"""Pure parsing tests for the Java backend's Surefire / JaCoCo / PIT parsers.

Uses realistic XML fixtures under ``tests/fixtures/`` and a temporary repo
directory with pre-written report files, so no Maven or JVM is needed.
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from helpers import FIXTURES_DIR, temp_dir, write_text  # noqa: E402

from testgen_agent.backends.java import (  # noqa: E402
    JavaBackend,
    build_diff_summary,
    build_mutant_id,
    map_pit_status,
    parse_jacoco_report,
    parse_pit_report,
    parse_surefire_reports,
)
from testgen_agent.errors import BackendError  # noqa: E402

SUREFIRE_FIXTURE = FIXTURES_DIR / "surefire"
SUREFIRE_MULTI_FIXTURE = FIXTURES_DIR / "surefire-multi"
SUREFIRE_BAD_FIXTURE = FIXTURES_DIR / "surefire-bad"
JACOCO_FIXTURE = FIXTURES_DIR / "jacoco" / "jacoco.xml"
PIT_FIXTURE = FIXTURES_DIR / "pit" / "mutations.xml"

TARGET_REL = "src/main/java/com/example/toy/PriceCalculator.java"
OTHER_REL = "src/main/java/com/example/toy/Other.java"


def make_source_repo(root: Path) -> Path:
    """Create a temp repo with pre-written target sources and the XML reports."""
    repo = root / "repo"
    price_lines = ["package com.example.toy;"] + [f"    // line {i}" for i in range(2, 121)]
    other_lines = ["package com.example.toy;"] + [f"    // other {i}" for i in range(2, 21)]
    write_text(repo / TARGET_REL, "\n".join(price_lines) + "\n")
    write_text(repo / OTHER_REL, "\n".join(other_lines) + "\n")
    write_text(repo / "pom.xml", "<project><artifactId>toy</artifactId></project>\n")
    shutil.copytree(SUREFIRE_FIXTURE, repo / "target" / "surefire-reports")
    (repo / "target" / "site" / "jacoco").mkdir(parents=True)
    shutil.copy2(JACOCO_FIXTURE, repo / "target" / "site" / "jacoco" / "jacoco.xml")
    (repo / "target" / "pit-reports").mkdir(parents=True)
    shutil.copy2(PIT_FIXTURE, repo / "target" / "pit-reports" / "mutations.xml")
    return repo


def manual_mutant_id(
    source_file: str,
    mutated_class: str,
    mutated_method: str,
    line: int,
    operator: str,
    description: str,
    indexes: str,
) -> str:
    payload = "|".join(
        [source_file, mutated_class, mutated_method, str(line), operator, description, indexes]
    )
    return "m-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


class SurefireParserTests(unittest.TestCase):
    def test_parses_fixture_counts_testcases_and_failures(self) -> None:
        parsed = parse_surefire_reports(SUREFIRE_FIXTURE)
        self.assertEqual(parsed["files_found"], 1)
        self.assertEqual(parsed["suites_parsed"], 1)
        self.assertEqual(parsed["total"], 6)
        self.assertEqual(parsed["failed"], 1)
        self.assertEqual(parsed["errors"], 1)
        self.assertEqual(parsed["skipped"], 1)
        self.assertEqual(parsed["parse_errors"], [])

        tests = parsed["tests"]
        self.assertEqual(len(tests), 6)
        self.assertEqual(
            [t["status"] for t in tests],
            ["passed", "passed", "passed", "failed", "error", "skipped"],
        )
        self.assertEqual(tests[0]["name"], "applyDiscountTenPercent")
        self.assertEqual(tests[0]["classname"], "com.example.toy.PriceCalculatorTest")
        self.assertAlmostEqual(tests[0]["time"], 0.010)
        self.assertAlmostEqual(tests[3]["time"], 0.012)
        self.assertAlmostEqual(tests[4]["time"], 0.020)

        failures = parsed["failures"]
        self.assertEqual(len(failures), 2)
        self.assertEqual(failures[0].test_name, "applyDiscountRejectsNegativePrice")
        self.assertEqual(failures[0].test_file, "com.example.toy.PriceCalculatorTest")
        self.assertEqual(failures[0].kind, "failure")
        self.assertEqual(
            failures[0].message,
            "org.opentest4j.AssertionFailedError: expected: <0> but was: <5>",
        )
        self.assertEqual(failures[1].test_name, "shippingFeeLargeParcel")
        self.assertEqual(failures[1].kind, "error")
        self.assertEqual(failures[1].message, "java.lang.IllegalStateException: boom")

    def test_parses_testsuites_root_with_multiple_suites(self) -> None:
        parsed = parse_surefire_reports(SUREFIRE_MULTI_FIXTURE)
        self.assertEqual(parsed["files_found"], 1)
        self.assertEqual(parsed["suites_parsed"], 2)
        self.assertEqual(parsed["total"], 5)
        self.assertEqual(parsed["failed"], 1)
        self.assertEqual(parsed["errors"], 0)
        self.assertEqual(parsed["skipped"], 0)
        self.assertEqual(len(parsed["tests"]), 5)
        self.assertEqual(len(parsed["failures"]), 1)
        self.assertEqual(parsed["failures"][0].test_name, "boundaryFails")
        self.assertEqual(
            parsed["failures"][0].message,
            "org.opentest4j.AssertionFailedError: expected: <300> but was: <500>",
        )
        self.assertEqual(parsed["failures"][0].test_file, "com.example.toy.generated.PriceCalculatorBoundaryTest")

    def test_malformed_fixture_records_parse_error(self) -> None:
        parsed = parse_surefire_reports(SUREFIRE_BAD_FIXTURE)
        self.assertEqual(parsed["files_found"], 1)
        self.assertEqual(parsed["suites_parsed"], 0)
        self.assertEqual(parsed["total"], 0)
        self.assertEqual(len(parsed["parse_errors"]), 1)
        self.assertIn("TEST-broken.xml", parsed["parse_errors"][0])

    def test_missing_directory_returns_empty_result(self) -> None:
        parsed = parse_surefire_reports(FIXTURES_DIR / "does-not-exist")
        self.assertEqual(parsed["files_found"], 0)
        self.assertEqual(parsed["suites_parsed"], 0)
        self.assertEqual(parsed["total"], 0)
        self.assertEqual(parsed["tests"], [])
        self.assertEqual(parsed["failures"], [])
        self.assertEqual(parsed["parse_errors"], [])

    def test_counts_fall_back_to_testcase_elements_and_wrong_root_is_reported(self) -> None:
        tmp = temp_dir(self)
        write_text(
            tmp / "TEST-nodata.xml",
            '<testsuite name="x">'
            '<testcase name="a" classname="x.A"/>'
            '<testcase name="b" classname="x.A"><failure type="java.lang.AssertionError"/></testcase>'
            '<testcase name="c" classname="x.A"><skipped/></testcase>'
            "</testsuite>",
        )
        write_text(tmp / "TEST-wrongroot.xml", "<report/>")
        parsed = parse_surefire_reports(tmp)
        self.assertEqual(parsed["files_found"], 2)
        self.assertEqual(parsed["suites_parsed"], 1)
        self.assertEqual(parsed["total"], 3)
        self.assertEqual(parsed["failed"], 1)
        self.assertEqual(parsed["errors"], 0)
        self.assertEqual(parsed["skipped"], 1)
        self.assertEqual(len(parsed["parse_errors"]), 1)
        self.assertIn("unexpected root element <report>", parsed["parse_errors"][0])
        self.assertEqual(parsed["failures"][0].message, "java.lang.AssertionError")
        self.assertEqual(parsed["failures"][0].kind, "failure")


class JacocoParserTests(unittest.TestCase):
    def test_parses_line_and_branch_coverage_for_target_package(self) -> None:
        result = parse_jacoco_report(JACOCO_FIXTURE, "PriceCalculator.java", package="com.example.toy")
        self.assertTrue(result.available)
        self.assertEqual(result.source_file, "PriceCalculator.java")
        self.assertEqual(result.lines_total, 6)
        self.assertEqual(result.lines_covered, 4)
        self.assertAlmostEqual(result.line_coverage, 100.0 * 4 / 6)
        self.assertEqual(result.branches_total, 4)
        self.assertEqual(result.branches_covered, 1)
        self.assertAlmostEqual(result.branch_coverage, 25.0)
        self.assertEqual(result.covered_lines, [20, 22, 28, 30])
        self.assertEqual(result.uncovered_lines, [25, 40])
        self.assertEqual(
            result.partial_branches,
            [
                {"line": 22, "covered": 0, "missed": 2},
                {"line": 28, "covered": 1, "missed": 1},
            ],
        )
        self.assertEqual(list(result.line_details), [20, 22, 25, 28, 30, 40])
        self.assertEqual(result.line_details[22], {"mi": 0, "ci": 2, "mb": 2, "cb": 0})
        self.assertEqual(result.line_details[25], {"mi": 3, "ci": 0, "mb": 0, "cb": 0})
        self.assertEqual(result.line_details[28], {"mi": 0, "ci": 1, "mb": 1, "cb": 1})

    def test_package_selection_and_fallback(self) -> None:
        other = parse_jacoco_report(JACOCO_FIXTURE, "PriceCalculator.java", package="com.example.other")
        self.assertTrue(other.available)
        self.assertEqual(other.lines_total, 1)
        self.assertEqual(other.lines_covered, 1)
        self.assertEqual(other.line_coverage, 100.0)
        self.assertIsNone(other.branch_coverage)
        self.assertEqual(other.covered_lines, [10])
        self.assertEqual(other.uncovered_lines, [])

        no_package = parse_jacoco_report(JACOCO_FIXTURE, "PriceCalculator.java", package="")
        self.assertEqual(no_package.lines_total, 6)
        self.assertEqual(no_package.covered_lines, [20, 22, 28, 30])

        unknown_package = parse_jacoco_report(
            JACOCO_FIXTURE, "PriceCalculator.java", package="com.example.nope"
        )
        self.assertEqual(unknown_package.lines_total, 6)

        other_file = parse_jacoco_report(JACOCO_FIXTURE, "Other.java", package="com.example.toy")
        self.assertTrue(other_file.available)
        self.assertEqual(other_file.lines_total, 1)
        self.assertEqual(other_file.covered_lines, [12])
        self.assertEqual(other_file.line_coverage, 100.0)

    def test_missing_sourcefile_missing_file_and_bad_xml(self) -> None:
        missing = parse_jacoco_report(JACOCO_FIXTURE, "Nope.java")
        self.assertFalse(missing.available)
        self.assertIn("Nope.java", missing.note)
        self.assertIn("not found", missing.note)
        self.assertEqual(missing.lines_total, 0)
        self.assertEqual(missing.line_details, {})

        absent = parse_jacoco_report(FIXTURES_DIR / "missing-jacoco.xml", "PriceCalculator.java")
        self.assertFalse(absent.available)
        self.assertIn("failed to parse", absent.note)

        tmp = temp_dir(self)
        wrong_root = write_text(tmp / "wrong.xml", "<notreport/>")
        result = parse_jacoco_report(wrong_root, "X.java")
        self.assertFalse(result.available)
        self.assertIn("unexpected root element", result.note)
        malformed = write_text(tmp / "bad.xml", "<report><package></report>")
        bad = parse_jacoco_report(malformed, "X.java")
        self.assertFalse(bad.available)
        self.assertIn("failed to parse", bad.note)


class PitParserTests(unittest.TestCase):
    def test_map_pit_status(self) -> None:
        self.assertEqual(map_pit_status("KILLED"), "killed")
        self.assertEqual(map_pit_status("SURVIVED"), "survived")
        self.assertEqual(map_pit_status("NO_COVERAGE"), "no_coverage")
        self.assertEqual(map_pit_status("TIMED_OUT"), "timeout")
        self.assertEqual(map_pit_status("RUN_ERROR"), "other")
        self.assertEqual(map_pit_status("MEMORY_ERROR"), "other")
        self.assertEqual(map_pit_status("SOMETHING_ELSE"), "other")
        self.assertEqual(map_pit_status("  killed  "), "killed")
        self.assertEqual(map_pit_status("Survived"), "survived")
        self.assertEqual(map_pit_status(""), "other")
        self.assertEqual(map_pit_status(None), "other")

    def test_build_mutant_id_matches_documented_formula(self) -> None:
        expected = manual_mutant_id(
            "PriceCalculator.java",
            "com.example.toy.PriceCalculator",
            "applyDiscount",
            30,
            "MathMutator",
            "Replaced long subtraction with addition",
            "4",
        )
        actual = build_mutant_id(
            "PriceCalculator.java",
            "com.example.toy.PriceCalculator",
            "applyDiscount",
            30,
            "MathMutator",
            "Replaced long subtraction with addition",
            [4],
        )
        self.assertEqual(actual, expected)
        self.assertRegex(actual, r"^m-[0-9a-f]{12}$")
        # Indexes are comma-joined, so a different index list gives a different id.
        multi = build_mutant_id(
            "PriceCalculator.java",
            "com.example.toy.PriceCalculator",
            "formatCents",
            95,
            "MathMutator",
            "Replaced integer modulus with multiplication",
            [1, 2],
        )
        self.assertEqual(
            multi,
            manual_mutant_id(
                "PriceCalculator.java",
                "com.example.toy.PriceCalculator",
                "formatCents",
                95,
                "MathMutator",
                "Replaced integer modulus with multiplication",
                "1,2",
            ),
        )
        self.assertNotEqual(
            multi,
            build_mutant_id(
                "PriceCalculator.java",
                "com.example.toy.PriceCalculator",
                "formatCents",
                95,
                "MathMutator",
                "Replaced integer modulus with multiplication",
                [1],
            ),
        )

    def test_build_diff_summary(self) -> None:
        summary = build_diff_summary(30, "MathMutator", "Replaced  subtraction with\naddition", "   return a - b;  ")
        self.assertEqual(
            summary,
            "line 30 [MathMutator] Replaced subtraction with addition | source: return a - b;",
        )
        no_source = build_diff_summary(7, "MathMutator", "desc")
        self.assertEqual(no_source, "line 7 [MathMutator] desc | source: (source line not available)")
        no_desc = build_diff_summary(7, "MathMutator", "", "x = 1;")
        self.assertEqual(no_desc, "line 7 [MathMutator] (no description) | source: x = 1;")
        long_source = "x" * 200
        truncated = build_diff_summary(7, "MathMutator", "desc", long_source)
        self.assertIn("...", truncated)
        self.assertLess(len(truncated), len(long_source))

    def test_parse_fixture_without_repo(self) -> None:
        mutants = parse_pit_report(PIT_FIXTURE)
        self.assertEqual(len(mutants), 9)
        self.assertEqual(
            [m.status for m in mutants],
            ["killed", "survived", "no_coverage", "timeout", "survived", "killed", "killed", "other", "survived"],
        )
        self.assertEqual(
            [m.raw_status for m in mutants],
            ["KILLED", "SURVIVED", "NO_COVERAGE", "TIMED_OUT", "SURVIVED", "KILLED", "KILLED", "RUN_ERROR", "SURVIVED"],
        )
        first = mutants[0]
        self.assertEqual(first.file, "PriceCalculator.java")
        self.assertEqual(first.line, 30)
        self.assertEqual(first.operator, "MathMutator")
        self.assertEqual(first.description, "Replaced long subtraction with addition")
        self.assertEqual(first.method, "applyDiscount")
        self.assertEqual(first.killing_test, "com.example.toy.PriceCalculatorTest.applyDiscountTenPercent")
        self.assertEqual(
            first.diff_summary,
            "line 30 [MathMutator] Replaced long subtraction with addition | source: (source line not available)",
        )
        self.assertEqual(
            first.id,
            manual_mutant_id(
                "PriceCalculator.java",
                "com.example.toy.PriceCalculator",
                "applyDiscount",
                30,
                "MathMutator",
                "Replaced long subtraction with addition",
                "4",
            ),
        )
        # m5 has two indexes; m9 differs from m2 only by its index list.
        self.assertEqual(
            mutants[4].id,
            manual_mutant_id(
                "PriceCalculator.java",
                "com.example.toy.PriceCalculator",
                "formatCents",
                95,
                "MathMutator",
                "Replaced integer modulus with multiplication",
                "1,2",
            ),
        )
        self.assertEqual(
            mutants[1].id,
            manual_mutant_id(
                "PriceCalculator.java",
                "com.example.toy.PriceCalculator",
                "clampRating",
                112,
                "ConditionalsBoundaryMutator",
                "changed conditional boundary",
                "0",
            ),
        )
        self.assertNotEqual(mutants[1].id, mutants[8].id)
        self.assertEqual(mutants[8].id, manual_mutant_id(
            "PriceCalculator.java",
            "com.example.toy.PriceCalculator",
            "clampRating",
            112,
            "ConditionalsBoundaryMutator",
            "changed conditional boundary",
            "0,1",
        ))
        self.assertEqual(mutants[4].operator, "MathMutator")  # short name, not the full class
        self.assertEqual(mutants[5].method, "applyDiscount")
        self.assertEqual(mutants[3].killing_test, "GLOBAL")

    def test_parse_ids_are_stable_across_repeated_parses(self) -> None:
        first = [m.id for m in parse_pit_report(PIT_FIXTURE)]
        second = [m.id for m in parse_pit_report(PIT_FIXTURE)]
        self.assertEqual(first, second)
        self.assertEqual(len(set(first)), 9)

    def test_target_class_filter_includes_nested_classes(self) -> None:
        filtered = parse_pit_report(PIT_FIXTURE, target_class="com.example.toy.PriceCalculator")
        self.assertEqual(len(filtered), 8)
        self.assertNotIn("Other", [m.file for m in filtered])
        statuses = [m.status for m in filtered]
        self.assertEqual(statuses.count("killed"), 2)
        self.assertEqual(statuses.count("survived"), 3)
        self.assertEqual(statuses.count("no_coverage"), 1)
        self.assertEqual(statuses.count("timeout"), 1)
        self.assertEqual(statuses.count("other"), 1)
        other = parse_pit_report(PIT_FIXTURE, target_class="com.example.toy.Other")
        self.assertEqual(len(other), 1)
        self.assertEqual(other[0].operator, "MathMutator")
        self.assertEqual(parse_pit_report(PIT_FIXTURE, target_class="com.example.toy.Nope"), [])

    def test_parse_with_repo_locates_sources_and_reads_source_lines(self) -> None:
        repo = make_source_repo(temp_dir(self))
        mutants = parse_pit_report(
            PIT_FIXTURE,
            repo_dir=repo,
            target_rel=TARGET_REL,
            target_class="com.example.toy.PriceCalculator",
        )
        self.assertEqual(len(mutants), 8)
        for mutant in mutants:
            self.assertEqual(mutant.file, TARGET_REL)
        self.assertEqual(
            mutants[0].diff_summary,
            "line 30 [MathMutator] Replaced long subtraction with addition | source: // line 30",
        )
        self.assertEqual(
            mutants[1].diff_summary,
            "line 112 [ConditionalsBoundaryMutator] changed conditional boundary | source: // line 112",
        )
        unfiltered = parse_pit_report(PIT_FIXTURE, repo_dir=repo)
        self.assertEqual(len(unfiltered), 9)
        other = next(m for m in unfiltered if m.operator == "MathMutator" and m.line == 10)
        self.assertEqual(other.file, OTHER_REL)
        self.assertTrue(other.diff_summary.endswith("| source: // other 10"))

    def test_parse_with_repo_missing_sources_falls_back_to_basename(self) -> None:
        empty_repo = temp_dir(self)
        mutants = parse_pit_report(PIT_FIXTURE, repo_dir=empty_repo, target_rel=TARGET_REL)
        self.assertEqual(mutants[0].file, "PriceCalculator.java")
        self.assertTrue(mutants[0].diff_summary.endswith("(source line not available)"))

    def test_malformed_and_wrong_root_raise_backend_error(self) -> None:
        tmp = temp_dir(self)
        bad = write_text(tmp / "bad.xml", "<mutations><mutation></mutations>")
        with self.assertRaises(BackendError):
            parse_pit_report(bad)
        wrong = write_text(tmp / "wrong.xml", "<report/>")
        with self.assertRaises(BackendError) as ctx:
            parse_pit_report(wrong)
        self.assertIn("unexpected root element", str(ctx.exception))
        with self.assertRaises(BackendError):
            parse_pit_report(tmp / "missing.xml")

    def test_missing_line_number_defaults_to_zero(self) -> None:
        tmp = temp_dir(self)
        xml = write_text(
            tmp / "mutations.xml",
            "<mutations><mutation status='SURVIVED'>"
            "<sourceFile>A.java</sourceFile><mutatedClass>a.A</mutatedClass>"
            "<mutatedMethod>m</mutatedMethod><mutator>x.MathMutator</mutator>"
            "<description>d</description><killingTest/>"
            "</mutation></mutations>",
        )
        mutants = parse_pit_report(xml)
        self.assertEqual(len(mutants), 1)
        self.assertEqual(mutants[0].line, 0)
        self.assertEqual(mutants[0].status, "survived")
        self.assertEqual(
            mutants[0].id,
            manual_mutant_id("A.java", "a.A", "m", 0, "MathMutator", "d", ""),
        )


class JavaBackendPreWrittenReportsTests(unittest.TestCase):
    """JavaBackend reads pre-written reports without invoking Maven."""

    def setUp(self) -> None:
        self.repo = make_source_repo(temp_dir(self))
        self.backend = JavaBackend()

    def test_read_mutation_report_from_prewritten_files(self) -> None:
        summary = self.backend.read_mutation_report(self.repo, TARGET_REL)
        self.assertIsNotNone(summary)
        assert summary is not None
        self.assertTrue(summary.available)
        self.assertEqual(summary.total, 8)
        self.assertEqual(summary.killed, 2)
        self.assertEqual(summary.survived, 3)
        self.assertEqual(summary.no_coverage, 1)
        self.assertEqual(summary.timeout, 1)
        self.assertEqual(summary.other, 1)
        self.assertEqual(summary.effective_total(), 7)
        self.assertAlmostEqual(summary.score(), 3 / 7)
        self.assertAlmostEqual(summary.score(include_timeout=False), 2 / 7)
        self.assertEqual(summary.report_path, "target/pit-reports/mutations.xml")
        self.assertIn("not a real source diff", summary.note)
        expected_ids = [
            m.id
            for m in parse_pit_report(
                PIT_FIXTURE, repo_dir=self.repo, target_rel=TARGET_REL,
                target_class="com.example.toy.PriceCalculator",
            )
        ]
        self.assertEqual([m.id for m in summary.mutants], expected_ids)

    def test_mutant_detail_and_status_lookup(self) -> None:
        summary = self.backend.read_mutation_report(self.repo, TARGET_REL)
        assert summary is not None
        survived = next(m for m in summary.mutants if m.status == "survived" and m.line == 112)
        detail = self.backend.mutant_detail(self.repo, survived.id)
        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail.id, survived.id)
        self.assertEqual(detail.file, TARGET_REL)
        self.assertEqual(detail.operator, "ConditionalsBoundaryMutator")
        self.assertEqual(self.backend.read_mutant_status(self.repo, survived.id), "survived")
        timed_out = next(m for m in summary.mutants if m.status == "timeout")
        self.assertEqual(self.backend.read_mutant_status(self.repo, timed_out.id), "timeout")
        self.assertIsNone(self.backend.mutant_detail(self.repo, "m-does-not-exist"))
        self.assertIsNone(self.backend.read_mutant_status(self.repo, "m-does-not-exist"))
        self.assertIsNone(self.backend.mutant_detail(self.repo, ""))

    def test_read_mutation_report_without_target_or_report(self) -> None:
        # Without a resolvable target the report is read unfiltered (all 9 mutants).
        unfiltered = self.backend.read_mutation_report(self.repo, "missing/Nope.java")
        self.assertIsNotNone(unfiltered)
        assert unfiltered is not None
        self.assertEqual(unfiltered.total, 9)
        self.assertEqual(unfiltered.killed, 3)
        # A repo without target/pit-reports/mutations.xml returns None.
        bare = temp_dir(self)
        self.assertIsNone(self.backend.read_mutation_report(bare, TARGET_REL))

    def test_surefire_and_jacoco_fixtures_through_temp_repo(self) -> None:
        surefire = parse_surefire_reports(self.repo / "target" / "surefire-reports")
        self.assertEqual(surefire["total"], 6)
        self.assertEqual(surefire["failed"], 1)
        self.assertEqual(surefire["errors"], 1)
        self.assertEqual(surefire["skipped"], 1)
        coverage = parse_jacoco_report(
            self.repo / "target" / "site" / "jacoco" / "jacoco.xml",
            "PriceCalculator.java",
            package="com.example.toy",
        )
        self.assertTrue(coverage.available)
        self.assertEqual(coverage.lines_covered, 4)
        self.assertEqual(coverage.lines_total, 6)
        self.assertEqual(coverage.branches_covered, 1)
        self.assertEqual(coverage.branches_total, 4)
        self.assertEqual(coverage.uncovered_lines, [25, 40])


if __name__ == "__main__":
    unittest.main()
