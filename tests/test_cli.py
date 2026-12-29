"""CLI tests that run ``python -m testgen_agent`` as a real subprocess.

Uses helpers.run_cli (PYTHONPATH=src, LLM_* stripped). No network, no API.
"""

from __future__ import annotations

import json
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from helpers import (  # noqa: E402
    TOY_REPO,
    TOY_TARGET,
    read_json,
    run_cli,
    temp_dir,
    write_json,
)

from testgen_agent.report import write_report  # noqa: E402


def sample_report(condition: str = "M1") -> dict:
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
            "generated_test_files": ["src/test/java/com/example/toy/generated/PriceCalculatorBoundaryTest.java"],
            "stop_reason": "max_iters",
            "iteration_stop_reason": "finish",
        },
    ]
    counts = {"available": True, "total": 40, "killed": 37, "survived": 3, "no_coverage": 0, "timeout": 0, "other": 0, "effective_total": 40}
    is_m1 = condition == "M1"
    if is_m1:
        for record in rounds:
            record["survivors_by_label"] = {"UNCOVERED": 0, "EXECUTED_NOT_DETECTED": 3, "UNKNOWN": 0}
    return {
        "schema_version": "f1.0",
        "run_id": f"cli-test-{condition.lower()}",
        "created_at": "2026-12-27T00:00:00+00:00",
        "condition": condition,
        "target": TOY_TARGET,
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
        "tests": {"visible": ["src/test/java/com/example/toy/PriceCalculatorTest.java"], "hidden": [], "generated": ["src/test/java/com/example/toy/generated/PriceCalculatorBoundaryTest.java"]},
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
            "target_kill": {"total": 3, "killed": 0, "by_label": {}},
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


class _AssetURLCollector(HTMLParser):
    """Collect src/href/srcset/action/poster/data attribute values."""

    URL_ATTRS = {"src", "href", "srcset", "action", "poster", "data"}

    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name.lower() in self.URL_ATTRS and value is not None:
                self.urls.append(value)

    handle_startendtag = handle_starttag


class CliArgumentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir(self)

    def test_help_lists_subcommands(self) -> None:
        result = run_cli(["--help"], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        for command in ("doctor", "run", "batch", "report"):
            self.assertIn(command, result.stdout)

    def test_unknown_condition_exits_2(self) -> None:
        out_dir = self.tmp / "out"
        result = run_cli(
            [
                "run",
                "--repo",
                TOY_REPO,
                "--target",
                TOY_TARGET,
                "--condition",
                "B9",
                "--out",
                out_dir,
            ],
            timeout=60,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid condition", result.stderr)
        self.assertIn("B0, B1, M0, M1", result.stderr)
        self.assertFalse(out_dir.exists())

    def test_missing_required_arguments_exit_2(self) -> None:
        result = run_cli(["run", "--repo", TOY_REPO], timeout=60)
        self.assertEqual(result.returncode, 2)
        self.assertIn("required", result.stderr)

    def test_missing_repo_exits_1(self) -> None:
        result = run_cli(
            [
                "run",
                "--repo",
                self.tmp / "missing-repo",
                "--target",
                TOY_TARGET,
                "--condition",
                "B0",
                "--out",
                self.tmp / "out",
            ],
            timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("testgen-agent: error:", result.stderr)
        self.assertIn("repository path does not exist", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse((self.tmp / "out").exists())

    def test_out_dir_inside_repo_exits_1(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()
        result = run_cli(
            [
                "run",
                "--repo",
                repo,
                "--target",
                "T.java",
                "--condition",
                "B0",
                "--out",
                repo / "out",
            ],
            timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("out_dir must not be inside the repository", result.stderr)
        self.assertFalse((repo / "out").exists())

    def test_lowercase_condition_is_accepted(self) -> None:
        # Reaching the repository check (exit 1, no "invalid condition") proves
        # the condition was normalized to M1.
        result = run_cli(
            [
                "run",
                "--repo",
                self.tmp / "missing-repo",
                "--target",
                TOY_TARGET,
                "--condition",
                "m1",
                "--out",
                self.tmp / "out",
            ],
            timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("invalid condition", result.stderr)
        self.assertIn("repository path does not exist", result.stderr)

    def test_batch_missing_manifest_exits_1(self) -> None:
        result = run_cli(
            ["batch", "--manifest", self.tmp / "nope.yaml", "--out", self.tmp / "batch-out"],
            timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("manifest file not found", result.stderr)


class CliReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir(self)
        self.run_dir = self.tmp / "run"
        write_report(self.run_dir, sample_report("M1"))

    def test_report_regenerates_markdown_and_html(self) -> None:
        # Corrupt the markdown to prove the command regenerates it from report.json.
        (self.run_dir / "report.md").write_text("stale", encoding="utf-8")
        result = run_cli(["report", "--run", self.run_dir, "--html"], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("report:", result.stdout)
        self.assertIn("markdown:", result.stdout)
        self.assertIn("html:", result.stdout)
        md = (self.run_dir / "report.md").read_text(encoding="utf-8")
        self.assertNotEqual(md, "stale")
        self.assertIn("# testgen-agent report: M1", md)
        self.assertIn("**Condition**: M1", md)
        self.assertIn("## Rounds", md)
        self.assertIn("| 0 | 14/14 passed |", md)
        self.assertIn("Tokens used", md)
        self.assertIn("| Tokens used | 255 |", md)
        self.assertIn("EXECUTED_NOT_DETECTED", md)

        html_path = self.run_dir / "report.html"
        self.assertTrue(html_path.is_file())
        self.assertIn(str(html_path), result.stdout)
        html = html_path.read_text(encoding="utf-8")
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("M1", html)
        self.assertIn("Rounds", html)
        self.assertIn("255", html)
        self.assertIn("EXECUTED_NOT_DETECTED", html)

    def test_html_has_no_external_urls(self) -> None:
        result = run_cli(["report", "--run", self.run_dir, "--html"], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        html = (self.run_dir / "report.html").read_text(encoding="utf-8")
        lower = html.lower()
        self.assertNotIn("http://", lower)
        self.assertNotIn("https://", lower)
        self.assertNotIn("//cdn", lower)
        self.assertNotIn("<script", lower)
        self.assertNotIn("<link", lower)
        collector = _AssetURLCollector()
        collector.feed(html)
        for url in collector.urls:
            self.assertFalse(
                url.lower().startswith(("http://", "https://", "//")),
                f"external URL in attribute: {url!r}",
            )
        # Self-check: the collector does detect external URLs when present.
        probe = _AssetURLCollector()
        probe.feed('<img src="https://example.com/x.png"><a href="#top">x</a>')
        self.assertEqual(probe.urls, ["https://example.com/x.png", "#top"])

    def test_report_without_html_flag_does_not_write_html(self) -> None:
        result = run_cli(["report", "--run", self.run_dir], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.run_dir / "report.md").is_file())
        self.assertFalse((self.run_dir / "report.html").exists())
        self.assertNotIn("html:", result.stdout)

    def test_report_accepts_report_json_path(self) -> None:
        (self.run_dir / "report.md").unlink()
        result = run_cli(["report", "--run", self.run_dir / "report.json"], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.run_dir / "report.md").is_file())

    def test_report_missing_run_exits_1(self) -> None:
        result = run_cli(["report", "--run", self.tmp / "no-such-run"], timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn("testgen-agent: error:", result.stderr)
        self.assertIn("report not found", result.stderr)

    def test_report_corrupt_report_json_exits_1_without_traceback(self) -> None:
        (self.run_dir / "report.json").write_bytes(b"\xff\xfe not utf-8")
        result = run_cli(["report", "--run", self.run_dir], timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn("testgen-agent: error:", result.stderr)
        self.assertIn("cannot read report", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


class CliDoctorTests(unittest.TestCase):
    def test_doctor_runs_and_prints_checks(self) -> None:
        result = run_cli(["doctor"], timeout=120)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        stdout = result.stdout
        for name in ("python", "java", "maven", "toy_repo", "maven_cache", "config", "llm_env"):
            self.assertRegex(stdout, rf"\[(ok|warn|fail)\] {name}: ", stdout)
        self.assertRegex(stdout, r"doctor: \d+ ok, \d+ warn, \d+ fail")
        self.assertIn("LLM_API_KEY: ", stdout)

    def test_doctor_json_output(self) -> None:
        result = run_cli(["doctor", "--json"], timeout=120)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        data = json.loads(result.stdout)
        self.assertIsInstance(data["ok"], bool)
        self.assertEqual(
            [c["name"] for c in data["checks"]],
            ["python", "java", "maven", "toy_repo", "maven_cache", "config", "llm_env"],
        )
        for check in data["checks"]:
            self.assertIn(check["status"], ("ok", "warn", "fail"))
            self.assertIsInstance(check["detail"], str)
            self.assertIsInstance(check["hint"], str)
        self.assertEqual(result.returncode, 0 if data["ok"] else 1)
        self.assertEqual(data["ok"], all(c["status"] != "fail" for c in data["checks"]))

    def test_doctor_never_prints_the_api_key(self) -> None:
        secret = "sk-cli-doctor-secret-1234567890"
        result = run_cli(
            ["doctor"],
            env={
                "LLM_API_KEY": secret,
                "LLM_BASE_URL": "https://api.example.com/v1",
                "LLM_MODEL": "demo-model",
            },
            timeout=120,
        )
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertNotIn(secret, result.stdout)
        self.assertNotIn(secret, result.stderr)
        self.assertIn("LLM_API_KEY: set", result.stdout)
        self.assertIn("LLM_MODEL: set (demo-model)", result.stdout)


if __name__ == "__main__":
    unittest.main()
