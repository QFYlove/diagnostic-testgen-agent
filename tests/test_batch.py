"""Tests for batch.py: manifest loading, run_batch orchestration and summaries."""

from __future__ import annotations

import contextlib
import csv
import io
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
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402
from testgen_agent import batch as batch_mod  # noqa: E402
from testgen_agent.batch import format_table, load_manifest, run_batch  # noqa: E402
from testgen_agent.errors import ConfigError  # noqa: E402
from testgen_agent.sandbox import hash_tree, tree_digest  # noqa: E402

TARGET = "src/main/java/demo/Calc.java"


def write_manifest(tmp: Path, text: str, name: str = "manifest.yaml") -> Path:
    path = tmp / name
    path.write_text(text, encoding="utf-8")
    return path


class FakeRunner:
    instances: list["FakeRunner"] = []
    fail_ids: set[str] = set()

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.out_dir = Path(kwargs["out_dir"])
        FakeRunner.instances.append(self)

    def run(self):
        run_id = self.kwargs.get("run_id")
        if run_id in FakeRunner.fail_ids:
            raise ConfigError(f"simulated failure for {run_id}")
        self.out_dir.mkdir(parents=True, exist_ok=True)
        report = {
            "schema_version": "f1.0",
            "run_id": run_id,
            "condition": self.kwargs["condition"],
            "target": self.kwargs["target"],
            "status": "ok",
            "stop_reason": "max_iters",
            "budget": {"tokens_used": 100, "elapsed_s": 1.5},
            "metrics": {
                "line_coverage": 90.0,
                "branch_coverage": 80.0,
                "mutation_score": 0.75,
                "mutation_score_killed_only": 0.7,
                "mutation_counts": {"killed": 6, "survived": 2, "no_coverage": 0, "timeout": 0, "other": 0},
                "test_total": 10,
                "test_passed": 10,
                "test_failed": 0,
                "test_errors": 0,
                "test_skipped": 0,
                "survivors_by_label": {"EXECUTED_NOT_DETECTED": 2} if self.kwargs["condition"] == "M1" else {},
                "target_kill": {"total": 0, "killed": 0, "by_label": {}},
            },
        }
        (self.out_dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
        return report


class LoadManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_loads_pilot_manifest(self) -> None:
        manifest = load_manifest(ROOT / "configs" / "pilot.yaml")
        self.assertEqual(manifest["name"], "pilot")
        self.assertEqual(manifest["defaults"]["max_iters"], 2)
        self.assertEqual(manifest["defaults"]["token_budget"], 200000)
        self.assertEqual(manifest["defaults"]["timeout_seconds"], 1800.0)
        self.assertEqual([r["id"] for r in manifest["runs"]], ["toy-b0", "toy-b1", "toy-m0", "toy-m1"])
        self.assertEqual([r["condition"] for r in manifest["runs"]], ["B0", "B1", "M0", "M1"])
        for run in manifest["runs"]:
            self.assertEqual(run["repo"], "examples/toy-java")
            self.assertEqual(run["target"], TARGET.replace("demo/Calc", "com/example/toy/PriceCalculator"))
            self.assertEqual(run["repeats"], 1)
        self.assertEqual(manifest["runs"][1]["fake_llm_script"], "examples/fake_llm_script.json")
        self.assertEqual(manifest["runs"][2]["fake_llm_script"], "examples/fake_llm_script.json")
        self.assertEqual(manifest["runs"][3]["fake_llm_script"], "examples/fake_llm_script_m1.json")
        self.assertNotIn("fake_llm_script", manifest["runs"][0])
        self.assertTrue(Path(manifest["path"]).is_absolute())

    def test_loads_optional_fields_and_defaults(self) -> None:
        path = write_manifest(
            self.tmp,
            """
name: mini
defaults:
  max_iters: 3
  llm_mode: fake
runs:
  - id: a
    repo: repo-a
    target: T.java
    condition: b1
    repeats: 2
    token_budget: 500
  - id: b
    repo: repo-b
    target: T.java
    condition: M1
    timeout_seconds: 12.5
    fake_llm_script: scripts/fake.json
""",
        )
        manifest = load_manifest(path)
        self.assertEqual(manifest["name"], "mini")
        self.assertEqual(manifest["defaults"], {"max_iters": 3, "llm_mode": "fake"})
        a, b = manifest["runs"]
        self.assertEqual(a["condition"], "B1")
        self.assertEqual(a["repeats"], 2)
        self.assertEqual(a["token_budget"], 500)
        self.assertEqual(b["repeats"], 1)
        self.assertEqual(b["timeout_seconds"], 12.5)
        self.assertEqual(b["fake_llm_script"], "scripts/fake.json")

    def test_manifest_errors(self) -> None:
        with self.assertRaises(ConfigError):
            load_manifest(self.tmp / "missing.yaml")
        bad_yaml = write_manifest(self.tmp, "name: [unterminated\n", "bad.yaml")
        with self.assertRaises(ConfigError):
            load_manifest(bad_yaml)
        cases = [
            "just a string\n",
            "defaults: {}\nruns: []\n",  # missing name
            "name: x\n",  # missing runs
            "name: x\nruns: []\n",  # empty runs
            "name: x\nunknown: 1\nruns:\n  - id: a\n    repo: r\n    target: t\n    condition: B0\n",
            "name: x\nruns:\n  - id: a\n    repo: r\n    target: t\n",  # missing condition
            "name: x\nruns:\n  - id: a\n    repo: r\n    target: t\n    condition: Z9\n",
            "name: x\nruns:\n  - id: a\n    repo: r\n    target: t\n    condition: B0\n    bogus: 1\n",
            "name: x\nruns:\n  - id: a\n    repo: r\n    target: t\n    condition: B0\n  - id: a\n    repo: r2\n    target: t\n    condition: B1\n",
            "name: x\nruns:\n  - id: a\n    repo: r\n    target: t\n    condition: B0\n    repeats: 0\n",
            "name: x\nruns:\n  - id: a\n    repo: r\n    target: t\n    condition: B0\n    max_iters: -1\n",
            "name: x\nruns:\n  - id: a\n    repo: r\n    target: t\n    condition: B0\n    timeout_seconds: 0\n",
            "name: x\nruns:\n  - id: a\n    repo: r\n    target: t\n    condition: B0\n    llm_mode: weird\n",
            "name: x\ndefaults:\n  nope: 1\nruns:\n  - id: a\n    repo: r\n    target: t\n    condition: B0\n",
            "name: x\nruns:\n  - id: ''\n    repo: r\n    target: t\n    condition: B0\n",
            "name: x\nruns:\n  - id: a\n    repo: ''\n    target: t\n    condition: B0\n",
        ]
        for index, text in enumerate(cases):
            path = write_manifest(self.tmp, text, f"case{index}.yaml")
            with self.assertRaises(ConfigError, msg=text):
                load_manifest(path)


class RunBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "out"
        FakeRunner.instances = []
        FakeRunner.fail_ids = set()
        self._cwd = os.getcwd()
        os.chdir(self.tmp)
        (self.tmp / "repo-a").mkdir()
        (self.tmp / "repo-b").mkdir()

    def tearDown(self) -> None:
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def _run(self, manifest_text: str, cli_overrides: dict | None = None, name: str = "m.yaml"):
        path = write_manifest(self.tmp, manifest_text, name)
        buf = io.StringIO()
        with mock.patch.object(batch_mod, "AgentRunner", FakeRunner), contextlib.redirect_stdout(buf):
            summary = run_batch(path, self.out, cli_overrides=cli_overrides, env={})
        return summary, buf.getvalue()

    def test_batch_runs_repeats_and_summaries(self) -> None:
        summary, output = self._run(
            """
name: suite
runs:
  - id: alpha
    repo: repo-a
    target: src/A.java
    condition: B0
    repeats: 2
  - id: beta
    repo: repo-b
    target: src/B.java
    condition: M1
    fake_llm_script: fake.json
"""
        )
        self.assertEqual([r["run_id"] for r in summary["runs"]], ["alpha-r1", "alpha-r2", "beta"])
        self.assertEqual([r["repeat"] for r in summary["runs"]], [1, 2, 1])
        self.assertEqual([r["id"] for r in summary["runs"]], ["alpha", "alpha", "beta"])
        self.assertEqual(summary["name"], "suite")
        self.assertTrue(summary["manifest"].endswith("m.yaml"))
        self.assertIn("started_at", summary)
        self.assertIn("finished_at", summary)
        self.assertEqual(summary["totals"]["runs"], 3)
        self.assertEqual(summary["totals"]["ok"], 3)
        self.assertEqual(summary["totals"]["error"], 0)
        self.assertEqual(summary["totals"]["tokens_used"], 300)
        self.assertEqual(summary["totals"]["by_condition"], {"B0": 2, "M1": 1})
        for row in summary["runs"]:
            self.assertEqual(row["status"], "ok")
            self.assertEqual(row["stop_reason"], "max_iters")
            self.assertTrue(Path(row["report_path"]).is_file())
            self.assertEqual(
                Path(row["report_path"]).resolve(),
                (self.out / "runs" / row["run_id"] / "report.json").resolve(),
            )
            self.assertEqual(row["line_coverage"], 90.0)
            self.assertEqual(row["metrics"]["mutation_score"], 0.75)
            self.assertEqual(row["branch_coverage"], 80.0)
            self.assertEqual(row["mutation_score"], 0.75)
            self.assertEqual(row["mutation_counts"]["killed"], 6)
            self.assertEqual(row["test_total"], 10)
            self.assertTrue(Path(row["report_path"]).is_file())
        self.assertTrue((self.out / summary["runs"][0]["report_path"]).is_file())
        self.assertEqual(summary["runs"][2]["survivors_by_label"], {"EXECUTED_NOT_DETECTED": 2})
        # Runner ids and config implications.
        self.assertEqual(FakeRunner.instances[0].kwargs["run_id"], "alpha-r1")
        self.assertEqual(FakeRunner.instances[2].kwargs["run_id"], "beta")
        self.assertEqual(FakeRunner.instances[2].kwargs["config"]["llm"]["mode"], "fake")
        self.assertTrue(str(FakeRunner.instances[2].kwargs["fake_script_path"]).endswith("fake.json"))
        self.assertIsNone(FakeRunner.instances[0].kwargs["fake_script_path"])
        # Summary files.
        summary_json = json.loads((self.out / "batch_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary_json["totals"], summary["totals"])
        self.assertEqual(len(summary_json["runs"]), 3)
        with open(self.out / "batch_summary.csv", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["run_id"], "alpha-r1")
        self.assertEqual(rows[0]["condition"], "B0")
        self.assertEqual(rows[0]["mutation_killed"], "6")
        self.assertEqual(rows[2]["condition"], "M1")
        self.assertEqual(json.loads(rows[2]["survivors_by_label"]), {"EXECUTED_NOT_DETECTED": 2})
        # Printed table.
        self.assertIn("alpha-r1", output)
        self.assertIn("beta", output)
        self.assertIn("batch 'suite': 3 run(s), 3 ok, 0 error", output)

    def test_override_precedence_run_gt_defaults_gt_cli_gt_config(self) -> None:
        config_path = self.tmp / "base.toml"
        config_path.write_text("[agent]\nmax_iters = 9\ntoken_budget = 999\n", encoding="utf-8")
        summary, _ = self._run(
            """
name: prec
defaults:
  max_iters: 5
  token_budget: 500
runs:
  - id: with-run
    repo: repo-a
    target: T.java
    condition: B1
    max_iters: 3
    llm_mode: fake
  - id: no-run
    repo: repo-a
    target: T.java
    condition: B1
  - id: explicit-api
    repo: repo-a
    target: T.java
    condition: B1
    fake_llm_script: fake.json
    llm_mode: api
""",
            cli_overrides={"config_path": str(config_path), "max_iters": 7, "token_budget": 700},
        )
        by_id = {r["run_id"]: r for r in summary["runs"]}
        self.assertEqual(set(by_id), {"with-run", "no-run", "explicit-api"})
        runners = {inst.kwargs["run_id"]: inst for inst in FakeRunner.instances}
        self.assertEqual(runners["with-run"].kwargs["config"]["agent"]["max_iters"], 3)
        self.assertEqual(runners["with-run"].kwargs["config"]["agent"]["token_budget"], 500)
        self.assertEqual(runners["with-run"].kwargs["config"]["llm"]["mode"], "fake")
        self.assertEqual(runners["no-run"].kwargs["config"]["agent"]["max_iters"], 5)
        self.assertEqual(runners["no-run"].kwargs["config"]["agent"]["token_budget"], 500)
        # Explicit llm_mode wins over the fake-script implication.
        self.assertEqual(runners["explicit-api"].kwargs["config"]["llm"]["mode"], "api")

    def test_cli_overrides_used_when_no_defaults(self) -> None:
        config_path = self.tmp / "base.toml"
        config_path.write_text("[agent]\nmax_iters = 9\ntoken_budget = 999\ntimeout_seconds = 60\n", encoding="utf-8")
        summary, _ = self._run(
            """
name: cli
runs:
  - id: only
    repo: repo-a
    target: T.java
    condition: B0
""",
            cli_overrides={"config_path": str(config_path), "max_iters": 4, "token_budget": 400, "timeout_seconds": 30},
        )
        self.assertEqual(len(summary["runs"]), 1)
        cfg = FakeRunner.instances[0].kwargs["config"]
        self.assertEqual(cfg["agent"]["max_iters"], 4)
        self.assertEqual(cfg["agent"]["token_budget"], 400)
        self.assertEqual(cfg["agent"]["timeout_seconds"], 30)
        self.assertEqual(cfg["llm"]["mode"], "api")  # default from base config

    def test_failing_run_does_not_stop_batch(self) -> None:
        FakeRunner.fail_ids = {"bad"}
        summary, _ = self._run(
            """
name: errs
runs:
  - id: good
    repo: repo-a
    target: T.java
    condition: B0
  - id: bad
    repo: repo-missing
    target: T.java
    condition: B1
  - id: good2
    repo: repo-a
    target: T.java
    condition: B0
"""
        )
        rows = {r["run_id"]: r for r in summary["runs"]}
        self.assertEqual([r["run_id"] for r in summary["runs"]], ["good", "bad", "good2"])
        self.assertEqual(rows["bad"]["status"], "error")
        self.assertEqual(rows["bad"]["stop_reason"], "error")
        self.assertIn("simulated failure for bad", rows["bad"]["error"])
        self.assertEqual(rows["bad"]["tokens_used"], 0)
        self.assertIsNone(rows["bad"]["mutation_score"])
        self.assertTrue((self.out / "runs" / "bad" / "report.json").is_file())
        self.assertEqual(
            Path(rows["bad"]["report_path"]).resolve(),
            (self.out / "runs" / "bad" / "report.json").resolve(),
        )
        error_report = json.loads((self.out / "runs" / "bad" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(error_report["status"], "error")
        self.assertIn("simulated failure", error_report["error"])
        self.assertEqual(rows["good"]["status"], "ok")
        self.assertEqual(rows["good2"]["status"], "ok")
        self.assertEqual(summary["totals"]["runs"], 3)
        self.assertEqual(summary["totals"]["ok"], 2)
        self.assertEqual(summary["totals"]["error"], 1)
        with open(self.out / "batch_summary.csv", encoding="utf-8", newline="") as handle:
            csv_rows = {row["run_id"]: row for row in csv.DictReader(handle)}
        self.assertEqual(csv_rows["bad"]["status"], "error")
        self.assertIn("simulated failure", csv_rows["bad"]["error"])

    def test_repo_resolution_falls_back_to_manifest_dir(self) -> None:
        manifest_dir = self.tmp / "manifests"
        manifest_dir.mkdir()
        (manifest_dir / "repo-in-manifest").mkdir()
        path = manifest_dir / "m.yaml"
        path.write_text(
            "name: paths\nruns:\n  - id: r\n    repo: repo-in-manifest\n    target: T.java\n    condition: B0\n",
            encoding="utf-8",
        )
        buf = io.StringIO()
        with mock.patch.object(batch_mod, "AgentRunner", FakeRunner), contextlib.redirect_stdout(buf):
            summary = run_batch(path, self.out, env={})
        self.assertEqual(summary["totals"]["ok"], 1)
        self.assertEqual(
            Path(FakeRunner.instances[0].kwargs["repo_path"]).resolve(),
            (manifest_dir / "repo-in-manifest").resolve(),
        )

    def test_format_table(self) -> None:
        table = format_table(
            [
                {
                    "run_id": "r1",
                    "condition": "B1",
                    "status": "ok",
                    "stop_reason": "max_iters",
                    "line_coverage": 90.0,
                    "branch_coverage": 80.0,
                    "mutation_score": 0.75,
                    "test_passed": 10,
                    "test_total": 10,
                    "tokens_used": 123,
                    "elapsed_s": 1.5,
                }
            ]
        )
        lines = table.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("run_id", lines[0])
        self.assertIn("r1", lines[2])
        self.assertIn("90.0%", lines[2])
        self.assertIn("0.750", lines[2])
        self.assertIn("10/10", lines[2])


@unittest.skipUnless(helpers.java_mvn_available(), helpers.java_mvn_skip_reason())
class BatchToyJavaIntegrationTests(unittest.TestCase):
    """Slow integration test: real Maven/JaCoCo/PIT batch on examples/toy-java."""

    maxDiff = None

    def test_batch_b0_and_b1_fake_writes_summaries_and_reports(self) -> None:
        tmp = helpers.temp_dir(self)
        out = tmp / "batch-out"
        manifest = tmp / "manifest.yaml"
        manifest.write_text(
            "name: mini-integration\n"
            "defaults:\n"
            "  max_iters: 1\n"
            "  token_budget: 200000\n"
            "  timeout_seconds: 600\n"
            "runs:\n"
            "  - id: toy-b0\n"
            f"    repo: {helpers.TOY_REPO}\n"
            f"    target: {helpers.TOY_TARGET}\n"
            "    condition: B0\n"
            "  - id: toy-b1\n"
            f"    repo: {helpers.TOY_REPO}\n"
            f"    target: {helpers.TOY_TARGET}\n"
            "    condition: B1\n"
            f"    fake_llm_script: {helpers.FAKE_SCRIPT}\n",
            encoding="utf-8",
        )
        repo_hash_before = tree_digest(hash_tree(helpers.TOY_REPO))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            summary = run_batch(manifest, out, env={})
        output = buf.getvalue()

        self.assertEqual(summary["name"], "mini-integration")
        self.assertEqual([r["run_id"] for r in summary["runs"]], ["toy-b0", "toy-b1"])
        self.assertEqual([r["condition"] for r in summary["runs"]], ["B0", "B1"])
        self.assertEqual(summary["totals"]["runs"], 2)
        self.assertEqual(summary["totals"]["ok"], 2)
        self.assertEqual(summary["totals"]["error"], 0)
        self.assertEqual(summary["totals"]["by_condition"], {"B0": 1, "B1": 1})
        self.assertIn("batch 'mini-integration': 2 run(s), 2 ok, 0 error", output)
        self.assertIn("toy-b0", output)
        self.assertIn("toy-b1", output)

        rows = {row["run_id"]: row for row in summary["runs"]}
        b0, b1 = rows["toy-b0"], rows["toy-b1"]
        self.assertEqual(b0["status"], "ok")
        self.assertEqual(b0["stop_reason"], "b0_completed")
        self.assertEqual(b0["tokens_used"], 0)
        self.assertEqual(b0["test_total"], 3)
        self.assertEqual(b0["test_passed"], 3)
        self.assertEqual(b0["mutation_counts"]["total"], 40)
        self.assertEqual(b0["mutation_counts"]["killed"], 18)
        self.assertEqual(b0["mutation_counts"]["survived"], 6)
        self.assertEqual(b0["mutation_counts"]["no_coverage"], 16)
        self.assertAlmostEqual(b0["mutation_score"], 0.45)
        self.assertAlmostEqual(b0["line_coverage"], 100.0 * 16 / 34, places=1)
        self.assertAlmostEqual(b0["branch_coverage"], 100.0 * 10 / 26, places=1)
        self.assertEqual(b0["survivors_by_label"], {})

        self.assertEqual(b1["status"], "ok")
        self.assertEqual(b1["stop_reason"], "max_iters")
        self.assertGreater(b1["tokens_used"], 0)
        self.assertGreater(b1["mutation_counts"]["killed"], b0["mutation_counts"]["killed"])
        self.assertLess(b1["mutation_counts"]["survived"], b0["mutation_counts"]["survived"])
        self.assertLess(b1["mutation_counts"]["no_coverage"], b0["mutation_counts"]["no_coverage"])
        self.assertGreater(b1["mutation_score"], b0["mutation_score"])
        self.assertAlmostEqual(b1["line_coverage"], 100.0, places=1)
        self.assertEqual(b1["test_total"], 14)  # 3 original + 11 boundary tests
        self.assertEqual(b1["test_passed"], 14)

        # Summary files.
        summary_json_path = out / "batch_summary.json"
        summary_csv_path = out / "batch_summary.csv"
        self.assertTrue(summary_json_path.is_file())
        self.assertTrue(summary_csv_path.is_file())
        summary_json = helpers.read_json(summary_json_path)
        self.assertEqual(summary_json["name"], "mini-integration")
        self.assertEqual(summary_json["totals"], summary["totals"])
        self.assertEqual([r["run_id"] for r in summary_json["runs"]], ["toy-b0", "toy-b1"])
        with open(summary_csv_path, encoding="utf-8", newline="") as handle:
            csv_rows = list(csv.DictReader(handle))
        self.assertEqual([r["run_id"] for r in csv_rows], ["toy-b0", "toy-b1"])
        csv_by_id = {r["run_id"]: r for r in csv_rows}
        self.assertEqual(csv_by_id["toy-b0"]["condition"], "B0")
        self.assertEqual(csv_by_id["toy-b0"]["status"], "ok")
        self.assertEqual(csv_by_id["toy-b0"]["stop_reason"], "b0_completed")
        self.assertEqual(csv_by_id["toy-b0"]["mutation_killed"], "18")
        self.assertEqual(csv_by_id["toy-b0"]["mutation_survived"], "6")
        self.assertEqual(csv_by_id["toy-b0"]["mutation_no_coverage"], "16")
        self.assertEqual(csv_by_id["toy-b0"]["test_total"], "3")
        self.assertEqual(csv_by_id["toy-b1"]["condition"], "B1")
        self.assertEqual(csv_by_id["toy-b1"]["stop_reason"], "max_iters")
        self.assertEqual(csv_by_id["toy-b1"]["mutation_no_coverage"], "0")
        self.assertEqual(csv_by_id["toy-b1"]["test_total"], "14")
        self.assertTrue(Path(csv_by_id["toy-b1"]["report_path"]).is_file())

        # Per-run reports and artifacts.
        for run_id, row in (("toy-b0", b0), ("toy-b1", b1)):
            run_dir = out / "runs" / run_id
            self.assertEqual(Path(row["report_path"]).resolve(), (run_dir / "report.json").resolve())
            for name in ("report.json", "report.md", "config.json", "trace.jsonl", "tests_patch.diff", "mutation_summary.json", "prompts.json"):
                self.assertTrue((run_dir / name).is_file(), f"{run_id}/{name}")
            report = helpers.read_json(run_dir / "report.json")
            self.assertEqual(report["run_id"], run_id)
            self.assertEqual(report["condition"], row["condition"])
            self.assertTrue(report["repo"]["unchanged"])
            self.assertEqual(report["repo"]["hash_before"], report["repo"]["hash_after"])
        b0_dir, b1_dir = out / "runs" / "toy-b0", out / "runs" / "toy-b1"
        self.assertEqual((b0_dir / "tests_patch.diff").read_text(encoding="utf-8"), "")
        self.assertEqual(list((b0_dir / "generated_tests").iterdir()), [])
        b1_patch = (b1_dir / "tests_patch.diff").read_text(encoding="utf-8")
        self.assertIn("+++ b/src/test/java/com/example/toy/generated/PriceCalculatorBoundaryTest.java", b1_patch)
        self.assertTrue(
            (b1_dir / "generated_tests" / "PriceCalculatorBoundaryTest.java").is_file()
        )
        b1_prompts = helpers.read_json(b1_dir / "prompts.json")
        self.assertIsNone(helpers.MUTATION_WORD_RE.search(b1_prompts["feedback"][0]["text"]))
        # The original repository is unchanged after the whole batch.
        self.assertEqual(tree_digest(hash_tree(helpers.TOY_REPO)), repo_hash_before)


if __name__ == "__main__":
    unittest.main()
