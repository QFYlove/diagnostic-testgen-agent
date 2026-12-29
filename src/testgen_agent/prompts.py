"""Prompt templates and builders for B1 / M0 / M1.

B1, M0 and M1 share the same system prompt, prompt skeleton, budgets and
termination rules. Only the condition-specific ``feedback_section`` differs:

* B1: empty (no mutation wording appears anywhere in the prompt).
* M0: "Surviving mutants" section (id, file, line, operator, description,
  diff summary).
* M1: M0 plus a per-survivor coverage label and the label legend.
"""

from __future__ import annotations

import hashlib
from typing import Any, Mapping

from .conditions import CONDITION_SPECS, Condition, parse_condition
from .mutation_labels import EXECUTED_NOT_DETECTED, UNCOVERED, UNKNOWN

PROMPT_VERSION = "f1.0"

SYSTEM_PROMPT_TEMPLATE = """You are a code test-generation agent. Your job is to write unit tests for the target source file below and make them pass.

Target source file: {target_path}
Generated test root (the only directory you may write to): {generated_test_root}
Existing test root (read-only reference): {test_root}

Available tools:
- list_files: list files in a directory of the repository
- search_code: search the repository for text or symbols
- read_file: read a range of lines from a file in the repository
- write_test: create or overwrite a test file under {generated_test_root}
- run_tests: run the test suite and return the result
- get_coverage: collect line and branch coverage for the target source file
- finish: end the current round and report a short summary (set stop=true to end the run early)
Additional tools may be provided in this session; use only the tools that are actually offered to you.

Rules:
1. Read the target source file first (and any related code you need) before writing tests.
2. Write test files ONLY under {generated_test_root}. Do not modify the target source file or any existing test file.
3. Run the tests after writing them and fix failures until they pass.
4. Keep the tests deterministic and self-contained; do not use the network.
5. When you are done with the round, call the finish tool with a short summary.
"""

FEEDBACK_TEMPLATE = """## Iteration {iteration} of {max_iters}

Target source file: {target_path}
Generated test root: {generated_test_root}

### Budget
- Tokens: {tokens_used} used of {token_budget} ({tokens_remaining} remaining)
- Model calls: {model_calls} of {max_model_calls}
- Elapsed time: {elapsed_s:.1f}s of {timeout_seconds:.1f}s

### Test results
{test_section}

### Coverage
{coverage_section}{feedback_section}
"""

M1_LABEL_LEGEND = (
    "Label legend:\n"
    f"- {UNCOVERED} = no test executed the mutated line\n"
    f"- {EXECUTED_NOT_DETECTED} = the mutated line was executed but the mutant survived "
    "(observation only; it does not by itself show that assertions are weak - the defect "
    "may not propagate to an observable output, or the mutant may be equivalent)\n"
    f"- {UNKNOWN} = could not be determined reliably"
)

_MAX_FAILURES_SHOWN = 12
_MAX_FAILURE_MESSAGE_CHARS = 600
_MAX_UNCOVERED_LINES_SHOWN = 80
_MAX_PARTIAL_BRANCHES_SHOWN = 20
_MAX_DESCRIPTION_CHARS = 300
_MAX_DIFF_CHARS = 500


def _one_line(text: Any, max_chars: int) -> str:
    collapsed = " ".join(str(text if text is not None else "").split())
    if len(collapsed) > max_chars:
        return collapsed[: max_chars - 3] + "..."
    return collapsed


def _fmt_test_section(tests: Mapping[str, Any] | None) -> str:
    if not tests:
        return "No test results yet."
    timed_out = bool(tests.get("timed_out", False))
    if timed_out:
        status = "TIMED OUT"
    elif tests.get("ok"):
        status = "PASSED"
    else:
        status = "FAILED"
    lines = [f"- Status: {status}"]
    if "exit_code" in tests:
        lines.append(f"- Exit code: {tests.get('exit_code')}")
    lines.append(
        "- Tests: total={total}, passed={passed}, failed={failed}, errors={errors}, skipped={skipped}".format(
            total=tests.get("total", 0),
            passed=tests.get("passed", 0),
            failed=tests.get("failed", 0),
            errors=tests.get("errors", 0),
            skipped=tests.get("skipped", 0),
        )
    )
    duration = tests.get("duration_s")
    if duration is not None:
        try:
            lines.append(f"- Duration: {float(duration):.2f}s")
        except (TypeError, ValueError):
            lines.append(f"- Duration: {duration}")
    note = tests.get("note")
    if note:
        lines.append(f"- Note: {_one_line(note, 400)}")
    failures = tests.get("failures") or []
    if failures:
        lines.append("- Failures:")
        for failure in failures[:_MAX_FAILURES_SHOWN]:
            if isinstance(failure, Mapping):
                name = failure.get("test_name") or "(unknown test)"
                kind = failure.get("kind") or "failure"
                file_name = failure.get("test_file") or ""
                message = _one_line(failure.get("message", ""), _MAX_FAILURE_MESSAGE_CHARS)
                location = f"{file_name}: " if file_name else ""
                lines.append(f"  - {name} [{kind}] {location}{message}".rstrip())
            else:
                lines.append(f"  - {_one_line(failure, _MAX_FAILURE_MESSAGE_CHARS)}")
        extra = len(failures) - _MAX_FAILURES_SHOWN
        if extra > 0:
            lines.append(f"  - ... and {extra} more failures")
    for key, label in (("stdout_tail", "stdout tail"), ("stderr_tail", "stderr tail")):
        tail = tests.get(key)
        if tail:
            lines.append(f"- {label}: {_one_line(tail, 400)}")
    return "\n".join(lines)


def _fmt_coverage_section(coverage: Mapping[str, Any] | None) -> str:
    if not coverage or not coverage.get("available", False):
        note = coverage.get("note") if isinstance(coverage, Mapping) else ""
        if note:
            return f"Coverage: not available. Note: {_one_line(note, 400)}"
        return "Coverage: not available."
    lines: list[str] = []
    line_cov = coverage.get("line_coverage")
    lines_covered = coverage.get("lines_covered", 0)
    lines_total = coverage.get("lines_total", 0)
    if line_cov is None:
        lines.append(f"- Line coverage: n/a ({lines_covered}/{lines_total} lines)")
    else:
        try:
            lines.append(
                f"- Line coverage: {float(line_cov):.1f}% ({lines_covered}/{lines_total} lines)"
            )
        except (TypeError, ValueError):
            lines.append(f"- Line coverage: {line_cov} ({lines_covered}/{lines_total} lines)")
    branch_cov = coverage.get("branch_coverage")
    branches_covered = coverage.get("branches_covered", 0)
    branches_total = coverage.get("branches_total", 0)
    if branch_cov is not None:
        try:
            lines.append(
                f"- Branch coverage: {float(branch_cov):.1f}% "
                f"({branches_covered}/{branches_total} branches)"
            )
        except (TypeError, ValueError):
            lines.append(
                f"- Branch coverage: {branch_cov} "
                f"({branches_covered}/{branches_total} branches)"
            )
    uncovered = list(coverage.get("uncovered_lines") or [])
    if uncovered:
        shown = ", ".join(str(n) for n in uncovered[:_MAX_UNCOVERED_LINES_SHOWN])
        extra = len(uncovered) - _MAX_UNCOVERED_LINES_SHOWN
        suffix = f" ... (+{extra} more)" if extra > 0 else ""
        lines.append(f"- Uncovered lines: {shown}{suffix}")
    partial = list(coverage.get("partial_branches") or [])
    if partial:
        parts = []
        for entry in partial[:_MAX_PARTIAL_BRANCHES_SHOWN]:
            if isinstance(entry, Mapping):
                parts.append(
                    "line {line} (covered {covered}, missed {missed})".format(
                        line=entry.get("line", "?"),
                        covered=entry.get("covered", 0),
                        missed=entry.get("missed", 0),
                    )
                )
            else:
                parts.append(str(entry))
        extra = len(partial) - _MAX_PARTIAL_BRANCHES_SHOWN
        suffix = f" ... (+{extra} more)" if extra > 0 else ""
        lines.append(f"- Partially covered branches: {'; '.join(parts)}{suffix}")
    note = coverage.get("note")
    if note:
        lines.append(f"- Note: {_one_line(note, 400)}")
    return "\n".join(lines)


def _fmt_survivor_line(mutant: Mapping[str, Any], include_label: bool) -> str:
    description = _one_line(mutant.get("description", ""), _MAX_DESCRIPTION_CHARS) or "(none)"
    diff_summary = _one_line(mutant.get("diff_summary", ""), _MAX_DIFF_CHARS) or "(none)"
    parts = [
        f"id={mutant.get('id', '?')}",
        f"file={mutant.get('file', '?')}",
        f"line={mutant.get('line', '?')}",
        f"operator={mutant.get('operator', '?')}",
        f"description={description}",
        f"diff={diff_summary}",
    ]
    if include_label:
        label = mutant.get("label") or UNKNOWN
        parts.append(f"label={label}")
    return "- " + " | ".join(parts)


def _fmt_feedback_section(state: Mapping[str, Any], show_labels: bool) -> str:
    survivors = list(state.get("survivors") or [])
    feedback_total = state.get("feedback_total", len(survivors))
    if feedback_total is None:
        feedback_total = len(survivors)
    total_mutants = state.get("total_mutants", feedback_total)
    if total_mutants is None:
        total_mutants = feedback_total

    lines: list[str] = [
        "",
        "",
        "### Surviving mutants",
        f"Feedback-set mutants: {feedback_total} (total mutants: {total_mutants}); "
        f"surviving in the feedback set: {len(survivors)}.",
    ]
    if show_labels:
        summary = state.get("labels_summary") or {}
        if isinstance(summary, Mapping) and summary:
            ordered: list[str] = []
            for label in (UNCOVERED, EXECUTED_NOT_DETECTED, UNKNOWN):
                if label in summary:
                    ordered.append(f"{label}={summary[label]}")
            for label in sorted(k for k in summary if k not in (UNCOVERED, EXECUTED_NOT_DETECTED, UNKNOWN)):
                ordered.append(f"{label}={summary[label]}")
            lines.append("Label summary: " + ", ".join(ordered))
        else:
            lines.append(f"Label summary: {UNCOVERED}=0, {EXECUTED_NOT_DETECTED}=0, {UNKNOWN}=0")
    lines.append(
        "Use list_survivors and show_mutant to inspect the feedback-set mutants in more detail."
    )
    if not survivors:
        lines.append("No surviving mutants in the feedback set.")
    else:
        lines.append("Surviving mutants in the feedback set:")
        for mutant in survivors:
            if isinstance(mutant, Mapping):
                lines.append(_fmt_survivor_line(mutant, show_labels))
            else:
                lines.append(f"- {mutant}")
    if show_labels:
        lines.append("")
        lines.append(M1_LABEL_LEGEND)
    return "\n".join(lines)


def build_system_prompt(target_path: str, generated_test_root: str, test_root: str) -> str:
    """Build the shared system prompt (identical for B1/M0/M1)."""
    return SYSTEM_PROMPT_TEMPLATE.format(
        target_path=target_path,
        generated_test_root=generated_test_root,
        test_root=test_root,
    )


def build_feedback_message(state: Mapping[str, Any], condition: "Condition | str") -> str:
    """Build the per-iteration feedback message for ``condition``.

    ``state`` keys: iteration, max_iters, target_path, generated_test_root,
    tokens_used, token_budget, model_calls, max_model_calls, elapsed_s,
    timeout_seconds, tests (dict), coverage (dict), survivors (list of dicts),
    feedback_total, total_mutants, labels_summary.
    """
    spec = CONDITION_SPECS[parse_condition(condition)]
    tokens_used = int(state.get("tokens_used", 0) or 0)
    token_budget = int(state.get("token_budget", 0) or 0)
    tokens_remaining = max(token_budget - tokens_used, 0)
    feedback_section = (
        _fmt_feedback_section(state, show_labels=spec.shows_labels)
        if spec.shows_mutants
        else ""
    )
    return FEEDBACK_TEMPLATE.format(
        iteration=state.get("iteration", 0),
        max_iters=state.get("max_iters", 0),
        target_path=state.get("target_path", ""),
        generated_test_root=state.get("generated_test_root", ""),
        tokens_used=tokens_used,
        token_budget=token_budget,
        tokens_remaining=tokens_remaining,
        model_calls=state.get("model_calls", 0),
        max_model_calls=state.get("max_model_calls", 0),
        elapsed_s=float(state.get("elapsed_s", 0.0) or 0.0),
        timeout_seconds=float(state.get("timeout_seconds", 0.0) or 0.0),
        test_section=_fmt_test_section(state.get("tests")),
        coverage_section=_fmt_coverage_section(state.get("coverage")),
        feedback_section=feedback_section,
    )


def prompt_hash(system_template: str, feedback_template: str) -> str:
    """Return the sha256 hex digest of the concatenated prompt templates."""
    return hashlib.sha256((system_template + feedback_template).encode("utf-8")).hexdigest()


__all__ = [
    "PROMPT_VERSION",
    "SYSTEM_PROMPT_TEMPLATE",
    "FEEDBACK_TEMPLATE",
    "M1_LABEL_LEGEND",
    "build_system_prompt",
    "build_feedback_message",
    "prompt_hash",
]
