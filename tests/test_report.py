"""Tests for report.py and html_report.py (stdlib unittest, hermetic)."""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from testgen_agent.errors import TestgenError  # noqa: E402
from testgen_agent.html_report import render_html  # noqa: E402
from testgen_agent.report import (  # noqa: E402
    load_report,
    regenerate_report,
    render_markdown,
    write_html,
    write_report,
)


def sample_report(condition: str = "M1") -> dict:
    is_m1 = condition == "M1"
    rounds = [
        {
            "iteration": 0,
            "tests": {"ok": True, "total": 14, "passed": 14, "failed": 0, "errors": 0, "skipped": 0, "timed_out": False, "duration_s": 2.0, "note": "", "failures": [], "command": ["mvn", "test"]},
            "coverage": {"available": True, "line_coverage": 100.0, "branch_coverage": 100.0, "lines_covered": 34, "lines_total": 34, "branches_covered": 26, "branches_total": 26, "uncovered_lines": [], "partial_branches": [], "note": ""},
            "mutation": {"available": True, "total": 40, "killed": 37, "survived": 3, "no_coverage": 0, "timeout": 0, "other": 0, "effective_total": 40, "score": 0.925, "score_killed_only": 0.925, "feedback_score": 0.925, "holdout_score": None, "evaluation_score": 0.925, "survivors": 3, "note": "", "report_path": "target/pit-reports/mutations.xml"},
            "tokens_delta": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            "tokens_cumulative": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            "model_calls": 3,
            "tool_calls": 3,
            "duration_s": 8.4,
            "generated_test_files": ["src/test/java/com/example/toy/generated/PriceCalculatorBoundaryTest.java"],
            "stop_reason": None,
            "iteration_stop_reason": "finish",
        },
        {
            "iteration": 1,
            "tests": {"ok": True, "total": 21, "passed": 21, "failed": 0, "errors": 0, "skipped": 0, "timed_out": False, "duration_s": 2.1, "note": "", "failures": [], "command": ["mvn", "test"]},
            "coverage": {"available": True, "line_coverage": 100.0, "branch_coverage": 100.0, "lines_covered": 34, "lines_total": 34, "branches_covered": 26, "branches_total": 26, "uncovered_lines": [], "partial_branches": [], "note": ""},
            "mutation": {"available": True, "total": 40, "killed": 37, "survived": 3, "no_coverage": 0, "timeout": 0, "other": 0, "effective_total": 40, "score": 0.925, "score_killed_only": 0.925, "feedback_score": 0.925, "holdout_score": None, "evaluation_score": 0.925, "survivors": 3, "note": "", "report_path": "target/pit-reports/mutations.xml"},
            "tokens_delta": {"prompt_tokens": 110, "completion_tokens": 25, "total_tokens": 135},
            "tokens_cumulative": {"prompt_tokens": 210, "completion_tokens": 45, "total_tokens": 255},
            "model_calls": 3,
            "tool_calls": 3,
            "duration_s": 8.2,
            "generated_test_files": [
                "src/test/java/com/example/toy/generated/PriceCalculatorBoundaryTest.java",
                "src/test/java/com/example/toy/generated/PriceCalculatorEdgeTest.java",
            ],
            "stop_reason": "max_iters",
            "iteration_stop_reason": "finish",
        },
    ]
    for record in rounds:
        if is_m1:
            record["survivors_by_label"] = {"UNCOVERED": 0, "EXECUTED_NOT_DETECTED": 3, "UNKNOWN": 0}
    counts = {"available": True, "total": 40, "killed": 37, "survived": 3, "no_coverage": 0, "timeout": 0, "other": 0, "effective_total": 40}
    return {
        "schema_version": "f1.0",
        "run_id": f"20261227-000000-{condition.lower()}-toy-java-pricecalculator",
        "created_at": "2026-12-27T00:00:00+00:00",
        "condition": condition,
        "target": "src/main/java/com/example/toy/PriceCalculator.java",
        "status": "ok",
        "stop_reason": "max_iters",
        "error": None,
        "repo": {
            "path": "/tmp/toy-java",
            "commit": None,
            "license": "LICENSE",
            "hash_before": "a" * 64,
            "hash_after": "a" * 64,
            "unchanged": True,
            "changed_paths": [],
            "sandbox_changed_outside_generated": [],
        },
        "model": {"provider": "openai-compatible", "model": "fake", "llm_kind": "fake", "is_real_api": False, "temperature": 0.0, "max_tokens": 2048},
        "prompt": {"version": "f1.0", "hash": "b" * 64, "used": True},
        "config": {"llm": {"mode": "fake"}},
        "budget": {"max_iters": 2, "token_budget": 200000, "timeout_seconds": 1800.0, "tokens_used": 255, "prompt_tokens": 210, "completion_tokens": 45, "model_calls": 6, "tool_calls": 6, "elapsed_s": 24.5},
        "mutation_split": {"feedback_count": 40, "holdout_count": 0, "holdout_fraction": 0.0, "split_seed": 0, "uses_holdout": False},
        "tests": {
            "visible": ["src/test/java/com/example/toy/PriceCalculatorTest.java"],
            "hidden": [],
            "generated": [
                "src/test/java/com/example/toy/generated/PriceCalculatorBoundaryTest.java",
                "src/test/java/com/example/toy/generated/PriceCalculatorEdgeTest.java",
            ],
        },
        "rounds": rounds,
        "initial": {"iteration": -1, "tests": {"ok": True, "total": 3, "passed": 3}, "coverage": {"line_coverage": 47.1, "branch_coverage": 38.5}, "mutation": {"killed": 18, "survived": 6}},
        "final": {"iteration": 1, "tests": {"ok": True, "total": 21, "passed": 21}, "coverage": {"line_coverage": 100.0, "branch_coverage": 100.0}, "mutation": {"killed": 37, "survived": 3}},
        "metrics": {
            "line_coverage": 100.0,
            "branch_coverage": 100.0,
            "mutation_score": 0.925,
            "mutation_score_killed_only": 0.925,
            "mutation_counts": counts,
            "mutation_counts_all": counts,
            "mutation_score_feedback": 0.925,
            "mutation_score_holdout": None,
            "mutation_score_all": 0.925,
            "test_total": 21,
            "test_passed": 21,
            "test_failed": 0,
            "test_errors": 0,
            "test_skipped": 0,
            "survivors_by_label": {"UNCOVERED": 0, "EXECUTED_NOT_DETECTED": 3, "UNKNOWN": 0} if is_m1 else {},
            "target_kill": {"total": 3, "killed": 0, "by_label": {"EXECUTED_NOT_DETECTED": {"total": 3, "killed": 0}} if is_m1 else {}},
            "evaluation_set": "all",
        },
        "artifacts": {
            "report_json": "report.json",
            "report_md": "report.md",
            "config": "config.json",
            "trace": "trace.jsonl",
            "tests_patch": "tests_patch.diff",
            "mutation_summary": "mutation_summary.json",
            "prompts": "prompts.json",
            "generated_tests": "generated_tests",
            "hidden_tests": "hidden_tests",
        },
        "is_real_api": False,
        "uses_holdout": False,
    }


class MarkdownTests(unittest.TestCase):
    def test_markdown_sections_and_values(self) -> None:
        report = sample_report("M1")
        md = render_markdown(report)
        for needle in (
            "# testgen-agent report",
            "**Condition**: M1",
            "**Target**: `src/main/java/com/example/toy/PriceCalculator.java`",
            "**Stop reason**: `max_iters`",
            "## Budget and tokens",
            "## Rounds",
            "| Iter | Tests | Line cov | Branch cov | Mutation score | Killed | Survived | Tokens (delta) | Duration (s) |",
            "| 0 | 14/14 passed | 100.0% | 100.0% | 0.925 | 37 | 3 | 120 | 8.40 |",
            "| 1 | 21/21 passed | 100.0% | 100.0% | 0.925 | 37 | 3 | 135 | 8.20 |",
            "## Final metrics",
            "| Line coverage | 100.0% |",
            "| Branch coverage | 100.0% |",
            "| Mutation score | 0.925 |",
            "## Mutation counts",
            "## Survivors by label (M1)",
            "UNCOVERED=0, EXECUTED_NOT_DETECTED=3, UNKNOWN=0",
            "does not by itself show that assertions are weak",
            "## Artifacts",
            "`trace.jsonl` (trace)",
        ):
            self.assertIn(needle, md, needle)
        self.assertNotIn("weak assertions", md.lower())
        self.assertNotIn("断言不足", md)

    def test_markdown_non_m1_has_no_label_legend(self) -> None:
        md = render_markdown(sample_report("B1"))
        self.assertIn("Per-survivor coverage labels are recorded only for condition M1", md)
        self.assertNotIn("Label legend:", md)
        self.assertNotIn("does not by itself show that assertions are weak", md)

    def test_markdown_handles_minimal_error_report(self) -> None:
        md = render_markdown(
            {
                "run_id": "x",
                "condition": "B1",
                "target": "t.java",
                "status": "error",
                "stop_reason": "error",
                "error": "boom",
                "rounds": [],
                "metrics": {},
            }
        )
        self.assertIn("**Status**: error", md)
        self.assertIn("No rounds recorded.", md)
        self.assertIn("boom", md)


class HtmlTests(unittest.TestCase):
    def test_html_is_self_contained(self) -> None:
        html = render_html(sample_report("M1"))
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("<style>", html)
        for forbidden in ("http://", "https://", "<script", "<link", "@import", "cdn", "fonts.googleapis"):
            self.assertNotIn(forbidden, html.lower(), forbidden)
        self.assertNotIn("<a ", html)

    def test_html_shows_required_sections(self) -> None:
        html = render_html(sample_report("M1"))
        for needle in (
            "M1",
            "src/main/java/com/example/toy/PriceCalculator.java",
            "max_iters",
            "Rounds",
            "Final metrics",
            "Mutation counts",
            "Survivors by label",
            "EXECUTED_NOT_DETECTED",
            "UNCOVERED",
            "UNKNOWN",
            "does not by itself show that assertions are weak",
            "21/21 passed",
            "255",
            "0.925",
            "37",
            "14/14 passed",
        ):
            self.assertIn(needle, html, needle)
        self.assertNotIn("weak assertions", html.lower())
        self.assertNotIn("断言不足", html)

    def test_html_escapes_values(self) -> None:
        report = sample_report("B1")
        report["target"] = 'src/<script>alert("x")</script>/A&B.java'
        report["error"] = "<b>bad</b> & worse"
        report["metrics"]["target_kill"] = {"total": 1, "killed": 1, "by_label": {}}
        html = render_html(report)
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;", html)
        self.assertIn("A&amp;B.java", html)
        self.assertIn("&lt;b&gt;bad&lt;/b&gt; &amp; worse", html)

    def test_html_non_m1_and_empty_rounds(self) -> None:
        report = sample_report("B1")
        report["rounds"] = []
        html = render_html(report)
        self.assertIn("No rounds recorded.", html)
        self.assertIn("Per-survivor coverage labels are recorded only for condition M1", html)
        self.assertNotIn("Label legend", html)

    def test_html_minimal_error_report(self) -> None:
        html = render_html({"condition": "B0", "status": "error", "stop_reason": "error", "error": "x"})
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("B0", html)


class ReportFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name) / "run"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_write_and_load_round_trip(self) -> None:
        report = sample_report("M1")
        paths = write_report(self.dir, report)
        self.assertTrue(paths["json"].is_file())
        self.assertTrue(paths["markdown"].is_file())
        loaded = load_report(self.dir)
        self.assertEqual(loaded["run_id"], report["run_id"])
        self.assertEqual(loaded["condition"], "M1")
        self.assertEqual(loaded["metrics"]["mutation_score"], 0.925)
        self.assertEqual(load_report(paths["json"])["run_id"], report["run_id"])
        self.assertIn("# testgen-agent report", paths["markdown"].read_text(encoding="utf-8"))

    def test_load_report_missing(self) -> None:
        with self.assertRaises(TestgenError):
            load_report(self.dir)
        self.dir.mkdir(parents=True)
        (self.dir / "report.json").write_text("not json", encoding="utf-8")
        with self.assertRaises(TestgenError):
            load_report(self.dir)
        (self.dir / "report.json").write_text("[1, 2]", encoding="utf-8")
        with self.assertRaises(TestgenError):
            load_report(self.dir)
        # Regression: a non-UTF-8 report file raises TestgenError, not UnicodeDecodeError.
        (self.dir / "report.json").write_bytes(b"\xff\xfe not utf-8")
        with self.assertRaises(TestgenError):
            load_report(self.dir)

    def test_write_html_and_regenerate(self) -> None:
        report = sample_report("M1")
        write_report(self.dir, report)
        html_path = write_html(self.dir)
        self.assertEqual(html_path, self.dir / "report.html")
        self.assertTrue(html_path.is_file())
        html = html_path.read_text(encoding="utf-8")
        self.assertIn("EXECUTED_NOT_DETECTED", html)

        result = regenerate_report(self.dir, html=True)
        self.assertEqual(result["json"], self.dir / "report.json")
        self.assertEqual(result["markdown"], self.dir / "report.md")
        self.assertEqual(result["html"], self.dir / "report.html")
        self.assertEqual(result["report"]["run_id"], report["run_id"])

        (self.dir / "report.html").unlink()
        result_no_html = regenerate_report(self.dir, html=False)
        self.assertIsNone(result_no_html["html"])
        self.assertFalse((self.dir / "report.html").exists())
        self.assertTrue((self.dir / "report.md").is_file())

    def test_regenerate_accepts_report_json_path(self) -> None:
        report = sample_report("B1")
        write_report(self.dir, report)
        result = regenerate_report(self.dir / "report.json", html=True)
        self.assertTrue((self.dir / "report.html").is_file())
        self.assertEqual(result["report"]["condition"], "B1")


if __name__ == "__main__":
    unittest.main()
