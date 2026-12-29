"""Tests for the minimal Python pure-function sample adapter and subprocess runner."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402

from testgen_agent.diagnosis import instrument  # noqa: E402
from testgen_agent.diagnosis.python_sample import PythonPureFunctionSampleAdapter  # noqa: E402

MODULE_SOURCE = "def fee(amount):\n    if amount <= 0:\n        return 0\n    if amount >= 100:\n        return 0\n    return 10\n"


class AdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = helpers.temp_dir(self)
        self.test_file = helpers.write_text(
            self.tmp / "test_fixture_test.py",
            "from fee import fee\n\n\ndef test_case():\n    assert fee(100) >= 0\n",
        )
        self.work = self.tmp / "work"

    def test_instrumented_run_records_call_and_probe(self) -> None:
        adapter = PythonPureFunctionSampleAdapter(timeout_s=10.0)
        inst = instrument.instrument_source(MODULE_SOURCE, 4, ">=", file_label="fee.py")
        self.assertEqual(inst.status, "ok", inst.reason)
        result = adapter.run(
            "original",
            "fee",
            "fee",
            inst.source,
            self.test_file,
            "test_case",
            self.work,
            instrumented=True,
        )
        self.assertEqual(result["status"], "ok", result["reason"])
        payload = result["result"]
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["instrumented"])
        self.assertTrue(payload["test"]["passed"])
        self.assertEqual(payload["probe_count"], 1)
        call = payload["calls"][0]
        self.assertEqual(call["version"], "original")
        self.assertEqual(call["args"], [100])
        self.assertEqual(call["outcome"], {"outcome": "return", "return_value": 0})
        probe = call["probes"][0]
        self.assertEqual(probe["op"], "GtE")
        self.assertEqual(probe["left"], 100)
        self.assertEqual(probe["right"], 100)
        self.assertIs(probe["result"], True)
        self.assertEqual(payload["runtime_issues"], [])
        self.assertNotIn(str(self.tmp), json.dumps(payload))

    def test_no_probe_run_has_no_calls(self) -> None:
        adapter = PythonPureFunctionSampleAdapter(timeout_s=10.0)
        result = adapter.run(
            "mutant",
            "fee",
            "fee",
            MODULE_SOURCE.replace("amount >= 100", "amount > 100"),
            self.test_file,
            "test_case",
            self.work,
            instrumented=False,
        )
        self.assertEqual(result["status"], "ok", result["reason"])
        payload = result["result"]
        self.assertFalse(payload["instrumented"])
        self.assertTrue(payload["test"]["passed"])
        self.assertEqual(payload["calls"], [])
        self.assertEqual(payload["probe_count"], 0)

    def test_failing_test_is_ok_outcome_not_error(self) -> None:
        test_file = helpers.write_text(
            self.tmp / "test_failing.py",
            "from fee import fee\n\n\ndef test_case():\n    assert fee(100) == 0\n",
        )
        adapter = PythonPureFunctionSampleAdapter(timeout_s=10.0)
        result = adapter.run(
            "mutant",
            "fee",
            "fee",
            MODULE_SOURCE.replace("amount >= 100", "amount > 100"),
            test_file,
            "test_case",
            self.work,
            instrumented=False,
        )
        self.assertEqual(result["status"], "ok", result["reason"])
        payload = result["result"]
        self.assertFalse(payload["test"]["passed"])
        self.assertEqual(payload["test"]["error_type"], "AssertionError")

    def test_import_error_reports_error_status(self) -> None:
        adapter = PythonPureFunctionSampleAdapter(timeout_s=10.0)
        result = adapter.run(
            "original",
            "fee",
            "fee",
            "def fee(:\n",
            self.test_file,
            "test_case",
            self.work,
            instrumented=True,
        )
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["result"])
        self.assertIn("runner exited with code 1", result["reason"])
        self.assertNotIn(str(self.tmp), result["reason"])

    def test_timeout_reports_timeout_status(self) -> None:
        slow_source = "def slow(x):\n    total = 0\n    while True:\n        total += 1\n    return x\n"
        test_file = helpers.write_text(
            self.tmp / "test_slow.py",
            "from slow_mod import slow\n\n\ndef test_case():\n    slow(1)\n",
        )
        adapter = PythonPureFunctionSampleAdapter(timeout_s=0.4)
        result = adapter.run(
            "original",
            "slow_mod",
            "slow",
            slow_source,
            test_file,
            "test_case",
            self.work,
            instrumented=False,
        )
        self.assertEqual(result["status"], "timeout")
        self.assertIn("subprocess timeout after 0.4 s", result["reason"])
        self.assertIsNone(result["result"])

    def test_adapter_is_not_a_registered_backend(self) -> None:
        from testgen_agent.backends import SUPPORTED_LANGUAGES, get_backend
        from testgen_agent.errors import BackendError

        self.assertEqual(PythonPureFunctionSampleAdapter.language, "python")
        self.assertNotIn("python", SUPPORTED_LANGUAGES)
        with self.assertRaises(BackendError):
            get_backend("python")


if __name__ == "__main__":
    unittest.main()
