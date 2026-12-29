"""Metric helpers over test, coverage and mutation results."""

from __future__ import annotations

import hashlib
from typing import Any, Iterable, Mapping

from .models import CoverageResult, Mutant, MutationSummary, TestRunResult
from .mutation_labels import UNKNOWN

KILLED_STATUSES = ("killed", "timeout")


def mutation_counts(summary: MutationSummary | None) -> dict[str, Any]:
    """Return a plain dict of mutation counts (including effective_total)."""
    if summary is None:
        return {
            "available": False,
            "total": 0,
            "killed": 0,
            "survived": 0,
            "no_coverage": 0,
            "timeout": 0,
            "other": 0,
            "effective_total": 0,
        }
    return {
        "available": summary.available,
        "total": summary.total,
        "killed": summary.killed,
        "survived": summary.survived,
        "no_coverage": summary.no_coverage,
        "timeout": summary.timeout,
        "other": summary.other,
        "effective_total": summary.effective_total(),
    }


def mutation_score(summary: MutationSummary | None, include_timeout: bool = True) -> float | None:
    """Mutation score (timeouts count as killed by default); None if no mutants."""
    if summary is None:
        return None
    return summary.score(include_timeout=include_timeout)


def mutation_score_killed_only(summary: MutationSummary | None) -> float | None:
    """Mutation score counting only ``killed`` mutants."""
    return mutation_score(summary, include_timeout=False)


def survivors(summary: MutationSummary | None) -> list[Mutant]:
    """Return all surviving mutants (``survived`` or ``no_coverage``)."""
    if summary is None:
        return []
    return [m for m in summary.mutants if m.is_survivor()]


def split_mutants(
    mutants: Iterable[Mutant], holdout_fraction: float, seed: int
) -> tuple[list[str], list[str]]:
    """Deterministically split mutant ids into (feedback_ids, holdout_ids).

    The assignment uses ``sha256(f"{seed}:{mutant.id}")`` mapped to [0, 1).
    ``holdout_fraction <= 0`` puts everything in feedback; ``>= 1`` puts
    everything in holdout.
    """
    items = list(mutants)

    def _mutant_id(m: Any) -> str:
        return m if isinstance(m, str) else m.id

    if holdout_fraction <= 0:
        return [_mutant_id(m) for m in items], []
    if holdout_fraction >= 1:
        return [], [_mutant_id(m) for m in items]
    feedback: list[str] = []
    holdout: list[str] = []
    for mutant in items:
        mutant_id = _mutant_id(mutant)
        digest = hashlib.sha256(f"{seed}:{mutant_id}".encode("utf-8")).hexdigest()
        bucket = int(digest[:16], 16) / float(1 << 64)
        if bucket < holdout_fraction:
            holdout.append(mutant_id)
        else:
            feedback.append(mutant_id)
    return feedback, holdout


def target_kill_stats(
    prev: Iterable[Mapping[str, Any]], current: MutationSummary | None
) -> dict[str, Any]:
    """Compute how many previously surviving targets were killed this round.

    ``prev`` is a list of ``{"id", "label"}`` dicts (e.g. the previous round's
    surviving mutants and their M1 labels). A mutant counts as killed when its
    current status is ``killed`` or ``timeout``.
    """
    status_by_id: dict[str, str] = {}
    if current is not None:
        for mutant in current.mutants:
            status_by_id[mutant.id] = mutant.status
    total = 0
    killed = 0
    by_label: dict[str, dict[str, int]] = {}
    for item in prev:
        mutant_id = item.get("id")
        label = item.get("label") or UNKNOWN
        bucket = by_label.setdefault(label, {"total": 0, "killed": 0})
        bucket["total"] += 1
        total += 1
        if status_by_id.get(mutant_id) in KILLED_STATUSES:
            bucket["killed"] += 1
            killed += 1
    return {"total": total, "killed": killed, "by_label": by_label}


def summarize_test_result(r: TestRunResult | None) -> dict[str, Any]:
    """Return a compact dict summary of a :class:`TestRunResult`."""
    if r is None:
        return {
            "ok": False,
            "exit_code": -1,
            "total": 0,
            "passed": 0,
            "failed": 0,
            "errors": 0,
            "skipped": 0,
            "timed_out": False,
            "duration_s": 0.0,
            "note": "",
            "failures": [],
            "command": [],
        }
    return {
        "ok": r.ok,
        "exit_code": r.exit_code,
        "total": r.total,
        "passed": r.passed,
        "failed": r.failed,
        "errors": r.errors,
        "skipped": r.skipped,
        "timed_out": r.timed_out,
        "duration_s": r.duration_s,
        "note": r.note,
        "failures": [
            f.to_dict() if hasattr(f, "to_dict") else dict(f) for f in r.failures
        ],
        "command": list(r.command),
    }


def summarize_coverage(c: CoverageResult | None) -> dict[str, Any]:
    """Return a compact dict summary of a :class:`CoverageResult`."""
    if c is None:
        return {
            "available": False,
            "source_file": "",
            "line_coverage": None,
            "branch_coverage": None,
            "lines_covered": 0,
            "lines_total": 0,
            "branches_covered": 0,
            "branches_total": 0,
            "uncovered_lines": [],
            "partial_branches": [],
            "note": "",
        }
    return {
        "available": c.available,
        "source_file": c.source_file,
        "line_coverage": c.line_coverage,
        "branch_coverage": c.branch_coverage,
        "lines_covered": c.lines_covered,
        "lines_total": c.lines_total,
        "branches_covered": c.branches_covered,
        "branches_total": c.branches_total,
        "uncovered_lines": list(c.uncovered_lines),
        "partial_branches": [
            dict(p) if isinstance(p, Mapping) else p for p in c.partial_branches
        ],
        "note": c.note,
    }


__all__ = [
    "KILLED_STATUSES",
    "mutation_counts",
    "mutation_score",
    "mutation_score_killed_only",
    "survivors",
    "split_mutants",
    "target_kill_stats",
    "summarize_test_result",
    "summarize_coverage",
]
