"""Pure unit tests for diagnosis rule classification (no subprocesses, no I/O)."""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402,F401  (puts src on sys.path)

from testgen_agent.diagnosis import rules  # noqa: E402


def make_call(
    *,
    version: str = "original",
    args=(100,),
    probe_result=None,
    probe_present: bool = True,
    probe_count: int = 1,
    outcome=None,
) -> dict:
    probes = []
    for _ in range(probe_count if probe_present else 0):
        probes.append(
            {
                "left": args[0] if args else None,
                "right": 100,
                "op": "GtE",
                "result": probe_result,
                "operand_types": ["int", "int"],
                "primitive": True,
            }
        )
    return {
        "version": version,
        "call_index": 0,
        "args": list(args),
        "kwargs": {},
        "probes": probes,
        "outcome": outcome if outcome is not None else {"outcome": "return", "return_value": 0},
    }


def make_version(
    *,
    version: str,
    calls: list[dict],
    status: str = "ok",
    instrument_status: str = "ok",
    called: bool | None = None,
    reached: bool | None = None,
    stable: bool = True,
    reasons: list[str] | None = None,
) -> dict:
    probe_count = sum(len(c.get("probes") or []) for c in calls)
    return {
        "version": version,
        "status": status,
        "instrument_status": instrument_status,
        "site": {"file": "x.py", "line": 4, "col_start": 0, "col_end": 1, "expression": "", "operator_ast": "GtE", "operator_symbol": ">="},
        "called": (len(calls) > 0) if called is None else called,
        "reached": (probe_count > 0) if reached is None else reached,
        "calls": calls,
        "probe_count": probe_count,
        "test_passed": True,
        "test_outcome": {"passed": True, "error_type": None, "error_message": None},
        "test_passed_plain": True,
        "test_outcome_plain": {"passed": True, "error_type": None, "error_message": None},
        "stable": stable,
        "duration_ms": 1.0,
        "reasons": list(reasons or []),
    }


def make_evidence(
    orig: dict,
    mutant: dict,
    *,
    original_test_passed=True,
    mutant_test_passed=True,
    mutant_test_failure=None,
    stable=True,
    alignment="aligned",
    evidence_status="ok",
    reasons=None,
    extra=None,
) -> dict:
    ev = {
        "schema": "diag-evidence/1",
        "run_id": "unit",
        "round": 1,
        "mutant": {"id": "m", "file": "x.py", "line": 4, "col_start": 0, "col_end": 1, "expression": "x >= 1", "operator_original": ">=", "operator_mutated": ">"},
        "target": {"file": "x.py", "function": "some_fn"},
        "test": {"id": "T", "file": "tests/test_x.py", "name": "test_something", "source": "def test_something(): ..."},
        "versions": {"original": orig, "mutant": mutant},
        "comparison_results": {"original": [], "mutant": [], "differ": False},
        "observable_results": {"original": [], "mutant": [], "differ": False},
        "original_test_passed": original_test_passed,
        "mutant_test_passed": mutant_test_passed,
        "mutant_test_failure": mutant_test_failure,
        "stable": stable,
        "alignment": alignment,
        "evidence_status": evidence_status,
        "duration_ms": 1.0,
        "reasons": list(reasons or []),
        "reason": "",
    }
    if extra:
        ev.update(extra)
    return ev


class RuleClassificationTests(unittest.TestCase):
    def assert_result(self, result: dict, rule: str, status: str, diagnosis: str) -> None:
        self.assertEqual(result["rule"], rule)
        self.assertEqual(result["status"], status)
        self.assertEqual(result["diagnosis"], diagnosis)
        self.assertEqual(result["equivalent"], "NOT_DETERMINED")
        for key in ("reason", "evidence_sufficient", "survivor_feedback"):
            self.assertIn(key, result)

    def test_rule_a_same_comparison_same_observable(self) -> None:
        orig = make_version(version="original", calls=[make_call(probe_result=True)])
        mutant = make_version(version="mutant", calls=[make_call(version="mutant", probe_result=True)])
        result = rules.classify(make_evidence(orig, mutant))
        self.assert_result(result, "A", "DIAGNOSED", "INPUT_DOES_NOT_TRIGGER_DIFFERENCE")
        self.assertTrue(result["survivor_feedback"])
        self.assertTrue(result["evidence_sufficient"])

    def test_rule_b_comparison_and_observable_differ(self) -> None:
        orig = make_version(
            version="original",
            calls=[make_call(probe_result=True, outcome={"outcome": "return", "return_value": 0})],
        )
        mutant = make_version(
            version="mutant",
            calls=[
                make_call(
                    version="mutant",
                    probe_result=False,
                    outcome={"outcome": "return", "return_value": 10},
                )
            ],
        )
        result = rules.classify(make_evidence(orig, mutant))
        self.assert_result(result, "B", "DIAGNOSED", "COMPARISON_AND_OBSERVABLE_DIFFER")
        self.assertTrue(result["survivor_feedback"])

    def test_rule_c_not_reached_after_call(self) -> None:
        call = make_call(probe_present=False, probe_count=0)
        orig = make_version(version="original", calls=[call], called=True, reached=False)
        mutant_call = make_call(version="mutant", probe_present=False, probe_count=0)
        mutant = make_version(version="mutant", calls=[mutant_call], called=True, reached=False)
        result = rules.classify(make_evidence(orig, mutant))
        self.assert_result(result, "C", "DIAGNOSED", "TARGET_EXPRESSION_NOT_REACHED")
        self.assertTrue(result["survivor_feedback"])

    def test_rule_d_observation_point_cannot_reflect_difference(self) -> None:
        orig = make_version(
            version="original",
            calls=[make_call(probe_result=True, outcome={"outcome": "return", "return_value": 0})],
        )
        mutant = make_version(
            version="mutant",
            calls=[
                make_call(
                    version="mutant",
                    probe_result=False,
                    outcome={"outcome": "return", "return_value": 0},
                )
            ],
        )
        result = rules.classify(make_evidence(orig, mutant))
        self.assert_result(result, "D", "UNKNOWN", "OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE")
        self.assertEqual(result["equivalent"], "NOT_DETERMINED")
        self.assertFalse(result["survivor_feedback"])

    def test_rule_f_detected_before_stability_check(self) -> None:
        orig = make_version(version="original", calls=[make_call(probe_result=True)])
        mutant = make_version(version="mutant", calls=[make_call(version="mutant", probe_result=False)], stable=False)
        ev = make_evidence(
            orig,
            mutant,
            original_test_passed=True,
            mutant_test_passed=False,
            mutant_test_failure={"type": "AssertionError", "message": ""},
            stable=False,
        )
        result = rules.classify(ev)
        self.assert_result(result, "F", "DETECTED", "DETECTED")
        self.assertFalse(result["survivor_feedback"])
        self.assertIn("AssertionError", result["reason"])

    def test_rule_e_timeout_and_error(self) -> None:
        orig = make_version(version="original", calls=[], status="timeout", reasons=["subprocess timeout after 5 s"])
        mutant = make_version(version="mutant", calls=[])
        ev = make_evidence(orig, mutant, evidence_status="timeout", reasons=["subprocess timeout after 5 s"])
        result = rules.classify(ev)
        self.assert_result(result, "E", "EXECUTION_ERROR", "EXECUTION_TIMEOUT")
        self.assertFalse(result["evidence_sufficient"])
        self.assertFalse(result["survivor_feedback"])

        orig2 = make_version(version="original", calls=[], status="error", reasons=["runner exited with code 1"])
        ev2 = make_evidence(orig2, mutant, evidence_status="error", reasons=["runner exited with code 1"])
        result2 = rules.classify(ev2)
        self.assert_result(result2, "E", "EXECUTION_ERROR", "EXECUTION_ERROR")

    def test_rule_e_original_test_failed(self) -> None:
        orig = make_version(version="original", calls=[make_call(probe_result=True)])
        mutant = make_version(version="mutant", calls=[make_call(version="mutant", probe_result=True)])
        ev = make_evidence(orig, mutant, original_test_passed=False)
        result = rules.classify(ev)
        self.assert_result(result, "E", "UNKNOWN", "ORIGINAL_TEST_FAILED")
        self.assertFalse(result["survivor_feedback"])

    def test_rule_e_unstable_replay(self) -> None:
        orig = make_version(version="original", calls=[make_call(probe_result=True)], stable=False)
        mutant = make_version(version="mutant", calls=[make_call(version="mutant", probe_result=True)])
        ev = make_evidence(orig, mutant, stable=False, evidence_status="insufficient", reasons=["unstable_replay"])
        result = rules.classify(ev)
        self.assert_result(result, "E", "UNKNOWN", "UNSTABLE_REPLAY")
        self.assertFalse(result["survivor_feedback"])
        self.assertEqual(result["equivalent"], "NOT_DETERMINED")

    def test_rule_e_unsupported_instrumentation_variants(self) -> None:
        cases = [
            ("unsupported_chained", "UNSUPPORTED_CHAINED_COMPARISON"),
            ("unsupported_ambiguous", "UNSUPPORTED_AMBIGUOUS_EXPRESSION"),
            ("probe_missing", "PROBE_MISSING"),
            ("unsupported_syntax", "UNSUPPORTED_EXPRESSION"),
            ("unsupported_unknown_operator", "UNSUPPORTED_EXPRESSION"),
        ]
        for inst_status, diagnosis in cases:
            with self.subTest(inst_status=inst_status):
                orig = make_version(
                    version="original",
                    calls=[],
                    status="unsupported",
                    instrument_status=inst_status,
                    called=False,
                    reached=False,
                    stable=False,
                    reasons=[inst_status],
                )
                mutant = make_version(version="mutant", calls=[], status="unsupported", instrument_status=inst_status, called=False, reached=False, stable=False, reasons=[inst_status])
                ev = make_evidence(
                    orig,
                    mutant,
                    alignment="unsupported",
                    evidence_status="unsupported",
                    reasons=[inst_status],
                )
                result = rules.classify(ev)
                self.assert_result(result, "E", "UNKNOWN", diagnosis)
                self.assertFalse(result["survivor_feedback"])
                self.assertFalse(result["evidence_sufficient"])

    def test_rule_e_probe_missing_on_only_one_version_still_e(self) -> None:
        orig = make_version(
            version="original",
            calls=[],
            status="unsupported",
            instrument_status="probe_missing",
            called=False,
            reached=False,
            stable=False,
            reasons=["probe_missing"],
        )
        mutant = make_version(
            version="mutant", calls=[make_call(version="mutant", probe_result=True)]
        )
        ev = make_evidence(
            orig,
            mutant,
            alignment="unsupported",
            evidence_status="unsupported",
            reasons=["probe_missing"],
        )
        result = rules.classify(ev)
        self.assert_result(result, "E", "UNKNOWN", "PROBE_MISSING")
        self.assertFalse(result["survivor_feedback"])

    def test_rule_e_overloaded_comparison_runtime_issue(self) -> None:
        orig = make_version(
            version="original",
            calls=[make_call(probe_result=True)],
            reasons=["runtime_issue:overloaded_comparison"],
        )
        mutant = make_version(
            version="mutant",
            calls=[make_call(version="mutant", probe_result=True)],
            reasons=["runtime_issue:overloaded_comparison"],
        )
        ev = make_evidence(
            orig,
            mutant,
            alignment="unsupported",
            evidence_status="insufficient",
            reasons=["runtime_issue:overloaded_comparison"],
        )
        result = rules.classify(ev)
        self.assert_result(result, "E", "UNKNOWN", "UNSUPPORTED_OVERLOADED_COMPARISON")

    def test_rule_e_instrumentation_changed_test_outcome(self) -> None:
        orig = make_version(
            version="original",
            calls=[make_call(probe_result=True)],
            reasons=["instrumentation_changed_test_outcome"],
        )
        mutant = make_version(version="mutant", calls=[make_call(version="mutant", probe_result=True)])
        ev = make_evidence(
            orig,
            mutant,
            evidence_status="insufficient",
            reasons=["instrumentation_changed_test_outcome"],
        )
        result = rules.classify(ev)
        self.assert_result(result, "E", "UNKNOWN", "UNSUPPORTED_EXPRESSION")

    def test_rule_e_no_target_call(self) -> None:
        orig = make_version(version="original", calls=[], called=False, reached=False)
        mutant = make_version(version="mutant", calls=[], called=False, reached=False)
        ev = make_evidence(orig, mutant, alignment="no_target_call", evidence_status="insufficient", reasons=["no_target_call"])
        result = rules.classify(ev)
        self.assert_result(result, "E", "UNKNOWN", "NO_TARGET_CALL")
        self.assertFalse(result["survivor_feedback"])

    def test_rule_e_alignment_diagnoses(self) -> None:
        mappings = {
            "call_count_mismatch": "CALL_COUNT_MISMATCH",
            "argument_mismatch": "ARGUMENT_MISMATCH",
            "probe_count_mismatch": "PROBE_COUNT_MISMATCH",
            "multiple_probe_evaluations": "MULTIPLE_PROBE_EVALUATIONS",
            "reachability_mismatch": "REACHABILITY_MISMATCH",
            "something_else": "UNSUPPORTED_ALIGNMENT",
        }
        orig = make_version(version="original", calls=[make_call(probe_result=True)])
        mutant = make_version(version="mutant", calls=[make_call(version="mutant", probe_result=True)])
        for alignment, diagnosis in mappings.items():
            with self.subTest(alignment=alignment):
                ev = make_evidence(orig, mutant, alignment=alignment, evidence_status="insufficient")
                result = rules.classify(ev)
                self.assert_result(result, "E", "UNKNOWN", diagnosis)
                self.assertFalse(result["survivor_feedback"])
                self.assertEqual(result["equivalent"], "NOT_DETERMINED")

    def test_rule_e_mixed_call_patterns(self) -> None:
        call_a = make_call(probe_result=True, outcome={"outcome": "return", "return_value": 0})
        call_b = make_call(probe_result=False, outcome={"outcome": "return", "return_value": 10})
        orig = make_version(version="original", calls=[call_a, call_a])
        mutant = make_version(version="mutant", calls=[dict(call_a, version="mutant"), dict(call_b, version="mutant")])
        result = rules.classify(make_evidence(orig, mutant))
        self.assert_result(result, "E", "UNKNOWN", "MIXED_CALL_PATTERNS")

    def test_rule_e_unclassified_when_observable_differs_but_comparison_same(self) -> None:
        orig = make_version(
            version="original",
            calls=[make_call(probe_result=True, outcome={"outcome": "return", "return_value": 0})],
        )
        mutant = make_version(
            version="mutant",
            calls=[
                make_call(
                    version="mutant",
                    probe_result=True,
                    outcome={"outcome": "return", "return_value": 5},
                )
            ],
        )
        result = rules.classify(make_evidence(orig, mutant))
        self.assert_result(result, "E", "UNKNOWN", "UNCLASSIFIED_DIFFERENCE_PATTERN")

    def test_malformed_evidence_is_handled(self) -> None:
        for bad in ({}, {"versions": {}}, {"evidence_status": "ok"}, "not-a-dict", None):
            with self.subTest(bad=bad):
                result = rules.classify(bad)  # type: ignore[arg-type]
                self.assert_result(result, "E", "UNKNOWN", "MALFORMED_EVIDENCE")
                self.assertFalse(result["evidence_sufficient"])
                self.assertFalse(result["survivor_feedback"])

    def test_rules_module_does_not_import_feedback_or_collector(self) -> None:
        source_path = Path(rules.__file__)
        self.assertEqual(source_path.name, "rules.py")
        source = source_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.append(node.module or "")
                imported.extend(alias.name for alias in node.names)
        joined = " ".join(imported)
        self.assertIn("typing", imported)
        for forbidden in ("feedback", "collector", "pipeline", "instrument", "python_sample", "runner"):
            self.assertNotIn(forbidden, joined)
        self.assertTrue(
            set(imported) <= {"__future__", "annotations", "typing", "Any"},
            f"unexpected imports in rules.py: {imported!r}",
        )
        self.assertNotIn("importlib", source)
        self.assertNotIn("__import__", source)
        self.assertFalse(hasattr(rules, "feedback"))
        self.assertFalse(hasattr(rules, "collector"))

    def test_rules_ignore_names_and_constants(self) -> None:
        orig = make_version(version="original", calls=[make_call(probe_result=True, outcome={"outcome": "return", "return_value": 0})])
        mutant = make_version(version="mutant", calls=[make_call(version="mutant", probe_result=False, outcome={"outcome": "return", "return_value": 10})])
        base = make_evidence(orig, mutant)
        renamed = make_evidence(orig, mutant)
        renamed["target"] = {"file": "totally_different.py", "function": "zzz"}
        renamed["test"] = {"id": "Z", "file": "tests/test_zzz.py", "name": "test_zzz", "source": "assert 1 == 1"}
        renamed["mutant"] = dict(renamed["mutant"], expression="other_param >= 99999", operator_original=">=", operator_mutated=">")
        self.assertEqual(rules.classify(base), rules.classify(renamed))


if __name__ == "__main__":
    unittest.main()
