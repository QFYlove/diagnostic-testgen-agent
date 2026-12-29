"""CLI tests for the offline ``diagnose`` subcommand (real subprocesses, no network).

Uses ``helpers.run_cli`` (``sys.executable -m testgen_agent`` with
``PYTHONPATH=src`` and LLM_* env vars stripped), exactly like ``test_cli.py``.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402

FIXTURE_FEE_REL = "examples/diag-fee"
FIXTURE_REG_REL = "examples/diag-regression"

# (test_id, expected stdout columns: test_id sample_id rule status diagnosis)
EXPECTED_FEE_ROWS = [
    ("A", ["A", "fee", "A", "DIAGNOSED", "INPUT_DOES_NOT_TRIGGER_DIFFERENCE"]),
    ("B", ["B", "fee", "B", "DIAGNOSED", "COMPARISON_AND_OBSERVABLE_DIFFER"]),
    ("C", ["C", "fee", "C", "DIAGNOSED", "TARGET_EXPRESSION_NOT_REACHED"]),
    ("D", ["D", "fee_masked", "D", "UNKNOWN", "OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE"]),
    ("E", ["E", "fee", "E", "UNKNOWN", "NO_TARGET_CALL"]),
    ("F", ["F", "fee", "F", "DETECTED", "DETECTED"]),
]


class DiagnoseCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = helpers.temp_dir(self)

    def test_diagnose_fee_fixture_relative_path(self) -> None:
        out = self.tmp / "out"
        result = helpers.run_cli(
            ["diagnose", "--fixture", FIXTURE_FEE_REL, "--out", str(out)], timeout=180
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("diagnosis.json", "diagnosis.md", "evidence.jsonl", "patches.json"):
            self.assertTrue((out / name).is_file(), name)
        self.assertTrue((out / "patched_tests").is_dir())
        self.assertIn("patches: 2 detected 2", result.stdout)

        rows: dict[str, list[str]] = {}
        for line in result.stdout.splitlines():
            parts = line.split()
            if parts and parts[0] in {"A", "B", "C", "D", "E", "F"} and len(parts) >= 5:
                rows[parts[0]] = parts
        self.assertEqual(set(rows), {"A", "B", "C", "D", "E", "F"})
        for test_id, expected in EXPECTED_FEE_ROWS:
            with self.subTest(test_id=test_id):
                self.assertEqual(rows[test_id], expected)

        doc = helpers.read_json(out / "diagnosis.json")
        self.assertEqual(doc["run_id"], "diag-diag-fee-r1")
        self.assertEqual(doc["round"], 1)
        by_test = {entry["test_id"]: entry for entry in doc["results"]}
        for test_id, expected in EXPECTED_FEE_ROWS:
            with self.subTest(test_id=test_id):
                entry = by_test[test_id]
                self.assertEqual(entry["rule"], expected[2])
                self.assertEqual(entry["status"], expected[3])
                self.assertEqual(entry["diagnosis"], expected[4])
        self.assertEqual(len(helpers.read_jsonl(out / "evidence.jsonl")), 8)

    def test_help_lists_diagnose_and_existing_commands(self) -> None:
        result = helpers.run_cli(["--help"], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        for command in ("doctor", "run", "batch", "report", "diagnose"):
            self.assertIn(command, result.stdout)

    def test_diagnose_help_lists_options(self) -> None:
        result = helpers.run_cli(["diagnose", "--help"], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        for option in ("--fixture", "--out", "--run-id", "--round", "--timeout-seconds"):
            self.assertIn(option, result.stdout)

    def test_missing_fixture_exits_1_with_error_in_stderr(self) -> None:
        out = self.tmp / "out"
        result = helpers.run_cli(
            ["diagnose", "--fixture", str(self.tmp / "missing-fixture"), "--out", str(out)],
            timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("error", result.stderr.lower())
        self.assertIn("fixture not found", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(out.exists())

    def test_run_id_and_round_overrides(self) -> None:
        out2 = self.tmp / "out-reg"
        result = helpers.run_cli(
            [
                "diagnose",
                "--fixture",
                FIXTURE_REG_REL,
                "--out",
                str(out2),
                "--run-id",
                "x",
                "--round",
                "2",
            ],
            timeout=180,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        doc = helpers.read_json(out2 / "diagnosis.json")
        self.assertEqual(doc["run_id"], "x")
        self.assertEqual(doc["round"], 2)
        self.assertEqual(doc["fixture_id"], "diag-regression")
        self.assertEqual(
            {entry["test_id"]: entry["rule"] for entry in doc["results"]},
            {"A": "A", "B": "B", "C": "C", "F": "F"},
        )
        records = helpers.read_jsonl(out2 / "evidence.jsonl")
        self.assertEqual(len(records), 4)
        for record in records:
            self.assertEqual(record["run_id"], "x")
            self.assertEqual(record["round"], 2)

    def test_unknown_option_exits_2(self) -> None:
        out = self.tmp / "out"
        result = helpers.run_cli(
            ["diagnose", "--fixture", FIXTURE_FEE_REL, "--out", str(out), "--unknown-option"],
            timeout=60,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("unrecognized arguments", result.stderr)
        self.assertFalse(out.exists())

    def test_missing_out_exits_2(self) -> None:
        result = helpers.run_cli(["diagnose", "--fixture", FIXTURE_FEE_REL], timeout=60)
        self.assertEqual(result.returncode, 2)
        self.assertIn("required", result.stderr)

    def test_invalid_timeout_and_round_exit_1(self) -> None:
        out = self.tmp / "out-timeout"
        result = helpers.run_cli(
            ["diagnose", "--fixture", FIXTURE_REG_REL, "--out", str(out), "--timeout-seconds", "0"],
            timeout=60,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("error", result.stderr.lower())
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(out.exists())

        out_round = self.tmp / "out-round"
        result_round = helpers.run_cli(
            ["diagnose", "--fixture", FIXTURE_REG_REL, "--out", str(out_round), "--round", "-1"],
            timeout=60,
        )
        self.assertEqual(result_round.returncode, 1)
        self.assertIn("error", result_round.stderr.lower())
        self.assertNotIn("Traceback", result_round.stderr)
        self.assertFalse(out_round.exists())


if __name__ == "__main__":
    unittest.main()
