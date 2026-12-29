"""Self-contained HTML report renderer.

``render_html(report)`` returns a single HTML document with inline CSS and no
external URLs, CDNs, scripts or fonts. Every value taken from the report is
escaped with :func:`html.escape`.
"""

from __future__ import annotations

import html
from typing import Any, Iterable, Mapping

from .mutation_labels import EXECUTED_NOT_DETECTED, UNCOVERED, UNKNOWN

_CSS = """
body { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
       margin: 0 auto; max-width: 1100px; padding: 24px; color: #1f2328; background: #ffffff;
       line-height: 1.45; font-size: 14px; }
h1 { font-size: 22px; margin: 0 0 4px 0; }
h2 { font-size: 17px; margin: 28px 0 8px 0; padding-bottom: 4px; border-bottom: 1px solid #d0d7de; }
table { border-collapse: collapse; width: 100%; margin: 8px 0 4px 0; }
th, td { border: 1px solid #d0d7de; padding: 5px 8px; text-align: left; vertical-align: top; }
th { background: #f6f8fa; font-weight: 600; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
code { background: #f6f8fa; padding: 1px 4px; border-radius: 3px; font-size: 12.5px; }
.muted { color: #57606a; }
.badge { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 12px;
         font-weight: 600; border: 1px solid #d0d7de; background: #f6f8fa; }
.badge-ok { background: #dafbe1; border-color: #4ac26b; }
.badge-error { background: #ffebe9; border-color: #ff8182; }
.note { background: #fff8c5; border: 1px solid #d4a72c; padding: 8px 12px; border-radius: 4px; }
.legend li { margin: 2px 0; }
"""


def _e(value: Any) -> str:
    if value is None:
        return ""
    return html.escape(str(value), quote=True)


def _fmt_pct(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return _e(value)


def _fmt_score(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return _e(value)


def _fmt_float(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return _e(value)


def _fmt_int(value: Any) -> str:
    if value is None:
        return "0"
    try:
        return str(int(value))
    except (TypeError, ValueError):
        return _e(value)


def _kv_table(rows: Iterable[tuple[str, str]]) -> str:
    body = "".join(f"<tr><th>{_e(key)}</th><td>{value}</td></tr>" for key, value in rows)
    return f"<table>{body}</table>"


def _label_summary_text(summary: Mapping[str, Any] | None) -> str:
    if not isinstance(summary, Mapping) or not summary:
        return "n/a"
    ordered = [UNCOVERED, EXECUTED_NOT_DETECTED, UNKNOWN]
    parts = [f"{label}={_fmt_int(summary.get(label, 0))}" for label in ordered]
    for key in sorted(k for k in summary if k not in ordered):
        parts.append(f"{_e(key)}={_fmt_int(summary.get(key, 0))}")
    return ", ".join(parts)


def _label_legend_html() -> str:
    items = [
        f"<li><code>{_e(UNCOVERED)}</code> = no test executed the mutated line.</li>",
        (
            f"<li><code>{_e(EXECUTED_NOT_DETECTED)}</code> = the mutated line was executed but the "
            "mutant was not detected. This is an observation only: it does not by itself show that "
            "assertions are weak - the defect may not propagate to an observable output, or the "
            "mutant may be equivalent.</li>"
        ),
        f"<li><code>{_e(UNKNOWN)}</code> = could not be determined reliably.</li>",
    ]
    return '<ul class="legend">' + "".join(items) + "</ul>"


def _round_rows(report: Mapping[str, Any]) -> str:
    rounds = report.get("rounds") or []
    show_labels = report.get("condition") == "M1"
    rows: list[str] = []
    for record in rounds:
        if not isinstance(record, Mapping):
            continue
        tests = record.get("tests") or {}
        coverage = record.get("coverage") or {}
        mutation = record.get("mutation") or {}
        tokens_delta = record.get("tokens_delta") or {}
        tokens_cum = record.get("tokens_cumulative") or {}
        cells = [
            f'<td class="num">{_fmt_int(record.get("iteration"))}</td>',
            (
                f'<td class="num">{_fmt_int(tests.get("passed"))}/{_fmt_int(tests.get("total"))} '
                f'passed, {_fmt_int(tests.get("failed"))} failed, {_fmt_int(tests.get("errors"))} '
                f'errors, {_fmt_int(tests.get("skipped"))} skipped</td>'
            ),
            f'<td class="num">{_fmt_pct(coverage.get("line_coverage"))}</td>',
            f'<td class="num">{_fmt_pct(coverage.get("branch_coverage"))}</td>',
            f'<td class="num">{_fmt_score(mutation.get("evaluation_score", mutation.get("score")))}</td>',
            f'<td class="num">{_fmt_int(mutation.get("killed"))}</td>',
            f'<td class="num">{_fmt_int(mutation.get("survived"))}</td>',
            f'<td class="num">{_fmt_int(mutation.get("no_coverage"))}</td>',
            f'<td class="num">{_fmt_int(mutation.get("timeout"))}</td>',
            f'<td class="num">{_fmt_int(tokens_delta.get("total_tokens"))} '
            f'({_fmt_int(tokens_cum.get("total_tokens"))})</td>',
            f'<td class="num">{_fmt_float(record.get("duration_s"))}</td>',
            f'<td class="num">{_fmt_int(record.get("model_calls"))}</td>',
            f'<td class="num">{_fmt_int(record.get("tool_calls"))}</td>',
        ]
        if show_labels:
            cells.append(f"<td>{_e(_label_summary_text(record.get('survivors_by_label')))}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    if not rows:
        return '<tr><td colspan="14" class="muted">No rounds recorded.</td></tr>'
    return "".join(rows)


def render_html(report: Mapping[str, Any]) -> str:
    """Render ``report`` as a single self-contained HTML document."""
    if not isinstance(report, Mapping):
        raise TypeError("render_html() expects a report mapping")
    condition = report.get("condition", "")
    status = report.get("status", "")
    run_id = report.get("run_id", "")
    target = report.get("target", "")
    stop_reason = report.get("stop_reason", "")
    error = report.get("error")
    model = report.get("model") or {}
    budget = report.get("budget") or {}
    metrics = report.get("metrics") or {}
    split = report.get("mutation_split") or {}
    tests_info = report.get("tests") or {}
    repo = report.get("repo") or {}
    rounds = report.get("rounds") or []
    show_labels = condition == "M1"

    badge_class = "badge badge-ok" if status == "ok" else "badge badge-error"
    summary_rows = [
        ("Run ID", f"<code>{_e(run_id)}</code>"),
        ("Condition", f"<strong>{_e(condition)}</strong>"),
        ("Target", f"<code>{_e(target)}</code>"),
        ("Status", f'<span class="{badge_class}">{_e(status)}</span>'),
        ("Stop reason", f"<code>{_e(stop_reason)}</code>"),
        (
            "Model",
            f"{_e(model.get('model') or 'n/a')} (llm_kind={_e(model.get('llm_kind'))}, "
            f"is_real_api={_e(model.get('is_real_api'))})",
        ),
        ("Repository unchanged", _e(repo.get("unchanged"))),
        ("Uses holdout", _e(report.get("uses_holdout"))),
    ]
    if error:
        summary_rows.append(("Error", f"<code>{_e(error)}</code>"))

    budget_rows = [
        ("Max iterations", _fmt_int(budget.get("max_iters"))),
        ("Token budget", _fmt_int(budget.get("token_budget"))),
        ("Tokens used", _fmt_int(budget.get("tokens_used"))),
        ("Prompt tokens", _fmt_int(budget.get("prompt_tokens"))),
        ("Completion tokens", _fmt_int(budget.get("completion_tokens"))),
        ("Model calls", _fmt_int(budget.get("model_calls"))),
        ("Tool calls", _fmt_int(budget.get("tool_calls"))),
        ("Elapsed (s)", _fmt_float(budget.get("elapsed_s"))),
    ]

    visible = tests_info.get("visible") or []
    hidden = tests_info.get("hidden") or []
    generated = tests_info.get("generated") or []
    tests_rows = [
        ("Visible original tests", f"{len(visible)}"),
        ("Hidden tests (moved out of the sandbox)", f"{len(hidden)}"),
        ("Generated test files", f"{len(generated)}"),
        ("Final test totals", (
            f"total={_fmt_int(metrics.get('test_total'))}, "
            f"passed={_fmt_int(metrics.get('test_passed'))}, "
            f"failed={_fmt_int(metrics.get('test_failed'))}, "
            f"errors={_fmt_int(metrics.get('test_errors'))}, "
            f"skipped={_fmt_int(metrics.get('test_skipped'))}"
        )),
    ]

    counts = metrics.get("mutation_counts") or {}
    mutation_rows = [
        ("Evaluated set", _e(metrics.get("evaluation_set"))),
        ("Total mutants", _fmt_int(counts.get("total"))),
        ("Killed", _fmt_int(counts.get("killed"))),
        ("Survived", _fmt_int(counts.get("survived"))),
        ("No coverage", _fmt_int(counts.get("no_coverage"))),
        ("Timeout", _fmt_int(counts.get("timeout"))),
        ("Other", _fmt_int(counts.get("other"))),
        ("Effective total", _fmt_int(counts.get("effective_total"))),
    ]

    final_rows = [
        ("Line coverage", _fmt_pct(metrics.get("line_coverage"))),
        ("Branch coverage", _fmt_pct(metrics.get("branch_coverage"))),
        ("Mutation score", _fmt_score(metrics.get("mutation_score"))),
        ("Mutation score (killed only)", _fmt_score(metrics.get("mutation_score_killed_only"))),
        ("Mutation score (feedback set)", _fmt_score(metrics.get("mutation_score_feedback"))),
        ("Mutation score (all mutants)", _fmt_score(metrics.get("mutation_score_all"))),
        ("Survivors by label", _e(_label_summary_text(metrics.get("survivors_by_label")))),
    ]
    target_kill = metrics.get("target_kill") or {}
    final_rows.append(
        (
            "Target kill (previous round survivors)",
            f"{_fmt_int(target_kill.get('killed'))}/{_fmt_int(target_kill.get('total'))}",
        )
    )

    split_rows = [
        ("Feedback-set mutants", _fmt_int(split.get("feedback_count"))),
        ("Holdout mutants", _fmt_int(split.get("holdout_count"))),
        ("Holdout fraction", _e(split.get("holdout_fraction"))),
        ("Split seed", _e(split.get("split_seed"))),
        ("Uses holdout", _e(split.get("uses_holdout"))),
    ]

    artifacts = report.get("artifacts") or {}
    artifact_items = "".join(
        f"<li><code>{_e(value)}</code> ({_e(key)})</li>"
        for key, value in sorted(artifacts.items())
    ) or '<li class="muted">No artifacts recorded.</li>'

    label_section = ""
    if show_labels:
        label_section = (
            '<section id="labels"><h2>Survivors by label (M1)</h2>'
            f"<p>{_e(_label_summary_text(metrics.get('survivors_by_label')))}</p>"
            f"{_label_legend_html()}</section>"
        )
    else:
        label_section = (
            '<section id="labels"><h2>Survivors by label</h2>'
            f'<p class="muted">Per-survivor coverage labels are recorded only for condition M1 '
            f"(this run: {_e(condition)}).</p></section>"
        )

    round_headers = [
        "Iteration",
        "Tests",
        "Line cov",
        "Branch cov",
        "Mutation score",
        "Killed",
        "Survived",
        "No coverage",
        "Timeout",
        "Tokens (delta / cumulative)",
        "Duration (s)",
        "Model calls",
        "Tool calls",
    ]
    if show_labels:
        round_headers.append("Survivors by label")

    header_cells = "".join(f"<th>{_e(h)}</th>" for h in round_headers)
    if not rounds:
        round_rows = f'<tr><td colspan="{len(round_headers)}" class="muted">No rounds recorded.</td></tr>'
    else:
        round_rows = _round_rows(report)

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        f"<title>testgen-agent report - {_e(condition)} - {_e(run_id)}</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n<body>\n"
        f"<h1>testgen-agent report</h1>\n"
        f'<p class="muted">schema {_e(report.get("schema_version"))} &middot; created '
        f'{_e(report.get("created_at"))} &middot; condition <strong>{_e(condition)}</strong> '
        f"&middot; target <code>{_e(target)}</code></p>\n"
        '<section id="summary"><h2>Run summary</h2>'
        + _kv_table(summary_rows)
        + "</section>\n"
        '<section id="budget"><h2>Budget and tokens</h2>'
        + _kv_table(budget_rows)
        + "</section>\n"
        '<section id="tests"><h2>Tests</h2>'
        + _kv_table(tests_rows)
        + "</section>\n"
        '<section id="split"><h2>Mutation split</h2>'
        + _kv_table(split_rows)
        + "</section>\n"
        '<section id="rounds"><h2>Rounds</h2>'
        f"<table><thead><tr>{header_cells}</tr></thead><tbody>{round_rows}</tbody></table>"
        "</section>\n"
        '<section id="final"><h2>Final metrics</h2>'
        + _kv_table(final_rows)
        + "</section>\n"
        '<section id="mutation"><h2>Mutation counts</h2>'
        + _kv_table(mutation_rows)
        + "</section>\n"
        + label_section
        + "\n"
        '<section id="artifacts"><h2>Artifacts</h2><ul>'
        + artifact_items
        + "</ul></section>\n"
        "</body>\n</html>\n"
    )


__all__ = ["render_html"]
