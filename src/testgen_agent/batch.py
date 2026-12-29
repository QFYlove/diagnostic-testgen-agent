"""Batch runner: manifest-driven sequential runs plus summary tables.

A manifest (YAML subset parsed by :mod:`testgen_agent.yaml_lite`) looks like::

    name: pilot
    defaults:
      max_iters: 2
      token_budget: 200000
      timeout_seconds: 1800
    runs:
      - id: toy-b1
        repo: examples/toy-java
        target: src/main/java/com/example/toy/PriceCalculator.java
        condition: B1
        repeats: 1
        fake_llm_script: examples/fake_llm_script.json

Precedence for per-run settings (lowest to highest):
base config file values loaded by :func:`testgen_agent.config.load_config`
-> CLI overrides -> manifest ``defaults`` -> the run entry.

Relative ``repo`` paths are resolved against the current directory first,
falling back to the manifest's directory (and then its parent, so that
``configs/pilot.yaml`` works from any working directory). One failing run
never stops the batch: it is recorded with ``status: "error"``.
"""

from __future__ import annotations

import copy
import csv
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .agent import AgentRunner
from .backends import get_backend
from .conditions import parse_condition
from .config import load_config, validate_config
from .errors import ConfigError, TestgenError
from .report import write_report
from .yaml_lite import load_file as load_yaml_file

PROJECT_ROOT = Path(__file__).resolve().parents[2]

_DEFAULT_KEYS = ("max_iters", "token_budget", "timeout_seconds", "llm_mode", "fake_llm_script")
_RUN_KEYS = ("id", "repo", "target", "condition", "repeats") + _DEFAULT_KEYS
_TOP_KEYS = ("name", "defaults", "runs")

CSV_FIELDS = (
    "run_id",
    "id",
    "repeat",
    "condition",
    "target",
    "repo",
    "status",
    "stop_reason",
    "report_path",
    "tokens_used",
    "elapsed_s",
    "line_coverage",
    "branch_coverage",
    "mutation_score",
    "mutation_score_killed_only",
    "mutation_killed",
    "mutation_survived",
    "mutation_no_coverage",
    "mutation_timeout",
    "mutation_other",
    "test_total",
    "test_passed",
    "test_failed",
    "test_errors",
    "test_skipped",
    "survivors_by_label",
    "error",
)


def _validate_overrides(raw: Mapping[str, Any], where: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in _DEFAULT_KEYS:
            raise ConfigError(f"{where}: unknown key {key!r}")
        if value is None:
            continue
        if key in ("max_iters", "token_budget"):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ConfigError(f"{where}: {key} must be an integer >= 0, got {value!r}")
        elif key == "timeout_seconds":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) <= 0:
                raise ConfigError(f"{where}: {key} must be a number > 0, got {value!r}")
            value = float(value)
        elif key == "llm_mode":
            if value not in ("api", "fake", "none"):
                raise ConfigError(
                    f"{where}: llm_mode must be one of 'api', 'fake', 'none'; got {value!r}"
                )
        elif key == "fake_llm_script":
            if not isinstance(value, str) or not value.strip():
                raise ConfigError(f"{where}: fake_llm_script must be a non-empty string")
            value = value.strip()
        out[key] = value
    return out


def load_manifest(path: "str | Path") -> dict[str, Any]:
    """Load and validate a batch manifest; return a normalized dict."""
    manifest_path = Path(path)
    if not manifest_path.is_file():
        raise ConfigError(f"manifest file not found: {manifest_path}")
    try:
        data = load_yaml_file(manifest_path)
    except ValueError as exc:
        raise ConfigError(f"invalid YAML in manifest {manifest_path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read manifest {manifest_path}: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ConfigError(f"manifest {manifest_path} must be a YAML mapping")

    unknown = sorted(set(data) - set(_TOP_KEYS))
    if unknown:
        raise ConfigError(
            f"manifest {manifest_path}: unknown top-level key(s): {', '.join(unknown)}"
        )
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError(f"manifest {manifest_path}: 'name' must be a non-empty string")

    defaults_raw = data.get("defaults")
    if defaults_raw is None:
        defaults_raw = {}
    if not isinstance(defaults_raw, Mapping):
        raise ConfigError(f"manifest {manifest_path}: 'defaults' must be a mapping")
    defaults = _validate_overrides(defaults_raw, f"manifest {manifest_path}: defaults")

    runs_raw = data.get("runs")
    if not isinstance(runs_raw, list) or not runs_raw:
        raise ConfigError(f"manifest {manifest_path}: 'runs' must be a non-empty list")
    runs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(runs_raw):
        where = f"manifest {manifest_path}: runs[{index}]"
        if not isinstance(item, Mapping):
            raise ConfigError(f"{where} must be a mapping")
        unknown = sorted(set(item) - set(_RUN_KEYS))
        if unknown:
            raise ConfigError(f"{where}: unknown key(s): {', '.join(unknown)}")
        for required in ("id", "repo", "target", "condition"):
            if required not in item:
                raise ConfigError(f"{where}: missing required key {required!r}")
        run_id = item.get("id")
        if not isinstance(run_id, str) or not run_id.strip():
            raise ConfigError(f"{where}: 'id' must be a non-empty string")
        run_id = run_id.strip()
        if run_id in seen_ids:
            raise ConfigError(f"{where}: duplicate run id {run_id!r}")
        seen_ids.add(run_id)
        repo = item.get("repo")
        target = item.get("target")
        if not isinstance(repo, str) or not repo.strip():
            raise ConfigError(f"{where}: 'repo' must be a non-empty string")
        if not isinstance(target, str) or not target.strip():
            raise ConfigError(f"{where}: 'target' must be a non-empty string")
        try:
            condition = parse_condition(item.get("condition"))
        except ValueError as exc:
            raise ConfigError(f"{where}: {exc}") from exc
        repeats = item.get("repeats", 1)
        if isinstance(repeats, bool) or not isinstance(repeats, int) or repeats < 1:
            raise ConfigError(f"{where}: 'repeats' must be an integer >= 1, got {repeats!r}")
        overrides = _validate_overrides(
            {key: value for key, value in item.items() if key in _DEFAULT_KEYS}, where
        )
        entry: dict[str, Any] = {
            "id": run_id,
            "repo": repo.strip(),
            "target": target.strip().replace("\\", "/"),
            "condition": condition.value,
            "repeats": repeats,
        }
        entry.update(overrides)
        runs.append(entry)

    resolved = manifest_path.resolve()
    return {
        "name": name.strip(),
        "defaults": defaults,
        "runs": runs,
        "path": str(resolved),
        "directory": str(resolved.parent),
    }


def _resolve_repo(value: str, manifest_dir: Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    for candidate in (Path.cwd() / path, manifest_dir / path, manifest_dir.parent / path):
        if candidate.exists():
            return candidate
    return Path.cwd() / path


def _resolve_script(value: "str | Path", manifest_dir: Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    for candidate in (Path.cwd() / path, manifest_dir / path, manifest_dir.parent / path):
        if candidate.is_file():
            return candidate
    return Path.cwd() / path


def _build_run_config(
    base_cfg: Mapping[str, Any], layers: Sequence[Mapping[str, Any] | None]
) -> tuple[dict[str, Any], str | None, str | None]:
    """Merge override layers (lowest priority first) onto the base config."""
    cfg: dict[str, Any] = copy.deepcopy(dict(base_cfg))
    fake_script: str | None = None
    model_override: str | None = None
    explicit_llm_mode: str | None = None
    for layer in layers:
        if not isinstance(layer, Mapping):
            continue
        overrides: dict[str, dict[str, Any]] = {}
        for key in ("max_iters", "token_budget", "timeout_seconds", "no_improve_limit"):
            if layer.get(key) is not None:
                overrides.setdefault("agent", {})[key] = layer[key]
        for key in ("holdout_fraction", "split_seed", "hidden_test_globs"):
            if layer.get(key) is not None:
                overrides.setdefault("evaluation", {})[key] = layer[key]
        if layer.get("llm_mode") is not None:
            overrides.setdefault("llm", {})["mode"] = layer["llm_mode"]
            explicit_llm_mode = str(layer["llm_mode"])
        if overrides:
            cfg = _deep_merge(cfg, overrides)
        if layer.get("fake_llm_script") is not None:
            fake_script = str(layer["fake_llm_script"])
        if layer.get("model") is not None:
            model_override = str(layer["model"])
    if fake_script is not None and explicit_llm_mode is None:
        # Providing a fake script without an explicit llm_mode selects the
        # deterministic fake LLM instead of the default api mode.
        cfg["llm"]["mode"] = "fake"
    validate_config(cfg)
    return cfg, fake_script, model_override


def _deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    from .config import deep_merge

    return deep_merge(base, override)


def _empty_metrics() -> dict[str, Any]:
    return {
        "line_coverage": None,
        "branch_coverage": None,
        "mutation_score": None,
        "mutation_score_killed_only": None,
        "mutation_counts": {
            "available": False,
            "total": 0,
            "killed": 0,
            "survived": 0,
            "no_coverage": 0,
            "timeout": 0,
            "other": 0,
            "effective_total": 0,
        },
        "test_total": 0,
        "test_passed": 0,
        "test_failed": 0,
        "test_errors": 0,
        "test_skipped": 0,
        "survivors_by_label": {},
        "target_kill": {"total": 0, "killed": 0, "by_label": {}},
    }


def _error_report(run_id: str, run: Mapping[str, Any], message: str) -> dict[str, Any]:
    return {
        "schema_version": "f1.0",
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "condition": run.get("condition", ""),
        "target": run.get("target", ""),
        "status": "error",
        "stop_reason": "error",
        "error": message,
        "repo": {"path": run.get("repo", ""), "unchanged": None},
        "model": {"provider": "openai-compatible", "model": "", "llm_kind": "none", "is_real_api": False},
        "budget": {"tokens_used": 0, "elapsed_s": 0.0},
        "mutation_split": {"feedback_count": 0, "holdout_count": 0, "uses_holdout": False},
        "tests": {"visible": [], "hidden": [], "generated": []},
        "rounds": [],
        "metrics": _empty_metrics(),
        "artifacts": {"report_json": "report.json", "report_md": "report.md"},
        "is_real_api": False,
        "uses_holdout": False,
    }


def _row_from_report(report: Mapping[str, Any]) -> dict[str, Any]:
    metrics = report.get("metrics") or {}
    budget = report.get("budget") or {}
    counts = metrics.get("mutation_counts") or {}
    flat = {
        "status": report.get("status", "error"),
        "stop_reason": report.get("stop_reason", ""),
        "error": report.get("error"),
        "tokens_used": int(budget.get("tokens_used", 0) or 0),
        "elapsed_s": float(budget.get("elapsed_s", 0.0) or 0.0),
        "line_coverage": metrics.get("line_coverage"),
        "branch_coverage": metrics.get("branch_coverage"),
        "mutation_score": metrics.get("mutation_score"),
        "mutation_score_killed_only": metrics.get("mutation_score_killed_only"),
        "mutation_counts": dict(counts),
        "test_total": int(metrics.get("test_total", 0) or 0),
        "test_passed": int(metrics.get("test_passed", 0) or 0),
        "test_failed": int(metrics.get("test_failed", 0) or 0),
        "test_errors": int(metrics.get("test_errors", 0) or 0),
        "test_skipped": int(metrics.get("test_skipped", 0) or 0),
        "survivors_by_label": dict(metrics.get("survivors_by_label") or {}),
        "target_kill": dict(metrics.get("target_kill") or {}),
    }
    flat["metrics"] = {
        "line_coverage": flat["line_coverage"],
        "branch_coverage": flat["branch_coverage"],
        "mutation_score": flat["mutation_score"],
        "mutation_score_killed_only": flat["mutation_score_killed_only"],
        "mutation_counts": dict(flat["mutation_counts"]),
        "test_total": flat["test_total"],
        "test_passed": flat["test_passed"],
        "test_failed": flat["test_failed"],
        "test_errors": flat["test_errors"],
        "test_skipped": flat["test_skipped"],
        "survivors_by_label": dict(flat["survivors_by_label"]),
        "target_kill": dict(flat["target_kill"]),
    }
    return flat


def _csv_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    if value is None:
        return ""
    return value


def _write_csv(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(CSV_FIELDS), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            counts = row.get("mutation_counts") or {}
            flat = {
                "run_id": row.get("run_id"),
                "id": row.get("id"),
                "repeat": row.get("repeat"),
                "condition": row.get("condition"),
                "target": row.get("target"),
                "repo": row.get("repo"),
                "status": row.get("status"),
                "stop_reason": row.get("stop_reason"),
                "report_path": row.get("report_path"),
                "tokens_used": row.get("tokens_used"),
                "elapsed_s": row.get("elapsed_s"),
                "line_coverage": row.get("line_coverage"),
                "branch_coverage": row.get("branch_coverage"),
                "mutation_score": row.get("mutation_score"),
                "mutation_score_killed_only": row.get("mutation_score_killed_only"),
                "mutation_killed": counts.get("killed", 0),
                "mutation_survived": counts.get("survived", 0),
                "mutation_no_coverage": counts.get("no_coverage", 0),
                "mutation_timeout": counts.get("timeout", 0),
                "mutation_other": counts.get("other", 0),
                "test_total": row.get("test_total"),
                "test_passed": row.get("test_passed"),
                "test_failed": row.get("test_failed"),
                "test_errors": row.get("test_errors"),
                "test_skipped": row.get("test_skipped"),
                "survivors_by_label": row.get("survivors_by_label") or {},
                "error": row.get("error"),
            }
            writer.writerow({key: _csv_value(flat.get(key)) for key in CSV_FIELDS})


def _fmt_pct(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return str(value)


def _fmt_score(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return str(value)


def format_table(rows: Sequence[Mapping[str, Any]]) -> str:
    """Return a short fixed-width summary table for the batch runs."""
    headers = [
        "run_id",
        "condition",
        "status",
        "stop_reason",
        "line_cov",
        "branch_cov",
        "mutation",
        "tests",
        "tokens",
        "elapsed_s",
    ]
    body: list[list[str]] = []
    for row in rows:
        counts = row.get("mutation_counts") or {}
        body.append(
            [
                str(row.get("run_id", "")),
                str(row.get("condition", "")),
                str(row.get("status", "")),
                str(row.get("stop_reason", "")),
                _fmt_pct(row.get("line_coverage")),
                _fmt_pct(row.get("branch_coverage")),
                _fmt_score(row.get("mutation_score")),
                f"{int(row.get('test_passed', 0) or 0)}/{int(row.get('test_total', 0) or 0)}",
                str(row.get("tokens_used", 0)),
                f"{float(row.get('elapsed_s', 0.0) or 0.0):.1f}",
            ]
        )
        _ = counts
    widths = [len(h) for h in headers]
    for cells in body:
        for index, cell in enumerate(cells):
            widths[index] = max(widths[index], len(cell))
    lines = ["  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for cells in body:
        lines.append("  ".join(cells[i].ljust(widths[i]) for i in range(len(headers))).rstrip())
    return "\n".join(lines)


def run_batch(
    manifest_path: "str | Path",
    out_dir: "str | Path",
    cli_overrides: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Run every manifest entry sequentially and write the batch summaries."""
    manifest = load_manifest(manifest_path)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    manifest_dir = Path(manifest["directory"])
    overrides = dict(cli_overrides or {})
    base_config_path = overrides.get("config_path")
    base_cfg = load_config(config_path=base_config_path, project_root=PROJECT_ROOT)
    validate_config(base_cfg)
    env_map = dict(os.environ) if env is None else dict(env)
    backend = get_backend("java")

    started_at = datetime.now(timezone.utc).isoformat()
    rows: list[dict[str, Any]] = []
    for run in manifest["runs"]:
        repeats = int(run.get("repeats", 1))
        for repeat in range(1, repeats + 1):
            run_id = f"{run['id']}-r{repeat}" if repeats > 1 else run["id"]
            run_dir = out_path / "runs" / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            row: dict[str, Any] = {
                "run_id": run_id,
                "id": run["id"],
                "repeat": repeat,
                "condition": run["condition"],
                "target": run["target"],
                "repo": run["repo"],
            }
            wall_start = time.monotonic()
            try:
                repo_path = _resolve_repo(run["repo"], manifest_dir)
                cfg, fake_script, model_override = _build_run_config(
                    base_cfg, [overrides, manifest["defaults"], run]
                )
                fake_resolved: Path | None = None
                if fake_script is not None:
                    fake_resolved = _resolve_script(fake_script, manifest_dir)
                runner = AgentRunner(
                    repo_path=repo_path,
                    target=run["target"],
                    condition=run["condition"],
                    out_dir=run_dir,
                    config=cfg,
                    backend=backend,
                    env=env_map,
                    fake_script_path=fake_resolved,
                    model_override=model_override,
                    run_id=run_id,
                )
                report = runner.run()
                row.update(_row_from_report(report))
                row["report_path"] = str((run_dir / "report.json").resolve())
                if not row.get("elapsed_s"):
                    row["elapsed_s"] = round(time.monotonic() - wall_start, 3)
            except Exception as exc:  # noqa: BLE001 - one failing run must not stop the batch
                message = str(exc).strip() if isinstance(exc, TestgenError) else f"{type(exc).__name__}: {exc}"
                row.update(
                    {
                        "status": "error",
                        "stop_reason": "error",
                        "error": message,
                        "tokens_used": 0,
                        "elapsed_s": round(time.monotonic() - wall_start, 3),
                        "line_coverage": None,
                        "branch_coverage": None,
                        "mutation_score": None,
                        "mutation_score_killed_only": None,
                        "mutation_counts": _empty_metrics()["mutation_counts"],
                        "test_total": 0,
                        "test_passed": 0,
                        "test_failed": 0,
                        "test_errors": 0,
                        "test_skipped": 0,
                        "survivors_by_label": {},
                        "target_kill": {"total": 0, "killed": 0, "by_label": {}},
                        "report_path": None,
                    }
                )
                try:
                    write_report(run_dir, _error_report(run_id, run, message))
                    row["report_path"] = str((run_dir / "report.json").resolve())
                except Exception:  # noqa: BLE001 - best effort error report
                    pass
            rows.append(row)

    finished_at = datetime.now(timezone.utc).isoformat()
    by_condition: dict[str, int] = {}
    for row in rows:
        key = str(row.get("condition", ""))
        by_condition[key] = by_condition.get(key, 0) + 1
    totals = {
        "runs": len(rows),
        "ok": sum(1 for row in rows if row.get("status") == "ok"),
        "error": sum(1 for row in rows if row.get("status") != "ok"),
        "tokens_used": sum(int(row.get("tokens_used", 0) or 0) for row in rows),
        "elapsed_s": sum(float(row.get("elapsed_s", 0.0) or 0.0) for row in rows),
        "by_condition": by_condition,
    }
    summary = {
        "name": manifest["name"],
        "manifest": manifest["path"],
        "started_at": started_at,
        "finished_at": finished_at,
        "runs": rows,
        "totals": totals,
    }
    summary_json = out_path / "batch_summary.json"
    summary_csv = out_path / "batch_summary.csv"
    summary_json.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    _write_csv(summary_csv, rows)

    print(format_table(rows))
    print(
        f"batch {manifest['name']!r}: {totals['runs']} run(s), {totals['ok']} ok, "
        f"{totals['error']} error, tokens={totals['tokens_used']}, elapsed={totals['elapsed_s']:.1f}s"
    )
    print(f"summary: {summary_json}")
    return summary


__all__ = ["load_manifest", "run_batch", "format_table", "CSV_FIELDS"]
