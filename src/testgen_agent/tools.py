"""OpenAI-style tool schemas and the ToolExecutor used by the agent loop.

The tool set is condition-dependent:

* Base tools (all conditions): ``list_files``, ``search_code``, ``read_file``,
  ``write_test``, ``run_tests``, ``get_coverage``, ``finish``.
* Mutation tools (``M0`` and ``M1`` only): ``list_survivors``, ``show_mutant``.

Every tool result has the same shape::

    {"ok": bool, "summary": str, "data": Any, "raw_tail": str}

``raw_tail`` is always truncated to ``config["limits"]["raw_tail_chars"]`` and
large payloads in ``data`` are bounded by the ``limits`` section. Mutation
tools only ever expose mutants in the feedback split: holdout mutants are
never visible to the agent, and an unknown or holdout id is reported as
``not found in feedback set``.

For ``M1`` the surviving mutants also carry ``label`` + ``evidence`` computed
by :mod:`testgen_agent.mutation_labels`; ``M0`` results never contain label
keys.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .conditions import CONDITION_SPECS, Condition, parse_condition
from .errors import PathSecurityError
from .metrics import summarize_coverage, summarize_test_result
from .models import CoverageResult, Mutant, MutationSummary, TestRunResult
from .mutation_labels import UNKNOWN, summarize_labels
from .sandbox import EXCLUDED_DIRS, PathGuard, truncate_tail

MAX_LIST_ENTRIES = 2000
MAX_SEARCH_FILE_BYTES = 2 * 1024 * 1024
_MAX_SEARCH_SNIPPET_CHARS = 240

_BASE_TOOL_NAMES = (
    "list_files",
    "search_code",
    "read_file",
    "write_test",
    "run_tests",
    "get_coverage",
    "finish",
)
_MUTATION_TOOL_NAMES = ("list_survivors", "show_mutant")


def _fn(
    name: str,
    description: str,
    properties: Mapping[str, Any] | None = None,
    required: Iterable[str] | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "type": "object",
        "properties": dict(properties or {}),
        "required": list(required or []),
    }
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": params},
    }


def _base_tool_schemas() -> list[dict[str, Any]]:
    return [
        _fn(
            "list_files",
            "List files under a directory of the repository (recursive, sorted, relative to the repository root).",
            {
                "path": {
                    "type": "string",
                    "description": "Directory relative to the repository root (default '.').",
                    "default": ".",
                },
                "max_entries": {
                    "type": "integer",
                    "description": "Maximum number of entries to return (default 200).",
                    "default": 200,
                },
            },
        ),
        _fn(
            "search_code",
            "Search repository files for a literal text query and return the matching lines.",
            {
                "query": {"type": "string", "description": "Literal text to search for."},
                "path": {
                    "type": "string",
                    "description": "Directory (or file) to search, relative to the repository root (default '.').",
                    "default": ".",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of matches to return (default 50).",
                    "default": 50,
                },
            },
            ["query"],
        ),
        _fn(
            "read_file",
            "Read a range of lines from a repository file.",
            {
                "path": {"type": "string", "description": "File path relative to the repository root."},
                "start_line": {
                    "type": "integer",
                    "description": "First line to read, 1-based (default 1).",
                    "default": 1,
                },
                "end_line": {
                    "type": "integer",
                    "description": "Last line to read, inclusive (default 200).",
                    "default": 200,
                },
            },
            ["path"],
        ),
        _fn(
            "write_test",
            "Create or overwrite a test file under the generated test root. The path must be inside the generated test root and end with the test file suffix required by the language backend.",
            {
                "path": {
                    "type": "string",
                    "description": "Test file path relative to the repository root; must be inside the generated test root.",
                },
                "content": {"type": "string", "description": "Full UTF-8 content of the test file."},
            },
            ["path", "content"],
        ),
        _fn("run_tests", "Run the project's test suite and return the result.", {}),
        _fn(
            "get_coverage",
            "Collect line and branch coverage for the target source file and return uncovered lines and partially covered branches.",
            {},
        ),
        _fn(
            "finish",
            "Finish the current iteration and report a short summary. Set stop=true to end the whole run early.",
            {
                "summary": {"type": "string", "description": "Short summary of what was done."},
                "stop": {
                    "type": "boolean",
                    "description": "End the whole run early when true (default false).",
                    "default": False,
                },
            },
            ["summary"],
        ),
    ]


def _mutation_tool_schemas() -> list[dict[str, Any]]:
    return [
        _fn(
            "list_survivors",
            "List the surviving mutants in the feedback set with id, file, line, operator, description and diff summary.",
            {},
        ),
        _fn(
            "show_mutant",
            "Show details for one mutant in the feedback set.",
            {
                "mutant_id": {
                    "type": "string",
                    "description": "Mutant id as returned by list_survivors.",
                }
            },
            ["mutant_id"],
        ),
    ]


def tool_schemas(condition: "Condition | str") -> list[dict[str, Any]]:
    """Return the OpenAI tool schemas offered for ``condition``.

    ``list_survivors`` and ``show_mutant`` are included only for conditions
    with ``has_mutation_tools`` (M0 and M1); ``B1`` never sees them.
    """
    spec = CONDITION_SPECS[parse_condition(condition)]
    schemas = _base_tool_schemas()
    if spec.has_mutation_tools:
        # Keep ``finish`` as the last tool in the list.
        schemas = schemas[:-1] + _mutation_tool_schemas() + schemas[-1:]
    return schemas


def tool_names(condition: "Condition | str") -> list[str]:
    """Return the tool names offered for ``condition`` (in schema order)."""
    return [entry["function"]["name"] for entry in tool_schemas(condition)]


def resolve_test_file_suffix(probe: Any = None, backend: Any = None) -> str:
    """Return the test file suffix advertised by ``probe`` or ``backend``.

    The core has no language-specific default: it checks
    ``probe.test_file_suffix`` first and then ``backend.test_file_suffix``
    (attribute or zero-argument callable). The result is normalized to start
    with a dot (e.g. ``".java"``). Returns ``""`` when neither advertises a
    suffix.
    """
    for source in (probe, backend):
        if source is None:
            continue
        value = getattr(source, "test_file_suffix", None)
        if callable(value):
            try:
                value = value()
            except Exception:  # noqa: BLE001 - treat a failing suffix probe as absent
                value = None
        if value:
            text = str(value).strip()
            if text:
                return text if text.startswith(".") else "." + text
    return ""


@dataclass
class ToolState:
    """Mutable state shared between the agent runner and a ToolExecutor.

    A plain ``dict`` with the same keys is also accepted by
    :class:`ToolExecutor`; the executor reads and writes keys via attribute or
    mapping access so both forms work.
    """

    guard: PathGuard
    backend: Any
    sandbox_dir: Path
    target: str
    probe: Any
    condition: Condition
    config: dict[str, Any]
    feedback_mutants: list[Mutant] = field(default_factory=list)
    labels: dict[str, dict[str, Any]] = field(default_factory=dict)
    coverage_result: CoverageResult | None = None
    mutation_summary: MutationSummary | None = None
    feedback_ids: list[str] = field(default_factory=list)
    holdout_ids: list[str] = field(default_factory=list)
    protected_paths: list[str] = field(default_factory=list)
    test_result: TestRunResult | None = None


def _mutant_attr(mutant: Any, key: str, default: Any = None) -> Any:
    if isinstance(mutant, Mapping):
        return mutant.get(key, default)
    return getattr(mutant, key, default)


def _int_arg(args: Mapping[str, Any], key: str, default: int, *, minimum: int | None = None) -> int:
    raw = args.get(key, default)
    if raw is None:
        return int(default)
    if isinstance(raw, bool):
        raise ValueError(f"{key} must be an integer, got {raw!r}")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, float) and raw.is_integer():
        value = int(raw)
    elif isinstance(raw, str) and raw.strip().lstrip("+-").isdigit():
        value = int(raw.strip())
    else:
        raise ValueError(f"{key} must be an integer, got {raw!r}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{key} must be >= {minimum}, got {value}")
    return value


def _walk_files(start: Path):
    """Yield regular files below ``start`` (or ``start`` itself), skipping excluded dirs and symlinks."""
    if start.is_file():
        yield start
        return
    for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in EXCLUDED_DIRS and not os.path.islink(os.path.join(dirpath, d))
        )
        for name in sorted(filenames):
            full = Path(dirpath) / name
            if full.is_symlink() or not full.is_file():
                continue
            yield full


def _read_line_range(handle: Any, start_line: int, end_line: int, max_read_chars: int) -> tuple[int, str, bool]:
    """Stream a text handle and collect a bounded line range.

    Returns ``(total_lines, content, truncated)``. Only lines in
    ``[start_line, end_line]`` are kept and at most ``max_read_chars``
    characters are collected; the rest of the file is counted line by line
    without ever being loaded into memory.
    """
    parts: list[str] = []
    chars = 0
    truncated = False
    total = 0
    for lineno, raw_line in enumerate(handle, 1):
        total = lineno
        if lineno < start_line or lineno > end_line:
            continue
        if truncated:
            continue
        line = raw_line[:-1] if raw_line.endswith("\n") else raw_line
        separator = 1 if parts else 0
        available = max_read_chars - chars - separator
        if available < 0:
            truncated = True
            continue
        if len(line) > available:
            if available > 0:
                parts.append(line[:available])
                chars += separator + available
            truncated = True
            continue
        parts.append(line)
        chars += separator + len(line)
    return total, "\n".join(parts), truncated


class ToolExecutor:
    """Execute tool calls against the sandbox workspace.

    ``state`` is a :class:`ToolState`, a mapping, or any object exposing the
    same attributes: ``guard``, ``backend``, ``sandbox_dir``, ``target``,
    ``probe``, ``condition``, ``config``, ``feedback_mutants``, ``labels``,
    ``coverage_result``, ``mutation_summary``, ``feedback_ids``,
    ``holdout_ids``.
    """

    def __init__(self, state: Mapping[str, Any] | Any) -> None:
        self.state = state
        condition = self._get("condition")
        if condition is None:
            raise ValueError("ToolExecutor state requires a 'condition'")
        self.condition: Condition = parse_condition(condition)
        self.spec = CONDITION_SPECS[self.condition]
        self.finished = False
        self.finish_summary = ""
        self.finish_stop = False
        self.written_files: list[str] = []
        self.tool_call_count = 0

    # -- state access -------------------------------------------------------

    def _get(self, key: str, default: Any = None) -> Any:
        state = self.state
        if isinstance(state, Mapping):
            return state.get(key, default)
        return getattr(state, key, default)

    def _set(self, key: str, value: Any) -> None:
        state = self.state
        if isinstance(state, dict):
            state[key] = value
        else:
            try:
                setattr(state, key, value)
            except (AttributeError, TypeError):
                pass

    def set_evaluation_state(
        self,
        feedback_mutants: Iterable[Mutant] | None = None,
        labels: Mapping[str, Any] | None = None,
        coverage_result: CoverageResult | None = None,
        mutation_summary: MutationSummary | None = None,
        feedback_ids: Iterable[str] | None = None,
        holdout_ids: Iterable[str] | None = None,
    ) -> None:
        """Refresh the evaluation-derived state after each round.

        ``None`` leaves a field unchanged; pass an empty collection to clear.
        """
        if feedback_mutants is not None:
            self._set("feedback_mutants", list(feedback_mutants))
        if labels is not None:
            normalized: dict[str, dict[str, Any]] = {}
            for key, value in labels.items():
                if isinstance(value, Mapping):
                    normalized[str(key)] = {
                        "label": value.get("label", UNKNOWN),
                        "evidence": dict(value.get("evidence") or {}),
                    }
                else:
                    normalized[str(key)] = {"label": value, "evidence": {}}
            self._set("labels", normalized)
        if coverage_result is not None:
            self._set("coverage_result", coverage_result)
        if mutation_summary is not None:
            self._set("mutation_summary", mutation_summary)
        if feedback_ids is not None:
            self._set("feedback_ids", [str(i) for i in feedback_ids])
        if holdout_ids is not None:
            self._set("holdout_ids", [str(i) for i in holdout_ids])

    def reset_iteration(self) -> None:
        """Reset per-iteration finish flags (called by the runner each iteration)."""
        self.finished = False
        self.finish_summary = ""
        self.finish_stop = False

    # -- result helpers -----------------------------------------------------

    def _limits(self) -> Mapping[str, Any]:
        cfg = self._get("config") or {}
        if isinstance(cfg, Mapping):
            limits = cfg.get("limits")
            if isinstance(limits, Mapping):
                return limits
        return {}

    def _limit(self, key: str, default: int) -> int:
        """Return a positive integer limit.

        ``validate_config`` requires every ``limits.*`` value to be >= 1; if a
        caller bypasses validation and passes a non-positive value anyway, the
        default is used instead of silently disabling the limit.
        """
        try:
            value = int(self._limits().get(key, default))
        except (TypeError, ValueError):
            return default
        return value if value > 0 else default

    def _raw_limit(self) -> int:
        return self._limit("raw_tail_chars", 2000)

    def _ok(self, summary: str, data: Any = None, raw: str = "") -> dict[str, Any]:
        return {
            "ok": True,
            "summary": summary,
            "data": data,
            "raw_tail": truncate_tail(raw or "", self._raw_limit()),
        }

    def _err(self, message: str, data: Any = None, raw: str = "") -> dict[str, Any]:
        return {
            "ok": False,
            "summary": message,
            "data": data,
            "raw_tail": truncate_tail(raw or "", self._raw_limit()),
        }

    @staticmethod
    def _exc_message(exc: BaseException) -> str:
        text = str(exc).strip()
        if text:
            return text
        return type(exc).__name__

    def _guard(self) -> PathGuard:
        guard = self._get("guard")
        if guard is None:
            raise PathSecurityError("tool state has no PathGuard")
        return guard

    def _sandbox_dir(self) -> Path:
        return Path(self._get("sandbox_dir"))

    def _display_rel(self, guard: PathGuard, resolved: Path) -> str:
        try:
            rel = guard.to_rel(resolved)
        except PathSecurityError:
            return str(resolved)
        return rel or "."

    # -- dispatch -----------------------------------------------------------

    def _handlers(self) -> dict[str, Any]:
        handlers: dict[str, Any] = {
            "list_files": self._tool_list_files,
            "search_code": self._tool_search_code,
            "read_file": self._tool_read_file,
            "write_test": self._tool_write_test,
            "run_tests": self._tool_run_tests,
            "get_coverage": self._tool_get_coverage,
            "finish": self._tool_finish,
        }
        if self.spec.has_mutation_tools:
            handlers["list_survivors"] = self._tool_list_survivors
            handlers["show_mutant"] = self._tool_show_mutant
        return handlers

    def execute(self, name: Any, arguments: Any = None) -> dict[str, Any]:
        """Execute one tool call and always return a result dict.

        Unknown tools and exceptions never propagate: they become
        ``{"ok": False, "summary": <message>, ...}`` results.
        """
        args: Mapping[str, Any] = arguments if isinstance(arguments, Mapping) else {}
        if not isinstance(name, str) or not name:
            return self._err(f"unknown tool: {name!r}")
        handler = self._handlers().get(name)
        if handler is None:
            return self._err(f"unknown tool: {name}")
        self.tool_call_count += 1
        try:
            return handler(args)
        except Exception as exc:  # noqa: BLE001 - tool errors must not crash the loop
            return self._err(self._exc_message(exc))

    # -- file tools ---------------------------------------------------------

    def _tool_list_files(self, args: Mapping[str, Any]) -> dict[str, Any]:
        guard = self._guard()
        raw_path = args.get("path", ".")
        if raw_path is None:
            raw_path = "."
        resolved = guard.resolve_read(raw_path)
        max_entries = _int_arg(args, "max_entries", 200, minimum=1)
        max_entries = min(max_entries, MAX_LIST_ENTRIES)
        char_budget = self._limit("max_tool_output_chars", 8000)
        entries: list[str] = []
        used_chars = 0
        truncated = False
        if not resolved.is_dir() and not resolved.is_file():
            return self._err(f"not a file or directory: {raw_path!r}")
        for full in _walk_files(resolved):
            rel = guard.to_rel(full)
            if len(entries) >= max_entries or used_chars + len(rel) + 1 > char_budget:
                truncated = True
                break
            entries.append(rel)
            used_chars += len(rel) + 1
        display = self._display_rel(guard, resolved)
        data = {
            "path": display,
            "entries": entries,
            "count": len(entries),
            "truncated": truncated,
        }
        summary = f"listed {len(entries)} file(s) under {display}"
        if truncated:
            summary += " (truncated)"
        return self._ok(summary, data)

    def _tool_search_code(self, args: Mapping[str, Any]) -> dict[str, Any]:
        guard = self._guard()
        query = args.get("query")
        if not isinstance(query, str) or query == "":
            return self._err("query must be a non-empty string")
        raw_path = args.get("path", ".")
        if raw_path is None:
            raw_path = "."
        resolved = guard.resolve_read(raw_path)
        if not resolved.is_dir() and not resolved.is_file():
            return self._err(f"not a file or directory: {raw_path!r}")
        max_results = _int_arg(args, "max_results", 50, minimum=1)
        cap = self._limit("max_search_results", 50)
        max_results = min(max_results, cap)
        char_budget = self._limit("max_tool_output_chars", 8000)
        matches: list[dict[str, Any]] = []
        used_chars = 0
        truncated = False
        for full in _walk_files(resolved):
            try:
                if full.stat().st_size > MAX_SEARCH_FILE_BYTES:
                    continue
                raw = full.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:4096]:
                continue
            text = raw.decode("utf-8", errors="replace")
            rel = guard.to_rel(full)
            for lineno, line in enumerate(text.splitlines(), 1):
                if query not in line:
                    continue
                snippet = line.strip()
                if len(snippet) > _MAX_SEARCH_SNIPPET_CHARS:
                    snippet = snippet[: _MAX_SEARCH_SNIPPET_CHARS - 3] + "..."
                if len(matches) >= max_results or used_chars + len(rel) + len(snippet) + 8 > char_budget:
                    truncated = True
                    break
                matches.append({"file": rel, "line": lineno, "text": snippet})
                used_chars += len(rel) + len(snippet) + 8
            if truncated:
                break
        display = self._display_rel(guard, resolved)
        data = {
            "query": query,
            "path": display,
            "matches": matches,
            "count": len(matches),
            "truncated": truncated,
        }
        summary = f"{len(matches)} match(es) for {query!r} under {display}"
        if truncated:
            summary += " (truncated)"
        return self._ok(summary, data)

    def _tool_read_file(self, args: Mapping[str, Any]) -> dict[str, Any]:
        guard = self._guard()
        raw_path = args.get("path")
        if raw_path is None:
            return self._err("path is required")
        resolved = guard.resolve_read(raw_path)
        if not resolved.is_file():
            return self._err(f"not a file: {raw_path!r}")
        max_file_bytes = self._limit("max_file_bytes", 200000)
        try:
            size = resolved.stat().st_size
        except OSError as exc:
            return self._err(f"cannot read {raw_path!r}: {exc}")
        if size > max_file_bytes:
            return self._err(
                f"file too large: {size} bytes exceeds limits.max_file_bytes={max_file_bytes}"
            )
        max_read_lines = self._limit("max_read_lines", 400)
        max_read_chars = self._limit("max_read_chars", 8000)
        start_line = _int_arg(args, "start_line", 1, minimum=1)
        end_line = _int_arg(args, "end_line", 200, minimum=1)
        if end_line < start_line:
            return self._err(f"end_line ({end_line}) must be >= start_line ({start_line})")
        if end_line - start_line + 1 > max_read_lines:
            end_line = start_line + max_read_lines - 1
        rel = guard.to_rel(resolved)
        try:
            with open(resolved, "r", encoding="utf-8", errors="replace", newline=None) as handle:
                total, content, truncated = _read_line_range(
                    handle, start_line, end_line, max_read_chars
                )
        except OSError as exc:
            return self._err(f"cannot read {raw_path!r}: {exc}")
        if start_line > total:
            data = {
                "path": rel,
                "start_line": start_line,
                "end_line": start_line - 1,
                "total_lines": total,
                "content": "",
                "truncated": False,
            }
            return self._ok(
                f"read {rel}: start_line {start_line} is beyond the end of the file ({total} lines)",
                data,
            )
        actual_end = min(end_line, total)
        data = {
            "path": rel,
            "start_line": start_line,
            "end_line": actual_end,
            "total_lines": total,
            "content": content,
            "truncated": truncated,
        }
        summary = f"read {rel} lines {start_line}-{actual_end} of {total} ({len(content)} chars)"
        if truncated:
            summary += f" (truncated to {max_read_chars} chars)"
        return self._ok(summary, data)

    def _tool_write_test(self, args: Mapping[str, Any]) -> dict[str, Any]:
        guard = self._guard()
        raw_path = args.get("path")
        if raw_path is None:
            return self._err("path is required")
        content = args.get("content")
        if not isinstance(content, str):
            return self._err("content must be a string")
        # PathGuard rejects traversal, absolute paths, '~', NUL bytes, symlink
        # escapes, wrong suffixes and paths outside the generated test root.
        resolved = guard.resolve_write(raw_path)
        rel = guard.to_rel(resolved)
        protected = {str(p) for p in (self._get("protected_paths") or [])}
        existed = resolved.exists()
        if existed and rel in protected:
            return self._err(f"refusing to overwrite pre-existing file: {rel}")
        payload = content.encode("utf-8")
        max_bytes = self._limit("max_file_bytes", 200000)
        if len(payload) > max_bytes:
            return self._err(
                f"file too large: {len(payload)} bytes exceeds limits.max_file_bytes={max_bytes}"
            )
        try:
            resolved.parent.mkdir(parents=True, exist_ok=True)
            with open(resolved, "wb") as handle:
                handle.write(payload)
        except OSError as exc:
            return self._err(f"cannot write {rel}: {exc}")
        if rel not in self.written_files:
            self.written_files.append(rel)
        data = {
            "path": rel,
            "bytes": len(payload),
            "lines": len(content.splitlines()),
            "created": not existed,
        }
        return self._ok(f"wrote {rel} ({len(payload)} bytes)", data)

    # -- execution tools ----------------------------------------------------

    def _tool_run_tests(self, args: Mapping[str, Any]) -> dict[str, Any]:
        backend = self._get("backend")
        if backend is None:
            return self._err("no backend configured")
        cfg = self._get("config") or {}
        timeout_s = float(
            (cfg.get("execution") or {}).get("test_timeout_s", 300)
            if isinstance(cfg, Mapping)
            else 300
        )
        result = backend.run_tests(self._sandbox_dir(), timeout_s)
        self._set("test_result", result)
        data = summarize_test_result(result)
        if result.timed_out:
            status = "TIMED OUT"
        elif result.ok:
            status = "PASSED"
        else:
            status = "FAILED"
        summary = (
            f"tests {status}: {result.passed}/{result.total} passed, "
            f"{result.failed} failed, {result.errors} errors, {result.skipped} skipped "
            f"(exit {result.exit_code})"
        )
        if result.note:
            summary += f"; note: {result.note}"
        raw = "\n".join(part for part in (result.stdout_tail, result.stderr_tail) if part)
        if result.ok:
            return self._ok(summary, data, raw)
        return self._err(summary, data, raw)

    def _tool_get_coverage(self, args: Mapping[str, Any]) -> dict[str, Any]:
        backend = self._get("backend")
        if backend is None:
            return self._err("no backend configured")
        cfg = self._get("config") or {}
        timeout_s = float(
            (cfg.get("execution") or {}).get("coverage_timeout_s", 300)
            if isinstance(cfg, Mapping)
            else 300
        )
        target = self._get("target")
        result = backend.coverage(self._sandbox_dir(), target, timeout_s)
        self._set("coverage_result", result)
        data = summarize_coverage(result)
        if not result.available:
            summary = "coverage not available"
            if result.note:
                summary += f": {result.note}"
            return self._err(summary, data, result.note or "")
        line_cov = result.line_coverage
        branch_cov = result.branch_coverage
        line_text = f"{line_cov:.1f}%" if line_cov is not None else "n/a"
        branch_text = f"{branch_cov:.1f}%" if branch_cov is not None else "n/a"
        summary = (
            f"line coverage {line_text} ({result.lines_covered}/{result.lines_total} lines), "
            f"branch coverage {branch_text} "
            f"({result.branches_covered}/{result.branches_total} branches), "
            f"{len(result.uncovered_lines)} uncovered line(s), "
            f"{len(result.partial_branches)} partially covered branch(es)"
        )
        return self._ok(summary, data, result.note or "")

    # -- mutation tools (M0 / M1 only) -------------------------------------

    def _feedback_pool(self) -> list[Mutant]:
        holdout = {str(x) for x in (self._get("holdout_ids") or [])}
        feedback_ids_raw = self._get("feedback_ids")
        feedback_ids = {str(x) for x in (feedback_ids_raw or [])}
        pool: list[Mutant] = []
        for mutant in self._get("feedback_mutants") or []:
            mid = _mutant_attr(mutant, "id")
            if mid is None:
                continue
            mid = str(mid)
            if mid in holdout:
                continue
            if feedback_ids and mid not in feedback_ids:
                continue
            pool.append(mutant)
        return pool

    @staticmethod
    def _is_survivor(mutant: Any) -> bool:
        if hasattr(mutant, "is_survivor"):
            return bool(mutant.is_survivor())
        return _mutant_attr(mutant, "status") in ("survived", "no_coverage")

    def _feedback_survivors(self) -> list[Mutant]:
        survivors = [m for m in self._feedback_pool() if self._is_survivor(m)]
        survivors.sort(
            key=lambda m: (
                str(_mutant_attr(m, "file", "") or ""),
                int(_mutant_attr(m, "line", 0) or 0),
                str(_mutant_attr(m, "id", "") or ""),
            )
        )
        return survivors

    def _label_entry(self, mutant_id: str, is_survivor: bool) -> dict[str, Any]:
        labels = self._get("labels") or {}
        entry = labels.get(mutant_id) if isinstance(labels, Mapping) else None
        if isinstance(entry, Mapping) and entry.get("label"):
            evidence = entry.get("evidence")
            return {
                "label": str(entry.get("label")),
                "evidence": dict(evidence) if isinstance(evidence, Mapping) else {},
            }
        if is_survivor:
            return {"label": UNKNOWN, "evidence": {"reason": "label_not_computed"}}
        return {"label": None, "evidence": None}

    def _mutant_item(self, mutant: Any, include_label: bool, detailed: bool) -> dict[str, Any]:
        mid = str(_mutant_attr(mutant, "id", ""))
        item: dict[str, Any] = {
            "id": mid,
            "file": _mutant_attr(mutant, "file", ""),
            "line": _mutant_attr(mutant, "line", 0),
            "operator": _mutant_attr(mutant, "operator", ""),
            "description": _mutant_attr(mutant, "description", ""),
            "diff_summary": _mutant_attr(mutant, "diff_summary", ""),
        }
        if detailed:
            item["status"] = _mutant_attr(mutant, "status", "")
            item["raw_status"] = _mutant_attr(mutant, "raw_status", "")
            item["method"] = _mutant_attr(mutant, "method", "")
            item["killing_test"] = _mutant_attr(mutant, "killing_test", "")
        if include_label:
            item.update(self._label_entry(mid, self._is_survivor(mutant)))
        return item

    def _tool_list_survivors(self, args: Mapping[str, Any]) -> dict[str, Any]:
        if not self.spec.has_mutation_tools:  # pragma: no cover - guarded by dispatch
            return self._err("unknown tool: list_survivors")
        include_label = bool(self.spec.shows_labels)
        survivors = self._feedback_survivors()
        items = [self._mutant_item(m, include_label, detailed=False) for m in survivors]
        pool = self._feedback_pool()
        summary_obj = self._get("mutation_summary")
        total_mutants = None
        if summary_obj is not None:
            total_mutants = getattr(summary_obj, "total", None)
            if total_mutants is None and isinstance(summary_obj, Mapping):
                total_mutants = summary_obj.get("total")
        if total_mutants is None:
            total_mutants = len(pool)
        data: dict[str, Any] = {
            "survivors": items,
            "count": len(items),
            "feedback_total": len(pool),
            "total_mutants": int(total_mutants),
        }
        if include_label:
            labels = self._get("labels") or {}
            data["labels_summary"] = summarize_labels(
                {m_id: labels.get(m_id, {"label": UNKNOWN}) for m_id in
                 (str(_mutant_attr(m, "id", "")) for m in survivors)}
            )
        return self._ok(f"{len(items)} surviving mutant(s) in the feedback set", data)

    def _tool_show_mutant(self, args: Mapping[str, Any]) -> dict[str, Any]:
        if not self.spec.has_mutation_tools:  # pragma: no cover - guarded by dispatch
            return self._err("unknown tool: show_mutant")
        raw_id = args.get("mutant_id")
        if raw_id is None:
            raw_id = args.get("id")
        if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()):
            return self._err("mutant_id is required")
        mutant_id = str(raw_id).strip()
        include_label = bool(self.spec.shows_labels)
        for mutant in self._feedback_pool():
            if str(_mutant_attr(mutant, "id", "")) == mutant_id:
                item = self._mutant_item(mutant, include_label, detailed=True)
                return self._ok(f"mutant {mutant_id}", item)
        return self._err(f"mutant {mutant_id} not found in feedback set")

    # -- finish -------------------------------------------------------------

    def _tool_finish(self, args: Mapping[str, Any]) -> dict[str, Any]:
        summary = args.get("summary", "")
        if summary is None:
            summary = ""
        if not isinstance(summary, str):
            summary = str(summary)
        stop_raw = args.get("stop", False)
        if isinstance(stop_raw, str):
            stop = stop_raw.strip().lower() in ("true", "1", "yes")
        else:
            stop = bool(stop_raw)
        self.finished = True
        self.finish_summary = summary
        self.finish_stop = stop
        text = f"finish: {summary}" if summary else "finish"
        return self._ok(text, {"summary": summary, "stop": stop})


__all__ = [
    "ToolState",
    "ToolExecutor",
    "tool_schemas",
    "tool_names",
    "resolve_test_file_suffix",
]
