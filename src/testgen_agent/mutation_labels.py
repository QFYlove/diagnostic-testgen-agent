"""Per-survivor coverage labels for condition M1.

``EXECUTED_NOT_DETECTED`` is ONLY an observation: the mutated line was
executed by the test suite, but the mutant was not detected. It is NOT proof
that assertions are weak -- the defect may simply not propagate to an
observable output, or the mutant may be equivalent. Never present this label
as evidence of insufficient assertions.

Labels:

* ``UNCOVERED`` - no test executed the mutated line.
* ``EXECUTED_NOT_DETECTED`` - the line was executed, the mutant survived.
* ``UNKNOWN`` - the label could not be determined reliably; never guess.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from .models import CoverageResult, Mutant

UNCOVERED = "UNCOVERED"
EXECUTED_NOT_DETECTED = "EXECUTED_NOT_DETECTED"
UNKNOWN = "UNKNOWN"
LABELS = (UNCOVERED, EXECUTED_NOT_DETECTED, UNKNOWN)


def _evidence(mutant: Mutant, reason: str, jacoco: Mapping[str, Any] | None = None) -> dict[str, Any]:
    evidence: dict[str, Any] = {
        "pit_status": mutant.status,
        "line": mutant.line,
        "reason": reason,
    }
    if jacoco is not None:
        evidence["jacoco"] = dict(jacoco)
    return evidence


def compute_coverage_label(
    mutant: Mutant, coverage: CoverageResult | None
) -> tuple[str, dict[str, Any]]:
    """Return ``(label, evidence)`` for one mutant using JaCoCo line coverage.

    Rules (in order):

    1. coverage missing/unavailable -> ``UNKNOWN`` (``coverage_unavailable``).
    2. ``mutant.status == "no_coverage"`` -> ``UNCOVERED`` (source ``pit_status``).
    3. ``mutant.status == "survived"``:
       - line present in ``coverage.line_details``: ``ci > 0`` ->
         ``EXECUTED_NOT_DETECTED`` else ``UNCOVERED``;
       - else line in ``coverage.covered_lines`` -> ``EXECUTED_NOT_DETECTED``;
       - else line in ``coverage.uncovered_lines`` -> ``UNCOVERED``;
       - else ``UNKNOWN`` (``line_not_in_coverage_report``).
    4. any other mutant status -> ``UNKNOWN``.
    """
    if coverage is None or not getattr(coverage, "available", False):
        return UNKNOWN, _evidence(mutant, "coverage_unavailable")

    if mutant.status == "no_coverage":
        return UNCOVERED, _evidence(mutant, "pit_status")

    if mutant.status == "survived":
        line_details = getattr(coverage, "line_details", None) or {}
        detail = line_details.get(mutant.line)
        if detail is None:
            detail = line_details.get(str(mutant.line))
        if detail is not None:
            covered_instructions = int(detail.get("ci", 0) or 0)
            label = EXECUTED_NOT_DETECTED if covered_instructions > 0 else UNCOVERED
            return label, _evidence(mutant, "jacoco_line_details", jacoco=detail)
        covered_lines = set(getattr(coverage, "covered_lines", None) or [])
        uncovered_lines = set(getattr(coverage, "uncovered_lines", None) or [])
        if mutant.line in covered_lines:
            return EXECUTED_NOT_DETECTED, _evidence(mutant, "covered_lines")
        if mutant.line in uncovered_lines:
            return UNCOVERED, _evidence(mutant, "uncovered_lines")
        return UNKNOWN, _evidence(mutant, "line_not_in_coverage_report")

    return UNKNOWN, _evidence(mutant, "mutant_not_survived")


def label_mutants(
    mutants: Iterable[Mutant], coverage: CoverageResult | None
) -> dict[str, dict[str, Any]]:
    """Map ``mutant.id`` -> ``{"label": ..., "evidence": {...}}``."""
    result: dict[str, dict[str, Any]] = {}
    for mutant in mutants:
        label, evidence = compute_coverage_label(mutant, coverage)
        result[mutant.id] = {"label": label, "evidence": evidence}
    return result


def summarize_labels(mutant_labels: Mapping[str, Any]) -> dict[str, int]:
    """Count labels: ``{label: count}`` (all three labels always present)."""
    counts: dict[str, int] = {label: 0 for label in LABELS}
    for value in mutant_labels.values():
        if isinstance(value, Mapping):
            label = value.get("label", UNKNOWN)
        else:
            label = value
        if not isinstance(label, str) or not label:
            label = UNKNOWN
        counts[label] = counts.get(label, 0) + 1
    return counts


__all__ = [
    "UNCOVERED",
    "EXECUTED_NOT_DETECTED",
    "UNKNOWN",
    "LABELS",
    "compute_coverage_label",
    "label_mutants",
    "summarize_labels",
]
