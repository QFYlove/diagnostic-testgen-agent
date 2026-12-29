"""Proxy runtime executed inside the diagnostic subprocess driver.

``tg_probe`` is installed as the module-global ``__tg_probe__`` of the
instrumented module. It evaluates the comparison exactly once, records the
operands/result/outcome into the active :class:`Recorder`, and returns the
comparison result unchanged.
"""

from __future__ import annotations

import operator
from typing import Any

from .evidence import is_primitive, safe_value, type_name

OPS = {
    "Eq": operator.eq,
    "NotEq": operator.ne,
    "Lt": operator.lt,
    "LtE": operator.le,
    "Gt": operator.gt,
    "GtE": operator.ge,
    "Is": operator.is_,
    "IsNot": operator.is_not,
    "In": lambda a, b: a in b,
    "NotIn": lambda a, b: a not in b,
}


class Recorder:
    """Collects target-function calls, probe evaluations and runtime issues."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.runtime_issues: list[dict[str, Any]] = []
        self._stack: list[dict[str, Any]] = []
        self._call_counter = -1

    def add_issue(self, kind: str, **detail: Any) -> None:
        issue: dict[str, Any] = {"issue": kind}
        for key, value in detail.items():
            issue[key] = safe_value(value)
        self.runtime_issues.append(issue)

    def begin_call(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        if self._stack:
            self.add_issue("nested_call", call_index=self._call_counter)
        self._call_counter += 1
        record: dict[str, Any] = {
            "version": None,
            "call_index": self._call_counter,
            "args": [safe_value(a) for a in args],
            "kwargs": {str(k): safe_value(v) for k, v in kwargs.items()},
            "probes": [],
            "outcome": None,
        }
        self.calls.append(record)
        self._stack.append(record)

    def current_call(self) -> dict[str, Any] | None:
        return self._stack[-1] if self._stack else None

    def record_probe(
        self,
        left: Any,
        right: Any,
        op_ast_name: str,
        result: Any,
        operand_types: list[str],
        primitive: bool,
    ) -> None:
        call = self.current_call()
        if call is None:
            self.add_issue("probe_outside_call", op=op_ast_name)
            return
        call["probes"].append(
            {
                "left": safe_value(left),
                "right": safe_value(right),
                "op": op_ast_name,
                "result": safe_value(result),
                "operand_types": list(operand_types),
                "primitive": bool(primitive),
            }
        )

    def end_return(self, value: Any) -> None:
        call = self.current_call()
        if call is None:
            self.add_issue("end_without_call", outcome="return")
            return
        call["outcome"] = {"outcome": "return", "return_value": safe_value(value)}
        self._stack.pop()

    def end_exception(self, exc: BaseException) -> None:
        call = self.current_call()
        if call is None:
            self.add_issue("end_without_call", outcome="exception")
            return
        call["outcome"] = {
            "outcome": "exception",
            "exception_type": type(exc).__name__,
            "exception_message": str(exc)[:300],
        }
        self._stack.pop()

    def snapshot(self) -> dict[str, Any]:
        probe_count = sum(len(call.get("probes") or []) for call in self.calls)
        return {
            "calls": self.calls,
            "runtime_issues": self.runtime_issues,
            "probe_count": probe_count,
        }


# Module-level singleton used by the runner (one subprocess = one test run).
_ACTIVE: Recorder | None = None


def reset() -> Recorder:
    """Create a fresh active recorder and return it."""
    global _ACTIVE
    _ACTIVE = Recorder()
    return _ACTIVE


def get_recorder() -> Recorder:
    global _ACTIVE
    if _ACTIVE is None:
        _ACTIVE = Recorder()
    return _ACTIVE


def begin_call(args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
    get_recorder().begin_call(args, kwargs)


def end_return(value: Any) -> None:
    get_recorder().end_return(value)


def end_exception(exc: BaseException) -> None:
    get_recorder().end_exception(exc)


def add_issue(kind: str, **detail: Any) -> None:
    get_recorder().add_issue(kind, **detail)


def snapshot() -> dict[str, Any]:
    return get_recorder().snapshot()


def tg_probe(left: Any, right: Any, op_ast_name: str) -> Any:
    """Evaluate one comparison once and record it; return the comparison result."""
    recorder = get_recorder()
    op = OPS.get(op_ast_name)
    operand_types = [type_name(left), type_name(right)]
    if op is None:
        recorder.add_issue("unknown_operator", op=op_ast_name)
        raise ValueError(f"unsupported comparison operator: {op_ast_name!r}")
    primitive = is_primitive(left) and is_primitive(right)
    try:
        result = op(left, right)
    except BaseException as exc:  # noqa: BLE001 - recorded then re-raised unchanged
        recorder.add_issue(
            "comparison_raised",
            op=op_ast_name,
            exception_type=type(exc).__name__,
            operand_types=operand_types,
        )
        raise
    if not primitive:
        recorder.add_issue(
            "overloaded_comparison",
            op=op_ast_name,
            operand_types=operand_types,
        )
    recorder.record_probe(left, right, op_ast_name, result, operand_types, primitive)
    return result


__all__ = [
    "OPS",
    "Recorder",
    "tg_probe",
    "begin_call",
    "end_return",
    "end_exception",
    "add_issue",
    "snapshot",
    "reset",
    "get_recorder",
]
