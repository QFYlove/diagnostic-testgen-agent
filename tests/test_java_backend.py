"""Tests for the Java 17 language backend (Maven + JUnit 5 + JaCoCo + PIT).

The fast tests use a fake ``java``/``mvn`` toolchain written into a temporary
directory, so they run hermetically without Maven. The real end-to-end test
against ``examples/toy-java`` is opt-in: set ``TESTGEN_JAVA_INTEGRATION=1``.

Run with:
    PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest discover -s tests -v
    TESTGEN_JAVA_INTEGRATION=1 PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest tests.test_java_backend -v
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from testgen_agent.backends import get_backend  # noqa: E402
from testgen_agent.backends import java as java_mod  # noqa: E402
from testgen_agent.backends.java import (  # noqa: E402
    JavaBackend,
    build_diff_summary,
    build_mutant_id,
    map_pit_status,
    parse_jacoco_report,
    parse_java_version,
    parse_package,
    parse_pit_report,
    parse_surefire_reports,
)
from testgen_agent.errors import BackendError, UnsupportedTargetError  # noqa: E402
from testgen_agent.models import CoverageResult, Mutant, MutationSummary, TestRunResult  # noqa: E402
from testgen_agent.sandbox import copy_repo  # noqa: E402

TOY_REPO = ROOT / "examples" / "toy-java"
TARGET_REL = "src/main/java/com/example/toy/PriceCalculator.java"

PRICE_CALCULATOR_JAVA = """package com.example.toy;

public final class PriceCalculator {
    private PriceCalculator() {
    }

    public static int applyDiscount(int priceCents, int percent) {
        if (priceCents < 0) {
            throw new IllegalArgumentException("priceCents must be >= 0");
        }
        return priceCents;
    }
}
"""

FAKE_JAVA_17 = """#!/bin/sh
if [ "$1" = "-version" ]; then
  echo 'openjdk version "17.0.5" 2023-01-01' >&2
fi
exit 0
"""

FAKE_JAVA_11 = """#!/bin/sh
if [ "$1" = "-version" ]; then
  echo 'openjdk version "11.0.2" 2019-01-15' >&2
fi
exit 0
"""

FAKE_MVN_BODY = r'''
import os
import sys
import time
from pathlib import Path

args = sys.argv[1:]
here = Path.cwd()
log = os.environ.get("FAKE_MVN_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(" ".join(args) + "\n")
mode = os.environ.get("FAKE_MVN_MODE", "ok")


def write(rel, text):
    path = here / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


SUREFIRE_OK = """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="com.example.toy.PriceCalculatorTest" tests="3" errors="0" skipped="0" failures="0" time="0.05">
  <testcase name="t1" classname="com.example.toy.PriceCalculatorTest" time="0.01"/>
  <testcase name="t2" classname="com.example.toy.PriceCalculatorTest" time="0.01"/>
  <testcase name="t3" classname="com.example.toy.PriceCalculatorTest" time="0.03"/>
</testsuite>
"""

SUREFIRE_FAIL = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="com.example.toy.PriceCalculatorTest" tests="4" errors="1" skipped="1" failures="1" time="0.2">
    <testcase name="okTest" classname="com.example.toy.PriceCalculatorTest" time="0.01"/>
    <testcase name="badTest" classname="com.example.toy.PriceCalculatorTest" time="0.02">
      <failure message="expected: &lt;900&gt; but was: &lt;1000&gt;" type="org.opentest4j.AssertionFailedError">stack trace here</failure>
    </testcase>
    <testcase name="boomTest" classname="com.example.toy.PriceCalculatorTest" time="0.01">
      <error message="boom" type="java.lang.IllegalStateException"/>
    </testcase>
    <testcase name="skipTest" classname="com.example.toy.PriceCalculatorTest" time="0.0">
      <skipped message="disabled"/>
    </testcase>
  </testsuite>
</testsuites>
"""

JACOCO_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<report name="toy-java">
  <package name="com/example/toy">
    <sourcefile name="PriceCalculator.java">
      <line nr="37" mi="0" ci="2" mb="1" cb="1"/>
      <line nr="38" mi="6" ci="0" mb="0" cb="0"/>
      <line nr="49" mi="0" ci="10" mb="0" cb="0"/>
    </sourcefile>
  </package>
</report>
"""

PIT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<mutations partial="true">
<mutation detected='true' status='KILLED' numberOfTestsRun='3'><sourceFile>PriceCalculator.java</sourceFile><mutatedClass>com.example.toy.PriceCalculator</mutatedClass><mutatedMethod>applyDiscount</mutatedMethod><methodDescription>(II)I</methodDescription><lineNumber>7</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.MathMutator</mutator><indexes><index>56</index></indexes><blocks><block>11</block></blocks><killingTest>com.example.toy.PriceCalculatorTest.t1</killingTest><description>Replaced long multiplication with division</description></mutation>
<mutation detected='false' status='SURVIVED' numberOfTestsRun='1'><sourceFile>PriceCalculator.java</sourceFile><mutatedClass>com.example.toy.PriceCalculator</mutatedClass><mutatedMethod>applyDiscount</mutatedMethod><methodDescription>(II)I</methodDescription><lineNumber>8</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.ConditionalsBoundaryMutator</mutator><indexes><index>4</index></indexes><blocks><block>0</block></blocks><killingTest/><description>changed conditional boundary</description></mutation>
<mutation detected='false' status='NO_COVERAGE' numberOfTestsRun='0'><sourceFile>PriceCalculator.java</sourceFile><mutatedClass>com.example.toy.PriceCalculator</mutatedClass><mutatedMethod>clampRating</mutatedMethod><methodDescription>(I)I</methodDescription><lineNumber>11</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.PrimitiveReturnsMutator</mutator><indexes><index>7</index></indexes><blocks><block>1</block></blocks><killingTest/><description>replaced int return with 0 for com/example/toy/PriceCalculator::clampRating</description></mutation>
</mutations>
"""

if "org.pitest:pitest-maven:mutationCoverage" in args:
    if mode == "no_pit_report":
        sys.stderr.write("PIT failed: no report\n")
        sys.exit(1)
    write("target/pit-reports/mutations.xml", PIT_XML)
    sys.exit(0)

if any("jacoco-maven-plugin:0.8.12:report" in a for a in args):
    if mode == "no_jacoco":
        sys.stderr.write("jacoco report failed\n")
        sys.exit(1)
    write("target/site/jacoco/jacoco.xml", JACOCO_XML)
    sys.exit(0)

# Otherwise: mvn ... test
if mode == "sleep":
    time.sleep(30)
if mode == "compile_error":
    sys.stderr.write("[ERROR] COMPILATION ERROR : cannot find symbol\n")
    sys.exit(1)
if mode == "failing":
    write("target/surefire-reports/TEST-com.example.toy.PriceCalculatorTest.xml", SUREFIRE_FAIL)
    sys.exit(1)
write("target/surefire-reports/TEST-com.example.toy.PriceCalculatorTest.xml", SUREFIRE_OK)
if mode in ("ok", "jacoco_ok"):
    write("target/site/jacoco/jacoco.xml", JACOCO_XML)
sys.exit(0)
'''


def _write_fake_java(bin_dir: Path, body: str = FAKE_JAVA_17) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    java = bin_dir / "java"
    java.write_text(body, encoding="utf-8")
    java.chmod(0o755)
    return java


def _write_fake_mvn(bin_dir: Path) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    mvn = bin_dir / "mvn"
    mvn.write_text(f"#!{sys.executable}\n" + FAKE_MVN_BODY, encoding="utf-8")
    mvn.chmod(0o755)
    return mvn


@contextlib.contextmanager
def fake_toolchain_env(bin_dir: Path, mode: str = "ok", log: Path | None = None):
    """Patch os.environ so tool discovery finds the fake java/mvn in ``bin_dir``."""
    env = dict(os.environ)
    env.pop("JAVA_HOME", None)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    env["FAKE_MVN_MODE"] = mode
    if log is not None:
        env["FAKE_MVN_LOG"] = str(log)
    else:
        env.pop("FAKE_MVN_LOG", None)
    with mock.patch.dict(os.environ, env, clear=True):
        yield


def _make_fake_repo(root: Path, with_pom: bool = True) -> Path:
    repo = root / "repo"
    (repo / "src" / "main" / "java" / "com" / "example" / "toy").mkdir(parents=True, exist_ok=True)
    (repo / "src" / "test" / "java" / "com" / "example" / "toy").mkdir(parents=True, exist_ok=True)
    if with_pom:
        (repo / "pom.xml").write_text(
            "<project><modelVersion>4.0.0</modelVersion></project>\n", encoding="utf-8"
        )
    (repo / TARGET_REL).write_text(PRICE_CALCULATOR_JAVA, encoding="utf-8")
    (repo / "src" / "test" / "java" / "com" / "example" / "toy" / "PriceCalculatorTest.java").write_text(
        "class PriceCalculatorTest {}\n", encoding="utf-8"
    )
    return repo


class ParseHelpersTests(unittest.TestCase):
    def test_parse_java_version(self) -> None:
        self.assertEqual(
            parse_java_version('openjdk version "17.0.21.1" 2026-11-17 LTS'),
            (17, "17.0.21.1"),
        )
        self.assertEqual(
            parse_java_version('java version "1.8.0_392"\nJava(TM) SE Runtime'),
            (8, "1.8.0_392"),
        )
        self.assertEqual(parse_java_version('openjdk version "21-ea" 2025-09-16'), (21, "21-ea"))
        self.assertIsNone(parse_java_version(""))
        self.assertIsNone(parse_java_version("command not found"))
        self.assertIsNone(parse_java_version('version "abc"'))

    def test_parse_package(self) -> None:
        self.assertEqual(parse_package("package com.example.toy;\n\nclass A {}"), "com.example.toy")
        self.assertEqual(parse_package("  package   a.b.c ;\nclass X {}"), "a.b.c")
        self.assertEqual(parse_package("class NoPackage {}"), "")
        self.assertEqual(parse_package(""), "")
        self.assertEqual(
            parse_package("/* header */\npackage org.demo.util;\npublic class U {}"),
            "org.demo.util",
        )

    def test_map_pit_status(self) -> None:
        self.assertEqual(map_pit_status("KILLED"), "killed")
        self.assertEqual(map_pit_status("SURVIVED"), "survived")
        self.assertEqual(map_pit_status("NO_COVERAGE"), "no_coverage")
        self.assertEqual(map_pit_status("TIMED_OUT"), "timeout")
        self.assertEqual(map_pit_status("NON_VIABLE"), "other")
        self.assertEqual(map_pit_status("RUN_ERROR"), "other")
        self.assertEqual(map_pit_status(""), "other")
        self.assertEqual(map_pit_status(None), "other")  # type: ignore[arg-type]

    def test_build_mutant_id_matches_documented_formula(self) -> None:
        payload = "PriceCalculator.java|com.example.toy.PriceCalculator|applyDiscount|37|ConditionalsBoundaryMutator|changed conditional boundary|4,9"
        expected = "m-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]
        actual = build_mutant_id(
            "PriceCalculator.java",
            "com.example.toy.PriceCalculator",
            "applyDiscount",
            37,
            "ConditionalsBoundaryMutator",
            "changed conditional boundary",
            ["4", "9"],
        )
        self.assertEqual(actual, expected)
        self.assertTrue(actual.startswith("m-"))
        self.assertEqual(len(actual), 14)
        # No indexes -> empty last segment.
        empty_payload = "A.java|p.A|m|1|MathMutator|desc|"
        self.assertEqual(
            build_mutant_id("A.java", "p.A", "m", 1, "MathMutator", "desc", []),
            "m-" + hashlib.sha1(empty_payload.encode("utf-8")).hexdigest()[:12],
        )
        # Deterministic across calls.
        self.assertEqual(
            build_mutant_id("A.java", "p.A", "m", 1, "MathMutator", "desc", ["3"]),
            build_mutant_id("A.java", "p.A", "m", 1, "MathMutator", "desc", ["3"]),
        )

    def test_build_diff_summary(self) -> None:
        summary = build_diff_summary(
            12, "ConditionalsBoundaryMutator", "changed conditional boundary", "    if (percent < 0) {"
        )
        self.assertEqual(
            summary,
            "line 12 [ConditionalsBoundaryMutator] changed conditional boundary | source: if (percent < 0) {",
        )
        missing = build_diff_summary(3, "MathMutator", "Replaced + with -", "")
        self.assertIn("line 3 [MathMutator] Replaced + with -", missing)
        self.assertIn("source line not available", missing)
        long_line = "x = " + "a" * 300 + ";"
        truncated = build_diff_summary(5, "MathMutator", "desc", long_line)
        self.assertIn("...", truncated)
        self.assertLess(len(truncated), 250)
        self.assertIn("(no description)", build_diff_summary(1, "X", "", "y"))


class ParseSurefireTests(unittest.TestCase):
    def test_parses_counts_testcases_and_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reports = Path(tmp) / "target" / "surefire-reports"
            reports.mkdir(parents=True)
            (reports / "TEST-com.example.A.xml").write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="com.example.A" tests="4" failures="1" errors="1" skipped="1" time="0.2">
  <testcase name="okTest" classname="com.example.A" time="0.01"/>
  <testcase name="badTest" classname="com.example.A" time="0.02">
    <failure message="expected: &lt;1&gt; but was: &lt;2&gt;" type="org.opentest4j.AssertionFailedError">trace</failure>
  </testcase>
  <testcase name="boomTest" classname="com.example.A" time="0.01">
    <error type="java.lang.NullPointerException"/>
  </testcase>
  <testcase name="skipTest" classname="com.example.A" time="0.0">
    <skipped message="disabled"/>
  </testcase>
</testsuite>
""",
                encoding="utf-8",
            )
            (reports / "TEST-com.example.B.xml").write_text(
                """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="com.example.B" tests="1" failures="0" errors="0" skipped="0" time="0.01">
  <testcase name="bTest" classname="com.example.B" time="0.01"/>
</testsuite>
""",
                encoding="utf-8",
            )
            (reports / "TEST-broken.xml").write_text("<testsuite><testcase>", encoding="utf-8")
            parsed = parse_surefire_reports(reports)
        self.assertEqual(parsed["files_found"], 3)
        self.assertEqual(parsed["suites_parsed"], 2)
        self.assertEqual(parsed["total"], 5)
        self.assertEqual(parsed["failed"], 1)
        self.assertEqual(parsed["errors"], 1)
        self.assertEqual(parsed["skipped"], 1)
        self.assertEqual(len(parsed["parse_errors"]), 1)
        self.assertIn("TEST-broken.xml", parsed["parse_errors"][0])
        self.assertEqual(len(parsed["tests"]), 5)
        by_name = {t["name"]: t for t in parsed["tests"]}
        self.assertEqual(by_name["okTest"]["status"], "passed")
        self.assertEqual(by_name["badTest"]["status"], "failed")
        self.assertEqual(by_name["boomTest"]["status"], "error")
        self.assertEqual(by_name["skipTest"]["status"], "skipped")
        self.assertAlmostEqual(by_name["badTest"]["time"], 0.02)
        self.assertEqual(by_name["badTest"]["classname"], "com.example.A")
        self.assertEqual(len(parsed["failures"]), 2)
        failure = next(f for f in parsed["failures"] if f.kind == "failure")
        self.assertEqual(failure.test_name, "badTest")
        self.assertEqual(failure.test_file, "com.example.A")
        self.assertIn("AssertionFailedError", failure.message)
        self.assertIn("expected: <1> but was: <2>", failure.message)
        error = next(f for f in parsed["failures"] if f.kind == "error")
        self.assertEqual(error.test_name, "boomTest")
        self.assertEqual(error.message, "java.lang.NullPointerException")

    def test_missing_directory_and_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parsed = parse_surefire_reports(Path(tmp) / "does-not-exist")
            self.assertEqual(parsed["suites_parsed"], 0)
            self.assertEqual(parsed["total"], 0)
            self.assertEqual(parsed["tests"], [])
            self.assertEqual(parsed["failures"], [])
            (Path(tmp) / "TEST-x.xml").write_text("<testsuite tests='0'/>", encoding="utf-8")
            parsed = parse_surefire_reports(tmp)
            self.assertEqual(parsed["suites_parsed"], 1)
            self.assertEqual(parsed["total"], 0)


class ParseJacocoTests(unittest.TestCase):
    JACOCO = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<report name="demo">
  <package name="com/example/toy">
    <class name="com/example/toy/Demo" sourcefilename="Demo.java"/>
    <sourcefile name="Demo.java">
      <line nr="10" mi="0" ci="4" mb="0" cb="0"/>
      <line nr="12" mi="3" ci="0" mb="2" cb="0"/>
      <line nr="14" mi="2" ci="5" mb="1" cb="1"/>
      <line nr="16" mi="1" ci="2" mb="0" cb="2"/>
    </sourcefile>
  </package>
  <package name="other">
    <sourcefile name="Demo.java">
      <line nr="1" mi="9" ci="0" mb="0" cb="0"/>
    </sourcefile>
  </package>
</report>
"""

    def test_parses_lines_branches_and_details(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "jacoco.xml"
            xml.write_text(self.JACOCO, encoding="utf-8")
            cov = parse_jacoco_report(xml, "Demo.java", package="com.example.toy")
        self.assertTrue(cov.available)
        self.assertEqual(cov.lines_total, 4)
        self.assertEqual(cov.lines_covered, 3)
        self.assertEqual(cov.uncovered_lines, [12])
        self.assertEqual(cov.covered_lines, [10, 14, 16])
        self.assertEqual(cov.branches_total, 6)
        self.assertEqual(cov.branches_covered, 3)
        self.assertAlmostEqual(cov.line_coverage, 75.0)
        self.assertAlmostEqual(cov.branch_coverage, 50.0)
        self.assertEqual(
            cov.partial_branches,
            [{"line": 12, "covered": 0, "missed": 2}, {"line": 14, "covered": 1, "missed": 1}],
        )
        self.assertEqual(cov.line_details[14], {"mi": 2, "ci": 5, "mb": 1, "cb": 1})
        self.assertEqual(cov.line_details[10], {"mi": 0, "ci": 4, "mb": 0, "cb": 0})
        self.assertEqual(len(cov.line_details), 4)

    def test_prefers_matching_package(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "jacoco.xml"
            xml.write_text(self.JACOCO, encoding="utf-8")
            cov = parse_jacoco_report(xml, "Demo.java", package="other")
        self.assertTrue(cov.available)
        self.assertEqual(cov.lines_total, 1)
        self.assertEqual(cov.lines_covered, 0)
        self.assertEqual(cov.line_coverage, 0.0)
        self.assertIsNone(cov.branch_coverage)
        self.assertEqual(cov.uncovered_lines, [1])

    def test_missing_sourcefile_and_malformed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "jacoco.xml"
            xml.write_text(self.JACOCO, encoding="utf-8")
            missing = parse_jacoco_report(xml, "Other.java")
            self.assertFalse(missing.available)
            self.assertIn("Other.java", missing.note)
            self.assertIsNone(missing.line_coverage)
            bad = Path(tmp) / "bad.xml"
            bad.write_text("<report><package>", encoding="utf-8")
            broken = parse_jacoco_report(bad, "Demo.java")
            self.assertFalse(broken.available)
            self.assertIn("failed to parse", broken.note)
            wrong_root = Path(tmp) / "wrong.xml"
            wrong_root.write_text("<other/>", encoding="utf-8")
            self.assertFalse(parse_jacoco_report(wrong_root, "Demo.java").available)


class ParsePitTests(unittest.TestCase):
    PIT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<mutations partial="true">
<mutation detected='true' status='KILLED' numberOfTestsRun='3'><sourceFile>Demo.java</sourceFile><mutatedClass>com.example.toy.Demo</mutatedClass><mutatedMethod>f</mutatedMethod><methodDescription>(I)I</methodDescription><lineNumber>5</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.ConditionalsBoundaryMutator</mutator><indexes><index>4</index></indexes><blocks><block>0</block></blocks><killingTest>com.example.toy.DemoTest.f</killingTest><description>changed conditional boundary</description></mutation>
<mutation detected='false' status='SURVIVED' numberOfTestsRun='1'><sourceFile>Demo.java</sourceFile><mutatedClass>com.example.toy.Demo</mutatedClass><mutatedMethod>f</mutatedMethod><methodDescription>(I)I</methodDescription><lineNumber>6</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.returns.PrimitiveReturnsMutator</mutator><indexes><index>12</index></indexes><blocks><block>1</block></blocks><killingTest/><description>replaced int return with 0 for com/example/toy/Demo::f</description></mutation>
<mutation detected='false' status='NO_COVERAGE' numberOfTestsRun='0'><sourceFile>Demo.java</sourceFile><mutatedClass>com.example.toy.Demo</mutatedClass><mutatedMethod>g</mutatedMethod><methodDescription>(I)I</methodDescription><lineNumber>8</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.NegateConditionalsMutator</mutator><indexes><index>7</index></indexes><blocks><block>2</block></blocks><killingTest/><description>negated conditional</description></mutation>
<mutation detected='true' status='TIMED_OUT' numberOfTestsRun='1'><sourceFile>Demo.java</sourceFile><mutatedClass>com.example.toy.Demo</mutatedClass><mutatedMethod>f</mutatedMethod><methodDescription>(I)I</methodDescription><lineNumber>5</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.MathMutator</mutator><indexes><index>20</index></indexes><blocks><block>3</block></blocks><killingTest/><description>Replaced int addition with subtraction</description></mutation>
<mutation detected='false' status='NON_VIABLE' numberOfTestsRun='0'><sourceFile>Demo.java</sourceFile><mutatedClass>com.example.toy.Demo</mutatedClass><mutatedMethod>f</mutatedMethod><methodDescription>(I)I</methodDescription><lineNumber>5</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.MathMutator</mutator><indexes><index>21</index></indexes><blocks><block>4</block></blocks><killingTest/><description>Replaced int multiplication with division</description></mutation>
<mutation detected='false' status='SURVIVED' numberOfTestsRun='1'><sourceFile>Demo.java</sourceFile><mutatedClass>com.example.toy.Demo$Inner</mutatedClass><mutatedMethod>h</mutatedMethod><methodDescription>()I</methodDescription><lineNumber>12</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.MathMutator</mutator><indexes><index>1</index></indexes><blocks><block>0</block></blocks><killingTest/><description>Replaced int addition with subtraction</description></mutation>
<mutation detected='false' status='SURVIVED' numberOfTestsRun='1'><sourceFile>Other.java</sourceFile><mutatedClass>com.example.toy.Other</mutatedClass><mutatedMethod>k</mutatedMethod><methodDescription>()I</methodDescription><lineNumber>3</lineNumber><mutator>org.pitest.mutationtest.engine.gregor.mutators.MathMutator</mutator><indexes><index>1</index></indexes><blocks><block>0</block></blocks><killingTest/><description>Replaced int addition with subtraction</description></mutation>
</mutations>
"""
    DEMO_SOURCE = """package com.example.toy;

public final class Demo {
    public static int f(int x) {
        if (x < 0) {
            return 0;
        }
        return x;
    }

    public static int g(int x) {
        return x + 1;
    }
}
"""

    def _make_repo(self, root: Path) -> Path:
        repo = root / "repo"
        src = repo / "src" / "main" / "java" / "com" / "example" / "toy"
        src.mkdir(parents=True)
        (src / "Demo.java").write_text(self.DEMO_SOURCE, encoding="utf-8")
        return repo

    def test_parses_all_statuses_and_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            xml = Path(tmp) / "mutations.xml"
            xml.write_text(self.PIT_XML, encoding="utf-8")
            mutants = parse_pit_report(xml, repo_dir=repo)
        self.assertEqual(len(mutants), 7)
        statuses = [m.status for m in mutants]
        self.assertEqual(
            statuses, ["killed", "survived", "no_coverage", "timeout", "other", "survived", "survived"]
        )
        self.assertEqual(mutants[4].raw_status, "NON_VIABLE")
        self.assertEqual(mutants[3].raw_status, "TIMED_OUT")
        first = mutants[0]
        self.assertEqual(first.operator, "ConditionalsBoundaryMutator")
        self.assertEqual(first.method, "f")
        self.assertEqual(first.line, 5)
        self.assertEqual(first.killing_test, "com.example.toy.DemoTest.f")
        self.assertEqual(first.description, "changed conditional boundary")
        self.assertEqual(first.file, "src/main/java/com/example/toy/Demo.java")
        self.assertEqual(
            first.diff_summary,
            "line 5 [ConditionalsBoundaryMutator] changed conditional boundary | source: if (x < 0) {",
        )
        self.assertEqual(
            first.id,
            build_mutant_id(
                "Demo.java", "com.example.toy.Demo", "f", 5, "ConditionalsBoundaryMutator",
                "changed conditional boundary", ["4"],
            ),
        )
        self.assertEqual(len({m.id for m in mutants}), len(mutants))
        self.assertTrue(mutants[1].is_survivor())
        self.assertTrue(mutants[2].is_survivor())
        self.assertFalse(mutants[0].is_survivor())
        self.assertFalse(mutants[3].is_survivor())
        self.assertEqual(
            mutants[1].diff_summary,
            "line 6 [PrimitiveReturnsMutator] replaced int return with 0 for com/example/toy/Demo::f | source: return 0;",
        )
        inner = mutants[5]
        self.assertEqual(inner.file, "src/main/java/com/example/toy/Demo.java")
        self.assertEqual(inner.operator, "MathMutator")

    def test_target_class_filter_includes_nested(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            xml = Path(tmp) / "mutations.xml"
            xml.write_text(self.PIT_XML, encoding="utf-8")
            mutants = parse_pit_report(
                xml, repo_dir=repo, target_rel="src/main/java/com/example/toy/Demo.java",
                target_class="com.example.toy.Demo",
            )
        self.assertEqual(len(mutants), 6)
        self.assertTrue(all(m.method != "k" for m in mutants))
        self.assertEqual(sum(1 for m in mutants if m.line == 12), 1)  # nested class mutant kept

    def test_without_repo_falls_back_to_basename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "mutations.xml"
            xml.write_text(self.PIT_XML, encoding="utf-8")
            mutants = parse_pit_report(xml)
        self.assertEqual(mutants[0].file, "Demo.java")
        self.assertIn("source line not available", mutants[0].diff_summary)

    def test_malformed_report_raises_backend_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "mutations.xml"
            bad.write_text("<mutations><mutation>", encoding="utf-8")
            with self.assertRaises(BackendError):
                parse_pit_report(bad)
            wrong = Path(tmp) / "wrong.xml"
            wrong.write_text("<other/>", encoding="utf-8")
            with self.assertRaises(BackendError):
                parse_pit_report(wrong)


class ToolchainTests(unittest.TestCase):
    def test_find_java_accepts_fake_java_17(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jdk = Path(tmp) / "jdk"
            bin_dir = jdk / "bin"
            _write_fake_java(bin_dir)
            with fake_toolchain_env(bin_dir):
                java_path, java_home, major, version = java_mod.find_java()
            self.assertEqual(Path(java_path).resolve(), (bin_dir / "java").resolve())
            self.assertEqual(Path(java_home).resolve(), jdk.resolve())
            self.assertEqual(major, 17)
            self.assertEqual(version, "17.0.5")

    def test_find_java_rejects_old_java(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "jdk" / "bin"
            _write_fake_java(bin_dir, FAKE_JAVA_11)
            with fake_toolchain_env(bin_dir):
                with mock.patch.object(
                    java_mod, "_java_candidates", return_value=[bin_dir / "java"]
                ):
                    with self.assertRaises(BackendError) as ctx:
                        java_mod.find_java()
        message = str(ctx.exception)
        self.assertIn("Java 17+", message)
        self.assertIn("11.0.2", message)
        self.assertIn("JAVA_HOME", message)

    def test_find_java_missing(self) -> None:
        with mock.patch.object(
            java_mod, "_java_candidates", return_value=[Path("/nonexistent/java")]
        ):
            with self.assertRaises(BackendError) as ctx:
                java_mod.find_java()
        self.assertIn("No Java runtime found", str(ctx.exception))
        self.assertIn("openjdk@17", str(ctx.exception))

    def test_find_mvn_fake_missing_and_mvnw(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "jdk" / "bin"
            mvn = _write_fake_mvn(bin_dir)
            with fake_toolchain_env(bin_dir):
                self.assertEqual(java_mod.find_mvn(), mvn)
            with mock.patch.object(java_mod, "_mvn_candidates", return_value=[]):
                with self.assertRaises(BackendError) as ctx:
                    java_mod.find_mvn()
            self.assertIn("Maven executable not found", str(ctx.exception))
            repo = Path(tmp) / "repo"
            repo.mkdir()
            mvnw = repo / "mvnw"
            mvnw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            mvnw.chmod(0o755)
            with mock.patch.object(java_mod, "_mvn_candidates", return_value=[mvnw]):
                self.assertEqual(java_mod.find_mvn(repo), mvnw)
            # A non-executable mvnw is not used and is mentioned in the error.
            mvnw.chmod(0o644)
            with mock.patch.object(java_mod, "_mvn_candidates", return_value=[mvnw]):
                with self.assertRaises(BackendError) as ctx:
                    java_mod.find_mvn(repo)
            self.assertIn("not executable", str(ctx.exception))

    def test_build_env_sets_java_home_and_strips_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            jdk = Path(tmp) / "jdk"
            bin_dir = jdk / "bin"
            _write_fake_java(bin_dir)
            _write_fake_mvn(bin_dir)
            with fake_toolchain_env(bin_dir):
                with mock.patch.dict(
                    os.environ,
                    {"LLM_API_KEY": "sk-secret-value", "LLM_BASE_URL": "https://x", "KEEP_ME": "1"},
                ):
                    backend = JavaBackend()
                    env = backend.build_env()
                    toolchain = backend.discover_tools()
        self.assertEqual(Path(env["JAVA_HOME"]).resolve(), jdk.resolve())
        self.assertTrue(env["PATH"].startswith(str(jdk.resolve() / "bin") + os.pathsep))
        self.assertNotIn("LLM_API_KEY", env)
        self.assertNotIn("LLM_BASE_URL", env)
        self.assertEqual(env["KEEP_ME"], "1")
        self.assertEqual(toolchain.java_major, 17)
        self.assertEqual(toolchain.mvn_path, str(bin_dir / "mvn"))
        self.assertNotIn("sk-secret-value", json.dumps(toolchain.to_dict()))


class BackendProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.jdk = self.tmp / "jdk"
        self.bin_dir = self.jdk / "bin"
        _write_fake_java(self.bin_dir)
        _write_fake_mvn(self.bin_dir)
        self.repo = _make_fake_repo(self.tmp)
        self.backend = JavaBackend()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_get_backend_java_and_unknown(self) -> None:
        backend = get_backend("java")
        self.assertIsInstance(backend, JavaBackend)
        self.assertEqual(backend.name, "java")
        self.assertEqual(backend.language, "java")
        self.assertEqual(backend.test_file_suffix, ".java")
        self.assertFalse(backend.supports_apply_mutant)
        with self.assertRaises(BackendError):
            get_backend("python")

    def test_probe_fields(self) -> None:
        with fake_toolchain_env(self.bin_dir):
            probe = self.backend.probe(self.repo, TARGET_REL)
        self.assertEqual(probe.language, "java")
        self.assertEqual(probe.build_tool, "maven")
        self.assertEqual(probe.build_command, ["mvn", "-B", "test"])
        self.assertEqual(probe.test_command, ["mvn", "-B", "-Dstyle.color=never", "test"])
        self.assertEqual(probe.target_path, TARGET_REL)
        self.assertEqual(probe.target_class, "com.example.toy.PriceCalculator")
        self.assertEqual(probe.package, "com.example.toy")
        self.assertEqual(probe.test_root, "src/test/java")
        self.assertEqual(probe.generated_test_root, "src/test/java/com/example/toy/generated")
        self.assertEqual(probe.test_file_suffix, ".java")
        self.assertEqual(
            probe.existing_test_files,
            ["src/test/java/com/example/toy/PriceCalculatorTest.java"],
        )
        self.assertEqual(probe.main_source_files, [TARGET_REL])
        self.assertIn("17.0.5", probe.notes)
        self.assertEqual(probe.to_dict()["target_class"], "com.example.toy.PriceCalculator")
        self.assertEqual(probe.to_dict()["test_file_suffix"], ".java")

    def test_probe_accepts_absolute_target_and_no_package(self) -> None:
        default_pkg = self.repo / "src" / "main" / "java" / "DefaultPkg.java"
        default_pkg.write_text("public final class DefaultPkg {}\n", encoding="utf-8")
        with fake_toolchain_env(self.bin_dir):
            probe = self.backend.probe(self.repo, default_pkg)
        self.assertEqual(probe.target_path, "src/main/java/DefaultPkg.java")
        self.assertEqual(probe.target_class, "DefaultPkg")
        self.assertEqual(probe.package, "")
        self.assertEqual(probe.generated_test_root, "src/test/java/generated")
        self.assertIn("src/main/java/DefaultPkg.java", probe.main_source_files)

    def test_probe_gradle_only_message(self) -> None:
        gradle_repo = self.tmp / "gradle-repo"
        gradle_repo.mkdir()
        (gradle_repo / "build.gradle").write_text("plugins {}\n", encoding="utf-8")
        with fake_toolchain_env(self.bin_dir):
            with self.assertRaises(BackendError) as ctx:
                self.backend.probe(gradle_repo, "src/main/java/A.java")
        self.assertEqual(
            str(ctx.exception),
            "Gradle build is not supported by the F1 Java backend; Maven pom.xml is required",
        )
        kotlin_repo = self.tmp / "gradle-kts-repo"
        kotlin_repo.mkdir()
        (kotlin_repo / "build.gradle.kts").write_text("plugins {}\n", encoding="utf-8")
        with fake_toolchain_env(self.bin_dir):
            with self.assertRaises(BackendError) as ctx2:
                self.backend.probe(kotlin_repo, "src/main/java/A.java")
        self.assertIn("Gradle build is not supported", str(ctx2.exception))

    def test_probe_missing_pom_target_and_bad_targets(self) -> None:
        empty_repo = self.tmp / "empty-repo"
        empty_repo.mkdir()
        with fake_toolchain_env(self.bin_dir):
            with self.assertRaises(BackendError) as ctx:
                self.backend.probe(empty_repo, "A.java")
            self.assertIn("pom.xml", str(ctx.exception))
            with self.assertRaises(UnsupportedTargetError):
                self.backend.probe(self.repo, "src/main/java/com/example/toy/Missing.java")
            outside = self.tmp / "Outside.java"
            outside.write_text("class Outside {}\n", encoding="utf-8")
            with self.assertRaises(UnsupportedTargetError):
                self.backend.probe(self.repo, outside)
            (self.repo / "notes.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(UnsupportedTargetError):
                self.backend.probe(self.repo, "notes.txt")
            with self.assertRaises(BackendError):
                self.backend.probe(self.tmp / "nope", TARGET_REL)

    def test_probe_missing_java_or_mvn(self) -> None:
        with fake_toolchain_env(self.bin_dir):
            with mock.patch.object(java_mod, "_java_candidates", return_value=[]):
                with self.assertRaises(BackendError) as ctx:
                    self.backend.probe(self.repo, TARGET_REL)
                self.assertIn("No Java runtime found", str(ctx.exception))
            with mock.patch.object(java_mod, "_mvn_candidates", return_value=[]):
                with self.assertRaises(BackendError) as ctx2:
                    self.backend.probe(self.repo, TARGET_REL)
                self.assertIn("Maven executable not found", str(ctx2.exception))

    def test_list_test_files(self) -> None:
        with fake_toolchain_env(self.bin_dir):
            files = self.backend.list_test_files(self.repo)
        self.assertEqual(files, ["src/test/java/com/example/toy/PriceCalculatorTest.java"])
        with self.assertRaises(BackendError):
            self.backend.list_test_files(self.tmp / "missing")


class BackendExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.jdk = self.tmp / "jdk"
        self.bin_dir = self.jdk / "bin"
        _write_fake_java(self.bin_dir)
        _write_fake_mvn(self.bin_dir)
        self.repo = _make_fake_repo(self.tmp)
        self.log = self.tmp / "mvn.log"
        self.backend = JavaBackend()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _env(self, mode: str = "ok"):
        return fake_toolchain_env(self.bin_dir, mode=mode, log=self.log)

    def _log_lines(self) -> list[str]:
        if not self.log.exists():
            return []
        return [line for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_run_tests_ok(self) -> None:
        with self._env("ok"):
            res = self.backend.run_tests(self.repo, 60)
        self.assertIsInstance(res, TestRunResult)
        self.assertTrue(res.ok)
        self.assertEqual(res.exit_code, 0)
        self.assertEqual(res.total, 3)
        self.assertEqual(res.passed, 3)
        self.assertEqual(res.failed, 0)
        self.assertEqual(res.errors, 0)
        self.assertEqual(res.skipped, 0)
        self.assertEqual(res.failures, [])
        self.assertEqual([t["name"] for t in res.tests], ["t1", "t2", "t3"])
        self.assertEqual(res.tests[0]["status"], "passed")
        self.assertFalse(res.timed_out)
        self.assertEqual(res.note, "")
        self.assertTrue((self.repo / "target" / "surefire-reports").is_dir())
        lines = self._log_lines()
        self.assertEqual(len(lines), 1)
        self.assertIn("-B", lines[0])
        self.assertIn("-Dstyle.color=never", lines[0])
        self.assertTrue(lines[0].endswith("test"))

    def test_run_tests_failures(self) -> None:
        with self._env("failing"):
            res = self.backend.run_tests(self.repo, 60)
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 1)
        self.assertEqual(res.total, 4)
        self.assertEqual(res.failed, 1)
        self.assertEqual(res.errors, 1)
        self.assertEqual(res.skipped, 1)
        self.assertEqual(res.passed, 1)
        self.assertEqual(len(res.failures), 2)
        self.assertEqual({f.kind for f in res.failures}, {"failure", "error"})
        failure = next(f for f in res.failures if f.kind == "failure")
        self.assertEqual(failure.test_name, "badTest")
        self.assertEqual(failure.test_file, "com.example.toy.PriceCalculatorTest")
        self.assertIn("expected: <900> but was: <1000>", failure.message)
        self.assertIn("AssertionFailedError", failure.message)
        error = next(f for f in res.failures if f.kind == "error")
        self.assertEqual(error.test_name, "boomTest")
        self.assertIn("IllegalStateException", error.message)
        statuses = {t["name"]: t["status"] for t in res.tests}
        self.assertEqual(
            statuses,
            {"okTest": "passed", "badTest": "failed", "boomTest": "error", "skipTest": "skipped"},
        )

    def test_run_tests_compile_error(self) -> None:
        with self._env("compile_error"):
            res = self.backend.run_tests(self.repo, 60)
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 1)
        self.assertEqual(res.total, 0)
        self.assertEqual(res.passed, 0)
        self.assertIn("no Surefire test reports", res.note)
        self.assertIn("COMPILATION ERROR", res.stderr_tail)

    def test_run_tests_timeout(self) -> None:
        with self._env("sleep"):
            res = self.backend.run_tests(self.repo, 0.5)
        self.assertTrue(res.timed_out)
        self.assertFalse(res.ok)
        self.assertIn("timed out", res.note)
        self.assertLess(res.duration_s, 10)

    def test_run_tests_removes_stale_reports(self) -> None:
        stale = self.repo / "target" / "surefire-reports" / "TEST-stale.xml"
        stale.parent.mkdir(parents=True)
        stale.write_text(
            "<testsuite tests='99' failures='0' errors='0' skipped='0'/>", encoding="utf-8"
        )
        with self._env("compile_error"):
            res = self.backend.run_tests(self.repo, 60)
        self.assertEqual(res.total, 0)
        self.assertFalse(stale.exists())

    def test_coverage_ok_without_fallback(self) -> None:
        with self._env("jacoco_ok"):
            cov = self.backend.coverage(self.repo, TARGET_REL, 60)
        self.assertIsInstance(cov, CoverageResult)
        self.assertTrue(cov.available)
        self.assertEqual(cov.source_file, TARGET_REL)
        self.assertEqual(cov.lines_total, 3)
        self.assertEqual(cov.lines_covered, 2)
        self.assertEqual(cov.uncovered_lines, [38])
        self.assertEqual(cov.covered_lines, [37, 49])
        self.assertAlmostEqual(cov.line_coverage, 200.0 / 3.0)
        self.assertEqual(cov.branches_total, 2)
        self.assertEqual(cov.branches_covered, 1)
        self.assertAlmostEqual(cov.branch_coverage, 50.0)
        self.assertEqual(cov.partial_branches, [{"line": 37, "covered": 1, "missed": 1}])
        self.assertEqual(cov.line_details[49], {"mi": 0, "ci": 10, "mb": 0, "cb": 0})
        self.assertEqual(cov.raw_report_path, "target/site/jacoco/jacoco.xml")
        self.assertEqual(cov.note, "")
        self.assertFalse(any("jacoco-maven-plugin" in line for line in self._log_lines()))

    def test_coverage_fallback_report_goal(self) -> None:
        with self._env("jacoco_fallback"):
            cov = self.backend.coverage(self.repo, TARGET_REL, 60)
        self.assertTrue(cov.available)
        self.assertEqual(cov.lines_covered, 2)
        self.assertIn("jacoco:report", cov.note)
        lines = self._log_lines()
        self.assertEqual(len(lines), 2)
        self.assertIn("org.jacoco:jacoco-maven-plugin:0.8.12:report", lines[1])

    def test_coverage_missing_report(self) -> None:
        with self._env("no_jacoco"):
            cov = self.backend.coverage(self.repo, TARGET_REL, 60)
        self.assertFalse(cov.available)
        self.assertIsNone(cov.line_coverage)
        self.assertIn("JaCoCo report not found", cov.note)
        self.assertEqual(cov.source_file, TARGET_REL)

    def test_coverage_timeout(self) -> None:
        with self._env("sleep"):
            cov = self.backend.coverage(self.repo, TARGET_REL, 0.5)
        self.assertFalse(cov.available)
        self.assertIn("timed out", cov.note)

    def test_run_mutation_ok_and_command_args(self) -> None:
        with self._env("ok"):
            summary = self.backend.run_mutation(self.repo, TARGET_REL, 60)
        self.assertIsInstance(summary, MutationSummary)
        self.assertTrue(summary.available)
        self.assertEqual(summary.total, 3)
        self.assertEqual(summary.killed, 1)
        self.assertEqual(summary.survived, 1)
        self.assertEqual(summary.no_coverage, 1)
        self.assertEqual(summary.timeout, 0)
        self.assertEqual(summary.other, 0)
        self.assertAlmostEqual(summary.score(), 1.0 / 3.0)
        self.assertEqual(summary.report_path, "target/pit-reports/mutations.xml")
        self.assertIn("not a real source diff", summary.note)
        self.assertEqual(len(summary.mutants), 3)
        self.assertEqual(summary.mutants[1].file, TARGET_REL)
        self.assertEqual(summary.mutants[1].status, "survived")
        self.assertEqual(
            summary.mutants[1].diff_summary,
            "line 8 [ConditionalsBoundaryMutator] changed conditional boundary | source: if (priceCents < 0) {",
        )
        self.assertIn("return priceCents;", summary.mutants[2].diff_summary)
        lines = self._log_lines()
        self.assertEqual(len(lines), 1)
        cmdline = lines[0]
        for expected in (
            "-B",
            "org.pitest:pitest-maven:mutationCoverage",
            "-DtargetClasses=com.example.toy.PriceCalculator",
            "-DtargetTests=com.example.toy.**",
            "-DoutputFormats=XML",
            "-DtimestampedReports=false",
            "-DfailWhenNoMutations=false",
            "-DreportsDirectory=target/pit-reports",
        ):
            self.assertIn(expected, cmdline)

    def test_run_mutation_missing_report(self) -> None:
        with self._env("no_pit_report"):
            summary = self.backend.run_mutation(self.repo, TARGET_REL, 60)
        self.assertFalse(summary.available)
        self.assertEqual(summary.total, 0)
        self.assertIsNone(summary.score())
        self.assertIn("PIT report not found", summary.note)
        self.assertIn("exited with code 1", summary.note)

    def test_read_report_detail_and_status(self) -> None:
        with self._env("ok"):
            self.assertIsNone(self.backend.read_mutation_report(self.repo, TARGET_REL))
            self.assertIsNone(self.backend.mutant_detail(self.repo, "m-unknown"))
            self.assertIsNone(self.backend.read_mutant_status(self.repo, "m-unknown"))
            summary = self.backend.run_mutation(self.repo, TARGET_REL, 60)
            reread = self.backend.read_mutation_report(self.repo, TARGET_REL)
            self.assertIsNotNone(reread)
            self.assertEqual(reread.total, 3)
            self.assertEqual(reread.killed, 1)
            self.assertEqual([m.id for m in reread.mutants], [m.id for m in summary.mutants])
            survivor = summary.mutants[1]
            detail = self.backend.mutant_detail(self.repo, survivor.id)
            self.assertIsNotNone(detail)
            self.assertEqual(detail.to_dict(), survivor.to_dict())
            self.assertEqual(self.backend.read_mutant_status(self.repo, survivor.id), "survived")
            self.assertEqual(self.backend.read_mutant_status(self.repo, summary.mutants[0].id), "killed")
            self.assertEqual(
                self.backend.read_mutant_status(self.repo, summary.mutants[2].id), "no_coverage"
            )

    def test_read_mutation_report_without_target_path_still_reads(self) -> None:
        with self._env("ok"):
            self.backend.run_mutation(self.repo, TARGET_REL, 60)
            summary = self.backend.read_mutation_report(
                self.repo, "src/main/java/com/example/toy/Missing.java"
            )
        self.assertIsNotNone(summary)
        self.assertEqual(summary.total, 3)

    def test_apply_revert_mutant_not_supported(self) -> None:
        self.assertFalse(self.backend.supports_apply_mutant)
        with self.assertRaises(NotImplementedError):
            self.backend.apply_mutant(self.repo, "m-abc")
        with self.assertRaises(NotImplementedError):
            self.backend.revert_mutant(self.repo, "m-abc")
        with self.assertRaises(NotImplementedError):
            self.backend.revert_mutant(self.repo)
        self.assertIsNone(self.backend.cleanup(self.repo))


@unittest.skipUnless(
    os.environ.get("TESTGEN_JAVA_INTEGRATION") == "1",
    "set TESTGEN_JAVA_INTEGRATION=1 to run the real Maven/JaCoCo/PIT integration test",
)
class ToyJavaIntegrationTests(unittest.TestCase):
    """Real end-to-end run against examples/toy-java (needs Java 17 + Maven + network/cache)."""

    def test_toy_repo_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "toy"
            info = copy_repo(TOY_REPO, repo)
            self.assertGreaterEqual(info["copied_files"], 4)
            backend = get_backend("java")
            probe = backend.probe(repo, TARGET_REL)
            self.assertEqual(probe.target_class, "com.example.toy.PriceCalculator")
            self.assertEqual(probe.generated_test_root, "src/test/java/com/example/toy/generated")
            self.assertIn(
                "src/test/java/com/example/toy/PriceCalculatorTest.java",
                probe.existing_test_files,
            )

            tr = backend.run_tests(repo, 600)
            self.assertTrue(tr.ok, tr.note)
            # Structural: the toy repo ships exactly 3 original G0 tests.
            self.assertEqual(tr.total, 3)
            self.assertEqual(tr.passed, 3)
            self.assertEqual(tr.failed, 0)
            self.assertTrue((repo / "target" / "site" / "jacoco" / "jacoco.xml").is_file())

            cov = backend.coverage(repo, TARGET_REL, 600)
            self.assertTrue(cov.available, cov.note)
            self.assertEqual(cov.source_file, TARGET_REL)
            # Relational coverage assertions (no golden line/branch literals).
            self.assertGreater(cov.lines_total, 0)
            self.assertGreater(cov.lines_covered, 0)
            self.assertLess(cov.lines_covered, cov.lines_total)
            self.assertGreater(cov.branches_total, 0)
            self.assertGreater(cov.branches_covered, 0)
            self.assertLess(cov.branches_covered, cov.branches_total)
            self.assertAlmostEqual(cov.line_coverage, 100.0 * cov.lines_covered / cov.lines_total)
            self.assertAlmostEqual(cov.branch_coverage, 100.0 * cov.branches_covered / cov.branches_total)
            self.assertGreater(cov.line_coverage, 0.0)
            self.assertLess(cov.line_coverage, 100.0)
            self.assertGreater(cov.branch_coverage, 0.0)
            self.assertLess(cov.branch_coverage, 100.0)
            self.assertTrue(cov.uncovered_lines)
            self.assertIn(112, cov.uncovered_lines)  # clampRating is never called by G0

            summary = backend.run_mutation(repo, TARGET_REL, 900)
            self.assertTrue(summary.available, summary.note)
            # Relational mutation assertions: the original tests kill some mutants,
            # leave some survivors and miss some lines, but do not reach 0 or 1.
            self.assertGreater(summary.total, 0)
            self.assertGreater(summary.killed, 0)
            self.assertGreater(summary.survived, 0)
            self.assertGreater(summary.no_coverage, 0)
            self.assertEqual(summary.timeout, 0)
            self.assertEqual(summary.other, 0)
            self.assertEqual(
                summary.killed + summary.survived + summary.no_coverage + summary.timeout + summary.other,
                summary.total,
            )
            self.assertEqual(summary.effective_total(), summary.total)
            self.assertGreater(summary.score(), 0.0)
            self.assertLess(summary.score(), 1.0)
            self.assertAlmostEqual(summary.score(), summary.killed / summary.effective_total())
            self.assertEqual(summary.report_path, "target/pit-reports/mutations.xml")
            survivors = [m for m in summary.mutants if m.is_survivor()]
            self.assertEqual(len(survivors), summary.survived + summary.no_coverage)
            for mutant in survivors:
                self.assertTrue(mutant.id.startswith("m-"))
                self.assertEqual(len(mutant.id), 14)
                self.assertEqual(mutant.file, TARGET_REL)
                self.assertTrue(mutant.diff_summary.startswith(f"line {mutant.line} ["))
                self.assertIn("| source:", mutant.diff_summary)
            killed = [m for m in summary.mutants if m.status == "killed"]
            self.assertEqual(len(killed), summary.killed)
            self.assertTrue(all(m.killing_test for m in killed))

            reread = backend.read_mutation_report(repo, TARGET_REL)
            self.assertIsNotNone(reread)
            self.assertEqual(reread.total, summary.total)
            self.assertEqual([m.id for m in reread.mutants], [m.id for m in summary.mutants])
            detail = backend.mutant_detail(repo, survivors[0].id)
            self.assertIsNotNone(detail)
            self.assertEqual(detail.to_dict(), survivors[0].to_dict())
            self.assertEqual(backend.read_mutant_status(repo, survivors[0].id), survivors[0].status)
            self.assertIsNone(backend.mutant_detail(repo, "m-000000000000"))


if __name__ == "__main__":
    unittest.main()
