"""AST instrumentation of ONE target comparison expression.

Supports a single simple comparison on one source line. Chained comparisons
(``a < b < c``), ambiguous multiple comparisons on the same line and
overloaded comparisons (detected at runtime by ``probe_runtime``) are marked
unsupported.

Semantics: the comparison is replaced by ``__tg_probe__(left, right, "<Op>")``
where the original operand nodes are moved (not copied) into the call
arguments. Python evaluates call arguments left-to-right, so each operand is
evaluated exactly once in the same order as the original comparison. Only the
``ast.Compare`` node itself is replaced, so surrounding boolean operators,
conditional expressions, loops and exception handlers keep their original
short-circuit behaviour before and after the probe.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any, Optional

SYMBOL_TO_AST = {
    ">=": "GtE",
    "<=": "LtE",
    ">": "Gt",
    "<": "Lt",
    "==": "Eq",
    "!=": "NotEq",
    "is": "Is",
    "is not": "IsNot",
    "in": "In",
    "not in": "NotIn",
}

PROBE_FUNCTION_NAME = "__tg_probe__"


@dataclass
class InstrumentationResult:
    status: str
    source: Optional[str]
    site: dict[str, Any]
    reason: str


def _base_site(file_label: str, line: int, operator_symbol: str) -> dict[str, Any]:
    return {
        "file": file_label,
        "line": int(line),
        "col_start": None,
        "col_end": None,
        "expression": "",
        "operator_ast": None,
        "operator_symbol": operator_symbol,
    }


def _site_for(
    source: str,
    node: ast.Compare,
    file_label: str,
    line: int,
    expected: str,
    operator_symbol: str,
) -> dict[str, Any]:
    segment = ""
    try:
        segment = ast.get_source_segment(source, node) or ""
    except Exception:  # noqa: BLE001 - source segment is best effort metadata only
        segment = ""
    return {
        "file": file_label,
        "line": int(line),
        "col_start": node.col_offset,
        "col_end": node.end_col_offset,
        "expression": segment,
        "operator_ast": expected,
        "operator_symbol": operator_symbol,
    }


class _ReplaceCompare(ast.NodeTransformer):
    """Replace exactly the target Compare node with a probe call."""

    def __init__(self, target: ast.Compare, expected: str) -> None:
        self._target = target
        self._expected = expected

    def visit_Compare(self, node: ast.Compare) -> Any:
        if node is self._target:
            call = ast.Call(
                func=ast.Name(id=PROBE_FUNCTION_NAME, ctx=ast.Load()),
                args=[node.left, node.comparators[0], ast.Constant(value=self._expected)],
                keywords=[],
            )
            return ast.copy_location(call, node)
        return self.generic_visit(node)


def instrument_source(
    source: str,
    line: int,
    operator_symbol: str,
    *,
    file_label: str = "",
) -> InstrumentationResult:
    """Instrument the single comparison at ``line`` matching ``operator_symbol``.

    Returns an :class:`InstrumentationResult`. ``status`` is ``"ok"`` when the
    module source was rewritten, otherwise one of the ``unsupported_*`` /
    ``probe_missing`` codes. No decision here depends on function names, test
    names or constant values.
    """
    base_site = _base_site(file_label, line, operator_symbol)
    expected = SYMBOL_TO_AST.get(operator_symbol)
    if expected is None:
        return InstrumentationResult(
            status="unsupported_unknown_operator",
            source=None,
            site=base_site,
            reason=f"unknown comparison operator: {operator_symbol!r}",
        )
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        reason = f"source is not valid Python: {exc.msg} (line {exc.lineno})"
        return InstrumentationResult(
            status="unsupported_syntax",
            source=None,
            site=base_site,
            reason=reason,
        )

    compares = [
        node for node in ast.walk(tree) if isinstance(node, ast.Compare) and node.lineno == line
    ]
    matches = [
        node
        for node in compares
        if len(node.ops) == 1 and type(node.ops[0]).__name__ == expected
    ]

    if len(matches) > 1:
        site = _site_for(source, matches[0], file_label, line, expected, operator_symbol)
        return InstrumentationResult(
            status="unsupported_ambiguous",
            source=None,
            site=site,
            reason=f"ambiguous: {len(matches)} comparisons with operator {operator_symbol!r} on line {line}",
        )
    if not matches:
        chained = [
            node
            for node in compares
            if len(node.ops) != 1 and any(type(op).__name__ == expected for op in node.ops)
        ]
        if chained:
            site = _site_for(source, chained[0], file_label, line, expected, operator_symbol)
            return InstrumentationResult(
                status="unsupported_chained",
                source=None,
                site=site,
                reason=f"chained comparison containing {operator_symbol!r} on line {line}",
            )
        return InstrumentationResult(
            status="probe_missing",
            source=None,
            site=base_site,
            reason=f"no single comparison with operator {operator_symbol!r} on line {line}",
        )

    target = matches[0]
    site = _site_for(source, target, file_label, line, expected, operator_symbol)
    transformer = _ReplaceCompare(target, expected)
    new_tree = transformer.visit(tree)
    ast.fix_missing_locations(new_tree)
    try:
        instrumented = ast.unparse(new_tree)
    except Exception as exc:  # noqa: BLE001 - defensive; unparse should not fail
        return InstrumentationResult(
            status="unsupported_syntax",
            source=None,
            site=site,
            reason=f"could not unparse instrumented source: {type(exc).__name__}",
        )
    return InstrumentationResult(status="ok", source=instrumented, site=site, reason="")


__all__ = [
    "SYMBOL_TO_AST",
    "PROBE_FUNCTION_NAME",
    "InstrumentationResult",
    "instrument_source",
]
