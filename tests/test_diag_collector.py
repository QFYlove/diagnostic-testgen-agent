"""Integration tests for differential evidence collection via the sample adapter.

Every evidence record is produced by really executing the original and mutant
modules in isolated subprocesses (``PythonPureFunctionSampleAdapter``), then
classified with the pure ``rules`` module. No network, no model, stdlib only.
All temporary directories are created through ``helpers.temp_dir`` (cleaned up
on test teardown), and timings are bounded by short subprocess timeouts.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402

from testgen_agent.diagnosis import collector, pipeline, rules  # noqa: E402
from testgen_agent.diagnosis.python_sample import PythonPureFunctionSampleAdapter  # noqa: E402

FIXTURE_FEE = helpers.repo_root() / "examples" / "diag-fee"

FEE_ORIGINAL = (
    "def fee(amount):\n"
    "    if amount <= 0:\n"
    "        return 0\n"
    "    if amount >= 100:\n"
    "        return 0\n"
    "    return 10\n"
)
FEE_MUTANT = FEE_ORIGINAL.replace("amount >= 100", "amount > 100")


class FeeFixtureCollectorTests(unittest.TestCase):
    """Run tests A-F through collector + adapter + rules on the real fee fixture."""

    @classmethod
    def setUpClass(cls) -> None:
        manifest = pipeline.load_fixture(FIXTURE_FEE)
        adapter = PythonPureFunctionSampleAdapter(timeout_s=10.0)
        cls.records: dict[tuple[str, str], dict] = {}
        cls.classifications: dict[tuple[str, str], dict] = {}
        for sample in manifest["samples"]:
            for test in sample["tests"]:
                record = collector.collect_evidence(
                    sample, test, FIXTURE_FEE, adapter, "unit-collector", 1
                )
                cls.records[(sample["id"], test["id"])] = record
                cls.classifications[(sample["id"], test["id"])] = rules.classify(record)

    def test_record_metadata_is_complete(self) -> None:
        self.assertEqual(
            set(self.records),
            {
                ("fee", "A"),
                ("fee", "B"),
                ("fee", "C"),
                ("fee", "E"),
                ("fee", "F"),
                ("fee_masked", "D"),
            },
        )
        for key, record in self.records.items():
            with self.subTest(key=key):
                self.assertEqual(record["schema"], "diag-evidence/1")
                self.assertEqual(record["run_id"], "unit-collector")
                self.assertEqual(record["round"], 1)
                self.assertIsInstance(record["stable"], bool)
                self.assertIsInstance(record["duration_ms"], (int, float))
                self.assertGreater(record["duration_ms"], 0)
                self.assertIsInstance(record["reason"], str)
                self.assertIn("alignment", record)
                self.assertIn("original_test_passed", record)
                self.assertIn("mutant_test_passed", record)
                self.assertIn("comparison_results", record)
                self.assertIn("observable_results", record)
                self.assertNotIn("/Users/", json.dumps(record, ensure_ascii=False))

    def test_rule_a_same_comparison_same_return(self) -> None:
        ev = self.records[("fee", "A")]
        cls = self.classifications[("fee", "A")]
        self.assertEqual(cls["rule"], "A")
        self.assertEqual(cls["status"], "DIAGNOSED")
        self.assertEqual(cls["diagnosis"], "INPUT_DOES_NOT_TRIGGER_DIFFERENCE")
        self.assertEqual(ev["comparison_results"]["original"], [True])
        self.assertEqual(ev["comparison_results"]["mutant"], [True])
        self.assertFalse(ev["comparison_results"]["differ"])
        self.assertEqual(
            ev["observable_results"]["original"], [{"outcome": "return", "return_value": 0}]
        )
        self.assertEqual(
            ev["observable_results"]["mutant"], [{"outcome": "return", "return_value": 0}]
        )
        self.assertFalse(ev["observable_results"]["differ"])
        self.assertEqual(ev["alignment"], "aligned")
        self.assertEqual(ev["evidence_status"], "ok")
        self.assertTrue(ev["original_test_passed"])
        self.assertTrue(ev["mutant_test_passed"])
        self.assertTrue(ev["stable"])
        # The probe really recorded fee(120)'s operands against the threshold.
        probe = ev["versions"]["original"]["calls"][0]["probes"][0]
        self.assertEqual((probe["left"], probe["right"]), (120, 100))
        self.assertEqual(probe["op"], "GtE")
        self.assertIs(probe["result"], True)

    def test_rule_b_comparison_and_return_differ_but_test_passes(self) -> None:
        ev = self.records[("fee", "B")]
        cls = self.classifications[("fee", "B")]
        self.assertEqual(cls["rule"], "B")
        self.assertEqual(cls["status"], "DIAGNOSED")
        self.assertEqual(cls["diagnosis"], "COMPARISON_AND_OBSERVABLE_DIFFER")
        self.assertEqual(ev["comparison_results"]["original"], [True])
        self.assertEqual(ev["comparison_results"]["mutant"], [False])
        self.assertTrue(ev["comparison_results"]["differ"])
        self.assertEqual(
            ev["observable_results"]["original"], [{"outcome": "return", "return_value": 0}]
        )
        self.assertEqual(
            ev["observable_results"]["mutant"], [{"outcome": "return", "return_value": 10}]
        )
        self.assertTrue(ev["observable_results"]["differ"])
        self.assertTrue(ev["original_test_passed"])
        self.assertTrue(ev["mutant_test_passed"])
        self.assertEqual(ev["alignment"], "aligned")
        self.assertEqual(ev["evidence_status"], "ok")

    def test_rule_c_called_but_target_expression_not_reached(self) -> None:
        ev = self.records[("fee", "C")]
        cls = self.classifications[("fee", "C")]
        self.assertEqual(cls["rule"], "C")
        self.assertEqual(cls["status"], "DIAGNOSED")
        self.assertEqual(cls["diagnosis"], "TARGET_EXPRESSION_NOT_REACHED")
        for name in ("original", "mutant"):
            block = ev["versions"][name]
            self.assertTrue(block["called"])
            self.assertFalse(block["reached"])
            self.assertEqual(block["probe_count"], 0)
            self.assertEqual(len(block["calls"]), 1)
            self.assertEqual(block["calls"][0]["args"], [0])
            self.assertEqual(block["calls"][0]["probes"], [])
            self.assertEqual(
                block["calls"][0]["outcome"], {"outcome": "return", "return_value": 0}
            )
        self.assertEqual(ev["alignment"], "aligned")
        self.assertEqual(ev["evidence_status"], "ok")
        self.assertTrue(ev["original_test_passed"])
        self.assertTrue(ev["mutant_test_passed"])

    def test_rule_d_comparison_differs_but_return_is_identical(self) -> None:
        ev = self.records[("fee_masked", "D")]
        cls = self.classifications[("fee_masked", "D")]
        self.assertEqual(cls["rule"], "D")
        self.assertEqual(cls["status"], "UNKNOWN")
        self.assertEqual(cls["diagnosis"], "OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE")
        self.assertFalse(cls["survivor_feedback"])
        self.assertEqual(cls["equivalent"], "NOT_DETERMINED")
        self.assertEqual(ev["comparison_results"]["original"], [True])
        self.assertEqual(ev["comparison_results"]["mutant"], [False])
        self.assertTrue(ev["comparison_results"]["differ"])
        self.assertEqual(
            ev["observable_results"]["original"], [{"outcome": "return", "return_value": 0}]
        )
        self.assertEqual(
            ev["observable_results"]["mutant"], [{"outcome": "return", "return_value": 0}]
        )
        self.assertFalse(ev["observable_results"]["differ"])
        self.assertTrue(ev["original_test_passed"])
        self.assertTrue(ev["mutant_test_passed"])
        self.assertEqual(ev["alignment"], "aligned")

    def test_rule_e_target_never_called_is_unknown_insufficient(self) -> None:
        ev = self.records[("fee", "E")]
        cls = self.classifications[("fee", "E")]
        self.assertEqual(cls["rule"], "E")
        self.assertEqual(cls["status"], "UNKNOWN")
        self.assertEqual(cls["diagnosis"], "NO_TARGET_CALL")
        self.assertFalse(cls["survivor_feedback"])
        self.assertFalse(ev["versions"]["original"]["called"])
        self.assertFalse(ev["versions"]["mutant"]["called"])
        self.assertEqual(ev["versions"]["original"]["calls"], [])
        self.assertEqual(ev["versions"]["mutant"]["calls"], [])
        self.assertEqual(ev["alignment"], "no_target_call")
        self.assertNotEqual(ev["evidence_status"], "ok")
        self.assertEqual(ev["evidence_status"], "insufficient")
        self.assertTrue(ev["original_test_passed"])
        self.assertTrue(ev["mutant_test_passed"])

    def test_rule_f_detected_with_assertion_error(self) -> None:
        ev = self.records[("fee", "F")]
        cls = self.classifications[("fee", "F")]
        self.assertEqual(cls["rule"], "F")
        self.assertEqual(cls["status"], "DETECTED")
        self.assertEqual(cls["diagnosis"], "DETECTED")
        self.assertFalse(cls["survivor_feedback"])
        self.assertTrue(ev["original_test_passed"])
        self.assertFalse(ev["mutant_test_passed"])
        self.assertEqual(ev["mutant_test_failure"]["type"], "AssertionError")
        self.assertIsInstance(ev["mutant_test_failure"]["message"], str)
        self.assertEqual(ev["evidence_status"], "ok")
        self.assertEqual(ev["alignment"], "aligned")


class EdgeFixtureCollectorTests(unittest.TestCase):
    """Collector edge cases built in temp dirs: unstable, timeout, misaligned, probe missing."""

    @staticmethod
    def _write_case(
        root: Path,
        module: str,
        original: str,
        mutant: str,
        test_src: str,
        *,
        function: str,
        line: int,
        op_orig: str = ">=",
        op_mut: str = ">",
    ) -> tuple[Path, dict, dict]:
        fixture = root / "fixture"
        helpers.write_text(fixture / "original" / f"{module}.py", original)
        helpers.write_text(fixture / "mutant" / f"{module}.py", mutant)
        test_rel = "tests/test_case.py"
        helpers.write_text(fixture / test_rel, test_src)
        sample = {
            "id": "sample",
            "module": module,
            "function": function,
            "original": f"original/{module}.py",
            "mutant": f"mutant/{module}.py",
            "mutation": {
                "id": "m-1",
                "file": f"{module}.py",
                "line": line,
                "operator_original": op_orig,
                "operator_mutated": op_mut,
            },
            "tests": [],
            "patches": [],
        }
        test = {"id": "T", "file": test_rel, "name": "test_case"}
        return fixture, sample, test

    def _collect(self, fixture: Path, sample: dict, test: dict, timeout_s: float = 10.0) -> dict:
        adapter = PythonPureFunctionSampleAdapter(timeout_s=timeout_s)
        return collector.collect_evidence(sample, test, fixture, adapter, "unit-edge", 1)

    def _assert_no_abs_paths(self, record: dict, tmp: Path) -> None:
        payload = json.dumps(record, ensure_ascii=False)
        self.assertNotIn(str(tmp), payload)
        self.assertNotIn("/Users/", payload)
        self.assertNotIn("/private/var/", payload)
        self.assertNotIn("/var/folders/", payload)
        self.assertNotIn("/tmp/", payload)

    def test_unstable_replay_is_unknown_e(self) -> None:
        tmp = helpers.temp_dir(self)
        state_dir = tmp / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        counter_file = state_dir / "counter.txt"
        lines = [
            "from pathlib import Path",
            "",
            f"_STATE = Path({str(counter_file)!r})",
            "",
            "",
            "def flaky(x):",
            "    n = int(_STATE.read_text()) if _STATE.exists() else 0",
            "    _STATE.write_text(str(n + 1))",
            "    if x >= 10:",
            "        return n + 10",
            "    return n",
        ]
        original = "\n".join(lines) + "\n"
        mutant = original.replace("x >= 10", "x > 10")
        line = lines.index("    if x >= 10:") + 1
        test_src = (
            "from flaky_mod import flaky\n"
            "\n"
            "\n"
            "def test_case():\n"
            "    assert flaky(5) >= 0\n"
        )
        fixture, sample, test = self._write_case(
            tmp, "flaky_mod", original, mutant, test_src, function="flaky", line=line
        )
        ev = self._collect(fixture, sample, test)
        # The module-level counter is persisted in a file, so the two
        # instrumented subprocess replays return different values (0, then 1).
        self.assertFalse(ev["stable"])
        self.assertIn("unstable_replay", ev["reasons"])
        self.assertEqual(ev["evidence_status"], "insufficient")
        self.assertTrue(ev["original_test_passed"])
        self.assertTrue(ev["mutant_test_passed"])
        self.assertGreaterEqual(int(counter_file.read_text(encoding="utf-8").strip()), 2)
        cls = rules.classify(ev)
        self.assertEqual(cls["rule"], "E")
        self.assertEqual(cls["status"], "UNKNOWN")
        self.assertEqual(cls["diagnosis"], "UNSTABLE_REPLAY")
        self.assertIn("unstable_replay", cls["reason"])
        self.assertFalse(cls["survivor_feedback"])
        self.assertEqual(cls["equivalent"], "NOT_DETERMINED")
        self._assert_no_abs_paths(ev, tmp)

    def test_timeout_is_execution_error_e(self) -> None:
        tmp = helpers.temp_dir(self)
        lines = [
            "def spin(x):",
            "    if x >= 10:",
            "        return 1",
            "    return 0",
        ]
        original = "\n".join(lines) + "\n"
        mutant = original.replace("x >= 10", "x > 10")
        test_src = (
            "from spin_mod import spin\n"
            "\n"
            "\n"
            "def test_case():\n"
            "    spin(1)\n"
            "    while True:\n"
            "        pass\n"
        )
        fixture, sample, test = self._write_case(
            tmp, "spin_mod", original, mutant, test_src, function="spin", line=2
        )
        ev = self._collect(fixture, sample, test, timeout_s=0.3)
        self.assertEqual(ev["evidence_status"], "timeout")
        self.assertEqual(ev["versions"]["original"]["status"], "timeout")
        self.assertEqual(ev["versions"]["mutant"]["status"], "timeout")
        self.assertIn("timeout", ev["reason"])
        self.assertTrue(any("timeout" in reason for reason in ev["reasons"]))
        cls = rules.classify(ev)
        self.assertEqual(cls["rule"], "E")
        self.assertEqual(cls["status"], "EXECUTION_ERROR")
        self.assertEqual(cls["diagnosis"], "EXECUTION_TIMEOUT")
        self.assertIn("timeout", cls["reason"])
        self.assertFalse(cls["evidence_sufficient"])
        self.assertFalse(cls["survivor_feedback"])
        self._assert_no_abs_paths(ev, tmp)

    def test_call_count_mismatch_is_unknown_e(self) -> None:
        tmp = helpers.temp_dir(self)
        test_src = (
            "from fee import fee\n"
            "\n"
            "\n"
            "def test_case():\n"
            "    n = 1 if fee(100) == 0 else 2\n"
            "    for _ in range(n):\n"
            "        fee(100)\n"
        )
        fixture, sample, test = self._write_case(
            tmp, "fee", FEE_ORIGINAL, FEE_MUTANT, test_src, function="fee", line=4
        )
        ev = self._collect(fixture, sample, test)
        # Original: 1 probe call in the condition + 1 loop call = 2.
        # Mutant:   1 probe call in the condition + 2 loop calls = 3.
        self.assertEqual(ev["alignment"], "call_count_mismatch")
        self.assertIn("alignment_call_count_mismatch", ev["reasons"])
        self.assertEqual(ev["evidence_status"], "insufficient")
        self.assertEqual(len(ev["versions"]["original"]["calls"]), 2)
        self.assertEqual(len(ev["versions"]["mutant"]["calls"]), 3)
        self.assertTrue(ev["original_test_passed"])
        self.assertTrue(ev["mutant_test_passed"])
        cls = rules.classify(ev)
        self.assertEqual(cls["rule"], "E")
        self.assertEqual(cls["status"], "UNKNOWN")
        self.assertEqual(cls["diagnosis"], "CALL_COUNT_MISMATCH")
        self.assertFalse(cls["survivor_feedback"])
        self._assert_no_abs_paths(ev, tmp)

    def test_probe_missing_is_unknown_e(self) -> None:
        tmp = helpers.temp_dir(self)
        test_src = "from fee import fee\n\n\ndef test_case():\n    assert fee(120) == 0\n"
        # The mutation metadata claims operator ">" on original line 4, but the
        # original source has ">=" there, so the original probe cannot be placed.
        fixture, sample, test = self._write_case(
            tmp,
            "fee",
            FEE_ORIGINAL,
            FEE_MUTANT,
            test_src,
            function="fee",
            line=4,
            op_orig=">",
            op_mut=">",
        )
        ev = self._collect(fixture, sample, test)
        self.assertEqual(ev["versions"]["original"]["instrument_status"], "probe_missing")
        self.assertEqual(ev["versions"]["mutant"]["instrument_status"], "ok")
        self.assertEqual(ev["versions"]["original"]["status"], "unsupported")
        self.assertEqual(ev["evidence_status"], "unsupported")
        self.assertEqual(ev["alignment"], "unsupported")
        self.assertTrue(ev["original_test_passed"])
        self.assertTrue(ev["mutant_test_passed"])
        cls = rules.classify(ev)
        self.assertEqual(cls["rule"], "E")
        self.assertEqual(cls["status"], "UNKNOWN")
        self.assertEqual(cls["diagnosis"], "PROBE_MISSING")
        self.assertFalse(cls["survivor_feedback"])
        self._assert_no_abs_paths(ev, tmp)


if __name__ == "__main__":
    unittest.main()
