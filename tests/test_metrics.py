"""Tests for metrics.py: mutation scores, split_mutants, survivors, target_kill_stats, summaries."""

from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402  (ensures src/ is on sys.path)

from testgen_agent.metrics import (  # noqa: E402
    KILLED_STATUSES,
    mutation_counts,
    mutation_score,
    mutation_score_killed_only,
    split_mutants,
    summarize_coverage,
    summarize_test_result,
    survivors,
    target_kill_stats,
)
from testgen_agent.models import (  # noqa: E402
    CoverageResult,
    Mutant,
    MutationSummary,
    TestFailure,
    TestRunResult,
)


def make_mutant(mid: str, status: str, line: int = 10) -> Mutant:
    return Mutant(
        id=mid,
        file="src/main/java/demo/Calc.java",
        line=line,
        operator="MathMutator",
        description="desc",
        diff_summary="diff",
        status=status,
        raw_status=status.upper(),
    )


def make_summary(
    killed: int = 0,
    survived: int = 0,
    no_coverage: int = 0,
    timeout: int = 0,
    other: int = 0,
    mutants: list[Mutant] | None = None,
    available: bool = True,
) -> MutationSummary:
    if mutants is None:
        mutants = []
        for index, (status, count) in enumerate(
            (("killed", killed), ("survived", survived), ("no_coverage", no_coverage), ("timeout", timeout), ("other", other))
        ):
            for n in range(count):
                mutants.append(make_mutant(f"m-{status}-{n}", status, line=10 + index))
    return MutationSummary(
        available=available,
        total=len(mutants),
        killed=killed,
        survived=survived,
        no_coverage=no_coverage,
        timeout=timeout,
        other=other,
        mutants=mutants,
    )


class MutationScoreTests(unittest.TestCase):
    def test_score_with_and_without_timeout(self) -> None:
        summary = make_summary(killed=2, survived=1, no_coverage=1, timeout=1, other=3)
        self.assertEqual(summary.effective_total(), 5)  # other is excluded
        self.assertAlmostEqual(summary.score(), 3 / 5)  # timeout counts as killed by default
        self.assertAlmostEqual(summary.score(include_timeout=False), 2 / 5)
        self.assertAlmostEqual(mutation_score(summary), 0.6)
        self.assertAlmostEqual(mutation_score(summary, include_timeout=False), 0.4)
        self.assertAlmostEqual(mutation_score_killed_only(summary), 0.4)

    def test_timeout_only_and_empty_cases(self) -> None:
        timeouts = make_summary(timeout=2)
        self.assertAlmostEqual(mutation_score(timeouts), 1.0)
        self.assertAlmostEqual(mutation_score_killed_only(timeouts), 0.0)
        only_other = make_summary(other=4)
        self.assertEqual(only_other.effective_total(), 0)
        self.assertIsNone(mutation_score(only_other))
        self.assertIsNone(mutation_score_killed_only(only_other))
        self.assertIsNone(mutation_score(None))
        self.assertIsNone(mutation_score_killed_only(None))
        self.assertEqual(KILLED_STATUSES, ("killed", "timeout"))

    def test_mutation_counts(self) -> None:
        summary = make_summary(killed=3, survived=2, no_coverage=1, timeout=1, other=2)
        counts = mutation_counts(summary)
        self.assertEqual(
            counts,
            {
                "available": True,
                "total": 9,
                "killed": 3,
                "survived": 2,
                "no_coverage": 1,
                "timeout": 1,
                "other": 2,
                "effective_total": 7,
            },
        )
        self.assertEqual(
            mutation_counts(None),
            {
                "available": False,
                "total": 0,
                "killed": 0,
                "survived": 0,
                "no_coverage": 0,
                "timeout": 0,
                "other": 0,
                "effective_total": 0,
            },
        )


class SurvivorsTests(unittest.TestCase):
    def test_is_survivor_vocabulary(self) -> None:
        expected = {
            "killed": False,
            "survived": True,
            "no_coverage": True,
            "timeout": False,
            "other": False,
        }
        for status, value in expected.items():
            with self.subTest(status=status):
                self.assertIs(make_mutant("m", status).is_survivor(), value)

    def test_survivors_filters_survived_and_no_coverage(self) -> None:
        mutants = [make_mutant(s, s) for s in ("killed", "survived", "no_coverage", "timeout", "other")]
        summary = MutationSummary(available=True, total=5, mutants=mutants)
        result = survivors(summary)
        self.assertEqual([m.status for m in result], ["survived", "no_coverage"])
        self.assertEqual(survivors(None), [])
        self.assertEqual(survivors(MutationSummary()), [])


class SplitMutantsTests(unittest.TestCase):
    def test_zero_and_one_bounds(self) -> None:
        mutants = [make_mutant(f"m-{i:02d}", "survived") for i in range(10)]
        ids = [m.id for m in mutants]
        self.assertEqual(split_mutants(mutants, 0.0, 7), (ids, []))
        self.assertEqual(split_mutants(mutants, -0.5, 7), (ids, []))
        self.assertEqual(split_mutants(mutants, 1.0, 7), ([], ids))
        self.assertEqual(split_mutants(mutants, 2.0, 7), ([], ids))
        self.assertEqual(split_mutants([], 0.5, 0), ([], []))
        # Strings are accepted as well as Mutant objects.
        self.assertEqual(split_mutants(["a", "b"], 0.0, 0), (["a", "b"], []))
        self.assertEqual(split_mutants(["a", "b"], 1.0, 0), ([], ["a", "b"]))
        # Any iterable works (generators included).
        gen_feedback, gen_holdout = split_mutants((m for m in mutants), 0.0, 0)
        self.assertEqual(gen_feedback, ids)
        self.assertEqual(gen_holdout, [])

    def test_determinism_and_seed_dependence(self) -> None:
        ids = [f"m-{i:03d}" for i in range(60)]
        first = split_mutants(ids, 0.3, 11)
        second = split_mutants(ids, 0.3, 11)
        self.assertEqual(first, second)
        other_seed = split_mutants(ids, 0.3, 12)
        self.assertNotEqual(set(first[1]), set(other_seed[1]))
        # Order within each list follows the input order.
        self.assertEqual(first[0], [i for i in ids if i in set(first[0])])
        self.assertEqual(first[1], [i for i in ids if i in set(first[1])])

    def test_exact_hash_bucket_rule(self) -> None:
        ids = [f"m-{i:02d}" for i in range(40)]
        fraction, seed = 0.3, 42
        feedback, holdout = split_mutants(ids, fraction, seed)
        self.assertEqual(sorted(feedback + holdout), sorted(ids))
        self.assertEqual(set(feedback) & set(holdout), set())
        expected_holdout = []
        for mid in ids:
            digest = hashlib.sha256(f"{seed}:{mid}".encode("utf-8")).hexdigest()
            bucket = int(digest[:16], 16) / float(1 << 64)
            if bucket < fraction:
                expected_holdout.append(mid)
        self.assertEqual(holdout, expected_holdout)
        self.assertEqual(feedback, [i for i in ids if i not in set(expected_holdout)])

    def test_holdout_fraction_is_respected_approximately(self) -> None:
        ids = [f"m-{i:04d}" for i in range(500)]
        feedback, holdout = split_mutants(ids, 0.25, 0)
        self.assertEqual(len(feedback) + len(holdout), 500)
        self.assertGreater(len(holdout), 80)
        self.assertLess(len(holdout), 170)


class TargetKillStatsTests(unittest.TestCase):
    def test_counts_killed_and_timeout_by_label(self) -> None:
        prev = [
            {"id": "a", "label": "UNCOVERED"},
            {"id": "b", "label": "EXECUTED_NOT_DETECTED"},
            {"id": "c"},
            {"id": "d", "label": "UNKNOWN"},
            {"id": "e", "label": "UNCOVERED"},
        ]
        current = make_summary(
            mutants=[
                make_mutant("a", "killed"),
                make_mutant("b", "survived"),
                make_mutant("c", "timeout"),  # timeout counts as killed
                make_mutant("e", "no_coverage"),
                make_mutant("x", "killed"),
            ]
        )
        stats = target_kill_stats(prev, current)
        self.assertEqual(stats["total"], 5)
        self.assertEqual(stats["killed"], 2)
        self.assertEqual(
            stats["by_label"],
            {
                "UNCOVERED": {"total": 2, "killed": 1},
                "EXECUTED_NOT_DETECTED": {"total": 1, "killed": 0},
                "UNKNOWN": {"total": 2, "killed": 1},
            },
        )

    def test_none_current_and_empty_prev(self) -> None:
        prev = [{"id": "a", "label": "UNCOVERED"}, {"id": "b", "label": None}, {"id": "c", "label": ""}]
        stats = target_kill_stats(prev, None)
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["killed"], 0)
        self.assertEqual(stats["by_label"]["UNCOVERED"], {"total": 1, "killed": 0})
        self.assertEqual(stats["by_label"]["UNKNOWN"], {"total": 2, "killed": 0})
        self.assertEqual(target_kill_stats([], make_summary(killed=1)), {"total": 0, "killed": 0, "by_label": {}})


class SummarizeTests(unittest.TestCase):
    def test_summarize_test_result_none(self) -> None:
        summary = summarize_test_result(None)
        self.assertEqual(
            summary,
            {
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
            },
        )

    def test_summarize_test_result_fields(self) -> None:
        result = TestRunResult(
            ok=False,
            exit_code=1,
            total=3,
            passed=2,
            failed=1,
            errors=0,
            skipped=0,
            failures=[TestFailure(test_name="t", test_file="C", kind="failure", message="m")],
            tests=[{"name": "t", "status": "failed"}],
            duration_s=1.5,
            stdout_tail="out",
            stderr_tail="err",
            command=["mvn", "test"],
            timed_out=False,
            note="some note",
        )
        summary = summarize_test_result(result)
        self.assertEqual(
            summary,
            {
                "ok": False,
                "exit_code": 1,
                "total": 3,
                "passed": 2,
                "failed": 1,
                "errors": 0,
                "skipped": 0,
                "timed_out": False,
                "duration_s": 1.5,
                "note": "some note",
                "failures": [{"test_name": "t", "test_file": "C", "kind": "failure", "message": "m"}],
                "command": ["mvn", "test"],
            },
        )
        # The compact summary omits raw output tails and copies the command list.
        self.assertNotIn("stdout_tail", summary)
        summary["command"].append("--extra")
        self.assertEqual(result.command, ["mvn", "test"])

    def test_summarize_coverage(self) -> None:
        self.assertEqual(
            summarize_coverage(None),
            {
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
            },
        )
        partial = [{"line": 3, "covered": 1, "missed": 1}]
        coverage = CoverageResult(
            available=True,
            source_file="src/A.java",
            line_coverage=66.7,
            branch_coverage=25.0,
            lines_covered=4,
            lines_total=6,
            branches_covered=1,
            branches_total=4,
            uncovered_lines=[25, 40],
            covered_lines=[20, 22, 28, 30],
            partial_branches=partial,
            line_details={20: {"mi": 0, "ci": 3, "mb": 0, "cb": 0}},
            note="n",
        )
        summary = summarize_coverage(coverage)
        self.assertEqual(
            summary,
            {
                "available": True,
                "source_file": "src/A.java",
                "line_coverage": 66.7,
                "branch_coverage": 25.0,
                "lines_covered": 4,
                "lines_total": 6,
                "branches_covered": 1,
                "branches_total": 4,
                "uncovered_lines": [25, 40],
                "partial_branches": [{"line": 3, "covered": 1, "missed": 1}],
                "note": "n",
            },
        )
        self.assertNotIn("line_details", summary)
        # Lists and dicts are copies.
        summary["uncovered_lines"].append(99)
        summary["partial_branches"][0]["line"] = 999
        self.assertEqual(coverage.uncovered_lines, [25, 40])
        self.assertEqual(partial[0]["line"], 3)


if __name__ == "__main__":
    unittest.main()
