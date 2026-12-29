"""End-to-end tests for the offline diagnosis pipeline and CLI."""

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
FIXTURE_REG = helpers.repo_root() / "examples" / "diag-regression"

EVIDENCE_KEYS = {
    "schema",
    "run_id",
    "round",
    "mutant",
    "target",
    "test",
    "versions",
    "comparison_results",
    "observable_results",
    "original_test_passed",
    "mutant_test_passed",
    "mutant_test_failure",
    "stable",
    "alignment",
    "evidence_status",
    "duration_ms",
    "reasons",
    "reason",
}
VERSION_KEYS = {
    "version",
    "status",
    "instrument_status",
    "site",
    "called",
    "reached",
    "calls",
    "probe_count",
    "test_passed",
    "test_outcome",
    "test_passed_plain",
    "test_outcome_plain",
    "stable",
    "duration_ms",
    "reasons",
}


class FeeFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_holder = None
        import tempfile

        cls._tmp_holder = tempfile.TemporaryDirectory(prefix="diag-pipeline-test-")
        cls.out = Path(cls._tmp_holder.name) / "out"
        cls.diagnosis = pipeline.run_diagnosis(
            FIXTURE_FEE, cls.out, run_id="unit-fee", round_no=2, timeout_s=10.0
        )
        cls.evidence_records = helpers.read_jsonl(cls.out / "evidence.jsonl")
        cls.regular = [r for r in cls.evidence_records if "patch_id" not in r]
        cls.patched = [r for r in cls.evidence_records if "patch_id" in r]

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._tmp_holder is not None:
            cls._tmp_holder.cleanup()

    def result_map(self) -> dict:
        return {(r["sample_id"], r["test_id"]): r for r in self.diagnosis["results"]}

    def evidence_map(self) -> dict:
        return {(r["target"]["function"], r["test"]["id"]): r for r in self.regular}

    def test_rules_match_expected_letters(self) -> None:
        expected = {
            ("fee", "A"): ("A", "DIAGNOSED", "INPUT_DOES_NOT_TRIGGER_DIFFERENCE", True),
            ("fee", "B"): ("B", "DIAGNOSED", "COMPARISON_AND_OBSERVABLE_DIFFER", True),
            ("fee", "C"): ("C", "DIAGNOSED", "TARGET_EXPRESSION_NOT_REACHED", True),
            ("fee", "E"): ("E", "UNKNOWN", "NO_TARGET_CALL", False),
            ("fee", "F"): ("F", "DETECTED", "DETECTED", False),
            ("fee_masked", "D"): ("D", "UNKNOWN", "OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE", False),
        }
        results = self.result_map()
        self.assertEqual(set(results), set(expected))
        for key, (rule, status, diagnosis, survivor) in expected.items():
            with self.subTest(key=key):
                entry = results[key]
                self.assertEqual(entry["rule"], rule)
                self.assertEqual(entry["status"], status)
                self.assertEqual(entry["diagnosis"], diagnosis)
                self.assertEqual(entry["equivalent"], "NOT_DETERMINED")
                self.assertEqual(entry["survivor_feedback"], survivor)
                self.assertTrue(entry["feedback"])
                self.assertLessEqual(len(entry["feedback"].splitlines()), 4)

    def test_diagnosis_document_shape(self) -> None:
        doc = helpers.read_json(self.out / "diagnosis.json")
        self.assertEqual(doc["schema_version"], "diag-diagnosis/1")
        self.assertEqual(doc["run_id"], "unit-fee")
        self.assertEqual(doc["round"], 2)
        self.assertEqual(doc["fixture_id"], "diag-fee")
        self.assertEqual(len(doc["results"]), 6)
        self.assertEqual(len(doc["patches"]), 2)
        self.assertEqual(doc["artifacts"]["evidence_jsonl"], "evidence.jsonl")
        self.assertEqual([s["id"] for s in doc["samples"]], ["fee", "fee_masked"])
        self.assertEqual(doc["samples"][0]["test_count"], 5)
        self.assertEqual(doc["samples"][0]["patch_count"], 2)
        self.assertEqual(doc["samples"][1]["patch_count"], 0)

    def test_evidence_records_have_exact_fields_and_are_deidentified(self) -> None:
        self.assertEqual(len(self.regular), 6)
        for record in self.regular:
            with self.subTest(record=record.get("test", {}).get("id")):
                self.assertEqual(set(record.keys()), EVIDENCE_KEYS)
                self.assertEqual(record["schema"], "diag-evidence/1")
                self.assertEqual(record["run_id"], "unit-fee")
                self.assertEqual(record["round"], 2)
                self.assertEqual(set(record["versions"]["original"].keys()), VERSION_KEYS)
                self.assertEqual(set(record["versions"]["mutant"].keys()), VERSION_KEYS)
                self.assertEqual(
                    set(record["mutant"].keys()),
                    {
                        "id",
                        "file",
                        "line",
                        "col_start",
                        "col_end",
                        "expression",
                        "operator_original",
                        "operator_mutated",
                    },
                )
                self.assertEqual(set(record["test"].keys()), {"id", "file", "name", "source"})
                payload = str(record)
                self.assertNotIn(str(FIXTURE_FEE), payload)
                self.assertNotIn("/Users/", payload)
                self.assertNotIn("/private/var/", payload)
                self.assertNotIn("/var/folders/", payload)
                self.assertNotIn("/tmp/", payload)
                self.assertFalse(record["test"]["file"].startswith("/"))
        for record in self.patched:
            self.assertEqual(set(record.keys()), EVIDENCE_KEYS | {"patch_id"})

    def test_artifacts_exist_and_evidence_jsonl_parses(self) -> None:
        for name in ("diagnosis.json", "diagnosis.md", "evidence.jsonl", "patches.json"):
            path = self.out / name
            self.assertTrue(path.is_file(), name)
            self.assertGreater(path.stat().st_size, 0, name)
        patched_root = self.out / "patched_tests"
        self.assertTrue(patched_root.is_dir())
        self.assertTrue((patched_root / "patch-a-add-boundary-test").is_dir())
        self.assertTrue((patched_root / "patch-b-strengthen-assertion").is_dir())
        raw_lines = [
            line
            for line in (self.out / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(raw_lines), 8)  # 6 regular test records + 2 patched reruns
        parsed = [json.loads(line) for line in raw_lines]
        self.assertEqual(len(parsed), 8)
        self.assertTrue(all(isinstance(item, dict) for item in parsed))
        self.assertEqual(sum(1 for item in parsed if "patch_id" in item), 2)
        self.assertEqual(len(self.diagnosis["artifacts"]), 5)

    def test_evidence_versions_calls_and_probe_fields(self) -> None:
        for record in self.regular:
            with self.subTest(test=record["test"]["id"]):
                self.assertEqual(record["schema"], "diag-evidence/1")
                self.assertEqual(record["run_id"], "unit-fee")
                self.assertEqual(record["round"], 2)
                for key in ("id", "file", "name"):
                    self.assertIn(key, record["test"])
                self.assertIn("function", record["target"])
                self.assertIn("file", record["target"])
                for name in ("original", "mutant"):
                    block = record["versions"][name]
                    self.assertEqual(block["version"], name)
                    self.assertIsInstance(block["reached"], bool)
                    self.assertIsInstance(block["stable"], bool)
                    self.assertIsInstance(block["duration_ms"], (int, float))
                    self.assertIsInstance(block["reasons"], list)
                    for call in block["calls"]:
                        self.assertIsInstance(call["call_index"], int)
                        self.assertEqual(call["version"], name)
                        self.assertIsInstance(call["probes"], list)
                        for probe in call["probes"]:
                            for key in ("left", "right", "op", "result"):
                                self.assertIn(key, probe)
                self.assertIsInstance(record["stable"], bool)
                self.assertIsInstance(record["reason"], str)
                self.assertIsInstance(record["duration_ms"], (int, float))
                self.assertIn("alignment", record)
                self.assertIn("comparison_results", record)
                self.assertIn("observable_results", record)
        ev = self.evidence_map()
        # A/B/F and D reach the target comparison exactly once per version.
        for key in (("fee", "A"), ("fee", "B"), ("fee", "F"), ("fee_masked", "D")):
            record = ev[key]
            for name in ("original", "mutant"):
                calls = record["versions"][name]["calls"]
                self.assertEqual(len(calls), 1, (key, name))
                self.assertEqual(calls[0]["call_index"], 0)
                self.assertEqual(len(calls[0]["probes"]), 1, (key, name))
                self.assertIsInstance(calls[0]["probes"][0]["result"], bool)
        # C is called but returns before the target comparison; E never calls.
        for key in (("fee", "C"), ("fee", "E")):
            for name in ("original", "mutant"):
                for call in ev[key]["versions"][name]["calls"]:
                    self.assertEqual(call["probes"], [], (key, name))

    def test_raw_artifacts_are_deidentified(self) -> None:
        forbidden = [
            str(self.out),
            str(self.out.resolve()),
            str(FIXTURE_FEE),
            str(FIXTURE_FEE.resolve()),
            str(helpers.repo_root()),
            str(helpers.repo_root().resolve()),
            "/Users/",
            "/private/var/",
            "/var/folders/",
            "/tmp/",
        ]
        for name in ("diagnosis.json", "diagnosis.md", "evidence.jsonl", "patches.json"):
            text = (self.out / name).read_text(encoding="utf-8")
            for token in forbidden:
                self.assertNotIn(token, text, f"{token!r} leaked into {name}")

    def test_evidence_values_per_rule(self) -> None:
        ev = self.evidence_map()
        a = ev[("fee", "A")]
        self.assertEqual(a["comparison_results"]["original"], [True])
        self.assertEqual(a["comparison_results"]["mutant"], [True])
        self.assertFalse(a["comparison_results"]["differ"])
        self.assertEqual(a["observable_results"]["original"][0]["return_value"], 0)
        self.assertEqual(a["observable_results"]["mutant"][0]["return_value"], 0)
        self.assertFalse(a["observable_results"]["differ"])
        self.assertEqual(a["alignment"], "aligned")
        self.assertEqual(a["evidence_status"], "ok")
        self.assertEqual(a["mutant"]["expression"], "amount >= 100")
        self.assertEqual(a["mutant"]["line"], 4)
        self.assertEqual(a["mutant"]["file"], "fee.py")
        self.assertEqual(a["mutant"]["operator_original"], ">=")
        self.assertEqual(a["mutant"]["operator_mutated"], ">")
        self.assertEqual(a["target"], {"file": "fee.py", "function": "fee"})
        self.assertEqual(a["test"]["file"], "samples/fee/tests/test_a.py")
        self.assertEqual(a["test"]["name"], "test_a")
        self.assertIn("assert fee(120) == 0", a["test"]["source"])
        self.assertTrue(a["stable"])
        self.assertIs(a["original_test_passed"], True)
        self.assertIs(a["mutant_test_passed"], True)
        self.assertEqual(len(a["versions"]["original"]["site"]["expression"]), len("amount >= 100"))

        b = ev[("fee", "B")]
        self.assertEqual(b["comparison_results"]["original"], [True])
        self.assertEqual(b["comparison_results"]["mutant"], [False])
        self.assertTrue(b["comparison_results"]["differ"])
        self.assertEqual(b["observable_results"]["original"][0]["return_value"], 0)
        self.assertEqual(b["observable_results"]["mutant"][0]["return_value"], 10)
        self.assertTrue(b["observable_results"]["differ"])
        self.assertTrue(b["original_test_passed"])
        self.assertTrue(b["mutant_test_passed"])
        self.assertEqual(b["alignment"], "aligned")

        c = ev[("fee", "C")]
        self.assertTrue(c["versions"]["original"]["called"])
        self.assertFalse(c["versions"]["original"]["reached"])
        self.assertEqual(c["versions"]["original"]["probe_count"], 0)
        self.assertFalse(c["versions"]["mutant"]["reached"])
        self.assertEqual(c["alignment"], "aligned")
        self.assertEqual(c["evidence_status"], "ok")
        self.assertEqual(c["comparison_results"]["original"], [None])
        self.assertTrue(c["original_test_passed"])
        self.assertTrue(c["mutant_test_passed"])

        d = ev[("fee_masked", "D")]
        self.assertEqual(d["comparison_results"]["original"], [True])
        self.assertEqual(d["comparison_results"]["mutant"], [False])
        self.assertTrue(d["comparison_results"]["differ"])
        self.assertEqual(d["observable_results"]["original"][0]["return_value"], 0)
        self.assertEqual(d["observable_results"]["mutant"][0]["return_value"], 0)
        self.assertFalse(d["observable_results"]["differ"])
        self.assertTrue(d["original_test_passed"])
        self.assertTrue(d["mutant_test_passed"])
        self.assertEqual(d["alignment"], "aligned")
        self.assertEqual(d["test"]["file"], "samples/fee_masked/tests/test_d.py")
        self.assertEqual(d["target"]["function"], "fee_masked")
        self.assertEqual(d["mutant"]["expression"], "amount >= 100")

        e = ev[("fee", "E")]
        self.assertFalse(e["versions"]["original"]["called"])
        self.assertFalse(e["versions"]["mutant"]["called"])
        self.assertEqual(e["versions"]["original"]["calls"], [])
        self.assertEqual(e["versions"]["mutant"]["calls"], [])
        self.assertEqual(e["alignment"], "no_target_call")
        self.assertEqual(e["evidence_status"], "insufficient")
        self.assertTrue(e["original_test_passed"])
        self.assertTrue(e["mutant_test_passed"])

        f = ev[("fee", "F")]
        self.assertTrue(f["original_test_passed"])
        self.assertFalse(f["mutant_test_passed"])
        self.assertEqual(f["mutant_test_failure"]["type"], "AssertionError")
        self.assertEqual(f["comparison_results"]["original"], [True])
        self.assertEqual(f["comparison_results"]["mutant"], [False])
        self.assertEqual(f["observable_results"]["original"][0]["return_value"], 0)
        self.assertEqual(f["observable_results"]["mutant"][0]["return_value"], 10)
        self.assertEqual(f["alignment"], "aligned")
        self.assertEqual(f["evidence_status"], "ok")

    def test_patches_are_detected_and_marked_manual(self) -> None:
        self.assertEqual(len(self.diagnosis["patches"]), 2)
        by_id = {p["patch_id"]: p for p in self.diagnosis["patches"]}
        expected_files = {
            "patch-a-add-boundary-test": "samples/fee/tests/test_a_patch_boundary.py",
            "patch-b-strengthen-assertion": "samples/fee/tests/test_b.py",
        }
        for patch_id, test_file in expected_files.items():
            with self.subTest(patch_id=patch_id):
                item = by_id[patch_id]
                self.assertEqual(item["source"], "manual_human_preset")
                self.assertIn("不是模型生成", item["note"])
                self.assertIn("not model-generated", item["note"])
                self.assertEqual(item["test"]["file"], test_file)
                self.assertTrue(item["original_test_passed"])
                self.assertFalse(item["mutant_test_passed"])
                self.assertEqual(item["mutant_failure"]["type"], "AssertionError")
                self.assertTrue(item["detected"])
                self.assertEqual(item["diagnosis"]["rule"], "F")
                self.assertNotIn("evidence", item)
                copied = self.out / "patched_tests" / patch_id / test_file
                self.assertTrue(copied.is_file(), copied)
                self.assertIn("assert fee(100) == 0", copied.read_text(encoding="utf-8"))

        # Patch A adds a new boundary test file; patch B strengthens the assertion.
        copied_a = (
            self.out
            / "patched_tests"
            / "patch-a-add-boundary-test"
            / "samples/fee/tests/test_a_patch_boundary.py"
        )
        self.assertTrue(copied_a.is_file(), copied_a)
        self.assertIn("assert fee(100) == 0", copied_a.read_text(encoding="utf-8"))
        copied_b = (
            self.out
            / "patched_tests"
            / "patch-b-strengthen-assertion"
            / "samples/fee/tests/test_b.py"
        )
        text_b = copied_b.read_text(encoding="utf-8")
        self.assertIn("assert fee(100) == 0", text_b)
        self.assertNotIn(">= 0", text_b)

        patch_meta = helpers.read_json(self.out / "patches.json")
        self.assertEqual(len(patch_meta), 2)
        for item in patch_meta:
            self.assertNotIn("evidence", item)
            self.assertTrue(item["detected"])

        self.assertEqual(len(self.patched), 2)
        patched_by_id = {r["patch_id"]: r for r in self.patched}
        pa = patched_by_id["patch-a-add-boundary-test"]
        self.assertEqual(pa["test"]["file"], "samples/fee/tests/test_a_patch_boundary.py")
        self.assertTrue(pa["original_test_passed"])
        self.assertFalse(pa["mutant_test_passed"])
        self.assertEqual(pa["mutant_test_failure"]["type"], "AssertionError")
        pb = patched_by_id["patch-b-strengthen-assertion"]
        self.assertEqual(pb["test"]["file"], "samples/fee/tests/test_b.py")
        self.assertTrue(pb["original_test_passed"])
        self.assertFalse(pb["mutant_test_passed"])
        self.assertEqual(pb["mutant_test_failure"]["type"], "AssertionError")
        self.assertIn("assert fee(100) == 0", pb["test"]["source"])

    def test_markdown_report_contents(self) -> None:
        text = (self.out / "diagnosis.md").read_text(encoding="utf-8")
        self.assertIn("离线最小原型", text)
        self.assertIn("人工构造的验证补丁，不是模型生成", text)
        self.assertIn("manually constructed verification patches, not model-generated", text)
        self.assertIn("| fee | A | A | DIAGNOSED |", text)
        self.assertIn("| fee | F | F | DETECTED |", text)
        self.assertIn("OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE", text)
        self.assertIn("patch-a-add-boundary-test", text)
        self.assertIn("patch-b-strengthen-assertion", text)
        self.assertNotIn(str(FIXTURE_FEE), text)
        self.assertNotIn("/Users/", text)


class RegressionFixtureTests(unittest.TestCase):
    def test_different_threshold_and_function_name(self) -> None:
        tmp = helpers.temp_dir(self)
        out = tmp / "out"
        diagnosis = pipeline.run_diagnosis(FIXTURE_REG, out, timeout_s=10.0)
        results = {(r["sample_id"], r["test_id"]): r for r in diagnosis["results"]}
        expected = {
            ("delivery", "A"): ("A", "DIAGNOSED"),
            ("delivery", "B"): ("B", "DIAGNOSED"),
            ("delivery", "F"): ("F", "DETECTED"),
            ("delivery", "C"): ("C", "DIAGNOSED"),
        }
        self.assertEqual(set(results), set(expected))
        for key, (rule, status) in expected.items():
            self.assertEqual(results[key]["rule"], rule)
            self.assertEqual(results[key]["status"], status)
        self.assertEqual(diagnosis["patches"], [])
        self.assertEqual(diagnosis["fixture_id"], "diag-regression")
        self.assertEqual(diagnosis["run_id"], "diag-diag-regression-r1")

        records = helpers.read_jsonl(out / "evidence.jsonl")
        self.assertEqual(len(records), 4)
        by_test = {r["test"]["id"]: r for r in records}
        self.assertEqual(by_test["A"]["target"], {"file": "delivery.py", "function": "delivery_days"})
        self.assertEqual(by_test["A"]["mutant"]["expression"], "weight >= 50")
        self.assertIn("weight", by_test["A"]["mutant"]["expression"])
        self.assertIn("50", by_test["A"]["mutant"]["expression"])
        self.assertNotIn("fee", by_test["A"]["mutant"]["expression"])
        self.assertEqual(by_test["A"]["mutant"]["line"], 4)
        self.assertEqual(by_test["A"]["mutant"]["id"], "delivery-ge-to-gt")
        self.assertEqual(by_test["B"]["comparison_results"]["original"], [True])
        self.assertEqual(by_test["B"]["comparison_results"]["mutant"], [False])
        self.assertEqual(by_test["B"]["observable_results"]["original"][0]["return_value"], 1)
        self.assertEqual(by_test["B"]["observable_results"]["mutant"][0]["return_value"], 3)
        self.assertEqual(by_test["C"]["alignment"], "aligned")
        self.assertFalse(by_test["C"]["versions"]["original"]["reached"])
        self.assertEqual(by_test["F"]["mutant_test_failure"]["type"], "AssertionError")
        md = (out / "diagnosis.md").read_text(encoding="utf-8")
        self.assertIn("（无补丁）", md)
        self.assertNotIn(str(FIXTURE_REG), md)

    def test_run_diagnosis_rejects_invalid_arguments(self) -> None:
        from testgen_agent.errors import ConfigError

        tmp = helpers.temp_dir(self)
        with self.assertRaises(ConfigError):
            pipeline.run_diagnosis(tmp / "missing", tmp / "out")
        with self.assertRaises(ConfigError):
            pipeline.run_diagnosis(FIXTURE_REG, tmp / "out2", timeout_s=0)
        with self.assertRaises(ConfigError):
            pipeline.run_diagnosis(FIXTURE_REG, tmp / "out3", round_no=-1)
        self.assertFalse((tmp / "out").exists())
        self.assertFalse((tmp / "out2").exists())
        self.assertFalse((tmp / "out3").exists())

    def test_load_fixture_rejects_bad_manifests(self) -> None:
        tmp = helpers.temp_dir(self)
        bad = tmp / "bad"
        helpers.write_text(bad / "fixture.json", "{not json")
        with self.assertRaises(Exception):
            pipeline.load_fixture(bad)

        esc = tmp / "escape"
        helpers.write_text(esc / "fixture.json", '{"schema": "diag-fixture/1", "id": "x", "samples": [{"id": "s", "module": "m", "function": "f", "original": "../outside.py", "mutant": "m2.py", "mutation": {"id": "m", "file": "m.py", "line": 1, "operator_original": ">=", "operator_mutated": ">"}, "tests": [{"file": "t.py", "name": "t"}]}]}')
        with self.assertRaises(Exception):
            pipeline.load_fixture(esc)


class ChainedAndOverloadedTests(unittest.TestCase):
    def _write_fixture(self, root: Path, module: str, original: str, mutant: str, test_src: str, line: int, op_orig: str, op_mut: str) -> Path:
        fixture = root
        helpers.write_text(fixture / "samples" / "s" / "original" / f"{module}.py", original)
        helpers.write_text(fixture / "samples" / "s" / "mutant" / f"{module}.py", mutant)
        helpers.write_text(fixture / "samples" / "s" / "tests" / "test_case.py", test_src)
        manifest = {
            "schema": "diag-fixture/1",
            "id": "temp",
            "samples": [
                {
                    "id": "s",
                    "module": module,
                    "function": "target",
                    "original": f"samples/s/original/{module}.py",
                    "mutant": f"samples/s/mutant/{module}.py",
                    "mutation": {
                        "id": "m",
                        "file": f"{module}.py",
                        "line": line,
                        "operator_original": op_orig,
                        "operator_mutated": op_mut,
                    },
                    "tests": [{"id": "T", "file": "samples/s/tests/test_case.py", "name": "test_case"}],
                    "patches": [],
                }
            ],
        }
        helpers.write_json(fixture / "fixture.json", manifest)
        return fixture

    def test_chained_comparison_marked_unsupported(self) -> None:
        tmp = helpers.temp_dir(self)
        original = "def target(a, b):\n    if 0 <= a <= b:\n        return 1\n    return 0\n"
        mutant = "def target(a, b):\n    if 0 < a < b:\n        return 1\n    return 0\n"
        fixture = self._write_fixture(
            tmp / "fx",
            "chained_mod",
            original,
            mutant,
            "from chained_mod import target\n\n\ndef test_case():\n    assert target(1, 2) == 1\n",
            line=2,
            op_orig="<=",
            op_mut="<",
        )
        manifest = pipeline.load_fixture(fixture)
        sample = manifest["samples"][0]
        ev = collector.collect_evidence(
            sample, sample["tests"][0], fixture, PythonPureFunctionSampleAdapter(timeout_s=10.0), "unit", 1
        )
        self.assertEqual(ev["versions"]["original"]["instrument_status"], "unsupported_chained")
        self.assertEqual(ev["versions"]["mutant"]["instrument_status"], "unsupported_chained")
        self.assertEqual(ev["evidence_status"], "unsupported")
        self.assertEqual(ev["alignment"], "unsupported")
        self.assertEqual(ev["original_test_passed"], True)
        self.assertEqual(ev["mutant_test_passed"], True)
        result = rules.classify(ev)
        self.assertEqual(result["rule"], "E")
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["diagnosis"], "UNSUPPORTED_CHAINED_COMPARISON")

    def test_overloaded_comparison_marked_unsupported(self) -> None:
        tmp = helpers.temp_dir(self)
        original = (
            "class Box:\n"
            "    def __init__(self, value):\n"
            "        self.value = value\n"
            "\n"
            "    def __ge__(self, other):\n"
            "        return self.value >= other.value\n"
            "\n"
            "    def __gt__(self, other):\n"
            "        return self.value > other.value\n"
            "\n"
            "    def __repr__(self):\n"
            "        return f'Box({self.value})'\n"
            "\n"
            "\n"
            "def target(a, b):\n"
            "    return a >= b\n"
        )
        mutant = original.replace("    return a >= b\n", "    return a > b\n")
        fixture = self._write_fixture(
            tmp / "fx",
            "overload_mod",
            original,
            mutant,
            "from overload_mod import Box, target\n\n\ndef test_case():\n    assert target(Box(2), Box(1)) is True\n",
            line=16,
            op_orig=">=",
            op_mut=">",
        )
        manifest = pipeline.load_fixture(fixture)
        sample = manifest["samples"][0]
        ev = collector.collect_evidence(
            sample, sample["tests"][0], fixture, PythonPureFunctionSampleAdapter(timeout_s=10.0), "unit", 1
        )
        result = rules.classify(ev)
        self.assertEqual(result["rule"], "E")
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["diagnosis"], "UNSUPPORTED_OVERLOADED_COMPARISON")
        self.assertTrue(any(r == "runtime_issue:overloaded_comparison" for r in ev["reasons"]))


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = helpers.temp_dir(self)

    def test_help_lists_diagnose_and_existing_commands(self) -> None:
        result = helpers.run_cli(["--help"], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        for command in ("doctor", "run", "batch", "report", "diagnose"):
            self.assertIn(command, result.stdout)

    def test_cli_diagnose_smoke(self) -> None:
        out = self.tmp / "out"
        result = helpers.run_cli(
            ["diagnose", "--fixture", FIXTURE_FEE, "--out", out, "--timeout-seconds", "10"],
            timeout=180,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("A  fee  A  DIAGNOSED  INPUT_DOES_NOT_TRIGGER_DIFFERENCE", result.stdout)
        self.assertIn("B  fee  B  DIAGNOSED  COMPARISON_AND_OBSERVABLE_DIFFER", result.stdout)
        self.assertIn("C  fee  C  DIAGNOSED  TARGET_EXPRESSION_NOT_REACHED", result.stdout)
        self.assertIn("E  fee  E  UNKNOWN  NO_TARGET_CALL", result.stdout)
        self.assertIn("F  fee  F  DETECTED  DETECTED", result.stdout)
        self.assertIn("D  fee_masked  D  UNKNOWN  OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE", result.stdout)
        self.assertIn("patches: 2 detected 2", result.stdout)
        self.assertIn("diagnosis.json:", result.stdout)
        self.assertIn("diagnosis.md:", result.stdout)
        self.assertIn("evidence.jsonl:", result.stdout)
        self.assertTrue((out / "diagnosis.json").is_file())
        self.assertTrue((out / "diagnosis.md").is_file())
        self.assertTrue((out / "evidence.jsonl").is_file())
        doc = helpers.read_json(out / "diagnosis.json")
        self.assertEqual(doc["run_id"], "diag-diag-fee-r1")
        self.assertEqual(doc["round"], 1)

    def test_cli_missing_fixture_exits_1_without_traceback(self) -> None:
        out = self.tmp / "out"
        result = helpers.run_cli(
            ["diagnose", "--fixture", self.tmp / "missing-fixture", "--out", out], timeout=60
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("testgen-agent: error: fixture not found:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertFalse(out.exists())

    def test_cli_malformed_fixture_exits_1_without_traceback(self) -> None:
        bad = self.tmp / "bad-fixture"
        helpers.write_text(bad / "fixture.json", '{"schema": "diag-fixture/1", "id": "x", "samples": [}')
        result = helpers.run_cli(["diagnose", "--fixture", bad, "--out", self.tmp / "out"], timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn("testgen-agent: error:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

        bad2 = self.tmp / "bad-fixture-2"
        helpers.write_text(bad2 / "fixture.json", '{"schema": "other/1", "id": "x", "samples": []}')
        result2 = helpers.run_cli(["diagnose", "--fixture", bad2, "--out", self.tmp / "out2"], timeout=60)
        self.assertEqual(result2.returncode, 1)
        self.assertIn("testgen-agent: error:", result2.stderr)
        self.assertNotIn("Traceback", result2.stderr)

    def test_cli_bad_argument_types_exit_2(self) -> None:
        result = helpers.run_cli(
            ["diagnose", "--fixture", FIXTURE_FEE, "--out", self.tmp / "out", "--round", "abc"],
            timeout=60,
        )
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
