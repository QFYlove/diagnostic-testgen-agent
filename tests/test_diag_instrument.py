"""Unit tests for AST instrumentation and the probe runtime (no subprocesses)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402,F401  (puts src on sys.path)

from testgen_agent.diagnosis import evidence, instrument, probe_runtime  # noqa: E402


FEE_ORIGINAL = (
    "def fee(amount):\n"
    "    if amount <= 0:\n"
    "        return 0\n"
    "    if amount >= 100:\n"
    "        return 0\n"
    "    return 10\n"
)


def _exec_instrumented(source: str, line: int, op: str, probe):
    result = instrument.instrument_source(source, line, op, file_label="m.py")
    if result.status != "ok":
        raise AssertionError(f"instrumentation failed: {result.status} {result.reason}")
    namespace: dict = {"__tg_probe__": probe}
    exec(compile(result.source, "<instrumented>", "exec"), namespace)
    return result, namespace


class InstrumentSourceTests(unittest.TestCase):
    def test_single_comparison_replaced_with_probe_and_site_metadata(self) -> None:
        result = instrument.instrument_source(FEE_ORIGINAL, 4, ">=", file_label="fee.py")
        self.assertEqual(result.status, "ok", result.reason)
        self.assertIsNotNone(result.source)
        self.assertIn("__tg_probe__", result.source)
        self.assertNotIn("amount >= 100", result.source)
        self.assertEqual(result.site["file"], "fee.py")
        self.assertEqual(result.site["line"], 4)
        self.assertEqual(result.site["expression"], "amount >= 100")
        self.assertEqual(result.site["operator_ast"], "GtE")
        self.assertEqual(result.site["operator_symbol"], ">=")
        self.assertIsInstance(result.site["col_start"], int)
        self.assertIsInstance(result.site["col_end"], int)
        self.assertGreater(result.site["col_end"], result.site["col_start"])
        compile(result.source, "<instrumented-fee>", "exec")

    def test_mutant_source_gt_operator_site_metadata(self) -> None:
        mutant = FEE_ORIGINAL.replace("amount >= 100", "amount > 100")
        result = instrument.instrument_source(mutant, 4, ">", file_label="fee.py")
        self.assertEqual(result.status, "ok", result.reason)
        self.assertIsNotNone(result.source)
        self.assertIn("__tg_probe__", result.source)
        self.assertNotIn("amount > 100", result.source)
        self.assertEqual(result.site["expression"], "amount > 100")
        self.assertEqual(result.site["operator_ast"], "Gt")
        self.assertEqual(result.site["operator_symbol"], ">")
        self.assertEqual(result.site["line"], 4)
        compile(result.source, "<instrumented-mutant>", "exec")

    def test_instrumented_fee_preserves_return_values(self) -> None:
        probe_calls: list[tuple] = []

        def probe(left, right, op_name):
            probe_calls.append((left, right, op_name))
            return probe_runtime.OPS[op_name](left, right)

        _, ns = _exec_instrumented(FEE_ORIGINAL, 4, ">=", probe)
        originals: dict = {}
        exec(compile(FEE_ORIGINAL, "<original-fee>", "exec"), originals)
        for amount in (0, 50, 99, 100, 120):
            self.assertEqual(ns["fee"](amount), originals["fee"](amount), amount)
        # fee(0) returns before line 4, so only these four probes are recorded.
        self.assertEqual(
            probe_calls,
            [(50, 100, "GtE"), (99, 100, "GtE"), (100, 100, "GtE"), (120, 100, "GtE")],
        )

    def test_no_double_evaluation_with_side_effecting_operand(self) -> None:
        source = "def g(get):\n    return get() >= 10\n"
        counter: list[int] = []
        probe_calls: list[tuple] = []

        def probe(left, right, op_name):
            probe_calls.append((left, right, op_name))
            return probe_runtime.OPS[op_name](left, right)

        result = instrument.instrument_source(source, 2, ">=", file_label="m.py")
        self.assertEqual(result.status, "ok", result.reason)
        ns: dict = {"__tg_probe__": probe}
        exec(compile(result.source, "<instrumented-g>", "exec"), ns)
        value = ns["g"](lambda: (counter.append(1) or 7))
        self.assertIs(value, False)
        self.assertEqual(len(counter), 1)
        self.assertEqual(len(probe_calls), 1)
        self.assertEqual(probe_calls[0], (7, 10, "GtE"))

    def test_short_circuit_before_target_comparison_preserved(self) -> None:
        source = "def h(a, b):\n    return a is not None and a >= b\n"
        probe_calls: list[tuple] = []

        def probe(left, right, op_name):
            probe_calls.append((left, right, op_name))
            return probe_runtime.OPS[op_name](left, right)

        result = instrument.instrument_source(source, 2, ">=", file_label="m.py")
        self.assertEqual(result.status, "ok", result.reason)
        ns: dict = {"__tg_probe__": probe}
        exec(compile(result.source, "<instrumented-h>", "exec"), ns)
        # a is None -> ``a is not None`` short-circuits; target comparison never runs.
        self.assertIs(ns["h"](None, 5), False)
        self.assertEqual(probe_calls, [])
        self.assertIs(ns["h"](5, 3), True)
        self.assertEqual(probe_calls, [(5, 3, "GtE")])

    def test_chained_comparison_k_marked_unsupported(self) -> None:
        source = "def k(a, b, c):\n    return a < b < c\n"
        result = instrument.instrument_source(source, 2, "<", file_label="m.py")
        self.assertEqual(result.status, "unsupported_chained")
        self.assertIsNone(result.source)
        self.assertIn("chained", result.reason)
        self.assertEqual(result.site["expression"], "a < b < c")
        self.assertEqual(result.site["line"], 2)

    def test_ambiguous_two_and_comparisons_marked_unsupported(self) -> None:
        source = "def m(a, b, c, d):\n    return (a >= b) and (c >= d)\n"
        result = instrument.instrument_source(source, 2, ">=", file_label="m.py")
        self.assertEqual(result.status, "unsupported_ambiguous")
        self.assertIsNone(result.source)
        self.assertIn("ambiguous", result.reason)

    def test_operands_evaluated_once_in_order_and_probe_called_once(self) -> None:
        source = "def f(order):\n    return bump(order, 5) >= bump(order, 3)\n"
        bump_calls: list[str] = []

        def bump(tag, value):
            bump_calls.append(tag)
            return value

        probe_calls: list[tuple] = []

        def counting_probe(left, right, op_name):
            probe_calls.append((left, right, op_name))
            return probe_runtime.OPS[op_name](left, right)

        result, ns = _exec_instrumented(source, 2, ">=", counting_probe)
        ns["bump"] = bump
        self.assertIs(ns["f"]("x"), True)
        self.assertEqual(bump_calls, ["x", "x"])
        self.assertEqual(len(probe_calls), 1)
        self.assertEqual(probe_calls[0][0], 5)
        self.assertEqual(probe_calls[0][1], 3)
        self.assertEqual(probe_calls[0][2], "GtE")
        self.assertIn("bump(order, 5)", result.source)
        self.assertIn("bump(order, 3)", result.source)

    def test_short_circuit_semantics_preserved(self) -> None:
        source = (
            "def f(x, tag):\n"
            "    return x and (bump(tag) >= 10)\n"
            "\n"
            "def g(x, tag):\n"
            "    return x or (bump(tag) >= 10)\n"
        )
        bump_calls: list[str] = []

        def bump(tag):
            bump_calls.append(tag)
            return 20

        probe_calls = [0]

        def counting_probe(left, right, op_name):
            probe_calls[0] += 1
            return probe_runtime.OPS[op_name](left, right)

        _, ns = _exec_instrumented(source, 2, ">=", counting_probe)
        ns["bump"] = bump
        ns["__tg_probe__"] = counting_probe
        # Fix g's probe line: instrument_source only handles one target line, so
        # instrument line 5 separately for g.
        self.assertEqual(ns["f"](0, "a"), 0)
        self.assertEqual(bump_calls, [])
        self.assertEqual(probe_calls[0], 0)
        self.assertEqual(ns["f"](1, "b"), True)
        self.assertEqual(bump_calls, ["b"])
        self.assertEqual(probe_calls[0], 1)

        result_g = instrument.instrument_source(source, 5, ">=", file_label="m.py")
        self.assertEqual(result_g.status, "ok", result_g.reason)
        ns_g: dict = {"bump": bump, "__tg_probe__": counting_probe}
        exec(compile(result_g.source, "<instrumented-g>", "exec"), ns_g)
        before = len(bump_calls)
        self.assertIs(ns_g["g"](1, "c"), 1)
        self.assertEqual(len(bump_calls), before)
        self.assertIs(ns_g["g"](0, "d"), True)
        self.assertEqual(bump_calls[-1], "d")

    def test_probe_runtime_records_full_call(self) -> None:
        source = "def le(a, b):\n    return a <= b\n"
        probe_runtime.reset()
        result, ns = _exec_instrumented(source, 2, "<=", probe_runtime.tg_probe)
        self.assertEqual(result.site["operator_ast"], "LtE")
        probe_runtime.begin_call((3, 5), {})
        value = ns["le"](3, 5)
        probe_runtime.end_return(value)
        snap = probe_runtime.snapshot()
        self.assertEqual(snap["probe_count"], 1)
        self.assertEqual(snap["runtime_issues"], [])
        call = snap["calls"][0]
        self.assertEqual(call["args"], [3, 5])
        self.assertEqual(call["kwargs"], {})
        self.assertEqual(call["call_index"], 0)
        probe = call["probes"][0]
        self.assertEqual(probe["op"], "LtE")
        self.assertEqual(probe["left"], 3)
        self.assertEqual(probe["right"], 5)
        self.assertIs(probe["result"], True)
        self.assertEqual(probe["operand_types"], ["int", "int"])
        self.assertTrue(probe["primitive"])
        self.assertEqual(call["outcome"], {"outcome": "return", "return_value": True})

    def test_chained_comparison_unsupported(self) -> None:
        source = "def f(a, b):\n    return 0 <= a <= b\n"
        result = instrument.instrument_source(source, 2, "<=", file_label="x.py")
        self.assertEqual(result.status, "unsupported_chained")
        self.assertIsNone(result.source)
        self.assertEqual(result.site["expression"], "0 <= a <= b")

    def test_ambiguous_multiple_comparisons_unsupported(self) -> None:
        source = "def f(a, b):\n    return (a >= 1) + (b >= 2)\n"
        result = instrument.instrument_source(source, 2, ">=", file_label="x.py")
        self.assertEqual(result.status, "unsupported_ambiguous")
        self.assertIsNone(result.source)

    def test_probe_missing_when_no_matching_operator_on_line(self) -> None:
        result = instrument.instrument_source(FEE_ORIGINAL, 2, ">=", file_label="fee.py")
        self.assertEqual(result.status, "probe_missing")
        self.assertIsNone(result.source)
        self.assertEqual(result.site["line"], 2)

    def test_unknown_operator_symbol(self) -> None:
        result = instrument.instrument_source(FEE_ORIGINAL, 4, "===", file_label="fee.py")
        self.assertEqual(result.status, "unsupported_unknown_operator")
        self.assertIsNone(result.source)

    def test_syntax_error_unsupported(self) -> None:
        result = instrument.instrument_source("def f(:\n", 1, ">=", file_label="bad.py")
        self.assertEqual(result.status, "unsupported_syntax")
        self.assertIsNone(result.source)

    def test_all_supported_operators_map_to_expected_ast_names(self) -> None:
        self.assertEqual(instrument.SYMBOL_TO_AST[">="], "GtE")
        self.assertEqual(instrument.SYMBOL_TO_AST["=="], "Eq")
        self.assertEqual(instrument.SYMBOL_TO_AST["not in"], "NotIn")
        source = "def f(x):\n    return x is not None\n"
        result = instrument.instrument_source(source, 2, "is not", file_label="x.py")
        self.assertEqual(result.status, "ok", result.reason)
        self.assertEqual(result.site["operator_ast"], "IsNot")


class ProbeRuntimeTests(unittest.TestCase):
    def test_overloaded_comparison_detected_at_runtime(self) -> None:
        class Box:
            def __ge__(self, other):
                return True

        probe_runtime.reset()
        probe_runtime.begin_call((Box(),), {})
        outcome = probe_runtime.tg_probe(Box(), 1, "GtE")
        probe_runtime.end_return(outcome)
        snap = probe_runtime.snapshot()
        issues = [item["issue"] for item in snap["runtime_issues"]]
        self.assertIn("overloaded_comparison", issues)
        probe = snap["calls"][0]["probes"][0]
        self.assertFalse(probe["primitive"])
        self.assertEqual(probe["operand_types"], ["Box", "int"])
        self.assertIs(probe["result"], True)

    def test_comparison_raised_records_issue_and_reraises(self) -> None:
        class Boom:
            def __gt__(self, other):
                raise TypeError("no ordering")

        probe_runtime.reset()
        probe_runtime.begin_call((), {})
        with self.assertRaises(TypeError):
            probe_runtime.tg_probe(Boom(), 1, "Gt")
        issues = [item["issue"] for item in probe_runtime.snapshot()["runtime_issues"]]
        self.assertIn("comparison_raised", issues)

    def test_probe_outside_call_and_nested_call_issues(self) -> None:
        probe_runtime.reset()
        probe_runtime.tg_probe(1, 1, "Eq")
        issues = [item["issue"] for item in probe_runtime.snapshot()["runtime_issues"]]
        self.assertIn("probe_outside_call", issues)

        probe_runtime.reset()
        probe_runtime.begin_call((), {})
        probe_runtime.begin_call((), {})
        issues = [item["issue"] for item in probe_runtime.snapshot()["runtime_issues"]]
        self.assertIn("nested_call", issues)

    def test_safe_value_marks_non_json_values(self) -> None:
        self.assertIsNone(evidence.safe_value(None))
        self.assertIs(evidence.safe_value(True), True)
        self.assertEqual(evidence.safe_value(float("nan")), {"float": "nan"})
        self.assertEqual(evidence.safe_value(float("inf")), {"float": "inf"})
        self.assertEqual(evidence.safe_value(float("-inf")), {"float": "-inf"})
        self.assertEqual(evidence.safe_value(b"ab")["type"], "bytes")

        class Custom:
            def __repr__(self):
                return "Custom()"

        marker = evidence.safe_value(Custom())
        self.assertEqual(marker["type"], "Custom")
        self.assertEqual(marker["repr"], "Custom()")
        self.assertIs(marker["primitive"], False)
        self.assertFalse(evidence.is_primitive(Custom()))
        self.assertTrue(evidence.is_primitive(3))


if __name__ == "__main__":
    unittest.main()
