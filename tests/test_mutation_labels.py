"""Tests for mutation_labels.py: UNCOVERED / EXECUTED_NOT_DETECTED / UNKNOWN rules."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402  (ensures src/ is on sys.path)

from testgen_agent.models import CoverageResult, Mutant  # noqa: E402
from testgen_agent.mutation_labels import (  # noqa: E402
    EXECUTED_NOT_DETECTED,
    LABELS,
    UNCOVERED,
    UNKNOWN,
    compute_coverage_label,
    label_mutants,
    summarize_labels,
)


def mutant(status: str, line: int = 10, mid: str | None = None) -> Mutant:
    return Mutant(
        id=mid or f"m-{status}-{line}",
        file="src/main/java/demo/Calc.java",
        line=line,
        operator="MathMutator",
        description="desc",
        diff_summary="diff",
        status=status,
        raw_status=status.upper(),
    )


def coverage(**overrides) -> CoverageResult:
    data = dict(
        available=True,
        source_file="src/main/java/demo/Calc.java",
        covered_lines=[10, 11],
        uncovered_lines=[12, 13],
        line_details={
            10: {"mi": 0, "ci": 2, "mb": 0, "cb": 0},
            11: {"mi": 0, "ci": 1, "mb": 1, "cb": 1},
            12: {"mi": 3, "ci": 0, "mb": 0, "cb": 0},
            13: {"mi": 2, "ci": 0, "mb": 0, "cb": 0},
        },
    )
    data.update(overrides)
    return CoverageResult(**data)


class CoverageUnavailableTests(unittest.TestCase):
    def test_none_coverage_is_unknown(self) -> None:
        label, evidence = compute_coverage_label(mutant("survived"), None)
        self.assertEqual(label, UNKNOWN)
        self.assertEqual(evidence["reason"], "coverage_unavailable")
        self.assertEqual(evidence["pit_status"], "survived")
        self.assertEqual(evidence["line"], 10)
        self.assertNotIn("jacoco", evidence)

    def test_unavailable_coverage_is_unknown_even_for_no_coverage_status(self) -> None:
        unavailable = coverage(available=False)
        for status in ("survived", "no_coverage", "killed", "timeout", "other"):
            with self.subTest(status=status):
                label, evidence = compute_coverage_label(mutant(status), unavailable)
                self.assertEqual(label, UNKNOWN)
                self.assertEqual(evidence["reason"], "coverage_unavailable")


class NoCoverageStatusTests(unittest.TestCase):
    def test_no_coverage_status_is_uncovered(self) -> None:
        # Even when JaCoCo reports the line as covered, PIT's NO_COVERAGE wins.
        label, evidence = compute_coverage_label(mutant("no_coverage", line=10), coverage())
        self.assertEqual(label, UNCOVERED)
        self.assertEqual(evidence, {"pit_status": "no_coverage", "line": 10, "reason": "pit_status"})

    def test_no_coverage_status_with_line_missing_from_report(self) -> None:
        label, evidence = compute_coverage_label(mutant("no_coverage", line=999), coverage())
        self.assertEqual(label, UNCOVERED)
        self.assertEqual(evidence["reason"], "pit_status")


class SurvivedStatusTests(unittest.TestCase):
    def test_covered_instructions_positive_is_executed_not_detected(self) -> None:
        label, evidence = compute_coverage_label(mutant("survived", line=10), coverage())
        self.assertEqual(label, EXECUTED_NOT_DETECTED)
        self.assertEqual(evidence["reason"], "jacoco_line_details")
        self.assertEqual(evidence["pit_status"], "survived")
        self.assertEqual(evidence["line"], 10)
        self.assertEqual(evidence["jacoco"], {"mi": 0, "ci": 2, "mb": 0, "cb": 0})

    def test_covered_instructions_zero_is_uncovered(self) -> None:
        label, evidence = compute_coverage_label(mutant("survived", line=12), coverage())
        self.assertEqual(label, UNCOVERED)
        self.assertEqual(evidence["reason"], "jacoco_line_details")
        self.assertEqual(evidence["jacoco"], {"mi": 3, "ci": 0, "mb": 0, "cb": 0})

    def test_ci_boundary_one_is_enough_for_executed_not_detected(self) -> None:
        cov = coverage(line_details={10: {"mi": 0, "ci": 1, "mb": 0, "cb": 0}})
        label, evidence = compute_coverage_label(mutant("survived", line=10), cov)
        self.assertEqual(label, EXECUTED_NOT_DETECTED)
        self.assertEqual(evidence["reason"], "jacoco_line_details")

    def test_covered_lines_fallback_without_line_details(self) -> None:
        cov = coverage(line_details={}, covered_lines=[10], uncovered_lines=[12])
        label, evidence = compute_coverage_label(mutant("survived", line=10), cov)
        self.assertEqual(label, EXECUTED_NOT_DETECTED)
        self.assertEqual(evidence["reason"], "covered_lines")
        self.assertNotIn("jacoco", evidence)

    def test_uncovered_lines_fallback_without_line_details(self) -> None:
        cov = coverage(line_details={}, covered_lines=[10], uncovered_lines=[12])
        label, evidence = compute_coverage_label(mutant("survived", line=12), cov)
        self.assertEqual(label, UNCOVERED)
        self.assertEqual(evidence["reason"], "uncovered_lines")

    def test_line_missing_from_report_is_unknown(self) -> None:
        label, evidence = compute_coverage_label(mutant("survived", line=999), coverage())
        self.assertEqual(label, UNKNOWN)
        self.assertEqual(evidence["reason"], "line_not_in_coverage_report")
        self.assertEqual(evidence["line"], 999)
        self.assertNotIn("jacoco", evidence)

    def test_line_details_takes_precedence_over_line_lists(self) -> None:
        # A contradictory covered_lines entry must not override ci == 0 in line_details.
        cov = coverage(
            covered_lines=[12],
            uncovered_lines=[],
            line_details={12: {"mi": 4, "ci": 0, "mb": 0, "cb": 0}},
        )
        label, evidence = compute_coverage_label(mutant("survived", line=12), cov)
        self.assertEqual(label, UNCOVERED)
        self.assertEqual(evidence["reason"], "jacoco_line_details")


class OtherStatusTests(unittest.TestCase):
    def test_non_survived_statuses_are_unknown(self) -> None:
        for status in ("killed", "timeout", "other"):
            with self.subTest(status=status):
                label, evidence = compute_coverage_label(mutant(status, line=10), coverage())
                self.assertEqual(label, UNKNOWN)
                self.assertEqual(evidence["reason"], "mutant_not_survived")
                self.assertEqual(evidence["pit_status"], status)

    def test_executed_not_detected_evidence_is_observation_only(self) -> None:
        label, evidence = compute_coverage_label(mutant("survived", line=10), coverage())
        self.assertEqual(label, EXECUTED_NOT_DETECTED)
        blob = json.dumps(evidence).lower()
        self.assertNotIn("weak", blob)
        self.assertNotIn("断言不足", blob)
        self.assertEqual(LABELS, (UNCOVERED, EXECUTED_NOT_DETECTED, UNKNOWN))


class LabelMutantsAndSummaryTests(unittest.TestCase):
    def test_label_mutants_maps_ids_to_label_and_evidence(self) -> None:
        mutants = [
            mutant("survived", line=10, mid="m-1"),
            mutant("survived", line=12, mid="m-2"),
            mutant("no_coverage", line=99, mid="m-3"),
            mutant("survived", line=999, mid="m-4"),
            mutant("killed", line=10, mid="m-5"),
        ]
        result = label_mutants(mutants, coverage())
        self.assertEqual(set(result), {"m-1", "m-2", "m-3", "m-4", "m-5"})
        self.assertEqual(result["m-1"]["label"], EXECUTED_NOT_DETECTED)
        self.assertEqual(result["m-2"]["label"], UNCOVERED)
        self.assertEqual(result["m-3"]["label"], UNCOVERED)
        self.assertEqual(result["m-4"]["label"], UNKNOWN)
        self.assertEqual(result["m-5"]["label"], UNKNOWN)
        self.assertEqual(result["m-1"]["evidence"]["reason"], "jacoco_line_details")
        self.assertEqual(result["m-2"]["evidence"]["reason"], "jacoco_line_details")
        self.assertEqual(result["m-3"]["evidence"]["reason"], "pit_status")
        self.assertEqual(result["m-4"]["evidence"]["reason"], "line_not_in_coverage_report")
        self.assertEqual(result["m-5"]["evidence"]["reason"], "mutant_not_survived")

    def test_label_mutants_without_coverage_is_all_unknown(self) -> None:
        mutants = [mutant("survived", line=10, mid="m-1"), mutant("no_coverage", line=10, mid="m-2")]
        result = label_mutants(mutants, None)
        self.assertEqual({v["label"] for v in result.values()}, {UNKNOWN})
        self.assertEqual({v["evidence"]["reason"] for v in result.values()}, {"coverage_unavailable"})
        self.assertEqual(label_mutants([], None), {})

    def test_summarize_labels_always_has_three_keys(self) -> None:
        self.assertEqual(
            summarize_labels({}),
            {"UNCOVERED": 0, "EXECUTED_NOT_DETECTED": 0, "UNKNOWN": 0},
        )
        labels = {
            "a": {"label": UNCOVERED, "evidence": {}},
            "b": {"label": EXECUTED_NOT_DETECTED, "evidence": {}},
            "c": {"label": EXECUTED_NOT_DETECTED},
            "d": {"label": UNKNOWN},
            "e": {"evidence": {}},  # missing label -> UNKNOWN
            "f": {"label": ""},  # empty label -> UNKNOWN
            "g": UNCOVERED,  # plain string form
        }
        self.assertEqual(
            summarize_labels(labels),
            {"UNCOVERED": 2, "EXECUTED_NOT_DETECTED": 2, "UNKNOWN": 3},
        )

    def test_summarize_labels_counts_custom_labels(self) -> None:
        counts = summarize_labels({"a": {"label": "CUSTOM"}, "b": {"label": UNCOVERED}})
        self.assertEqual(counts["CUSTOM"], 1)
        self.assertEqual(counts["UNCOVERED"], 1)
        self.assertEqual(counts["EXECUTED_NOT_DETECTED"], 0)
        self.assertEqual(counts["UNKNOWN"], 0)


if __name__ == "__main__":
    unittest.main()
