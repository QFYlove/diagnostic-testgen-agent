"""AgentRunner: the bounded test-generation loop for B0 / B1 / M0 / M1.

Phases
------
PREPARE
    Validate paths, hash the source repository, copy it into a temporary
    sandbox, probe it with the language backend, move hidden tests out of the
    sandbox (``out_dir/hidden_tests/``) and create the generated test root.
INTERACT
    B0 runs tests + coverage + mutation once on the sandbox and stops
    (``b0_completed``). B1/M0/M1 build an LLM, run an initial evaluation
    (iteration -1), then iterate: build the condition-specific feedback
    message, run a bounded model/tool loop, re-evaluate and record a round.
FINALIZE
    Compute final metrics (mutation score on the holdout split when one is
    configured, else on all mutants), verify the repository and sandbox are
    unchanged outside the generated test directory, and write the artifacts:
    config.json, report.json, report.md, trace.jsonl, tests_patch.diff,
    mutation_summary.json, generated_tests/, prompts.json, hidden_tests/.

The API key is only read from the environment (``LLM_API_KEY``); it is never
written to any artifact.
"""

from __future__ import annotations

import copy
import difflib
import fnmatch
import json
import os
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Mapping

from . import metrics, prompts
from .backends.base import LanguageBackend
from .conditions import CONDITION_SPECS, Condition, parse_condition
from .config import DEFAULT_CONFIG, deep_merge, llm_env_summary, validate_config
from .errors import (
    BackendError,
    ConfigError,
    LLMConfigError,
    LLMError,
    TestgenError,
    UnsupportedTargetError,
)
from .llm import FakeLLM, LLMClient, make_llm
from .models import (
    CoverageResult,
    LLMUsage,
    Mutant,
    MutationSummary,
    TestRunResult,
)
from .mutation_labels import UNKNOWN, label_mutants, summarize_labels
from .prompts import (
    FEEDBACK_TEMPLATE,
    PROMPT_VERSION,
    SYSTEM_PROMPT_TEMPLATE,
    build_feedback_message,
    build_system_prompt,
    prompt_hash,
)
from .report import write_report
from .sandbox import (
    PathGuard,
    changed_paths,
    clean_env,
    copy_repo,
    hash_tree,
    run_command,
    tree_digest,
)
from .tools import ToolExecutor, ToolState, resolve_test_file_suffix, tool_schemas
from .trace import TraceWriter, redact

SCHEMA_VERSION = "f1.0"
_STOP_REASON_ERRORS = ("error", "llm_error")


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _write_json(path: Path, data: Any) -> None:
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n",
        encoding="utf-8",
    )


def _subset_summary(
    summary: MutationSummary | None, ids: set[str]
) -> MutationSummary | None:
    """Return a MutationSummary restricted to the mutants whose id is in ``ids``."""
    if summary is None:
        return None
    mutants = [m for m in summary.mutants if m.id in ids]
    counts = {"killed": 0, "survived": 0, "no_coverage": 0, "timeout": 0, "other": 0}
    for mutant in mutants:
        counts[mutant.status] = counts.get(mutant.status, 0) + 1
    return MutationSummary(
        available=bool(summary.available),
        total=len(mutants),
        killed=counts["killed"],
        survived=counts["survived"],
        no_coverage=counts["no_coverage"],
        timeout=counts["timeout"],
        other=counts["other"],
        mutants=mutants,
        note=summary.note,
        report_path=summary.report_path,
    )


def _improved(previous: float | None, current: float | None) -> bool:
    if current is None:
        return False
    if previous is None:
        return True
    try:
        return float(current) > float(previous) + 1e-9
    except (TypeError, ValueError):
        return False


@dataclass
class Evaluation:
    """One complete evaluation of the sandbox workspace."""

    iteration: int
    tests: TestRunResult
    coverage: CoverageResult
    mutation: MutationSummary
    feedback_ids: list[str] = field(default_factory=list)
    holdout_ids: list[str] = field(default_factory=list)
    feedback_mutants: list[Mutant] = field(default_factory=list)
    feedback_survivors: list[Mutant] = field(default_factory=list)
    labels: dict[str, dict[str, Any]] = field(default_factory=dict)
    labels_summary: dict[str, int] = field(default_factory=dict)
    feedback_score: float | None = None
    holdout_score: float | None = None
    evaluation_score: float | None = None
    evaluation_score_killed_only: float | None = None
    evaluation_summary: MutationSummary | None = None
    mutation_record: dict[str, Any] = field(default_factory=dict)


class AgentRunner:
    """Drive one testgen-agent run (B0/B1/M0/M1) and write its artifacts."""

    def __init__(
        self,
        repo_path: "str | Path",
        target: str,
        condition: "str | Condition",
        out_dir: "str | Path",
        config: Mapping[str, Any] | None,
        backend: LanguageBackend | None = None,
        llm: LLMClient | None = None,
        env: Mapping[str, str] | None = None,
        keep_sandbox: bool = False,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        fake_script_path: "str | Path | None" = None,
        model_override: str | None = None,
        run_id: str | None = None,
    ) -> None:
        try:
            self.condition = parse_condition(condition)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
        if not isinstance(target, str) or not target.strip():
            raise ConfigError(f"target must be a non-empty relative path, got {target!r}")
        if backend is None:
            raise ConfigError(
                "backend is required: pass a LanguageBackend instance "
                "(e.g. get_backend('java')); the core has no default language backend"
            )
        self.repo_path = Path(repo_path)
        self.target = target.strip().replace("\\", "/")
        self.out_dir = Path(out_dir)
        self.config, cfg_fake_script = self._normalize_config(config)
        self.backend: LanguageBackend = backend
        self.llm: LLMClient | None = llm
        self.env: dict[str, str] = dict(os.environ) if env is None else dict(env)
        self.keep_sandbox = bool(keep_sandbox)
        self.clock: Callable[[], float] = clock or time.monotonic
        self.sleep: Callable[[float], None] = sleep or time.sleep
        self.fake_script_path = fake_script_path if fake_script_path is not None else cfg_fake_script
        self.model_override = model_override
        self.run_id = run_id
        self.spec = CONDITION_SPECS[self.condition]

        mode = self.config["llm"]["mode"]
        if self.condition == Condition.B0 or mode == "none":
            self.llm_kind = "none"
        else:
            self.llm_kind = mode if mode in ("api", "fake") else "none"
        self.model_name = ""
        self.is_real_api = False

        # Populated during PREPARE / INTERACT / FINALIZE.
        self.probe: Any = None
        self.target_rel = self.target
        self.repo_resolved: Path = self.repo_path
        self.repo_hashes_before: dict[str, str] = {}
        self.repo_hash_before = ""
        self.repo_commit: str | None = None
        self.repo_license: str | None = None
        self.sandbox_root: Path | None = None
        self.sandbox_repo: Path | None = None
        self.sandbox_hashes_before: dict[str, str] = {}
        self.protected_paths: list[str] = []
        self.hidden_tests: list[str] = []
        self.visible_tests: list[str] = []
        self.guard: PathGuard | None = None
        self.trace: TraceWriter | None = None
        self.tool_state: ToolState | None = None
        self.executor: ToolExecutor | None = None
        self.system_prompt = ""
        self.feedback_texts: list[dict[str, Any]] = []
        self.evals: list[Evaluation] = []
        self.initial_eval: Evaluation | None = None
        self.last_eval: Evaluation | None = None
        self.rounds: list[dict[str, Any]] = []
        self.total_usage = LLMUsage()
        self.total_model_calls = 0
        self.total_tool_calls = 0
        self.error_info: str | None = None
        self._run_start = 0.0

    # -- configuration ------------------------------------------------------

    @staticmethod
    def _normalize_config(
        config: Mapping[str, Any] | None,
    ) -> tuple[dict[str, Any], Any]:
        if config is None:
            raw: dict[str, Any] = {}
        elif isinstance(config, Mapping):
            raw = copy.deepcopy(dict(config))
        else:
            raise ConfigError(f"config must be a mapping, got {type(config).__name__}")
        cfg_fake_script = None
        llm_section = raw.get("llm")
        if isinstance(llm_section, dict) and "fake_script_path" in llm_section:
            # ``llm.fake_script_path`` is not part of the validated schema; it
            # is accepted as a convenience fallback for the fake LLM script.
            cfg_fake_script = llm_section.pop("fake_script_path")
        merged = deep_merge(DEFAULT_CONFIG, raw)
        validate_config(merged)
        return merged, cfg_fake_script

    # -- small helpers ------------------------------------------------------

    def _elapsed(self) -> float:
        return max(0.0, float(self.clock() - self._run_start))

    def _timed_out(self) -> bool:
        timeout = float(self.config["agent"]["timeout_seconds"])
        return self._elapsed() >= timeout

    def _budget_exhausted(self) -> bool:
        budget = int(self.config["agent"]["token_budget"])
        if budget <= 0:
            return True
        return self.total_usage.total_tokens >= budget

    def _usage_snapshot(self) -> LLMUsage:
        return LLMUsage(
            self.total_usage.prompt_tokens,
            self.total_usage.completion_tokens,
            self.total_usage.total_tokens,
        )

    def _usage_delta(self, start: LLMUsage) -> LLMUsage:
        return LLMUsage(
            self.total_usage.prompt_tokens - start.prompt_tokens,
            self.total_usage.completion_tokens - start.completion_tokens,
            self.total_usage.total_tokens - start.total_tokens,
        )

    def _emit_trace(self, event: str, **fields: Any) -> None:
        if self.trace is not None:
            self.trace.emit(event, **fields)

    @staticmethod
    def _exc_text(exc: BaseException) -> str:
        text = str(exc).strip()
        return text if text else type(exc).__name__

    def _generate_run_id(self) -> str:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        cond = self.condition.value.lower()
        repo_name = self.repo_path.resolve().name if self.repo_path.exists() else self.repo_path.name
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", repo_name.lower()).strip("-") or "repo"
        stem = re.sub(r"[^a-zA-Z0-9]+", "-", Path(self.target).stem.lower()).strip("-")
        parts = [stamp, cond, slug]
        if stem:
            parts.append(stem)
        return "-".join(parts)

    @staticmethod
    def _git_commit(repo: Path) -> str | None:
        if not (repo / ".git").exists():
            return None
        try:
            res = run_command(
                ["git", "-C", str(repo), "rev-parse", "HEAD"],
                cwd=repo,
                timeout_s=10,
                env=clean_env(),
            )
        except TestgenError:
            return None
        if res.exit_code == 0 and not res.timed_out:
            lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
            if lines:
                return lines[0]
        return None

    @staticmethod
    def _license_file(repo: Path) -> str | None:
        for name in ("LICENSE", "LICENSE.txt", "LICENSE.md"):
            if (repo / name).is_file():
                return name
        return None

    # -- PREPARE ------------------------------------------------------------

    def _prepare(self) -> None:
        repo = self.repo_path
        if not repo.is_dir():
            raise ConfigError(f"repository path does not exist or is not a directory: {repo}")
        repo_resolved = repo.resolve()
        out_resolved = self.out_dir.resolve()
        if _is_within(out_resolved, repo_resolved):
            raise ConfigError(
                f"out_dir must not be inside the repository: out_dir={self.out_dir} repo={repo}"
            )
        self.repo_resolved = repo_resolved
        self.repo_hashes_before = hash_tree(repo_resolved)
        self.repo_hash_before = tree_digest(self.repo_hashes_before)
        self.repo_commit = self._git_commit(repo_resolved)
        self.repo_license = self._license_file(repo_resolved)

        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / "hidden_tests").mkdir(parents=True, exist_ok=True)

        self.sandbox_root = Path(tempfile.mkdtemp(prefix="testgen-sandbox-"))
        self.sandbox_repo = self.sandbox_root / "repo"
        copy_repo(repo_resolved, self.sandbox_repo)

        probe = self._probe_sandbox()
        self.probe = probe
        target_rel = str(getattr(probe, "target_path", "") or self.target).replace("\\", "/")
        self.target_rel = target_rel
        target_path = Path(target_rel)
        if not target_path.is_absolute():
            target_path = self.sandbox_repo / target_path
        if not target_path.is_file():
            raise UnsupportedTargetError(
                f"target source file not found in repository: {self.target}"
            )

        self._split_hidden_tests()

        gen_root = str(getattr(probe, "generated_test_root", "") or "")
        if not gen_root:
            raise BackendError("backend probe did not report a generated_test_root")
        gen_dir = self.sandbox_repo / gen_root
        self.protected_paths = []
        if gen_dir.is_dir():
            for path in sorted(gen_dir.rglob("*")):
                if path.is_file():
                    self.protected_paths.append(path.relative_to(self.sandbox_repo).as_posix())
        gen_dir.mkdir(parents=True, exist_ok=True)
        self.sandbox_hashes_before = hash_tree(self.sandbox_repo)

        suffix = resolve_test_file_suffix(self.probe, self.backend)
        if not suffix:
            raise BackendError(
                "backend did not report a test file suffix "
                "(expected probe.test_file_suffix or backend.test_file_suffix)"
            )
        self.guard = PathGuard(
            self.sandbox_repo, allowed_write_dirs=[gen_root], allowed_write_suffixes=[suffix]
        )

        trace_path = self.out_dir / "trace.jsonl"
        if trace_path.exists():
            trace_path.unlink()
        self.trace = TraceWriter(trace_path, self.run_id)

        self.tool_state = ToolState(
            guard=self.guard,
            backend=self.backend,
            sandbox_dir=self.sandbox_repo,
            target=self.target_rel,
            probe=probe,
            condition=self.condition,
            config=self.config,
            feedback_mutants=[],
            labels={},
            coverage_result=None,
            mutation_summary=None,
            feedback_ids=[],
            holdout_ids=[],
            protected_paths=list(self.protected_paths),
        )
        self.executor = ToolExecutor(self.tool_state)

    def _probe_sandbox(self) -> Any:
        """Run backend.probe on the sandbox, rewriting sandbox paths in errors."""
        try:
            return self.backend.probe(self.sandbox_repo, self.target)
        except TestgenError as exc:
            message = str(exc).replace(str(self.sandbox_repo), str(self.repo_resolved))
            if message == str(exc):
                raise
            raise type(exc)(message) from exc

    def _split_hidden_tests(self) -> None:
        globs = [str(g) for g in (self.config["evaluation"].get("hidden_test_globs") or [])]
        all_tests = [
            str(t).replace("\\", "/")
            for t in (getattr(self.probe, "existing_test_files", None) or [])
        ]
        hidden: list[str] = []
        if globs:
            for rel in all_tests:
                base = PurePosixPath(rel).name
                if any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(base, g) for g in globs):
                    hidden.append(rel)
        self.hidden_tests = sorted(set(hidden))
        hidden_dir = self.out_dir / "hidden_tests"
        hidden_dir.mkdir(parents=True, exist_ok=True)
        for rel in self.hidden_tests:
            src = self.sandbox_repo / rel
            if not src.is_file():
                continue
            dst = hidden_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                dst.unlink()
            shutil.move(str(src), str(dst))
        try:
            remaining = [
                str(t).replace("\\", "/") for t in self.backend.list_test_files(self.sandbox_repo)
            ]
        except Exception:  # noqa: BLE001 - fall back to the probe listing
            hidden_set = set(self.hidden_tests)
            remaining = [t for t in all_tests if t not in hidden_set]
        self.visible_tests = sorted(remaining)

    def _cleanup(self) -> None:
        trace = getattr(self, "trace", None)
        if trace is not None:
            try:
                trace.close()
            except Exception:  # noqa: BLE001 - best effort
                pass
            self.trace = None
        sandbox_root = getattr(self, "sandbox_root", None)
        if sandbox_root is not None and not self.keep_sandbox:
            shutil.rmtree(sandbox_root, ignore_errors=True)

    # -- run ----------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        """Execute the run and return the report dict (also written to out_dir)."""
        if not self.run_id:
            self.run_id = self._generate_run_id()
        self._run_start = self.clock()
        try:
            self._prepare()
        except BaseException:
            self._cleanup()
            raise
        stop_reason: str | None = None
        error_info: str | None = None
        try:
            if self.condition == Condition.B0:
                stop_reason = self._run_b0()
            else:
                stop_reason = self._run_agent()
        except LLMError as exc:
            stop_reason = "llm_error"
            error_info = self.error_info or self._exc_text(exc)
        except Exception as exc:  # noqa: BLE001 - recorded in the error report
            stop_reason = "error"
            error_info = self.error_info or f"{type(exc).__name__}: {exc}"
        if error_info is None and stop_reason in _STOP_REASON_ERRORS:
            error_info = self.error_info
        try:
            return self._finalize(stop_reason or "error", error_info)
        finally:
            self._cleanup()

    # -- INTERACT: B0 -------------------------------------------------------

    def _run_b0(self) -> str:
        self._emit_trace(
            "run_start",
            condition=self.condition.value,
            target=self.target_rel,
            repo=str(self.repo_resolved),
            llm_kind="none",
            model="",
            max_iters=int(self.config["agent"]["max_iters"]),
            token_budget=int(self.config["agent"]["token_budget"]),
            timeout_seconds=float(self.config["agent"]["timeout_seconds"]),
            holdout_fraction=float(self.config["evaluation"]["holdout_fraction"]),
            split_seed=int(self.config["evaluation"]["split_seed"]),
        )
        start = self.clock()
        ev = self._evaluate(0)
        duration = max(0.0, float(self.clock() - start))
        self.initial_eval = ev
        self.last_eval = ev
        self.evals.append(ev)
        record = self._round_record(
            iteration=0,
            ev=ev,
            tokens_delta=LLMUsage(),
            tokens_cumulative=LLMUsage(),
            model_calls=0,
            tool_calls=0,
            duration_s=duration,
            stop_reason="b0_completed",
            iteration_stop_reason="b0",
        )
        self.rounds.append(record)
        self._emit_trace(
            "round_end",
            iteration=0,
            tests={
                "ok": ev.tests.ok,
                "total": ev.tests.total,
                "passed": ev.tests.passed,
                "failed": ev.tests.failed,
                "errors": ev.tests.errors,
                "skipped": ev.tests.skipped,
            },
            coverage={
                "line_coverage": ev.coverage.line_coverage if ev.coverage else None,
                "branch_coverage": ev.coverage.branch_coverage if ev.coverage else None,
            },
            mutation=dict(ev.mutation_record),
            survivors_detail_count=len(record["surviving_mutants"]),
            survivors_detail=list(record["surviving_mutants"]),
            tokens_cumulative=LLMUsage().to_dict(),
            duration_s=duration,
            stop_reason="b0_completed",
            iteration_stop_reason="b0",
        )
        return "b0_completed"

    # -- INTERACT: B1 / M0 / M1 --------------------------------------------

    def _run_agent(self) -> str:
        agent_cfg = self.config["agent"]
        max_iters = int(agent_cfg["max_iters"])
        max_calls_per_iter = int(agent_cfg["max_model_calls_per_iter"])
        max_calls_total = int(agent_cfg["max_model_calls_total"])
        max_tool_calls_per_iter = int(agent_cfg["max_tool_calls_per_iter"])
        no_improve_limit = int(agent_cfg["no_improve_limit"])

        llm = self.llm
        if llm is None:
            llm = make_llm(
                self.config,
                self.env,
                fake_script_path=self.fake_script_path,
                model_override=self.model_override,
            )
        if llm is None:
            raise LLMConfigError(
                f"condition {self.condition.value} requires an LLM, but llm.mode is 'none'; "
                "use llm.mode='fake' with a fake script, or llm.mode='api' with "
                "LLM_BASE_URL / LLM_API_KEY / LLM_MODEL set in the environment"
            )
        self.llm = llm
        kind = getattr(llm, "kind", "") or ""
        if kind not in ("api", "fake", "none"):
            kind = "fake" if isinstance(llm, FakeLLM) else "api"
        self.llm_kind = kind
        self.model_name = str(getattr(llm, "model", "") or "")
        self.is_real_api = self.llm_kind == "api"

        self._emit_trace(
            "run_start",
            condition=self.condition.value,
            target=self.target_rel,
            repo=str(self.repo_resolved),
            llm_kind=self.llm_kind,
            model=self.model_name,
            max_iters=max_iters,
            token_budget=int(agent_cfg["token_budget"]),
            timeout_seconds=float(agent_cfg["timeout_seconds"]),
            holdout_fraction=float(self.config["evaluation"]["holdout_fraction"]),
            split_seed=int(self.config["evaluation"]["split_seed"]),
        )

        tools = tool_schemas(self.condition)
        self.system_prompt = build_system_prompt(
            self.target_rel, self.probe.generated_test_root, self.probe.test_root
        )

        initial = self._evaluate(-1)
        self.initial_eval = initial
        self.last_eval = initial
        self.evals.append(initial)
        self._apply_eval(initial)

        prev = initial
        no_improve = 0
        stop_reason: str | None = None

        for iteration in range(max_iters):
            if self._timed_out():
                stop_reason = "timeout"
                break
            if self._budget_exhausted():
                stop_reason = "budget_exhausted"
                break
            if self.total_model_calls >= max_calls_total:
                stop_reason = "model_call_limit"
                break
            iter_start = self.clock()
            usage_start = self._usage_snapshot()
            iter_model_calls = 0
            iter_tool_calls = 0
            self._emit_trace(
                "iteration_start",
                iteration=iteration,
                max_iters=max_iters,
                tokens_used=self.total_usage.total_tokens,
                elapsed_s=self._elapsed(),
            )
            feedback_text = build_feedback_message(
                self._feedback_state(iteration, prev), self.condition
            )
            self.feedback_texts.append({"iteration": iteration, "text": feedback_text})
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": feedback_text},
            ]
            self.executor.reset_iteration()
            end_reason: str | None = None

            while True:
                if self._timed_out():
                    end_reason = "timeout"
                    break
                if self._budget_exhausted():
                    end_reason = "budget_exhausted"
                    break
                if iter_model_calls >= max_calls_per_iter:
                    end_reason = "max_model_calls_per_iter"
                    break
                if self.total_model_calls >= max_calls_total:
                    end_reason = "model_call_limit"
                    break
                if iter_tool_calls >= max_tool_calls_per_iter:
                    end_reason = "max_tool_calls_per_iter"
                    break
                call_start = self.clock()
                try:
                    response = llm.chat(messages, tools=tools)
                except LLMError as exc:
                    message = self._exc_text(exc)
                    self.error_info = message
                    self._emit_trace(
                        "model_call",
                        iteration=iteration,
                        call_index=self.total_model_calls + 1,
                        model=self.model_name,
                        error=message,
                        duration_s=self.clock() - call_start,
                    )
                    end_reason = "llm_error"
                    break
                call_duration = self.clock() - call_start
                usage = response.usage if isinstance(response.usage, LLMUsage) else LLMUsage()
                self.total_usage.add(usage)
                iter_model_calls += 1
                self.total_model_calls += 1
                self._emit_trace(
                    "model_call",
                    iteration=iteration,
                    call_index=self.total_model_calls,
                    model=self.model_name,
                    usage=usage.to_dict(),
                    finish_reason=response.finish_reason,
                    tool_calls=[tc.name for tc in response.tool_calls],
                    content_chars=len(response.content or ""),
                    duration_s=call_duration,
                )
                assistant: dict[str, Any] = {
                    "role": "assistant",
                    "content": response.content or "",
                }
                if response.tool_calls:
                    assistant["tool_calls"] = [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(
                                    tc.arguments if isinstance(tc.arguments, dict) else {},
                                    ensure_ascii=False,
                                ),
                            },
                        }
                        for tc in response.tool_calls
                    ]
                messages.append(assistant)
                if not response.tool_calls:
                    end_reason = "no_tool_calls"
                    break
                for tc in response.tool_calls:
                    if iter_tool_calls >= max_tool_calls_per_iter:
                        end_reason = "max_tool_calls_per_iter"
                        break
                    tool_start = self.clock()
                    result = self.executor.execute(tc.name, tc.arguments)
                    tool_duration = self.clock() - tool_start
                    iter_tool_calls += 1
                    self.total_tool_calls += 1
                    self._emit_trace(
                        "tool_call",
                        iteration=iteration,
                        name=tc.name,
                        arguments=redact(tc.arguments),
                        ok=bool(result.get("ok")),
                        summary=str(result.get("summary", ""))[:500],
                        duration_s=tool_duration,
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "name": tc.name,
                            "content": json.dumps(result, ensure_ascii=False, default=str),
                        }
                    )
                    if tc.name == "finish":
                        end_reason = "agent_stop" if self.executor.finish_stop else "finish"
                        break
                if end_reason in ("finish", "agent_stop", "max_tool_calls_per_iter"):
                    break
                if self._timed_out():
                    end_reason = "timeout"
                    break
                if self._budget_exhausted():
                    end_reason = "budget_exhausted"
                    break

            if end_reason == "timeout":
                stop_reason = "timeout"
                break
            if end_reason == "llm_error" and iter_tool_calls == 0:
                stop_reason = "llm_error"
                break

            ev = self._evaluate(iteration)
            iter_duration = max(0.0, float(self.clock() - iter_start))
            self.last_eval = ev
            self.evals.append(ev)
            tokens_delta = self._usage_delta(usage_start)
            tokens_cumulative = self._usage_snapshot()

            round_stop: str | None = None
            if end_reason == "llm_error":
                round_stop = "llm_error"
            elif end_reason == "agent_stop":
                round_stop = "agent_stop"
            elif self._timed_out():
                round_stop = "timeout"
            elif self._budget_exhausted():
                round_stop = "budget_exhausted"
            elif self.total_model_calls >= max_calls_total:
                round_stop = "model_call_limit"
            else:
                if self._is_progress(prev, ev):
                    no_improve = 0
                else:
                    no_improve += 1
                if (
                    iteration + 1 < max_iters
                    and no_improve_limit > 0
                    and no_improve >= no_improve_limit
                ):
                    round_stop = "no_progress"

            record = self._round_record(
                iteration=iteration,
                ev=ev,
                tokens_delta=tokens_delta,
                tokens_cumulative=tokens_cumulative,
                model_calls=iter_model_calls,
                tool_calls=iter_tool_calls,
                duration_s=iter_duration,
                stop_reason=round_stop,
                iteration_stop_reason=end_reason,
            )
            self.rounds.append(record)
            self._emit_trace(
                "round_end",
                iteration=iteration,
                tests={
                    "ok": ev.tests.ok,
                    "total": ev.tests.total,
                    "passed": ev.tests.passed,
                    "failed": ev.tests.failed,
                    "errors": ev.tests.errors,
                    "skipped": ev.tests.skipped,
                },
                coverage={
                    "line_coverage": ev.coverage.line_coverage if ev.coverage else None,
                    "branch_coverage": ev.coverage.branch_coverage if ev.coverage else None,
                },
                mutation=dict(ev.mutation_record),
                survivors_detail_count=len(record["surviving_mutants"]),
                survivors_detail=list(record["surviving_mutants"]),
                tokens_cumulative=tokens_cumulative.to_dict(),
                duration_s=iter_duration,
                stop_reason=round_stop,
                iteration_stop_reason=end_reason,
            )
            self._apply_eval(ev)
            prev = ev
            if round_stop is not None:
                stop_reason = round_stop
                break
        else:
            stop_reason = "max_iters"
        return stop_reason or "max_iters"

    # -- evaluation ---------------------------------------------------------

    def _evaluate(self, iteration: int) -> Evaluation:
        exec_cfg = self.config["execution"]
        tests = self.backend.run_tests(
            self.sandbox_repo, float(exec_cfg["test_timeout_s"])
        )
        coverage = self.backend.coverage(
            self.sandbox_repo, self.target_rel, float(exec_cfg["coverage_timeout_s"])
        )
        mutation = self.backend.run_mutation(
            self.sandbox_repo, self.target_rel, float(exec_cfg["mutation_timeout_s"])
        )
        return self._build_evaluation(iteration, tests, coverage, mutation)

    def _build_evaluation(
        self,
        iteration: int,
        tests: TestRunResult,
        coverage: CoverageResult,
        mutation: MutationSummary,
    ) -> Evaluation:
        mutants = list(mutation.mutants) if mutation is not None else []
        eval_cfg = self.config["evaluation"]
        feedback_ids, holdout_ids = metrics.split_mutants(
            mutants, float(eval_cfg["holdout_fraction"]), int(eval_cfg["split_seed"])
        )
        feedback_set = set(feedback_ids)
        holdout_set = set(holdout_ids)
        feedback_mutants = [m for m in mutants if m.id in feedback_set]
        feedback_survivors = [m for m in feedback_mutants if m.is_survivor()]

        labels: dict[str, dict[str, Any]] = {}
        labels_summary: dict[str, int] = {}
        if self.spec.shows_labels:
            labels = label_mutants(feedback_survivors, coverage)
            labels_summary = summarize_labels(labels)

        feedback_summary = _subset_summary(mutation, feedback_set)
        feedback_score = metrics.mutation_score(feedback_summary)
        if holdout_set:
            evaluation_summary = _subset_summary(mutation, holdout_set)
            holdout_score = metrics.mutation_score(evaluation_summary)
        else:
            evaluation_summary = mutation
            holdout_score = None
        evaluation_score = metrics.mutation_score(evaluation_summary)
        evaluation_score_killed_only = metrics.mutation_score_killed_only(evaluation_summary)
        mutation_record = self._mutation_record(
            mutation,
            feedback_score=feedback_score,
            holdout_score=holdout_score,
            evaluation_score=evaluation_score,
            survivor_count=len(feedback_survivors),
        )
        return Evaluation(
            iteration=iteration,
            tests=tests,
            coverage=coverage,
            mutation=mutation,
            feedback_ids=list(feedback_ids),
            holdout_ids=list(holdout_ids),
            feedback_mutants=feedback_mutants,
            feedback_survivors=feedback_survivors,
            labels=labels,
            labels_summary=labels_summary,
            feedback_score=feedback_score,
            holdout_score=holdout_score,
            evaluation_score=evaluation_score,
            evaluation_score_killed_only=evaluation_score_killed_only,
            evaluation_summary=evaluation_summary,
            mutation_record=mutation_record,
        )

    @staticmethod
    def _mutation_record(
        summary: MutationSummary | None,
        *,
        feedback_score: float | None,
        holdout_score: float | None,
        evaluation_score: float | None,
        survivor_count: int,
    ) -> dict[str, Any]:
        record = metrics.mutation_counts(summary)
        record["score"] = metrics.mutation_score(summary)
        record["score_killed_only"] = metrics.mutation_score_killed_only(summary)
        record["feedback_score"] = feedback_score
        record["holdout_score"] = holdout_score
        record["evaluation_score"] = evaluation_score
        record["survivors"] = int(survivor_count)
        record["note"] = getattr(summary, "note", "") if summary is not None else ""
        record["report_path"] = getattr(summary, "report_path", None) if summary is not None else None
        return record

    def _apply_eval(self, ev: Evaluation) -> None:
        if self.executor is None:
            return
        self.executor.set_evaluation_state(
            feedback_mutants=ev.feedback_mutants,
            labels=ev.labels if self.spec.shows_labels else {},
            coverage_result=ev.coverage,
            mutation_summary=ev.mutation,
            feedback_ids=ev.feedback_ids,
            holdout_ids=ev.holdout_ids,
        )

    def _is_progress(self, prev: Evaluation, cur: Evaluation) -> bool:
        prev_branch = prev.coverage.branch_coverage if prev.coverage is not None else None
        cur_branch = cur.coverage.branch_coverage if cur.coverage is not None else None
        if _improved(prev_branch, cur_branch):
            return True
        return _improved(prev.feedback_score, cur.feedback_score)

    def _feedback_state(self, iteration: int, ev: Evaluation) -> dict[str, Any]:
        agent_cfg = self.config["agent"]
        state: dict[str, Any] = {
            "iteration": iteration,
            "max_iters": int(agent_cfg["max_iters"]),
            "target_path": self.target_rel,
            "generated_test_root": self.probe.generated_test_root,
            "tokens_used": self.total_usage.total_tokens,
            "token_budget": int(agent_cfg["token_budget"]),
            "model_calls": self.total_model_calls,
            "max_model_calls": int(agent_cfg["max_model_calls_total"]),
            "elapsed_s": self._elapsed(),
            "timeout_seconds": float(agent_cfg["timeout_seconds"]),
            "tests": metrics.summarize_test_result(ev.tests),
            "coverage": metrics.summarize_coverage(ev.coverage),
            "feedback_total": len(ev.feedback_ids),
            "total_mutants": len(ev.mutation.mutants) if ev.mutation is not None else 0,
            "survivors": [],
        }
        if self.spec.shows_mutants:
            survivors: list[dict[str, Any]] = []
            for mutant in ev.feedback_survivors:
                item: dict[str, Any] = {
                    "id": mutant.id,
                    "file": mutant.file,
                    "line": mutant.line,
                    "operator": mutant.operator,
                    "description": mutant.description,
                    "diff_summary": mutant.diff_summary,
                }
                if self.spec.shows_labels:
                    entry = ev.labels.get(mutant.id) or {}
                    item["label"] = entry.get("label") or UNKNOWN
                survivors.append(item)
            state["survivors"] = survivors
            if self.spec.shows_labels:
                state["labels_summary"] = dict(ev.labels_summary)
        return state

    def _survivor_details(self, ev: Evaluation) -> list[dict[str, Any]]:
        """Per-survivor detail records for the feedback set.

        Every condition records the feedback-set survivors with ``id``,
        ``file``, ``line``, ``operator``, ``status``, ``description`` and
        ``diff_summary``. Only M1 (``self.spec.shows_labels``) adds ``label``
        (from ``ev.labels``, falling back to ``UNKNOWN``).
        """
        items: list[dict[str, Any]] = []
        for mutant in ev.feedback_survivors:
            item: dict[str, Any] = {
                "id": mutant.id,
                "file": mutant.file,
                "line": mutant.line,
                "operator": mutant.operator,
                "status": mutant.status,
                "description": mutant.description,
                "diff_summary": mutant.diff_summary,
            }
            if self.spec.shows_labels:
                entry = ev.labels.get(mutant.id) or {}
                item["label"] = entry.get("label") or UNKNOWN
            items.append(item)
        return items

    def _round_record(
        self,
        *,
        iteration: int,
        ev: Evaluation,
        tokens_delta: LLMUsage,
        tokens_cumulative: LLMUsage,
        model_calls: int,
        tool_calls: int,
        duration_s: float,
        stop_reason: str | None,
        iteration_stop_reason: str | None,
    ) -> dict[str, Any]:
        record: dict[str, Any] = {
            "iteration": iteration,
            "tests": metrics.summarize_test_result(ev.tests),
            "coverage": metrics.summarize_coverage(ev.coverage),
            "mutation": dict(ev.mutation_record),
            "surviving_mutants": self._survivor_details(ev),
            "tokens_delta": tokens_delta.to_dict(),
            "tokens_cumulative": tokens_cumulative.to_dict(),
            "model_calls": int(model_calls),
            "tool_calls": int(tool_calls),
            "duration_s": float(duration_s),
            "generated_test_files": self._generated_test_files(),
            "stop_reason": stop_reason,
            "iteration_stop_reason": iteration_stop_reason,
        }
        if self.spec.shows_labels:
            record["survivors_by_label"] = dict(ev.labels_summary)
        return record

    def _generated_test_files(self) -> list[str]:
        if self.probe is None or self.sandbox_repo is None:
            return []
        gen_root = str(getattr(self.probe, "generated_test_root", "") or "")
        if not gen_root:
            return []
        gen_dir = self.sandbox_repo / gen_root
        if not gen_dir.is_dir():
            return []
        files: list[str] = []
        for path in sorted(gen_dir.rglob("*")):
            if path.is_file() and not path.is_symlink():
                files.append(path.relative_to(self.sandbox_repo).as_posix())
        return files

    # -- FINALIZE -----------------------------------------------------------

    def _finalize(self, stop_reason: str, error_info: str | None) -> dict[str, Any]:
        elapsed_s = self._elapsed()
        status = "error" if stop_reason in _STOP_REASON_ERRORS else "ok"

        repo_hashes_after = hash_tree(self.repo_resolved)
        repo_hash_after = tree_digest(repo_hashes_after)
        repo_unchanged = repo_hash_after == self.repo_hash_before
        changed_repo = changed_paths(self.repo_hashes_before, repo_hashes_after)

        sandbox_hashes_after = hash_tree(self.sandbox_repo)
        changed_sandbox = changed_paths(self.sandbox_hashes_before, sandbox_hashes_after)
        gen_root = str(getattr(self.probe, "generated_test_root", "") or "")
        gen_prefix = (gen_root.rstrip("/") + "/") if gen_root else None
        changed_outside = [
            path
            for path in changed_sandbox
            if not (
                gen_root
                and (
                    path == gen_root
                    or (gen_prefix is not None and path.startswith(gen_prefix))
                )
            )
        ]

        generated_files = self._generated_test_files()

        # generated_tests/ (copy of the generated test dir, relative to its root)
        gen_copy_dir = self.out_dir / "generated_tests"
        if gen_copy_dir.exists():
            shutil.rmtree(gen_copy_dir, ignore_errors=True)
        gen_copy_dir.mkdir(parents=True, exist_ok=True)
        if gen_root:
            gen_dir = self.sandbox_repo / gen_root
            if gen_dir.is_dir():
                for path in sorted(gen_dir.rglob("*")):
                    if path.is_file() and not path.is_symlink():
                        dst = gen_copy_dir / path.relative_to(gen_dir)
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(path, dst)

        # tests_patch.diff
        patch_text = self._build_tests_patch(generated_files)
        (self.out_dir / "tests_patch.diff").write_text(patch_text, encoding="utf-8")

        # mutation_summary.json
        _write_json(
            self.out_dir / "mutation_summary.json",
            self._mutation_summary_artifact(self.last_eval),
        )

        # prompts.json
        prompt_info = self._prompt_info()
        prompts_artifact = {
            "prompt_version": prompt_info["version"],
            "prompt_hash": prompt_info["hash"],
            "condition": self.condition.value,
            "used": self.condition != Condition.B0,
            "system_prompt": self.system_prompt if self.condition != Condition.B0 else "",
            "feedback": list(self.feedback_texts) if self.condition != Condition.B0 else [],
        }
        _write_json(self.out_dir / "prompts.json", prompts_artifact)

        # config.json (effective config + llm mode/model + env presence flags; NO key)
        config_artifact = {
            "run_id": self.run_id,
            "condition": self.condition.value,
            "target": self.target_rel,
            "config": copy.deepcopy(self.config),
            "llm": {
                "mode": self.config["llm"]["mode"],
                "model": self.model_name,
                "llm_kind": self.llm_kind,
                "is_real_api": self.is_real_api,
                "temperature": self.config["llm"]["temperature"],
                "max_tokens": self.config["llm"]["max_tokens"],
            },
            "env": llm_env_summary(self.env),
        }
        _write_json(self.out_dir / "config.json", config_artifact)

        # trace stop / run_end, then close the writer
        self._emit_trace("stop", stop_reason=stop_reason, status=status, error=error_info)
        self._emit_trace(
            "run_end",
            stop_reason=stop_reason,
            status=status,
            elapsed_s=elapsed_s,
            tokens=self.total_usage.to_dict(),
            model_calls=self.total_model_calls,
            tool_calls=self.total_tool_calls,
            rounds=len(self.rounds),
        )
        if self.trace is not None:
            self.trace.close()
            self.trace = None

        artifacts = {
            "report_json": "report.json",
            "report_md": "report.md",
            "config": "config.json",
            "trace": "trace.jsonl",
            "tests_patch": "tests_patch.diff",
            "mutation_summary": "mutation_summary.json",
            "prompts": "prompts.json",
            "generated_tests": "generated_tests",
            "hidden_tests": "hidden_tests",
        }
        report = self._build_report(
            stop_reason=stop_reason,
            status=status,
            error_info=error_info,
            elapsed_s=elapsed_s,
            repo_hash_after=repo_hash_after,
            repo_unchanged=repo_unchanged,
            changed_repo=changed_repo,
            changed_outside=changed_outside,
            generated_files=generated_files,
            artifacts=artifacts,
        )
        write_report(self.out_dir, report)
        return report

    def _build_tests_patch(self, generated_files: list[str]) -> str:
        gen_root = str(getattr(self.probe, "generated_test_root", "") or "")
        if not gen_root:
            return ""
        rels: set[str] = set(generated_files)
        orig_gen = self.repo_resolved / gen_root
        if orig_gen.is_dir():
            for path in orig_gen.rglob("*"):
                if path.is_file():
                    rels.add(path.relative_to(self.repo_resolved).as_posix())
        chunks: list[str] = []
        for rel in sorted(rels):
            old_path = self.repo_resolved / rel
            new_path = self.sandbox_repo / rel
            old_text = (
                old_path.read_text(encoding="utf-8", errors="replace")
                if old_path.is_file()
                else None
            )
            new_text = (
                new_path.read_text(encoding="utf-8", errors="replace")
                if new_path.is_file()
                else None
            )
            if old_text == new_text:
                continue
            old_lines = old_text.splitlines(keepends=True) if old_text is not None else []
            new_lines = new_text.splitlines(keepends=True) if new_text is not None else []
            fromfile = f"a/{rel}" if old_text is not None else "/dev/null"
            tofile = f"b/{rel}" if new_text is not None else "/dev/null"
            diff_lines = list(
                difflib.unified_diff(old_lines, new_lines, fromfile=fromfile, tofile=tofile, n=3)
            )
            if not diff_lines:
                continue
            header = f"diff --git a/{rel} b/{rel}\n"
            if old_text is None:
                header += "new file mode 100644\n"
            body: list[str] = []
            for line in diff_lines:
                if line.endswith("\n"):
                    body.append(line)
                else:
                    body.append(line + "\n\\ No newline at end of file\n")
            chunks.append(header + "".join(body))
        return "".join(chunks)

    def _mutation_summary_artifact(self, ev: Evaluation | None) -> dict[str, Any]:
        eval_cfg = self.config["evaluation"]
        split_info = {
            "feedback_count": len(ev.feedback_ids) if ev is not None else 0,
            "holdout_count": len(ev.holdout_ids) if ev is not None else 0,
            "holdout_fraction": float(eval_cfg["holdout_fraction"]),
            "split_seed": int(eval_cfg["split_seed"]),
            "uses_holdout": bool(ev.holdout_ids) if ev is not None else False,
        }
        data: dict[str, Any] = {
            "available": False,
            "total": 0,
            "killed": 0,
            "survived": 0,
            "no_coverage": 0,
            "timeout": 0,
            "other": 0,
            "effective_total": 0,
            "score": None,
            "score_killed_only": None,
            "evaluation_score": None,
            "feedback_score": None,
            "holdout_score": None,
            "note": "",
            "report_path": None,
            "split": split_info,
            "mutants": [],
        }
        if ev is None or ev.mutation is None:
            if self.spec.shows_labels:
                data["labels_summary"] = {}
            return data
        summary = ev.mutation
        data.update(metrics.mutation_counts(summary))
        data["score"] = metrics.mutation_score(summary)
        data["score_killed_only"] = metrics.mutation_score_killed_only(summary)
        data["evaluation_score"] = ev.evaluation_score
        data["feedback_score"] = ev.feedback_score
        data["holdout_score"] = ev.holdout_score
        data["note"] = summary.note
        data["report_path"] = summary.report_path
        feedback_set = set(ev.feedback_ids)
        holdout_set = set(ev.holdout_ids)
        mutants: list[dict[str, Any]] = []
        for mutant in summary.mutants:
            entry: dict[str, Any] = {
                "id": mutant.id,
                "file": mutant.file,
                "line": mutant.line,
                "operator": mutant.operator,
                "description": mutant.description,
                "diff_summary": mutant.diff_summary,
                "status": mutant.status,
                "raw_status": mutant.raw_status,
                "method": mutant.method,
                "killing_test": mutant.killing_test,
                "split": (
                    "feedback"
                    if mutant.id in feedback_set
                    else ("holdout" if mutant.id in holdout_set else "unassigned")
                ),
            }
            if self.spec.shows_labels:
                label_entry = ev.labels.get(mutant.id)
                if label_entry is not None:
                    entry["label"] = label_entry.get("label", UNKNOWN)
                    entry["evidence"] = label_entry.get("evidence", {})
            mutants.append(entry)
        data["mutants"] = mutants
        if self.spec.shows_labels:
            data["labels_summary"] = dict(ev.labels_summary)
        return data

    @staticmethod
    def _prompt_info() -> dict[str, str]:
        return {
            "version": PROMPT_VERSION,
            "hash": prompt_hash(SYSTEM_PROMPT_TEMPLATE, FEEDBACK_TEMPLATE),
        }

    @staticmethod
    def _eval_summary(ev: Evaluation | None) -> dict[str, Any] | None:
        if ev is None:
            return None
        return {
            "iteration": ev.iteration,
            "tests": metrics.summarize_test_result(ev.tests),
            "coverage": metrics.summarize_coverage(ev.coverage),
            "mutation": dict(ev.mutation_record),
        }

    def _final_metrics(self, ev: Evaluation | None) -> dict[str, Any]:
        if ev is None:
            counts = metrics.mutation_counts(None)
            return {
                "line_coverage": None,
                "branch_coverage": None,
                "mutation_score": None,
                "mutation_score_killed_only": None,
                "mutation_counts": counts,
                "mutation_counts_all": counts,
                "mutation_score_feedback": None,
                "mutation_score_holdout": None,
                "mutation_score_all": None,
                "test_total": 0,
                "test_passed": 0,
                "test_failed": 0,
                "test_errors": 0,
                "test_skipped": 0,
                "survivors_by_label": {},
                "target_kill": {"total": 0, "killed": 0, "by_label": {}},
                "evaluation_set": "none",
            }
        tests = ev.tests
        coverage = ev.coverage
        evaluated = ev.evaluation_summary if ev.evaluation_summary is not None else ev.mutation
        counts = metrics.mutation_counts(evaluated)
        counts_all = metrics.mutation_counts(ev.mutation)
        target_kill: dict[str, Any] = {"total": 0, "killed": 0, "by_label": {}}
        if len(self.evals) >= 2 and self.evals[-1] is ev:
            previous = self.evals[-2]
            prev_items: list[dict[str, Any]] = []
            for mutant in previous.feedback_survivors:
                label = None
                if self.spec.shows_labels:
                    label = (previous.labels.get(mutant.id) or {}).get("label")
                prev_items.append({"id": mutant.id, "label": label})
            target_kill = metrics.target_kill_stats(prev_items, ev.mutation)
        return {
            "line_coverage": coverage.line_coverage if coverage is not None else None,
            "branch_coverage": coverage.branch_coverage if coverage is not None else None,
            "mutation_score": ev.evaluation_score,
            "mutation_score_killed_only": ev.evaluation_score_killed_only,
            "mutation_counts": counts,
            "mutation_counts_all": counts_all,
            "mutation_score_feedback": ev.feedback_score,
            "mutation_score_holdout": ev.holdout_score,
            "mutation_score_all": metrics.mutation_score(ev.mutation),
            "test_total": tests.total,
            "test_passed": tests.passed,
            "test_failed": tests.failed,
            "test_errors": tests.errors,
            "test_skipped": tests.skipped,
            "survivors_by_label": dict(ev.labels_summary) if self.spec.shows_labels else {},
            "target_kill": target_kill,
            "evaluation_set": "holdout" if ev.holdout_ids else "all",
        }

    def _build_report(
        self,
        *,
        stop_reason: str,
        status: str,
        error_info: str | None,
        elapsed_s: float,
        repo_hash_after: str,
        repo_unchanged: bool,
        changed_repo: list[str],
        changed_outside: list[str],
        generated_files: list[str],
        artifacts: dict[str, str],
    ) -> dict[str, Any]:
        cfg = self.config
        eval_cfg = cfg["evaluation"]
        last = self.last_eval
        initial = self.initial_eval
        feedback_count = len(last.feedback_ids) if last is not None else 0
        holdout_count = len(last.holdout_ids) if last is not None else 0
        mutation_split = {
            "feedback_count": feedback_count,
            "holdout_count": holdout_count,
            "holdout_fraction": float(eval_cfg["holdout_fraction"]),
            "split_seed": int(eval_cfg["split_seed"]),
            "uses_holdout": holdout_count > 0,
        }
        prompt_info = self._prompt_info()
        probe_dict = None
        if self.probe is not None and hasattr(self.probe, "to_dict"):
            try:
                probe_dict = self.probe.to_dict()
            except Exception:  # noqa: BLE001 - probe metadata is informational
                probe_dict = None
        return {
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "condition": self.condition.value,
            "target": self.target_rel,
            "status": status,
            "stop_reason": stop_reason,
            "error": error_info,
            "repo": {
                "path": str(self.repo_resolved),
                "commit": self.repo_commit,
                "license": self.repo_license,
                "hash_before": self.repo_hash_before,
                "hash_after": repo_hash_after,
                "unchanged": repo_unchanged,
                "changed_paths": changed_repo,
                "sandbox_changed_outside_generated": changed_outside,
            },
            "model": {
                "provider": "openai-compatible",
                "model": self.model_name,
                "llm_kind": self.llm_kind,
                "is_real_api": self.is_real_api,
                "temperature": cfg["llm"]["temperature"],
                "max_tokens": cfg["llm"]["max_tokens"],
            },
            "prompt": {
                "version": prompt_info["version"],
                "hash": prompt_info["hash"],
                "used": self.condition != Condition.B0,
            },
            "config": copy.deepcopy(cfg),
            "budget": {
                "max_iters": int(cfg["agent"]["max_iters"]),
                "token_budget": int(cfg["agent"]["token_budget"]),
                "timeout_seconds": float(cfg["agent"]["timeout_seconds"]),
                "tokens_used": self.total_usage.total_tokens,
                "prompt_tokens": self.total_usage.prompt_tokens,
                "completion_tokens": self.total_usage.completion_tokens,
                "model_calls": self.total_model_calls,
                "tool_calls": self.total_tool_calls,
                "elapsed_s": elapsed_s,
            },
            "mutation_split": mutation_split,
            "tests": {
                "visible": list(self.visible_tests),
                "hidden": list(self.hidden_tests),
                "generated": list(generated_files),
            },
            "rounds": list(self.rounds),
            "initial": self._eval_summary(initial),
            "final": self._eval_summary(last),
            "metrics": self._final_metrics(last),
            "artifacts": dict(artifacts),
            "is_real_api": self.is_real_api,
            "uses_holdout": mutation_split["uses_holdout"],
            "probe": probe_dict,
            "sandbox": {
                "kept": bool(self.keep_sandbox),
                "path": (
                    str(self.sandbox_root)
                    if (self.keep_sandbox and self.sandbox_root is not None)
                    else None
                ),
            },
        }


__all__ = ["AgentRunner", "Evaluation", "SCHEMA_VERSION"]
