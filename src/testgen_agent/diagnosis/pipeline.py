"""Offline diagnosis pipeline: load fixture -> collect -> classify -> render -> write.

All artifacts use fixture-relative POSIX paths; absolute paths and temporary
directories are scrubbed before writing. This pipeline is standalone and is
not wired into ``AgentRunner`` / prompts / conditions (not part of D1).
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..errors import ConfigError
from . import collector, feedback, patches, rules
from . import evidence as ev_const
from .python_sample import PythonPureFunctionSampleAdapter

_TMP_PATH_RE = re.compile(r"(?:/private)?/var/folders/[^\s\"'\\]+|/tmp/[^\s\"'\\]+")


def _safe_rel(fixture_dir: Path, value: Any, kind: str, *, must_exist: bool = False) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"fixture {kind} path must be a non-empty string")
    if "\x00" in value:
        raise ConfigError(f"fixture {kind} path contains a NUL byte")
    if Path(value).is_absolute() or value.startswith("/") or value.startswith("\\"):
        raise ConfigError(f"fixture {kind} path must be relative: {value!r}")
    if ".." in value.replace("\\", "/").split("/"):
        raise ConfigError(f"fixture {kind} path must not contain '..': {value!r}")
    root = fixture_dir.resolve()
    resolved = (root / value).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ConfigError(f"fixture {kind} path escapes the fixture directory: {value!r}") from exc
    if must_exist and not resolved.is_file():
        raise ConfigError(f"fixture {kind} file not found: {value}")
    return str(value).replace("\\", "/")


def load_fixture(fixture_dir: Path) -> dict[str, Any]:
    """Load and validate ``fixture.json`` from ``fixture_dir``."""
    fixture_dir = Path(fixture_dir)
    manifest_path = fixture_dir / "fixture.json"
    if not manifest_path.is_file():
        raise ConfigError(f"invalid fixture: missing fixture.json in {fixture_dir}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"invalid fixture manifest: {type(exc).__name__}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ConfigError("invalid fixture manifest: expected a JSON object")
    if manifest.get("schema") != ev_const.FIXTURE_SCHEMA:
        raise ConfigError(
            f"invalid fixture schema: {manifest.get('schema')!r} (expected {ev_const.FIXTURE_SCHEMA!r})"
        )
    fixture_id = manifest.get("id")
    if not isinstance(fixture_id, str) or not fixture_id.strip():
        raise ConfigError("invalid fixture: missing string id")
    samples = manifest.get("samples")
    if not isinstance(samples, list) or not samples:
        raise ConfigError("invalid fixture: samples must be a non-empty list")

    for sample in samples:
        if not isinstance(sample, dict):
            raise ConfigError("invalid fixture: each sample must be an object")
        for key in ("id", "module", "function", "original", "mutant", "mutation", "tests"):
            if key not in sample:
                raise ConfigError(f"invalid fixture sample: missing {key!r}")
        if not isinstance(sample.get("module"), str) or not sample["module"].isidentifier():
            raise ConfigError(f"invalid fixture sample: bad module name {sample.get('module')!r}")
        if not isinstance(sample.get("function"), str) or not sample["function"]:
            raise ConfigError("invalid fixture sample: missing function name")
        _safe_rel(fixture_dir, sample.get("original"), "source", must_exist=True)
        _safe_rel(fixture_dir, sample.get("mutant"), "source", must_exist=True)
        mutation = sample.get("mutation")
        if not isinstance(mutation, dict):
            raise ConfigError("invalid fixture sample: mutation must be an object")
        for key in ("id", "file", "line", "operator_original", "operator_mutated"):
            if key not in mutation:
                raise ConfigError(f"invalid fixture mutation: missing {key!r}")
        if not isinstance(mutation.get("line"), int) or mutation["line"] < 1:
            raise ConfigError("invalid fixture mutation: line must be a positive integer")
        tests = sample.get("tests")
        if not isinstance(tests, list) or not tests:
            raise ConfigError("invalid fixture sample: tests must be a non-empty list")
        for test in tests:
            if not isinstance(test, dict):
                raise ConfigError("invalid fixture test: expected an object")
            if not isinstance(test.get("name"), str) or not test["name"]:
                raise ConfigError("invalid fixture test: missing name")
            _safe_rel(fixture_dir, test.get("file"), "test", must_exist=True)
        for patch in sample.get("patches") or []:
            if not isinstance(patch, dict):
                raise ConfigError("invalid fixture patch: expected an object")
            if not isinstance(patch.get("id"), str) or not patch["id"]:
                raise ConfigError("invalid fixture patch: missing id")
            ptest = patch.get("test")
            if not isinstance(ptest, dict) or not ptest.get("file") or not ptest.get("name"):
                raise ConfigError(f"invalid fixture patch {patch.get('id')!r}: missing test file/name")
            _safe_rel(fixture_dir, ptest.get("file"), "patch test")
            for op in patch.get("ops") or []:
                if not isinstance(op, dict):
                    raise ConfigError(f"invalid fixture patch {patch.get('id')!r}: op must be an object")
                _safe_rel(fixture_dir, op.get("path"), "patch op")
    return manifest


def scrub_paths(obj: Any, prefixes: list[str]) -> Any:
    """Recursively replace absolute prefix occurrences and temp paths in strings."""
    clean = [p for p in prefixes if p]
    clean.sort(key=len, reverse=True)

    def scrub_str(text: str) -> str:
        out = text
        for prefix in clean:
            out = out.replace(prefix, ".")
        return _TMP_PATH_RE.sub("<tmp>", out)

    if isinstance(obj, str):
        return scrub_str(obj)
    if isinstance(obj, dict):
        return {key: scrub_paths(value, prefixes) for key, value in obj.items()}
    if isinstance(obj, list):
        return [scrub_paths(item, prefixes) for item in obj]
    if isinstance(obj, tuple):
        return [scrub_paths(item, prefixes) for item in obj]
    return obj


def _copy_patched_tests(fixture_dir: Path, patch: dict[str, Any], dest_dir: Path) -> list[str]:
    ops = patch.get("ops") or []
    tmp_root = Path(tempfile.mkdtemp(prefix="tg_diag_patchcopy_"))
    copied: list[str] = []
    try:
        fixture_copy = tmp_root / "fixture"
        patches.apply_ops(fixture_dir, ops, fixture_copy)
        rels: list[str] = []
        for op in ops:
            if isinstance(op, dict) and isinstance(op.get("path"), str):
                rels.append(str(op["path"]).replace("\\", "/"))
        test_file = (patch.get("test") or {}).get("file")
        if isinstance(test_file, str):
            rels.append(str(test_file).replace("\\", "/"))
        for rel in dict.fromkeys(rels):
            src = fixture_copy / rel
            if not src.is_file():
                continue
            dst = dest_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(rel)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    return copied


def _render_markdown(diagnosis: dict[str, Any], evidence_records: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    lines.append("# 存活变异体差分诊断（离线最小原型）")
    lines.append("")
    lines.append(f"- fixture: `{diagnosis['fixture_id']}`")
    lines.append(f"- run_id: `{diagnosis['run_id']}`")
    lines.append(f"- round: {diagnosis['round']}")
    lines.append(f"- created_at: {diagnosis['created_at']}")
    lines.append("")
    lines.append("## 规则结果")
    lines.append("")
    lines.append("| sample | test | rule | status | diagnosis | evidence_sufficient | survivor_feedback |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for entry in diagnosis["results"]:
        lines.append(
            "| {sample} | {test} | {rule} | {status} | {diag} | {suff} | {fb} |".format(
                sample=entry.get("sample_id"),
                test=entry.get("test_id") or entry.get("test_name"),
                rule=entry.get("rule"),
                status=entry.get("status"),
                diag=entry.get("diagnosis"),
                suff=entry.get("evidence_sufficient"),
                fb=entry.get("survivor_feedback"),
            )
        )
    lines.append("")
    lines.append("## 逐测试反馈")
    for entry in diagnosis["results"]:
        label = entry.get("test_id") or entry.get("test_name")
        lines.append("")
        lines.append(f"### {entry.get('sample_id')} / {label} — rule {entry.get('rule')} ({entry.get('status')})")
        lines.append("")
        lines.append(f"- test: `{entry.get('test_file')}` :: `{entry.get('test_name')}`")
        lines.append(f"- diagnosis: `{entry.get('diagnosis')}`")
        lines.append("")
        lines.append(entry.get("feedback") or "")
    lines.append("")
    lines.append("## 人工验证补丁")
    lines.append("")
    lines.append(
        "说明：以下补丁均为人工构造的验证补丁，不是模型生成"
        "（manually constructed verification patches, not model-generated）。"
    )
    lines.append("")
    if diagnosis["patches"]:
        lines.append("| patch_id | sample | target_test | original_passed | mutant_passed | failure | detected | rule |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for p in diagnosis["patches"]:
            failure = p.get("mutant_failure") or {}
            failure_text = failure.get("type") or "n/a"
            lines.append(
                "| {pid} | {sample} | {target} | {orig} | {mut} | {fail} | {det} | {rule} |".format(
                    pid=p.get("patch_id"),
                    sample=p.get("sample_id"),
                    target=p.get("target_test"),
                    orig=p.get("original_test_passed"),
                    mut=p.get("mutant_test_passed"),
                    fail=failure_text,
                    det=p.get("detected"),
                    rule=(p.get("diagnosis") or {}).get("rule"),
                )
            )
        lines.append("")
        for p in diagnosis["patches"]:
            lines.append(f"- `{p.get('patch_id')}`: {p.get('note')}")
    else:
        lines.append("（无补丁）")
    lines.append("")
    lines.append("## 说明")
    lines.append("")
    lines.append(
        "- 规则 D/E 的证据结果是 UNKNOWN，`equivalent` 始终为 `NOT_DETERMINED`，"
        "不能当作等价变异体，也不能当作未覆盖或已杀死。"
    )
    lines.append(
        "- 证据字段与完整记录见 `evidence.jsonl`；补丁验证后的证据同样写入该文件并带 `patch_id`。"
    )
    lines.append("")
    return "\n".join(lines)


def run_diagnosis(
    fixture_dir: Path,
    out_dir: Path,
    run_id: str | None = None,
    round_no: int = 1,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Run the offline diagnosis prototype over a fixture and write artifacts."""
    fixture_dir = Path(fixture_dir).resolve()
    if not fixture_dir.is_dir():
        raise ConfigError(f"fixture not found: {fixture_dir}")
    if float(timeout_s) <= 0:
        raise ConfigError("timeout_seconds must be positive")
    if int(round_no) < 0:
        raise ConfigError("round must be a non-negative integer")

    manifest = load_fixture(fixture_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fixture_id = str(manifest["id"])
    run_id = run_id or f"diag-{fixture_id}-r{int(round_no)}"
    adapter = PythonPureFunctionSampleAdapter(timeout_s=float(timeout_s))

    evidence_records: list[dict[str, Any]] = []
    patched_evidence_records: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    patch_summaries: list[dict[str, Any]] = []
    patch_entries: list[tuple[str, dict[str, Any]]] = []

    for sample in manifest["samples"]:
        for test in sample.get("tests") or []:
            ev = collector.collect_evidence(
                sample, test, fixture_dir, adapter, run_id, int(round_no)
            )
            cls = rules.classify(ev)
            fb = feedback.render_feedback(ev, cls)
            evidence_records.append(ev)
            results.append(
                {
                    "sample_id": sample.get("id"),
                    "test_id": test.get("id"),
                    "test_file": ev["test"]["file"],
                    "test_name": test.get("name"),
                    "rule": cls["rule"],
                    "status": cls["status"],
                    "diagnosis": cls["diagnosis"],
                    "reason": cls["reason"],
                    "evidence_sufficient": cls["evidence_sufficient"],
                    "equivalent": cls["equivalent"],
                    "survivor_feedback": cls["survivor_feedback"],
                    "feedback": fb,
                }
            )
        for patch in sample.get("patches") or []:
            validation = patches.validate_patch(
                sample, patch, fixture_dir, adapter, run_id, int(round_no)
            )
            patched_ev = validation.pop("evidence")
            patched_ev = dict(patched_ev)
            patched_ev["patch_id"] = patch.get("id")
            patched_evidence_records.append(patched_ev)
            patch_summaries.append(validation)
            patch_entries.append((str(patch.get("id")), patch))

    patched_root = out_dir / "patched_tests"
    if patched_root.exists():
        shutil.rmtree(patched_root, ignore_errors=True)
    for patch_id, patch in patch_entries:
        _copy_patched_tests(fixture_dir, patch, patched_root / patch_id)

    samples_meta = [
        {
            "id": sample.get("id"),
            "module": sample.get("module"),
            "function": sample.get("function"),
            "mutation": sample.get("mutation"),
            "test_count": len(sample.get("tests") or []),
            "patch_count": len(sample.get("patches") or []),
        }
        for sample in manifest["samples"]
    ]
    diagnosis: dict[str, Any] = {
        "schema_version": ev_const.DIAGNOSIS_SCHEMA,
        "run_id": run_id,
        "round": int(round_no),
        "fixture_id": fixture_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "samples": samples_meta,
        "results": results,
        "patches": patch_summaries,
        "artifacts": {
            "diagnosis_json": "diagnosis.json",
            "diagnosis_md": "diagnosis.md",
            "evidence_jsonl": "evidence.jsonl",
            "patches_json": "patches.json",
            "patched_tests_dir": "patched_tests",
        },
    }

    prefixes = [str(fixture_dir), str(out_dir.resolve()), str(out_dir)]
    diagnosis = scrub_paths(diagnosis, prefixes)
    evidence_records = [scrub_paths(rec, prefixes) for rec in evidence_records]
    patched_evidence_records = [scrub_paths(rec, prefixes) for rec in patched_evidence_records]

    (out_dir / "diagnosis.json").write_text(
        json.dumps(diagnosis, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with open(out_dir / "evidence.jsonl", "w", encoding="utf-8") as handle:
        for record in evidence_records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        for record in patched_evidence_records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    (out_dir / "patches.json").write_text(
        json.dumps(diagnosis.get("patches") or [], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "diagnosis.md").write_text(
        _render_markdown(diagnosis, evidence_records), encoding="utf-8"
    )
    return diagnosis


__all__ = ["load_fixture", "run_diagnosis", "scrub_paths"]
