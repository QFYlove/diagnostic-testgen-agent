"""Pure feedback rendering for a classified differential evidence record.

Separate from rule classification: this module only turns
``(evidence, classification)`` into 1-4 short Chinese lines. It cites evidence
values when present but never hardcodes anything by test/function name.
"""

from __future__ import annotations

import json
from typing import Any


def _fmt(value: Any) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        text = repr(value)
    if len(text) > 80:
        text = text[:77] + "..."
    return text


def _first(values: Any) -> Any:
    if isinstance(values, list) and values:
        return values[0]
    return None


def _outcome_return(value: Any) -> str:
    if isinstance(value, dict):
        kind = value.get("outcome")
        if kind == "return":
            return _fmt(value.get("return_value"))
        if kind == "exception":
            return f"{value.get('exception_type')}({value.get('exception_message')})"
    return _fmt(value)


def render_feedback(evidence: dict[str, Any], classification: dict[str, Any]) -> str:
    """Render concise Chinese feedback for one test from evidence + classification."""
    if not isinstance(classification, dict):
        return "诊断结果缺失，标记为 UNKNOWN，不视为未覆盖或已杀死。"
    rule = classification.get("rule")
    diagnosis = classification.get("diagnosis", "UNKNOWN")
    reason = classification.get("reason", "")
    ev = evidence if isinstance(evidence, dict) else {}

    comp = ev.get("comparison_results") or {}
    obs = ev.get("observable_results") or {}
    cmp_o = _first(comp.get("original"))
    cmp_m = _first(comp.get("mutant"))
    obs_o = _first(obs.get("original"))
    obs_m = _first(obs.get("mutant"))

    if rule == "A":
        return (
            f"两版比较结果相同（{_fmt(cmp_o)}），可观察返回也相同（原版 {_outcome_return(obs_o)}，"
            f"变异版 {_outcome_return(obs_m)}）；当前输入未触发差异，建议补充能区分比较的边界输入"
            "（等于比较操作数及相邻值），而不是只加强断言。"
        )
    if rule == "B":
        return (
            f"两版比较结果不同（原版 {_fmt(cmp_o)}，变异版 {_fmt(cmp_m)}），可观察输出也不同"
            f"（原版 {_outcome_return(obs_o)}，变异版 {_outcome_return(obs_m)}），但原测试断言仍通过；"
            "建议先核实规格，再加强断言以覆盖该差异。"
        )
    if rule == "C":
        return (
            "目标函数已被调用，但目标比较表达式未执行（前置条件提前返回）；"
            "建议补充能到达该表达式的路径/前置条件输入。"
        )
    if rule == "D":
        return (
            f"两版比较结果不同（原版 {_fmt(cmp_o)}，变异版 {_fmt(cmp_m)}），"
            f"但可观察返回值相同（{_outcome_return(obs_o)}）；当前观察点无法体现差异，"
            "首版标记为 UNKNOWN，不判定等价。"
        )
    if rule == "F":
        failure = ev.get("mutant_test_failure") or {}
        ftype = failure.get("type") if isinstance(failure, dict) else None
        return (
            f"已检出：原版测试通过、变异版测试失败（{ftype or 'failure'}）；不再给出存活变异体诊断。"
        )
    detail = f"（{diagnosis}）" + (f"：{reason}" if reason else "")
    return f"证据不足或执行错误{detail}；标记为 UNKNOWN，不视为未覆盖或已杀死。"


__all__ = ["render_feedback"]
