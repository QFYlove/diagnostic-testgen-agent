"""Manual preset patch validation for the offline diagnostic prototype.

Patches are manually constructed verification patches ("manual_human_preset"),
NOT model generated. ``apply_ops`` applies add_file/replace operations inside a
fresh copy of the fixture; ``validate_patch`` reruns the patched test without
probes and through the full evidence collector + classifier.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from ..errors import ConfigError
from . import collector, rules
from .python_sample import PythonPureFunctionSampleAdapter


def _resolve_in(dest: Path, rel: Any) -> Path:
    if not isinstance(rel, str) or not rel.strip():
        raise ConfigError("patch path must be a non-empty string")
    if "\x00" in rel:
        raise ConfigError("patch path contains a NUL byte")
    if Path(rel).is_absolute() or rel.startswith("/") or rel.startswith("\\"):
        raise ConfigError(f"patch path must be relative: {rel!r}")
    parts = rel.replace("\\", "/").split("/")
    if ".." in parts:
        raise ConfigError(f"patch path must not contain '..': {rel!r}")
    dest_resolved = dest.resolve()
    candidate = (dest_resolved / rel).resolve()
    try:
        candidate.relative_to(dest_resolved)
    except ValueError as exc:
        raise ConfigError(f"patch path escapes destination: {rel!r}") from exc
    return candidate


def apply_ops(fixture_dir: Path, ops: list[dict[str, Any]], dest: Path) -> list[str]:
    """Copy ``fixture_dir`` into ``dest`` and apply patch ``ops`` in place.

    Supported operations:
      * ``{"op": "add_file", "path": relpath, "content": str}``
      * ``{"op": "replace", "path": relpath, "search": str, "replace": str}``
        (fails when ``search`` is not found)

    Paths are resolved inside ``dest``; escaping paths are rejected. Returns
    the list of affected fixture-relative POSIX paths.
    """
    fixture_dir = Path(fixture_dir)
    dest = Path(dest)
    if dest.resolve() == fixture_dir.resolve():
        raise ConfigError("patch destination must differ from the fixture directory")
    dest.mkdir(parents=True, exist_ok=True)
    if any(dest.iterdir()):
        raise ConfigError("patch destination must be an empty directory")
    shutil.copytree(fixture_dir, dest, dirs_exist_ok=True)

    applied: list[str] = []
    for op in ops or []:
        if not isinstance(op, dict):
            raise ConfigError("patch op must be an object")
        kind = op.get("op")
        rel = op.get("path")
        if kind == "add_file":
            target = _resolve_in(dest, rel)
            content = op.get("content")
            if not isinstance(content, str):
                raise ConfigError(f"add_file requires string content for {rel!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            applied.append(str(rel).replace("\\", "/"))
        elif kind == "replace":
            target = _resolve_in(dest, rel)
            search = op.get("search")
            replace = op.get("replace")
            if not isinstance(search, str) or not search:
                raise ConfigError(f"replace requires a non-empty search string for {rel!r}")
            if not isinstance(replace, str):
                raise ConfigError(f"replace requires a string replacement for {rel!r}")
            if not target.is_file():
                raise ConfigError(f"replace target not found: {rel!r}")
            text = target.read_text(encoding="utf-8")
            if search not in text:
                raise ConfigError(f"replace search text not found in {rel!r}")
            target.write_text(text.replace(search, replace), encoding="utf-8")
            applied.append(str(rel).replace("\\", "/"))
        else:
            raise ConfigError(f"unknown patch operation: {kind!r}")
    return applied


def validate_patch(
    sample: dict[str, Any],
    patch: dict[str, Any],
    fixture_dir: Path,
    adapter: PythonPureFunctionSampleAdapter,
    run_id: str,
    round_no: int,
) -> dict[str, Any]:
    """Validate one manual preset patch and return its summary + evidence."""
    fixture_dir = Path(fixture_dir)
    patch_id = str(patch.get("id"))
    test_spec = patch.get("test") or {}
    test_file = test_spec.get("file")
    test_name = test_spec.get("name")
    if not isinstance(test_file, str) or not isinstance(test_name, str):
        raise ConfigError(f"patch {patch_id!r} must specify test.file and test.name")

    tmp_root = Path(tempfile.mkdtemp(prefix="tg_diag_patch_"))
    try:
        fixture_copy = tmp_root / "fixture"
        apply_ops(fixture_dir, patch.get("ops") or [], fixture_copy)
        patched_test = {"id": patch_id, "file": test_file, "name": test_name}
        evidence_record = collector.collect_evidence(
            sample, patched_test, fixture_copy, adapter, run_id, round_no
        )
        classification = rules.classify(evidence_record)
        normalised_test_file = str(test_file).replace("\\", "/")
        evidence_record.setdefault("test", {})["file"] = normalised_test_file

        original_passed = evidence_record.get("original_test_passed") is True
        mutant_raw = evidence_record.get("mutant_test_passed")
        mutant_passed = mutant_raw is True
        mutant_failure: dict[str, Any] | None = None
        if mutant_raw is False and isinstance(evidence_record.get("mutant_test_failure"), dict):
            mutant_failure = dict(evidence_record["mutant_test_failure"])
        detected = bool(
            original_passed
            and mutant_raw is False
            and mutant_failure is not None
            and mutant_failure.get("type") == "AssertionError"
        )
        return {
            "patch_id": patch_id,
            "sample_id": sample.get("id"),
            "target_test": patch.get("target_test"),
            "source": patch.get("source", "manual_human_preset"),
            "note": patch.get("note", ""),
            "test": {"file": normalised_test_file, "name": test_name},
            "original_test_passed": original_passed,
            "mutant_test_passed": mutant_passed,
            "mutant_failure": mutant_failure,
            "detected": detected,
            "diagnosis": {
                "rule": classification.get("rule"),
                "status": classification.get("status"),
                "diagnosis": classification.get("diagnosis"),
                "reason": classification.get("reason"),
            },
            "evidence": evidence_record,
        }
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


__all__ = ["apply_ops", "validate_patch"]
