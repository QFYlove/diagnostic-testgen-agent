"""Pure rule classification for differential evidence.

Classification only: no I/O, no feedback text, and only stdlib imports. The
rules inspect evidence fields exclusively -- never function names, test names
or constant values. Decision order follows the prototype specification
(A input not triggering, B comparison+observable differ, C not reached,
D observation point cannot reflect difference, E insufficient/error, F detected).
"""

from __future__ import annotations

from typing import Any

_RULE_A = "INPUT_DOES_NOT_TRIGGER_DIFFERENCE"
_RULE_B = "COMPARISON_AND_OBSERVABLE_DIFFER"
_RULE_C = "TARGET_EXPRESSION_NOT_REACHED"
_RULE_D = "OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE"

_ALIGNMENT_DIAGNOSIS = {
    "call_count_mismatch": "CALL_COUNT_MISMATCH",
    "argument_mismatch": "ARGUMENT_MISMATCH",
    "probe_count_mismatch": "PROBE_COUNT_MISMATCH",
    "multiple_probe_evaluations": "MULTIPLE_PROBE_EVALUATIONS",
    "reachability_mismatch": "REACHABILITY_MISMATCH",
}

_REQUIRED_TOP = (
    "evidence_status",
    "versions",
    "original_test_passed",
    "mutant_test_passed",
    "stable",
    "alignment",
)
_REQUIRED_VERSION = ("status", "instrument_status", "calls", "called", "reached")


def _result(
    rule: str,
    status: str,
    diagnosis: str,
    reason: str,
    *,
    evidence_sufficient: bool,
    survivor_feedback: bool = False,
) -> dict[str, Any]:
    return {
        "rule": rule,
        "status": status,
        "diagnosis": diagnosis,
        "reason": reason,
        "evidence_sufficient": evidence_sufficient,
        "equivalent": "NOT_DETERMINED",
        "survivor_feedback": survivor_feedback,
    }


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, dict) or isinstance(right, dict):
        return repr(left) == repr(right)
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return left == right


def _collect_reasons(evidence: dict[str, Any]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    sources: list[Any] = [evidence.get("reasons")]
    versions = evidence.get("versions")
    if isinstance(versions, dict):
        for name in ("original", "mutant"):
            block = versions.get(name)
            if isinstance(block, dict):
                sources.append(block.get("reasons"))
    for source in sources:
        if not isinstance(source, list):
            continue
        for item in source:
            text = str(item)
            if text and text not in seen:
                seen.add(text)
                out.append(text)
    return out


def _reasons_text(reasons: list[str], fallback: str) -> str:
    if not reasons:
        return fallback
    return "; ".join(reasons)


def _is_shaped(evidence: Any) -> bool:
    if not isinstance(evidence, dict):
        return False
    if any(key not in evidence for key in _REQUIRED_TOP):
        return False
    versions = evidence.get("versions")
    if not isinstance(versions, dict):
        return False
    for name in ("original", "mutant"):
        block = versions.get(name)
        if not isinstance(block, dict):
            return False
        if any(key not in block for key in _REQUIRED_VERSION):
            return False
    return True


def classify(evidence: dict[str, Any]) -> dict[str, Any]:
    """Classify one evidence record into rule A-F with a status and reason."""
    if not _is_shaped(evidence):
        return _result(
            "E",
            "UNKNOWN",
            "MALFORMED_EVIDENCE",
            "evidence record is missing required fields",
            evidence_sufficient=False,
        )

    versions = evidence["versions"]
    orig = versions["original"]
    mutant = versions["mutant"]
    reasons = _collect_reasons(evidence)
    evidence_status = evidence.get("evidence_status")
    statuses = (orig.get("status"), mutant.get("status"))

    # 1) Timeout / execution error.
    if evidence_status in ("timeout", "error") or any(s in ("timeout", "error") for s in statuses):
        timeout = evidence_status == "timeout" or "timeout" in statuses
        diagnosis = "EXECUTION_TIMEOUT" if timeout else "EXECUTION_ERROR"
        return _result(
            "E",
            "EXECUTION_ERROR",
            diagnosis,
            _reasons_text(reasons, "differential execution failed"),
            evidence_sufficient=False,
        )

    # 2) The original test must pass without probes.
    if evidence.get("original_test_passed") is not True:
        return _result(
            "E",
            "UNKNOWN",
            "ORIGINAL_TEST_FAILED",
            "original test does not pass without probes",
            evidence_sufficient=False,
        )

    # 3) Already detected: original passes, mutant fails.
    if evidence.get("mutant_test_passed") is False:
        failure = evidence.get("mutant_test_failure")
        ftype = "failure"
        if isinstance(failure, dict) and failure.get("type"):
            ftype = str(failure["type"])
        return _result(
            "F",
            "DETECTED",
            "DETECTED",
            f"original passes, mutant fails with {ftype}",
            evidence_sufficient=True,
        )

    # 4) Unstable replay.
    if not evidence.get("stable"):
        return _result(
            "E",
            "UNKNOWN",
            "UNSTABLE_REPLAY",
            _reasons_text(reasons, "instrumented replays disagree"),
            evidence_sufficient=False,
        )

    # 5) Unsupported instrumentation or runtime issues.
    inst_statuses = (orig.get("instrument_status"), mutant.get("instrument_status"))
    issue_kinds = [r[len("runtime_issue:") :] for r in reasons if r.startswith("runtime_issue:")]
    changed = "instrumentation_changed_test_outcome" in reasons
    if (
        evidence_status == "unsupported"
        or any(s != "ok" for s in inst_statuses)
        or issue_kinds
        or changed
    ):
        if "overloaded_comparison" in issue_kinds:
            diagnosis = "UNSUPPORTED_OVERLOADED_COMPARISON"
        elif "unsupported_chained" in inst_statuses:
            diagnosis = "UNSUPPORTED_CHAINED_COMPARISON"
        elif "unsupported_ambiguous" in inst_statuses:
            diagnosis = "UNSUPPORTED_AMBIGUOUS_EXPRESSION"
        elif "probe_missing" in inst_statuses:
            diagnosis = "PROBE_MISSING"
        else:
            diagnosis = "UNSUPPORTED_EXPRESSION"
        return _result(
            "E",
            "UNKNOWN",
            diagnosis,
            _reasons_text(reasons, diagnosis.lower()),
            evidence_sufficient=False,
        )

    # 6) Target function never called.
    if (
        orig.get("called") is False
        or mutant.get("called") is False
        or evidence.get("alignment") == "no_target_call"
    ):
        return _result(
            "E",
            "UNKNOWN",
            "NO_TARGET_CALL",
            "target function was never called",
            evidence_sufficient=False,
        )

    # 7) Alignment failures.
    alignment = evidence.get("alignment")
    if alignment != "aligned":
        diagnosis = _ALIGNMENT_DIAGNOSIS.get(str(alignment), "UNSUPPORTED_ALIGNMENT")
        return _result(
            "E",
            "UNKNOWN",
            diagnosis,
            f"alignment={alignment}",
            evidence_sufficient=False,
        )

    # 8) Function called but the target expression was never reached.
    if orig.get("reached") is False and mutant.get("reached") is False:
        return _result(
            "C",
            "DIAGNOSED",
            _RULE_C,
            "target function was called but the target expression was not reached",
            evidence_sufficient=True,
            survivor_feedback=True,
        )

    # 9) Per aligned call pattern.
    calls_o = orig.get("calls")
    calls_m = mutant.get("calls")
    if not isinstance(calls_o, list) or not isinstance(calls_m, list) or not calls_o:
        return _result(
            "E",
            "UNKNOWN",
            "UNSUPPORTED_ALIGNMENT",
            "call records are missing after alignment",
            evidence_sufficient=False,
        )
    if len(calls_o) != len(calls_m):
        return _result(
            "E",
            "UNKNOWN",
            "CALL_COUNT_MISMATCH",
            "call count differs between versions",
            evidence_sufficient=False,
        )

    patterns: list[str | None] = []
    for call_o, call_m in zip(calls_o, calls_m):
        if not isinstance(call_o, dict) or not isinstance(call_m, dict):
            return _result(
                "E",
                "UNKNOWN",
                "MALFORMED_EVIDENCE",
                "call record is not an object",
                evidence_sufficient=False,
            )
        probes_o = call_o.get("probes") or []
        probes_m = call_m.get("probes") or []
        if len(probes_o) > 1 or len(probes_m) > 1:
            return _result(
                "E",
                "UNKNOWN",
                "MULTIPLE_PROBE_EVALUATIONS",
                "a single call evaluated the probe more than once",
                evidence_sufficient=False,
            )
        if len(probes_o) != len(probes_m):
            return _result(
                "E",
                "UNKNOWN",
                "PROBE_COUNT_MISMATCH",
                "probe evaluation count differs between versions",
                evidence_sufficient=False,
            )
        if probes_o:
            probe_result_o = probes_o[0].get("result") if isinstance(probes_o[0], dict) else None
            probe_result_m = probes_m[0].get("result") if isinstance(probes_m[0], dict) else None
            cmp_diff = not _values_equal(probe_result_o, probe_result_m)
        else:
            cmp_diff = False
        obs_diff = not _values_equal(call_o.get("outcome"), call_m.get("outcome"))
        if cmp_diff and obs_diff:
            patterns.append("B")
        elif cmp_diff and not obs_diff:
            patterns.append("D")
        elif not cmp_diff and not obs_diff:
            patterns.append("A")
        else:
            patterns.append(None)

    if any(p is None for p in patterns):
        return _result(
            "E",
            "UNKNOWN",
            "UNCLASSIFIED_DIFFERENCE_PATTERN",
            "observable outcome differs while the comparison result does not",
            evidence_sufficient=False,
        )
    unique = sorted({str(p) for p in patterns})
    if len(unique) != 1:
        return _result(
            "E",
            "UNKNOWN",
            "MIXED_CALL_PATTERNS",
            "calls produced mixed patterns: " + ",".join(unique),
            evidence_sufficient=False,
        )
    pattern = unique[0]

    # 10) Final mapping.
    if pattern == "A":
        return _result(
            "A",
            "DIAGNOSED",
            _RULE_A,
            "both versions produced the same comparison result and the same observable outcome",
            evidence_sufficient=True,
            survivor_feedback=True,
        )
    if pattern == "B":
        return _result(
            "B",
            "DIAGNOSED",
            _RULE_B,
            "comparison result and observable outcome differ while the original test passes",
            evidence_sufficient=True,
            survivor_feedback=True,
        )
    if pattern == "D":
        return _result(
            "D",
            "UNKNOWN",
            _RULE_D,
            "comparison result differs but the observable outcome is identical",
            evidence_sufficient=True,
            survivor_feedback=False,
        )
    return _result(
        "E",
        "UNKNOWN",
        "UNCLASSIFIED_DIFFERENCE_PATTERN",
        "difference pattern could not be classified",
        evidence_sufficient=False,
    )


__all__ = ["classify"]
