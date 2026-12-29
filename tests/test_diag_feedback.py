"""Unit tests for pure feedback rendering."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402,F401  (puts src on sys.path)

from testgen_agent.diagnosis import feedback  # noqa: E402


def evidence_with(comp_o, comp_m, obs_o, obs_m, failure=None):
    return {
        "comparison_results": {"original": comp_o, "mutant": comp_m, "differ": comp_o != comp_m},
        "observable_results": {"original": obs_o, "mutant": obs_m, "differ": obs_o != obs_m},
        "mutant_test_failure": failure,
        "target": {"function": "renamed_fn"},
        "test": {"name": "test_renamed"},
    }


class FeedbackTests(unittest.TestCase):
    def test_rule_a_advises_boundary_inputs_not_only_assertion(self) -> None:
        ev = evidence_with(
            [True], [True],
            [{"outcome": "return", "return_value": 42}],
            [{"outcome": "return", "return_value": 42}],
        )
        text = feedback.render_feedback(ev, {"rule": "A", "status": "DIAGNOSED", "diagnosis": "INPUT_DOES_NOT_TRIGGER_DIFFERENCE", "reason": ""})
        self.assertIn("两版比较结果相同", text)
        self.assertIn("可观察返回也相同", text)
        self.assertIn("42", text)
        self.assertIn("当前输入未触发差异", text)
        self.assertIn("边界输入", text)
        self.assertIn("而不是只加强断言", text)
        self.assertLessEqual(len(text.splitlines()), 4)

    def test_rule_b_mentions_difference_and_spec_check(self) -> None:
        ev = evidence_with(
            [True], [False],
            [{"outcome": "return", "return_value": 0}],
            [{"outcome": "return", "return_value": 10}],
        )
        text = feedback.render_feedback(ev, {"rule": "B", "status": "DIAGNOSED", "diagnosis": "COMPARISON_AND_OBSERVABLE_DIFFER", "reason": ""})
        self.assertIn("比较结果不同", text)
        self.assertIn("可观察输出也不同", text)
        self.assertIn("核实规格", text)
        self.assertIn("加强断言", text)
        self.assertIn("10", text)
        self.assertLessEqual(len(text.splitlines()), 4)

    def test_rule_c_mentions_precondition_path(self) -> None:
        ev = evidence_with([None], [None], [{"outcome": "return", "return_value": 0}], [{"outcome": "return", "return_value": 0}])
        text = feedback.render_feedback(ev, {"rule": "C", "status": "DIAGNOSED", "diagnosis": "TARGET_EXPRESSION_NOT_REACHED", "reason": ""})
        self.assertIn("目标函数已被调用", text)
        self.assertIn("未执行", text)
        self.assertIn("路径/前置条件", text)

    def test_rule_d_marks_unknown_and_not_equivalent(self) -> None:
        ev = evidence_with(
            [True], [False],
            [{"outcome": "return", "return_value": 0}],
            [{"outcome": "return", "return_value": 0}],
        )
        text = feedback.render_feedback(ev, {"rule": "D", "status": "UNKNOWN", "diagnosis": "OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE", "reason": ""})
        self.assertIn("比较结果不同", text)
        self.assertIn("可观察返回值相同", text)
        self.assertIn("UNKNOWN", text)
        self.assertIn("不判定等价", text)

    def test_rule_e_marks_unknown_not_uncovered_or_killed(self) -> None:
        ev = evidence_with([], [], [], [])
        text = feedback.render_feedback(ev, {"rule": "E", "status": "UNKNOWN", "diagnosis": "NO_TARGET_CALL", "reason": "target function was never called"})
        self.assertIn("NO_TARGET_CALL", text)
        self.assertIn("target function was never called", text)
        self.assertIn("UNKNOWN", text)
        self.assertIn("不视为未覆盖或已杀死", text)
        self.assertNotIn("已检出", text)

    def test_rule_f_reports_detected_without_survivor_diagnosis(self) -> None:
        ev = evidence_with(
            [True], [False],
            [{"outcome": "return", "return_value": 0}],
            [{"outcome": "return", "return_value": 10}],
            failure={"type": "AssertionError", "message": ""},
        )
        text = feedback.render_feedback(ev, {"rule": "F", "status": "DETECTED", "diagnosis": "DETECTED", "reason": ""})
        self.assertIn("已检出", text)
        self.assertIn("AssertionError", text)
        self.assertIn("不再给出存活变异体诊断", text)

    def test_feedback_does_not_depend_on_names(self) -> None:
        ev1 = evidence_with([True], [True], [{"outcome": "return", "return_value": 0}], [{"outcome": "return", "return_value": 0}])
        ev2 = evidence_with([True], [True], [{"outcome": "return", "return_value": 0}], [{"outcome": "return", "return_value": 0}])
        ev2["target"] = {"function": "other_function"}
        ev2["test"] = {"name": "test_other"}
        cls = {"rule": "A", "status": "DIAGNOSED", "diagnosis": "INPUT_DOES_NOT_TRIGGER_DIFFERENCE", "reason": ""}
        self.assertEqual(feedback.render_feedback(ev1, cls), feedback.render_feedback(ev2, cls))

    def test_feedback_handles_missing_evidence(self) -> None:
        text = feedback.render_feedback({}, {"rule": "E", "status": "UNKNOWN", "diagnosis": "MALFORMED_EVIDENCE", "reason": "missing"})
        self.assertIn("MALFORMED_EVIDENCE", text)
        self.assertIn("UNKNOWN", text)

    def test_missing_classification_is_unknown_not_uncovered_or_killed(self) -> None:
        text = feedback.render_feedback({}, None)  # type: ignore[arg-type]
        self.assertIn("UNKNOWN", text)
        self.assertIn("不视为未覆盖或已杀死", text)


if __name__ == "__main__":
    unittest.main()
