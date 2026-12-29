"""Differential evidence collection for one (sample, test) pair.

Collects evidence only: it runs the instrumented original and mutant modules
twice each (stability), runs both without probes (plain rerun), checks that
instrumentation and plain test outcomes agree, and aligns target-function
calls across versions. Classification and feedback are separate modules.

Every path stored in the evidence record is fixture-relative (POSIX); temp
directories and absolute paths are never included.
"""

from __future__ import annotations

import ast
import json
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

from . import evidence as ev
from . import instrument
from .python_sample import PythonPureFunctionSampleAdapter


def _rel_posix(value: Any, fixture_dir: Path) -> str:
    text = str(value)
    path = Path(text)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(fixture_dir.resolve()).as_posix()
        except ValueError:
            return path.name
    return PurePosixPath(text.replace("\\", "/")).as_posix()


def _normalize_test(test: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(test, dict):
        return None
    return {
        "passed": bool(test.get("passed")) if isinstance(test.get("passed"), bool) else None,
        "error_type": test.get("error_type"),
        "error_message": test.get("error_message"),
    }


def _test_source(fixture_dir: Path, test_rel: str, test_name: str) -> str:
    path = fixture_dir / test_rel
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return text[:600]
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == test_name:
            try:
                segment = ast.get_source_segment(text, node)
            except Exception:  # noqa: BLE001 - best effort metadata
                segment = None
            if segment:
                return segment[:600]
    return text[:600]


def _json_key(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _json_equal(left: Any, right: Any) -> bool:
    return _json_key(left) == _json_key(right)


def _scrub(text: str, replacements: list[tuple[str, str]]) -> str:
    out = str(text or "")
    for old, new in sorted(replacements, key=lambda p: len(p[0]), reverse=True):
        if old:
            out = out.replace(old, new)
    return out


def _base_version(version: str, instrument_status: str, site: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": version,
        "status": "ok",
        "instrument_status": instrument_status,
        "site": site,
        "called": False,
        "reached": False,
        "calls": [],
        "probe_count": 0,
        "test_passed": None,
        "test_outcome": None,
        "test_passed_plain": None,
        "test_outcome_plain": None,
        "stable": False,
        "duration_ms": 0.0,
        "reasons": [],
    }


def _run_plain(adapter, version, sample, source, test_abs, test_name, work_base):
    return adapter.run(
        version,
        sample["module"],
        sample["function"],
        source,
        test_abs,
        test_name,
        work_base,
        instrumented=False,
    )


def _collect_version(
    version: str,
    sample: dict[str, Any],
    test_abs: Path,
    test_name: str,
    fixture_dir: Path,
    adapter: PythonPureFunctionSampleAdapter,
    work_base: Path,
    scrubber: list[tuple[str, str]],
) -> dict[str, Any]:
    mutation = sample["mutation"]
    line = int(mutation["line"])
    operator_key = "operator_original" if version == "original" else "operator_mutated"
    operator = mutation.get(operator_key)
    file_label = str(mutation.get("file") or Path(str(sample[version])).name)

    try:
        source = (fixture_dir / sample[version]).read_text(encoding="utf-8")
    except OSError:
        block = _base_version(version, "probe_missing", {})
        block["status"] = "error"
        block["reasons"] = ["source_unreadable"]
        return block

    inst = instrument.instrument_source(
        source, line, str(operator), file_label=file_label
    )

    if inst.status != "ok" or inst.source is None:
        block = _base_version(version, inst.status, inst.site)
        block["status"] = "unsupported"
        block["reasons"] = [inst.status]
        plain = _run_plain(adapter, version, sample, source, test_abs, test_name, work_base)
        block["duration_ms"] = round(float(plain.get("duration_ms") or 0.0), 3)
        if plain["status"] == "ok":
            outcome = _normalize_test((plain.get("result") or {}).get("test"))
            block["test_passed_plain"] = outcome["passed"] if outcome else None
            block["test_outcome_plain"] = outcome
        else:
            block["reasons"].append(_scrub(plain.get("reason", ""), scrubber)[:300])
        block["reasons"] = ev.dedupe_reasons(block["reasons"])
        return block

    block = _base_version(version, inst.status, inst.site)
    run1 = adapter.run(
        version, sample["module"], sample["function"], inst.source, test_abs, test_name, work_base, instrumented=True
    )
    run2 = adapter.run(
        version, sample["module"], sample["function"], inst.source, test_abs, test_name, work_base, instrumented=True
    )
    plain = _run_plain(adapter, version, sample, source, test_abs, test_name, work_base)
    duration = sum(float(r.get("duration_ms") or 0.0) for r in (run1, run2, plain))
    block["duration_ms"] = round(duration, 3)
    reasons: list[str] = []

    if plain["status"] == "ok":
        outcome = _normalize_test((plain.get("result") or {}).get("test"))
        block["test_passed_plain"] = outcome["passed"] if outcome else None
        block["test_outcome_plain"] = outcome
    else:
        reasons.append(_scrub(plain.get("reason", ""), scrubber)[:300])

    failed = [r for r in (run1, run2) if r["status"] != "ok"]
    if failed:
        first = failed[0]
        block["status"] = first["status"]  # "timeout" or "error"
        reasons.append(_scrub(first.get("reason", ""), scrubber)[:300])
        ok_runs = [r for r in (run1, run2) if r["status"] == "ok"]
        if ok_runs:
            data = ok_runs[0].get("result") or {}
            calls = data.get("calls") or []
            for call in calls:
                if isinstance(call, dict):
                    call["version"] = version
            block["calls"] = calls
            block["probe_count"] = sum(len(c.get("probes") or []) for c in calls)
            block["called"] = len(calls) > 0
            block["reached"] = block["probe_count"] > 0
            outcome = _normalize_test(data.get("test"))
            block["test_passed"] = outcome["passed"] if outcome else None
            block["test_outcome"] = outcome
        block["reasons"] = ev.dedupe_reasons(reasons)
        return block

    data1 = run1.get("result") or {}
    data2 = run2.get("result") or {}
    calls1 = data1.get("calls") or []
    calls2 = data2.get("calls") or []
    for call in calls1:
        if isinstance(call, dict):
            call["version"] = version
    for call in calls2:
        if isinstance(call, dict):
            call["version"] = version
    test1 = _normalize_test(data1.get("test"))
    test2 = _normalize_test(data2.get("test"))
    block["test_passed"] = test1["passed"] if test1 else None
    block["test_outcome"] = test1
    block["calls"] = calls1
    block["probe_count"] = sum(len(c.get("probes") or []) for c in calls1)
    block["called"] = len(calls1) > 0
    block["reached"] = block["probe_count"] > 0
    block["stable"] = bool(_json_equal(calls1, calls2) and _json_equal(test1, test2))
    if not block["stable"]:
        reasons.append(ev.REASON_UNSTABLE)

    for data in (data1, data2):
        issues = data.get("runtime_issues") or []
        for issue in issues:
            if isinstance(issue, dict) and issue.get("issue"):
                reasons.append(f"{ev.REASON_RUNTIME_ISSUE_PREFIX}{issue['issue']}")

    if plain["status"] == "ok":
        plain_outcome = block["test_outcome_plain"]
        if test1 is not None and plain_outcome is not None and not _json_equal(test1, plain_outcome):
            reasons.append(ev.REASON_INSTRUMENTATION_CHANGED)
    elif block["status"] == "ok":
        block["status"] = plain["status"]

    block["reasons"] = ev.dedupe_reasons(reasons)
    return block


def _compute_alignment(orig: dict[str, Any], mutant: dict[str, Any]) -> str:
    statuses = (orig.get("status"), mutant.get("status"))
    inst_statuses = (orig.get("instrument_status"), mutant.get("instrument_status"))
    if any(s != "ok" for s in statuses) or any(s != "ok" for s in inst_statuses):
        return "unsupported"
    reasons = list(orig.get("reasons") or []) + list(mutant.get("reasons") or [])
    if ev.has_runtime_issue(reasons):
        return "unsupported"
    calls_o = orig.get("calls") or []
    calls_m = mutant.get("calls") or []
    if not calls_o and not calls_m:
        return "no_target_call"
    if len(calls_o) != len(calls_m):
        return "call_count_mismatch"
    for left, right in zip(calls_o, calls_m):
        if not _json_equal(left.get("args"), right.get("args")) or not _json_equal(
            left.get("kwargs"), right.get("kwargs")
        ):
            return "argument_mismatch"
    for left, right in zip(calls_o, calls_m):
        if len(left.get("probes") or []) != len(right.get("probes") or []):
            return "probe_count_mismatch"
    for left, right in zip(calls_o, calls_m):
        if len(left.get("probes") or []) > 1 or len(right.get("probes") or []) > 1:
            return "multiple_probe_evaluations"
    if bool(orig.get("reached")) != bool(mutant.get("reached")):
        return "reachability_mismatch"
    return "aligned"


def _probe_value(call: dict[str, Any]) -> Any:
    probes = call.get("probes") or []
    if not probes:
        return None
    if len(probes) == 1:
        return probes[0].get("result")
    return [p.get("result") for p in probes]


def _overall_stable(orig: dict[str, Any], mutant: dict[str, Any]) -> bool:
    statuses = (orig.get("status"), mutant.get("status"))
    if all(s == "unsupported" for s in statuses):
        return True
    if any(s == "unsupported" for s in statuses):
        others = [v for v in (orig, mutant) if v.get("status") != "unsupported"]
        return all(bool(v.get("stable")) for v in others)
    if any(s in ("timeout", "error") for s in statuses):
        return False
    return bool(orig.get("stable") and mutant.get("stable"))


def _differ(left: list[Any], right: list[Any]) -> bool:
    if len(left) != len(right):
        return True
    return any(not ev.values_equal(a, b) for a, b in zip(left, right))


def collect_evidence(
    sample: dict[str, Any],
    test: dict[str, Any],
    fixture_dir: Path,
    adapter: PythonPureFunctionSampleAdapter,
    run_id: str,
    round_no: int,
) -> dict[str, Any]:
    """Collect the differential evidence record for one sample/test pair.

    Always removes its temporary directory in a ``finally`` block. Returns a
    complete record even when execution fails; failures are recorded in
    ``status`` / ``evidence_status`` / ``reasons``.
    """
    fixture_dir = Path(fixture_dir)
    mutation = sample.get("mutation") or {}
    test_rel = _rel_posix(test.get("file"), fixture_dir)
    test_abs = (fixture_dir / test_rel).resolve()
    test_name = str(test.get("name"))
    line = mutation.get("line")
    tmp_root = Path(tempfile.mkdtemp(prefix="tg_diag_"))
    scrubber = [(str(tmp_root), "<workdir>")]
    work_base = tmp_root / "work"

    try:
        orig = _collect_version(
            "original", sample, test_abs, test_name, fixture_dir, adapter, work_base, scrubber
        )
        mutant = _collect_version(
            "mutant", sample, test_abs, test_name, fixture_dir, adapter, work_base, scrubber
        )
        alignment = _compute_alignment(orig, mutant)

        reasons: list[str] = []
        reasons.extend(orig.get("reasons") or [])
        reasons.extend(mutant.get("reasons") or [])
        if alignment not in ("aligned", "unsupported"):
            reasons.append(f"alignment_{alignment}")
        elif alignment == "no_target_call":
            reasons.append("no_target_call")

        calls_o = orig.get("calls") or []
        calls_m = mutant.get("calls") or []
        comp_o = [_probe_value(c) for c in calls_o]
        comp_m = [_probe_value(c) for c in calls_m]
        obs_o = [c.get("outcome") for c in calls_o]
        obs_m = [c.get("outcome") for c in calls_m]
        comparison_results = {
            "original": comp_o,
            "mutant": comp_m,
            "differ": _differ(comp_o, comp_m),
        }
        observable_results = {
            "original": obs_o,
            "mutant": obs_m,
            "differ": _differ(obs_o, obs_m),
        }

        original_test_passed = orig.get("test_passed")
        if original_test_passed is None:
            original_test_passed = orig.get("test_passed_plain")
        mutant_test_passed = mutant.get("test_passed")
        if mutant_test_passed is None:
            mutant_test_passed = mutant.get("test_passed_plain")

        mutant_failure: dict[str, Any] | None = None
        if mutant_test_passed is False:
            outcome = mutant.get("test_outcome") or mutant.get("test_outcome_plain") or {}
            mutant_failure = {
                "type": outcome.get("error_type"),
                "message": outcome.get("error_message"),
            }

        statuses = (orig.get("status"), mutant.get("status"))
        inst_statuses = (orig.get("instrument_status"), mutant.get("instrument_status"))
        stable = _overall_stable(orig, mutant)
        if "timeout" in statuses:
            evidence_status = "timeout"
        elif "error" in statuses:
            evidence_status = "error"
        elif any(s != "ok" for s in statuses) or any(s != "ok" for s in inst_statuses):
            evidence_status = "unsupported"
        elif ev.has_runtime_issue(reasons):
            evidence_status = "insufficient"
        elif ev.REASON_UNSTABLE in reasons or ev.REASON_INSTRUMENTATION_CHANGED in reasons:
            evidence_status = "insufficient"
        elif alignment != "aligned":
            evidence_status = "insufficient"
        else:
            evidence_status = "ok"

        site_primary = orig.get("site") or {}
        mutant_site = mutant.get("site") or {}
        if not site_primary.get("expression") and mutant_site.get("expression"):
            site_primary = mutant_site

        reasons = ev.dedupe_reasons(reasons)
        duration_ms = round(
            float(orig.get("duration_ms") or 0.0) + float(mutant.get("duration_ms") or 0.0), 3
        )
        summary_bits = [
            f"alignment={alignment}",
            f"original_test_passed={original_test_passed}",
            f"mutant_test_passed={mutant_test_passed}",
            f"comparison_differ={comparison_results['differ']}",
            f"observable_differ={observable_results['differ']}",
        ]
        if reasons:
            summary_bits.append("reasons=" + ",".join(reasons))
        reason = "; ".join(summary_bits)
        reason = _scrub(reason, scrubber)

        record: dict[str, Any] = {
            "schema": ev.EVIDENCE_SCHEMA,
            "run_id": run_id,
            "round": int(round_no),
            "mutant": {
                "id": mutation.get("id"),
                "file": mutation.get("file"),
                "line": line,
                "col_start": site_primary.get("col_start"),
                "col_end": site_primary.get("col_end"),
                "expression": site_primary.get("expression") or "",
                "operator_original": mutation.get("operator_original"),
                "operator_mutated": mutation.get("operator_mutated"),
            },
            "target": {
                "file": mutation.get("file"),
                "function": sample.get("function"),
            },
            "test": {
                "id": test.get("id"),
                "file": test_rel,
                "name": test_name,
                "source": _test_source(fixture_dir, test_rel, test_name),
            },
            "versions": {"original": orig, "mutant": mutant},
            "comparison_results": comparison_results,
            "observable_results": observable_results,
            "original_test_passed": original_test_passed,
            "mutant_test_passed": mutant_test_passed,
            "mutant_test_failure": mutant_failure,
            "stable": stable,
            "alignment": alignment,
            "evidence_status": evidence_status,
            "duration_ms": duration_ms,
            "reasons": reasons,
            "reason": reason,
        }
        return record
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


__all__ = ["collect_evidence"]
