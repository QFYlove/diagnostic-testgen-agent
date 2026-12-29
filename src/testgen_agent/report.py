"""Report writers and loaders: report.json, report.md and report.html."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .errors import TestgenError
from .mutation_labels import EXECUTED_NOT_DETECTED, UNCOVERED, UNKNOWN


def _pct(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return str(value)


def _score(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return str(value)


def _num(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _int(value: Any) -> str:
    if value is None:
        return "0"
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return str(value)


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def _label_summary(summary: Any) -> str:
    if not isinstance(summary, Mapping) or not summary:
        return "n/a"
    ordered = [UNCOVERED, EXECUTED_NOT_DETECTED, UNKNOWN]
    parts = [f"{label}={_int(summary.get(label, 0))}" for label in ordered]
    for key in sorted(k for k in summary if k not in ordered):
        parts.append(f"{key}={_int(summary.get(key, 0))}")
    return ", ".join(parts)


def _tests_cell(tests: Mapping[str, Any]) -> str:
    text = f"{_int(tests.get('passed'))}/{_int(tests.get('total'))} passed"
    if tests.get("failed"):
        text += f", {_int(tests.get('failed'))} failed"
    if tests.get("errors"):
        text += f", {_int(tests.get('errors'))} errors"
    if tests.get("skipped"):
        text += f", {_int(tests.get('skipped'))} skipped"
    if tests.get("timed_out"):
        text += " (TIMED OUT)"
    return text


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render ``report`` as a Markdown document."""
    if not isinstance(report, Mapping):
        raise TypeError("render_markdown() expects a report mapping")
    condition = report.get("condition", "")
    status = report.get("status", "")
    run_id = report.get("run_id", "")
    target = report.get("target", "")
    stop_reason = report.get("stop_reason", "")
    model = report.get("model") or {}
    budget = report.get("budget") or {}
    metrics = report.get("metrics") or {}
    split = report.get("mutation_split") or {}
    tests_info = report.get("tests") or {}
    repo = report.get("repo") or {}
    rounds = report.get("rounds") or []
    artifacts = report.get("artifacts") or {}
    error = report.get("error")
    show_labels = condition == "M1"

    lines: list[str] = []
    lines.append(f"# testgen-agent report: {condition} on `{target}`")
    lines.append("")
    lines.append(f"- **Run ID**: `{run_id}`")
    lines.append(f"- **Created**: {report.get('created_at', '')}")
    lines.append(f"- **Condition**: {condition}")
    lines.append(f"- **Target**: `{target}`")
    lines.append(f"- **Status**: {status}")
    lines.append(f"- **Stop reason**: `{stop_reason}`")
    if error:
        lines.append(f"- **Error**: `{_cell(error)}`")
    lines.append(
        f"- **Model**: {model.get('model') or 'n/a'} "
        f"(llm_kind={model.get('llm_kind', 'n/a')}, is_real_api={model.get('is_real_api', False)}, "
        f"temperature={model.get('temperature', 'n/a')}, max_tokens={model.get('max_tokens', 'n/a')})"
    )
    lines.append(f"- **Uses holdout**: {report.get('uses_holdout', False)}")
    lines.append("")

    lines.append("## Budget and tokens")
    lines.append("")
    lines.append("| Item | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| Max iterations | {_int(budget.get('max_iters'))} |")
    lines.append(f"| Token budget | {_int(budget.get('token_budget'))} |")
    lines.append(f"| Tokens used | {_int(budget.get('tokens_used'))} |")
    lines.append(f"| Prompt tokens | {_int(budget.get('prompt_tokens'))} |")
    lines.append(f"| Completion tokens | {_int(budget.get('completion_tokens'))} |")
    lines.append(f"| Model calls | {_int(budget.get('model_calls'))} |")
    lines.append(f"| Tool calls | {_int(budget.get('tool_calls'))} |")
    lines.append(f"| Elapsed (s) | {_num(budget.get('elapsed_s'))} |")
    lines.append(f"| Timeout (s) | {_num(budget.get('timeout_seconds'))} |")
    lines.append("")

    lines.append("## Repository")
    lines.append("")
    lines.append("| Item | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| Path | `{_cell(repo.get('path'))}` |")
    lines.append(f"| Commit | {_cell(repo.get('commit')) if repo.get('commit') else 'null'} |")
    lines.append(f"| License file | {_cell(repo.get('license')) if repo.get('license') else 'null'} |")
    lines.append(f"| Hash before | `{_cell(repo.get('hash_before'))}` |")
    lines.append(f"| Hash after | `{_cell(repo.get('hash_after'))}` |")
    lines.append(f"| Unchanged | {repo.get('unchanged')} |")
    changed_repo = repo.get("changed_paths") or []
    changed_outside = repo.get("sandbox_changed_outside_generated") or []
    lines.append(
        f"| Changed repository paths | {_cell(', '.join(changed_repo)) if changed_repo else 'none'} |"
    )
    lines.append(
        "| Sandbox files changed outside the generated test dir | "
        f"{_cell(', '.join(changed_outside)) if changed_outside else 'none'} |"
    )
    lines.append("")

    visible = tests_info.get("visible") or []
    hidden = tests_info.get("hidden") or []
    generated = tests_info.get("generated") or []
    lines.append("## Tests")
    lines.append("")
    lines.append(f"- Visible original tests ({len(visible)}): {', '.join(f'`{p}`' for p in visible) or 'none'}")
    lines.append(f"- Hidden tests moved out of the sandbox ({len(hidden)}): {', '.join(f'`{p}`' for p in hidden) or 'none'}")
    lines.append(f"- Generated test files ({len(generated)}): {', '.join(f'`{p}`' for p in generated) or 'none'}")
    lines.append(
        f"- Final totals: total={_int(metrics.get('test_total'))}, "
        f"passed={_int(metrics.get('test_passed'))}, failed={_int(metrics.get('test_failed'))}, "
        f"errors={_int(metrics.get('test_errors'))}, skipped={_int(metrics.get('test_skipped'))}"
    )
    lines.append("")

    lines.append("## Mutation split")
    lines.append("")
    lines.append(
        f"- feedback={_int(split.get('feedback_count'))}, holdout={_int(split.get('holdout_count'))}, "
        f"holdout_fraction={split.get('holdout_fraction', 0.0)}, split_seed={split.get('split_seed', 0)}, "
        f"uses_holdout={split.get('uses_holdout', False)}"
    )
    lines.append("")

    lines.append("## Rounds")
    lines.append("")
    if rounds:
        header = "| Iter | Tests | Line cov | Branch cov | Mutation score | Killed | Survived | Tokens (delta) | Duration (s) | Model calls | Tool calls |"
        sep = "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
        if show_labels:
            header += " Survivors by label |"
            sep += " --- |"
        lines.append(header)
        lines.append(sep)
        for record in rounds:
            if not isinstance(record, Mapping):
                continue
            tests = record.get("tests") or {}
            coverage = record.get("coverage") or {}
            mutation = record.get("mutation") or {}
            tokens_delta = record.get("tokens_delta") or {}
            mutation_score = mutation.get("evaluation_score", mutation.get("score"))
            row = (
                f"| {_int(record.get('iteration'))} "
                f"| {_cell(_tests_cell(tests))} "
                f"| {_pct(coverage.get('line_coverage'))} "
                f"| {_pct(coverage.get('branch_coverage'))} "
                f"| {_score(mutation_score)} "
                f"| {_int(mutation.get('killed'))} "
                f"| {_int(mutation.get('survived'))} "
                f"| {_int(tokens_delta.get('total_tokens'))} "
                f"| {_num(record.get('duration_s'))} "
                f"| {_int(record.get('model_calls'))} "
                f"| {_int(record.get('tool_calls'))} |"
            )
            if show_labels:
                row += f" {_cell(_label_summary(record.get('survivors_by_label')))} |"
            lines.append(row)
    else:
        lines.append("No rounds recorded.")
    lines.append("")

    lines.append("## Final metrics")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    lines.append(f"| Line coverage | {_pct(metrics.get('line_coverage'))} |")
    lines.append(f"| Branch coverage | {_pct(metrics.get('branch_coverage'))} |")
    lines.append(f"| Mutation score | {_score(metrics.get('mutation_score'))} |")
    lines.append(f"| Mutation score (killed only) | {_score(metrics.get('mutation_score_killed_only'))} |")
    lines.append(f"| Mutation score (feedback set) | {_score(metrics.get('mutation_score_feedback'))} |")
    lines.append(f"| Mutation score (all mutants) | {_score(metrics.get('mutation_score_all'))} |")
    lines.append(f"| Evaluated set | {_cell(metrics.get('evaluation_set'))} |")
    lines.append(f"| Test total | {_int(metrics.get('test_total'))} |")
    lines.append(f"| Test passed | {_int(metrics.get('test_passed'))} |")
    lines.append(f"| Test failed | {_int(metrics.get('test_failed'))} |")
    lines.append(f"| Test errors | {_int(metrics.get('test_errors'))} |")
    lines.append(f"| Test skipped | {_int(metrics.get('test_skipped'))} |")
    lines.append(f"| Survivors by label | {_cell(_label_summary(metrics.get('survivors_by_label')))} |")
    target_kill = metrics.get("target_kill") or {}
    lines.append(
        f"| Target kill (previous round survivors) | {_int(target_kill.get('killed'))}/{_int(target_kill.get('total'))} |"
    )
    lines.append("")

    lines.append("## Mutation counts")
    lines.append("")
    counts = metrics.get("mutation_counts") or {}
    counts_all = metrics.get("mutation_counts_all") or {}
    lines.append("| Set | Total | Killed | Survived | No coverage | Timeout | Other | Effective total |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    lines.append(
        f"| Evaluated ({_cell(metrics.get('evaluation_set'))}) | {_int(counts.get('total'))} "
        f"| {_int(counts.get('killed'))} | {_int(counts.get('survived'))} "
        f"| {_int(counts.get('no_coverage'))} | {_int(counts.get('timeout'))} "
        f"| {_int(counts.get('other'))} | {_int(counts.get('effective_total'))} |"
    )
    lines.append(
        f"| All mutants | {_int(counts_all.get('total'))} | {_int(counts_all.get('killed'))} "
        f"| {_int(counts_all.get('survived'))} | {_int(counts_all.get('no_coverage'))} "
        f"| {_int(counts_all.get('timeout'))} | {_int(counts_all.get('other'))} "
        f"| {_int(counts_all.get('effective_total'))} |"
    )
    lines.append("")
    lines.append(
        "The evaluated set is the holdout split when holdout mutants are configured, otherwise all "
        "mutants; `mutation_score` always refers to that set."
    )
    lines.append("")

    if show_labels:
        lines.append("## Survivors by label (M1)")
        lines.append("")
        lines.append(f"- {_label_summary(metrics.get('survivors_by_label'))}")
        lines.append("")
        lines.append("Label legend:")
        lines.append(f"- `{UNCOVERED}` = no test executed the mutated line")
        lines.append(
            f"- `{EXECUTED_NOT_DETECTED}` = the mutated line was executed but the mutant was not "
            "detected. This is an observation only: it does not by itself show that assertions are "
            "weak - the defect may not propagate to an observable output, or the mutant may be "
            "equivalent."
        )
        lines.append(f"- `{UNKNOWN}` = could not be determined reliably")
        lines.append("")
    else:
        lines.append("## Survivors by label")
        lines.append("")
        lines.append(f"Per-survivor coverage labels are recorded only for condition M1 (this run: {condition}).")
        lines.append("")

    lines.append("## Artifacts")
    lines.append("")
    if artifacts:
        for key in sorted(artifacts):
            lines.append(f"- `{artifacts[key]}` ({key})")
    else:
        lines.append("- none")
    lines.append("")
    return "\n".join(lines)


def write_report(run_dir: "str | Path", report: Mapping[str, Any]) -> dict[str, Path]:
    """Write ``report.json`` and ``report.md`` into ``run_dir``; return their paths."""
    directory = Path(run_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "report.json"
    md_path = directory / "report.md"
    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return {"json": json_path, "markdown": md_path}


def load_report(run_dir: "str | Path") -> dict[str, Any]:
    """Load ``report.json`` from ``run_dir`` (or from an explicit report.json path)."""
    path = Path(run_dir)
    if path.is_dir():
        path = path / "report.json"
    if not path.is_file():
        raise TestgenError(f"report not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TestgenError(f"cannot read report {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise TestgenError(f"report {path} must contain a JSON object")
    return data


def write_html(run_dir: "str | Path") -> Path:
    """Render ``report.html`` next to ``report.json`` and return its path."""
    from .html_report import render_html

    directory = Path(run_dir)
    if directory.is_file():
        directory = directory.parent
    report = load_report(directory)
    html_path = directory / "report.html"
    html_path.write_text(render_html(report), encoding="utf-8")
    return html_path


def regenerate_report(run_dir: "str | Path", html: bool = False) -> dict[str, Any]:
    """Re-write report.json/report.md (and optionally report.html) from an existing report."""
    directory = Path(run_dir)
    if directory.is_file():
        directory = directory.parent
    report = load_report(directory)
    paths = write_report(directory, report)
    result: dict[str, Any] = {
        "json": paths["json"],
        "markdown": paths["markdown"],
        "html": None,
        "report": report,
    }
    if html:
        result["html"] = write_html(directory)
    return result


__all__ = [
    "render_markdown",
    "write_report",
    "load_report",
    "write_html",
    "regenerate_report",
]
