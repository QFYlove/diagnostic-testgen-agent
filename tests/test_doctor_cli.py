"""Tests for doctor.py and cli.py (stdlib unittest, hermetic)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from testgen_agent import cli as cli_mod  # noqa: E402
from testgen_agent import doctor as doctor_mod  # noqa: E402
from testgen_agent.doctor import run_doctor  # noqa: E402
from testgen_agent.report import write_report  # noqa: E402

FAKE_JAVA_17 = """#!/bin/sh
if [ "$1" = "-version" ]; then
  echo 'openjdk version "17.0.21.1" 2026-11-17 LTS' >&2
fi
exit 0
"""

FAKE_JAVA_11 = """#!/bin/sh
if [ "$1" = "-version" ]; then
  echo 'openjdk version "11.0.2" 2019-01-15' >&2
fi
exit 0
"""

FAKE_MVN_OK = """#!/bin/sh
echo "Apache Maven 3.9.16 (2bdd9fddda4b155ebf8000e807eb73fd829a51d5)"
echo "Java version: ${JAVA_HOME:-unset}"
exit 0
"""

FAKE_MVN_FAIL = """#!/bin/sh
echo "mvn: JAVA_HOME is not defined correctly" >&2
exit 1
"""

POM_OK = """<project>
  <dependencies><dependency><artifactId>junit-jupiter</artifactId></dependency></dependencies>
  <plugins>
    <plugin><artifactId>jacoco-maven-plugin</artifactId></plugin>
    <plugin><artifactId>pitest-maven</artifactId></plugin>
    <plugin><artifactId>pitest-junit5-plugin</artifactId></plugin>
  </plugins>
</project>
"""


def make_exec(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


class DoctorTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.project = self.tmp / "project"
        (self.project / "configs").mkdir(parents=True)
        (self.project / "examples" / "toy-java").mkdir(parents=True)
        shutil.copy2(ROOT / "configs" / "default.toml", self.project / "configs" / "default.toml")
        (self.project / "examples" / "toy-java" / "pom.xml").write_text(POM_OK, encoding="utf-8")
        self.bin = self.tmp / "bin"
        self.java = make_exec(self.bin / "java", FAKE_JAVA_17)
        self.mvn = make_exec(self.bin / "mvn", FAKE_MVN_OK)
        self.home = self.tmp / "home"
        for marker in ("org/junit/jupiter", "org/jacoco", "org/pitest"):
            d = self.home / ".m2" / "repository" / marker
            d.mkdir(parents=True)
            (d / "artifact.txt").write_text("x", encoding="utf-8")
        self.env = {
            "PATH": str(self.bin) + os.pathsep + "/usr/bin:/bin",
            "HOME": str(self.home),
            "LLM_BASE_URL": "https://api.deepseek.com",
            "LLM_API_KEY": "sk-doctor-secret-12345678",
            "LLM_MODEL": "deepseek-flash",
        }
        self._patches = [
            mock.patch.object(doctor_mod, "PROJECT_ROOT", self.project),
            mock.patch.object(doctor_mod, "_java_candidates", lambda env: [self.java]),
            mock.patch.object(doctor_mod, "_mvn_candidates", lambda env: [self.mvn]),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self._patches):
            patcher.stop()
        self._tmp.cleanup()

    def run_doctor(self, env: dict | None = None, json_output: bool = False):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = run_doctor(env=self.env if env is None else env, json_output=json_output)
        return result, buf.getvalue()

    def status_of(self, result: dict, name: str) -> str:
        return next(c["status"] for c in result["checks"] if c["name"] == name)

    def detail_of(self, result: dict, name: str) -> str:
        return next(c["detail"] for c in result["checks"] if c["name"] == name)

    def check_of(self, result: dict, name: str) -> dict:
        return next(c for c in result["checks"] if c["name"] == name)


class DoctorTests(DoctorTestBase):
    def test_all_checks_pass_with_fake_env(self) -> None:
        result, output = self.run_doctor()
        self.assertTrue(result["ok"])
        self.assertEqual(
            [c["name"] for c in result["checks"]],
            ["python", "java", "maven", "toy_repo", "maven_cache", "config", "llm_env"],
        )
        for check in result["checks"]:
            self.assertEqual(check["status"], "ok", check)
            self.assertEqual(set(check.keys()), {"name", "status", "detail", "hint"})
        self.assertIn("17.0.21.1", self.detail_of(result, "java"))
        self.assertIn("Apache Maven 3.9.16", self.detail_of(result, "maven"))
        self.assertIn("[ok] python:", output)
        self.assertIn("doctor: 7 ok, 0 warn, 0 fail", output)
        # The API key value is never printed or returned.
        self.assertNotIn("sk-doctor-secret-12345678", output)
        self.assertNotIn("sk-doctor-secret-12345678", json.dumps(result))
        self.assertIn("LLM_API_KEY: set", self.detail_of(result, "llm_env"))

    def test_json_output(self) -> None:
        result, output = self.run_doctor(json_output=True)
        parsed = json.loads(output)
        self.assertEqual(parsed["ok"], result["ok"])
        self.assertEqual(len(parsed["checks"]), 7)
        self.assertNotIn("sk-doctor-secret-12345678", output)

    def test_missing_java_fails(self) -> None:
        with mock.patch.object(doctor_mod, "_java_candidates", lambda env: []):
            result, _ = self.run_doctor()
        self.assertFalse(result["ok"])
        self.assertEqual(self.status_of(result, "java"), "fail")
        self.assertTrue(self.check_of(result, "java")["hint"])
        # Maven then runs without JAVA_HOME.
        self.assertEqual(self.status_of(result, "maven"), "ok")

    def test_old_java_fails(self) -> None:
        make_exec(self.java, FAKE_JAVA_11)
        result, _ = self.run_doctor()
        self.assertFalse(result["ok"])
        self.assertEqual(self.status_of(result, "java"), "fail")
        self.assertIn("11.0.2", self.detail_of(result, "java"))

    def test_missing_maven_fails(self) -> None:
        with mock.patch.object(doctor_mod, "_mvn_candidates", lambda env: []):
            result, _ = self.run_doctor()
        self.assertFalse(result["ok"])
        self.assertEqual(self.status_of(result, "maven"), "fail")
        self.assertTrue(self.check_of(result, "maven")["hint"])

    def test_failing_mvn_version_fails(self) -> None:
        make_exec(self.mvn, FAKE_MVN_FAIL)
        result, _ = self.run_doctor()
        self.assertFalse(result["ok"])
        self.assertEqual(self.status_of(result, "maven"), "fail")
        self.assertIn("code 1", self.detail_of(result, "maven"))

    def test_maven_runs_with_java_home(self) -> None:
        result, _ = self.run_doctor()
        self.assertIn("JAVA_HOME=", self.detail_of(result, "maven"))

    def test_toy_repo_missing_plugin_fails(self) -> None:
        (self.project / "examples" / "toy-java" / "pom.xml").write_text(
            "<project><artifactId>pitest-maven</artifactId></project>", encoding="utf-8"
        )
        result, _ = self.run_doctor()
        self.assertFalse(result["ok"])
        self.assertEqual(self.status_of(result, "toy_repo"), "fail")
        self.assertIn("pitest-junit5-plugin", self.detail_of(result, "toy_repo"))
        self.assertIn("jacoco-maven-plugin", self.detail_of(result, "toy_repo"))

    def test_toy_repo_missing_pom_fails(self) -> None:
        (self.project / "examples" / "toy-java" / "pom.xml").unlink()
        result, _ = self.run_doctor()
        self.assertEqual(self.status_of(result, "toy_repo"), "fail")

    def test_maven_cache_missing_warns(self) -> None:
        env = dict(self.env)
        env["HOME"] = str(self.tmp / "empty-home")
        result, _ = self.run_doctor(env=env)
        self.assertTrue(result["ok"])  # warnings do not fail the doctor
        self.assertEqual(self.status_of(result, "maven_cache"), "warn")
        self.assertTrue(self.check_of(result, "maven_cache")["hint"])

    def test_invalid_config_fails(self) -> None:
        (self.project / "configs" / "default.toml").write_text("[agent]\nmax_iters = -1\n", encoding="utf-8")
        result, _ = self.run_doctor()
        self.assertFalse(result["ok"])
        self.assertEqual(self.status_of(result, "config"), "fail")

    def test_missing_config_fails(self) -> None:
        (self.project / "configs" / "default.toml").unlink()
        result, _ = self.run_doctor()
        self.assertEqual(self.status_of(result, "config"), "fail")

    def test_llm_env_missing_warns_and_never_leaks_key(self) -> None:
        env = {"PATH": self.env["PATH"], "HOME": self.env["HOME"], "LLM_API_KEY": "sk-only-key-1234567890"}
        result, output = self.run_doctor(env=env)
        self.assertTrue(result["ok"])
        self.assertEqual(self.status_of(result, "llm_env"), "warn")
        detail = self.detail_of(result, "llm_env")
        self.assertIn("LLM_API_KEY: set", detail)
        self.assertIn("LLM_BASE_URL: not set", detail)
        self.assertIn("LLM_MODEL: not set", detail)
        self.assertNotIn("sk-only-key-1234567890", output)
        self.assertNotIn("sk-only-key-1234567890", json.dumps(result))

    def test_python_check(self) -> None:
        result, _ = self.run_doctor()
        self.assertEqual(self.status_of(result, "python"), "ok")
        self.assertIn(sys.executable, self.detail_of(result, "python"))


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def invoke(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli_mod.main(argv)
            except SystemExit as exc:
                code = int(exc.code) if isinstance(exc.code, int) else 1
        return code, out.getvalue(), err.getvalue()

    def test_parser_run_defaults(self) -> None:
        parser = cli_mod.build_parser()
        args = parser.parse_args(
            ["run", "--repo", "r", "--target", "t.java", "--condition", "m1", "--out", "o"]
        )
        self.assertEqual(args.command, "run")
        self.assertEqual(args.condition, "M1")
        self.assertIsNone(args.max_iters)
        self.assertFalse(args.keep_sandbox)
        args = parser.parse_args(
            ["run", "--repo", "r", "--target", "t.java", "--condition", "B0", "--out", "o", "--hidden-test-glob", "a", "b"]
        )
        self.assertEqual(args.hidden_test_glob, ["a", "b"])

    def test_unknown_condition_is_argparse_error(self) -> None:
        code, out, err = self.invoke(
            ["run", "--repo", "r", "--target", "t.java", "--condition", "B9", "--out", "o"]
        )
        self.assertEqual(code, 2)
        self.assertIn("invalid condition", err)
        self.assertIn("B0, B1, M0, M1", err)

    def test_missing_required_args_is_argparse_error(self) -> None:
        code, _, err = self.invoke(["run", "--repo", "r"])
        self.assertEqual(code, 2)
        self.assertIn("required", err)

    def test_doctor_json_exit_code(self) -> None:
        fake = {"checks": [{"name": "python", "status": "ok", "detail": "x", "hint": ""}], "ok": True}
        with mock.patch.object(cli_mod, "run_doctor", return_value=fake) as mocked:
            code, out, err = self.invoke(["doctor", "--json"])
        self.assertEqual(code, 0)
        mocked.assert_called_once()
        self.assertTrue(mocked.call_args.kwargs["json_output"])
        fake_fail = {"checks": [{"name": "java", "status": "fail", "detail": "x", "hint": "y"}], "ok": False}
        with mock.patch.object(cli_mod, "run_doctor", return_value=fake_fail):
            code, _, _ = self.invoke(["doctor"])
        self.assertEqual(code, 1)

    def test_run_invalid_repo_exits_1(self) -> None:
        code, out, err = self.invoke(
            [
                "run",
                "--repo",
                str(self.tmp / "missing-repo"),
                "--target",
                "T.java",
                "--condition",
                "B0",
                "--out",
                str(self.tmp / "out"),
            ]
        )
        self.assertEqual(code, 1)
        self.assertIn("testgen-agent: error:", err)
        self.assertIn("repository path does not exist", err)
        self.assertEqual(out, "")

    def test_run_out_inside_repo_exits_1(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()
        code, _, err = self.invoke(
            ["run", "--repo", str(repo), "--target", "T.java", "--condition", "B0", "--out", str(repo / "out")]
        )
        self.assertEqual(code, 1)
        self.assertIn("out_dir must not be inside the repository", err)

    def test_run_config_overrides_and_flags(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()
        config_path = self.tmp / "cfg.toml"
        config_path.write_text("[agent]\nmax_iters = 8\n", encoding="utf-8")
        captured: dict = {}

        class FakeRunner:
            def __init__(self, **kwargs):
                captured.update(kwargs)

            def run(self):
                return {
                    "condition": captured["condition"],
                    "target": captured["target"],
                    "status": "ok",
                    "stop_reason": "max_iters",
                    "metrics": {"line_coverage": 50.0, "branch_coverage": 40.0, "mutation_score": 0.5, "mutation_counts": {"killed": 1, "survived": 1, "no_coverage": 0, "timeout": 0, "other": 0}, "test_total": 2, "test_passed": 2, "test_failed": 0, "test_errors": 0, "test_skipped": 0},
                    "budget": {"tokens_used": 10, "model_calls": 1, "tool_calls": 1, "elapsed_s": 0.5},
                    "error": None,
                }

        out_dir = self.tmp / "out"
        argv = [
            "run",
            "--repo",
            str(repo),
            "--target",
            "T.java",
            "--condition",
            "b1",
            "--out",
            str(out_dir),
            "--config",
            str(config_path),
            "--max-iters",
            "3",
            "--token-budget",
            "1234",
            "--timeout-seconds",
            "45",
            "--no-improve-limit",
            "4",
            "--holdout-fraction",
            "0.25",
            "--split-seed",
            "9",
            "--hidden-test-glob",
            "**/*A.java",
            "**/*B.java",
            "--llm-mode",
            "fake",
            "--fake-llm-script",
            "scripts/fake.json",
            "--model",
            "demo-model",
            "--keep-sandbox",
        ]
        with mock.patch.object(cli_mod, "AgentRunner", FakeRunner):
            code, out, err = self.invoke(argv)
        self.assertEqual(code, 0, err)
        self.assertEqual(captured["condition"], "B1")
        self.assertEqual(captured["target"], "T.java")
        self.assertTrue(captured["keep_sandbox"])
        self.assertEqual(captured["fake_script_path"], "scripts/fake.json")
        self.assertEqual(captured["model_override"], "demo-model")
        cfg = captured["config"]
        self.assertEqual(cfg["agent"]["max_iters"], 3)
        self.assertEqual(cfg["agent"]["token_budget"], 1234)
        self.assertEqual(cfg["agent"]["timeout_seconds"], 45.0)
        self.assertEqual(cfg["agent"]["no_improve_limit"], 4)
        self.assertEqual(cfg["evaluation"]["holdout_fraction"], 0.25)
        self.assertEqual(cfg["evaluation"]["split_seed"], 9)
        self.assertEqual(cfg["evaluation"]["hidden_test_globs"], ["**/*A.java", "**/*B.java"])
        self.assertEqual(cfg["llm"]["mode"], "fake")
        for needle in ("condition: B1", "stop_reason: max_iters", "line_coverage: 50.0%", "mutation_score: 0.500", "report:"):
            self.assertIn(needle, out)
        self.assertEqual(err, "")

    def test_run_uses_config_file_values_without_flags(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()
        config_path = self.tmp / "cfg.toml"
        config_path.write_text("[agent]\nmax_iters = 8\n", encoding="utf-8")
        captured: dict = {}

        class FakeRunner:
            def __init__(self, **kwargs):
                captured.update(kwargs)

            def run(self):
                return {"condition": "B0", "target": "T.java", "status": "ok", "stop_reason": "b0_completed", "metrics": {}, "budget": {}, "error": None}

        with mock.patch.object(cli_mod, "AgentRunner", FakeRunner):
            code, _, _ = self.invoke(
                ["run", "--repo", str(repo), "--target", "T.java", "--condition", "B0", "--out", str(self.tmp / "o"), "--config", str(config_path)]
            )
        self.assertEqual(code, 0)
        self.assertEqual(captured["config"]["agent"]["max_iters"], 8)

    def test_fake_script_without_llm_mode_implies_fake(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()
        captured: dict = {}

        class FakeRunner:
            def __init__(self, **kwargs):
                captured.update(kwargs)

            def run(self):
                return {"condition": "B1", "target": "T.java", "status": "ok", "stop_reason": "max_iters", "metrics": {}, "budget": {}, "error": None}

        with mock.patch.object(cli_mod, "AgentRunner", FakeRunner):
            code, _, _ = self.invoke(
                ["run", "--repo", str(repo), "--target", "T.java", "--condition", "B1", "--out", str(self.tmp / "o"), "--fake-llm-script", "s.json"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(captured["config"]["llm"]["mode"], "fake")

    def test_run_error_report_exits_1(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()

        class FakeRunner:
            def __init__(self, **kwargs):
                pass

            def run(self):
                return {
                    "condition": "B1",
                    "target": "T.java",
                    "status": "error",
                    "stop_reason": "llm_error",
                    "error": "LLM API mode is missing LLM_API_KEY",
                    "metrics": {},
                    "budget": {},
                }

        with mock.patch.object(cli_mod, "AgentRunner", FakeRunner):
            code, out, err = self.invoke(
                ["run", "--repo", str(repo), "--target", "T.java", "--condition", "B1", "--out", str(self.tmp / "o")]
            )
        self.assertEqual(code, 1)
        self.assertIn("stop_reason: llm_error", out)
        self.assertIn("LLM_API_KEY", err)

    def test_report_command_and_html(self) -> None:
        run_dir = self.tmp / "run"
        report = {"schema_version": "f1.0", "run_id": "r", "condition": "B1", "target": "T.java", "status": "ok", "stop_reason": "max_iters", "rounds": [], "metrics": {}, "artifacts": {}}
        write_report(run_dir, report)
        code, out, err = self.invoke(["report", "--run", str(run_dir)])
        self.assertEqual(code, 0)
        self.assertIn("report:", out)
        self.assertFalse((run_dir / "report.html").exists())
        code, out, err = self.invoke(["report", "--run", str(run_dir), "--html"])
        self.assertEqual(code, 0)
        self.assertIn("html:", out)
        self.assertIn(str(run_dir / "report.html"), out)
        self.assertTrue((run_dir / "report.html").is_file())
        self.assertIn("testgen-agent report", (run_dir / "report.html").read_text(encoding="utf-8"))

    def test_report_missing_run_exits_1(self) -> None:
        code, _, err = self.invoke(["report", "--run", str(self.tmp / "nope")])
        self.assertEqual(code, 1)
        self.assertIn("report not found", err)

    def test_batch_command_wires_overrides(self) -> None:
        captured: dict = {}

        def fake_batch(manifest_path, out_dir, cli_overrides=None, env=None):
            captured.update({"manifest": manifest_path, "out": out_dir, "overrides": cli_overrides})
            return {"runs": [], "totals": {"runs": 1, "ok": 1, "error": 0}}

        with mock.patch.object(cli_mod, "run_batch", side_effect=fake_batch):
            code, _, _ = self.invoke(
                [
                    "batch",
                    "--manifest",
                    "m.yaml",
                    "--out",
                    "o",
                    "--config",
                    "c.toml",
                    "--llm-mode",
                    "fake",
                    "--fake-llm-script",
                    "s.json",
                    "--max-iters",
                    "2",
                    "--token-budget",
                    "100",
                    "--timeout-seconds",
                    "30",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(captured["manifest"], "m.yaml")
        self.assertEqual(captured["out"], "o")
        self.assertEqual(
            captured["overrides"],
            {
                "config_path": "c.toml",
                "llm_mode": "fake",
                "fake_llm_script": "s.json",
                "max_iters": 2,
                "token_budget": 100,
                "timeout_seconds": 30.0,
            },
        )
        with mock.patch.object(cli_mod, "run_batch", return_value={"runs": [], "totals": {"runs": 2, "ok": 1, "error": 1}}):
            code, _, _ = self.invoke(["batch", "--manifest", "m.yaml", "--out", "o"])
        self.assertEqual(code, 1)

    def test_batch_missing_manifest_exits_1(self) -> None:
        code, _, err = self.invoke(["batch", "--manifest", str(self.tmp / "nope.yaml"), "--out", str(self.tmp / "out")])
        self.assertEqual(code, 1)
        self.assertIn("manifest file not found", err)


if __name__ == "__main__":
    unittest.main()
