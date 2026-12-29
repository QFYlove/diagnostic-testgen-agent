"""Evidence schema constants and JSON-safe value helpers (no I/O).

The diagnostic evidence record is kept as a plain dictionary so it can be
serialized to ``evidence.jsonl`` without a custom encoder.
"""

from __future__ import annotations

import math
from typing import Any, Tuple

EVIDENCE_SCHEMA = "diag-evidence/1"
DIAGNOSIS_SCHEMA = "diag-diagnosis/1"
FIXTURE_SCHEMA = "diag-fixture/1"

# Version block status values.
VERSION_STATUSES = ("ok", "timeout", "error", "unsupported")

# Instrumentation status values (see ``instrument.InstrumentationResult``).
INSTRUMENT_STATUSES = (
    "ok",
    "probe_missing",
    "unsupported_chained",
    "unsupported_ambiguous",
    "unsupported_unknown_operator",
    "unsupported_syntax",
)

# Alignment values between original and mutant executions.
ALIGNMENT_VALUES = (
    "aligned",
    "no_target_call",
    "call_count_mismatch",
    "argument_mismatch",
    "probe_count_mismatch",
    "multiple_probe_evaluations",
    "reachability_mismatch",
    "unsupported",
)

# Top-level evidence status values.
EVIDENCE_STATUSES = ("ok", "timeout", "error", "unsupported", "insufficient")

# Rule / status / diagnosis codes.
RULES = ("A", "B", "C", "D", "E", "F")
CLASSIFICATION_STATUSES = ("DIAGNOSED", "UNKNOWN", "EXECUTION_ERROR", "DETECTED")
EQUIVALENCE_UNKNOWN = "NOT_DETERMINED"

REASON_UNSTABLE = "unstable_replay"
REASON_INSTRUMENTATION_CHANGED = "instrumentation_changed_test_outcome"
REASON_RUNTIME_ISSUE_PREFIX = "runtime_issue:"

_PRIMITIVE_TYPES = (type(None), bool, int, float, str, bytes)


def type_name(value: Any) -> str:
    """Return the Python type name of ``value``."""
    return type(value).__name__


def is_primitive(value: Any) -> bool:
    """True for the supported primitive operand types only.

    Exact builtin types are required so custom subclasses that overload
    comparison operators are treated as non-primitive.
    """
    return type(value) in _PRIMITIVE_TYPES


def safe_value(value: Any) -> Any:
    """Convert ``value`` to a JSON-safe representation without calling ``str``.

    * ``None`` / ``bool`` / ``int`` / ``str`` are returned unchanged.
    * finite ``float`` is returned unchanged; ``nan`` / ``inf`` become a marker
      dict such as ``{"float": "nan"}``.
    * ``bytes`` becomes ``{"type": "bytes", "repr": ...}``.
    * any other object becomes ``{"type": ..., "repr": ..., "primitive": False}``
      with ``repr`` truncated to 200 characters.
    """
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if math.isnan(value):
            return {"float": "nan"}
        if math.isinf(value):
            return {"float": "inf"} if value > 0 else {"float": "-inf"}
        return value
    if isinstance(value, bytes):
        return {"type": "bytes", "repr": repr(value)[:200]}
    return {"type": type(value).__name__, "repr": repr(value)[:200], "primitive": False}


def values_equal(left: Any, right: Any) -> bool:
    """Compare two JSON-safe evidence values.

    Dict-shaped values (type markers / float markers) are compared by ``repr``;
    ``bool`` and ``int`` are kept distinct (``True != 1``).
    """
    if isinstance(left, dict) or isinstance(right, dict):
        return repr(left) == repr(right)
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return left == right


def dedupe_reasons(reasons: list[str]) -> list[str]:
    """Drop empty/duplicate reason strings while preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for reason in reasons:
        if not reason:
            continue
        text = str(reason)
        if text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


def has_runtime_issue(reasons: list[str]) -> bool:
    return any(str(r).startswith(REASON_RUNTIME_ISSUE_PREFIX) for r in reasons)


def runtime_issue_kinds(reasons: list[str]) -> list[str]:
    kinds: list[str] = []
    for reason in reasons:
        text = str(reason)
        if text.startswith(REASON_RUNTIME_ISSUE_PREFIX):
            kinds.append(text[len(REASON_RUNTIME_ISSUE_PREFIX) :])
    return kinds


def split_test_dict(test: dict[str, Any] | None) -> Tuple[bool | None, dict[str, Any] | None]:
    """Normalize a driver ``test`` dict into ``(passed, outcome)``."""
    if not isinstance(test, dict):
        return None, None
    passed = test.get("passed")
    if not isinstance(passed, bool):
        return None, None
    outcome = {
        "passed": passed,
        "error_type": test.get("error_type"),
        "error_message": test.get("error_message"),
    }
    return passed, outcome


__all__ = [
    "EVIDENCE_SCHEMA",
    "DIAGNOSIS_SCHEMA",
    "FIXTURE_SCHEMA",
    "VERSION_STATUSES",
    "INSTRUMENT_STATUSES",
    "ALIGNMENT_VALUES",
    "EVIDENCE_STATUSES",
    "RULES",
    "CLASSIFICATION_STATUSES",
    "EQUIVALENCE_UNKNOWN",
    "REASON_UNSTABLE",
    "REASON_INSTRUMENTATION_CHANGED",
    "REASON_RUNTIME_ISSUE_PREFIX",
    "type_name",
    "is_primitive",
    "safe_value",
    "values_equal",
    "dedupe_reasons",
    "has_runtime_issue",
    "runtime_issue_kinds",
    "split_test_dict",
]
