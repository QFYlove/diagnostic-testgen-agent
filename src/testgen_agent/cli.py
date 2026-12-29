"""Command line interface for testgen-agent.

Subcommands: ``doctor``, ``run``, ``batch``, ``report``, ``diagnose``.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Sequence

from .agent import AgentRunner
from .backends import get_backend
from .batch import run_batch
from .conditions import Condition
from .config import load_config, validate_config
from .doctor import run_doctor
from .errors import TestgenError
from .report import regenerate_report

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_CONDITION_CHOICES = [condition.value for condition in Condition]


def _condition_type(value: str) -> str:
    key = str(value).strip().upper()
    if key not in _CONDITION_CHOICES:
        raise argparse.ArgumentTypeError(
            f"invalid condition: {value!r} (choose from {', '.join(_CONDITION_CHOICES)})"
        )
    return key


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="testgen-agent",
        description="Code-agent unit test generation with language backends and mutation feedback.",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="{doctor,run,batch,report,diagnose}")

    p_doctor = sub.add_parser("doctor", help="check the local environment (Python, Java, Maven, toy repo, config, LLM env)")
    p_doctor.add_argument("--json", action="store_true", help="print the check results as JSON")

    p_run = sub.add_parser("run", help="run one condition (B0/B1/M0/M1) on a repository target")
    p_run.add_argument("--repo", required=True, help="path to the repository to test")
    p_run.add_argument("--target", required=True, help="target source file, relative to the repository")
    p_run.add_argument(
        "--condition",
        required=True,
        type=_condition_type,
        choices=_CONDITION_CHOICES,
        metavar="B0|B1|M0|M1",
        help="experimental condition",
    )
    p_run.add_argument("--out", required=True, help="output directory for the run artifacts")
    p_run.add_argument("--max-iters", type=int, default=None, help="override agent.max_iters")
    p_run.add_argument("--token-budget", type=int, default=None, help="override agent.token_budget")
    p_run.add_argument("--timeout-seconds", type=float, default=None, help="override agent.timeout_seconds")
    p_run.add_argument("--config", default=None, help="TOML config file (overrides configs/default.toml)")
    p_run.add_argument("--llm-mode", choices=["api", "fake", "none"], default=None, help="override llm.mode")
    p_run.add_argument("--fake-llm-script", default=None, help="JSON script for llm.mode=fake")
    p_run.add_argument("--model", default=None, help="override the model name (LLM_MODEL)")
    p_run.add_argument(
        "--hidden-test-glob",
        action="extend",
        nargs="+",
        default=None,
        metavar="GLOB",
        help="glob(s) of test files to hide from the agent (repeatable)",
    )
    p_run.add_argument("--no-improve-limit", type=int, default=None, help="override agent.no_improve_limit")
    p_run.add_argument("--holdout-fraction", type=float, default=None, help="override evaluation.holdout_fraction")
    p_run.add_argument("--split-seed", type=int, default=None, help="override evaluation.split_seed")
    p_run.add_argument("--keep-sandbox", action="store_true", help="keep the temporary sandbox directory")

    p_batch = sub.add_parser("batch", help="run every entry of a YAML manifest sequentially")
    p_batch.add_argument("--manifest", required=True, help="manifest YAML file")
    p_batch.add_argument("--out", required=True, help="output directory for runs/ and the summaries")
    p_batch.add_argument("--config", default=None, help="base TOML config file")
    p_batch.add_argument("--llm-mode", choices=["api", "fake", "none"], default=None)
    p_batch.add_argument("--fake-llm-script", default=None)
    p_batch.add_argument("--max-iters", type=int, default=None)
    p_batch.add_argument("--token-budget", type=int, default=None)
    p_batch.add_argument("--timeout-seconds", type=float, default=None)

    p_report = sub.add_parser("report", help="regenerate report.json/report.md (and report.html) from a run")
    p_report.add_argument("--run", required=True, help="run directory or report.json path")
    p_report.add_argument("--html", action="store_true", help="also write report.html next to report.json")

    p_diag = sub.add_parser(
        "diagnose", help="offline differential-execution diagnosis prototype for surviving mutants"
    )
    p_diag.add_argument(
        "--fixture", default="examples/diag-fee", help="diagnostic fixture directory (default: examples/diag-fee)"
    )
    p_diag.add_argument("--out", required=True, help="output directory for the diagnosis artifacts")
    p_diag.add_argument("--run-id", default=None, help="override the generated run id")
    p_diag.add_argument("--round", type=int, default=1, help="round number recorded in evidence (default: 1)")
    p_diag.add_argument(
        "--timeout-seconds", type=float, default=5.0, help="per-run subprocess timeout in seconds (default: 5.0)"
    )
    return parser


def _pct(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return str(value)


def _score(value: Any) -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return str(value)


def _print_run_summary(report: dict[str, Any], out_dir: Path) -> None:
    metrics = report.get("metrics") or {}
    budget = report.get("budget") or {}
    counts = metrics.get("mutation_counts") or {}
    print(f"condition: {report.get('condition')}")
    print(f"target: {report.get('target')}")
    print(f"status: {report.get('status')}")
    print(f"stop_reason: {report.get('stop_reason')}")
    print(f"line_coverage: {_pct(metrics.get('line_coverage'))}")
    print(f"branch_coverage: {_pct(metrics.get('branch_coverage'))}")
    print(f"mutation_score: {_score(metrics.get('mutation_score'))}")
    print(
        "mutation_counts: "
        + ", ".join(
            f"{key}={counts.get(key, 0)}"
            for key in ("killed", "survived", "no_coverage", "timeout", "other")
        )
    )
    print(
        f"tests: total={metrics.get('test_total', 0)} passed={metrics.get('test_passed', 0)} "
        f"failed={metrics.get('test_failed', 0)} errors={metrics.get('test_errors', 0)} "
        f"skipped={metrics.get('test_skipped', 0)}"
    )
    print(
        f"tokens_used: {budget.get('tokens_used', 0)} "
        f"(model_calls={budget.get('model_calls', 0)}, tool_calls={budget.get('tool_calls', 0)}, "
        f"elapsed_s={float(budget.get('elapsed_s', 0.0) or 0.0):.1f})"
    )
    print(f"report: {out_dir / 'report.json'}")
    if report.get("error"):
        print(f"error: {report['error']}", file=sys.stderr)


def _cmd_run(args: argparse.Namespace) -> int:
    overrides: dict[str, Any] = {}
    agent_overrides: dict[str, Any] = {}
    if args.max_iters is not None:
        agent_overrides["max_iters"] = args.max_iters
    if args.token_budget is not None:
        agent_overrides["token_budget"] = args.token_budget
    if args.timeout_seconds is not None:
        agent_overrides["timeout_seconds"] = args.timeout_seconds
    if args.no_improve_limit is not None:
        agent_overrides["no_improve_limit"] = args.no_improve_limit
    if agent_overrides:
        overrides["agent"] = agent_overrides
    evaluation_overrides: dict[str, Any] = {}
    if args.hidden_test_glob:
        evaluation_overrides["hidden_test_globs"] = list(args.hidden_test_glob)
    if args.holdout_fraction is not None:
        evaluation_overrides["holdout_fraction"] = args.holdout_fraction
    if args.split_seed is not None:
        evaluation_overrides["split_seed"] = args.split_seed
    if evaluation_overrides:
        overrides["evaluation"] = evaluation_overrides
    if args.llm_mode is not None:
        overrides["llm"] = {"mode": args.llm_mode}
    elif args.fake_llm_script:
        # A fake script without an explicit --llm-mode selects the fake LLM.
        overrides["llm"] = {"mode": "fake"}

    cfg = load_config(config_path=args.config, overrides=overrides, project_root=PROJECT_ROOT)
    validate_config(cfg)
    runner = AgentRunner(
        repo_path=args.repo,
        target=args.target,
        condition=args.condition,
        out_dir=args.out,
        config=cfg,
        backend=get_backend("java"),
        env=os.environ,
        keep_sandbox=args.keep_sandbox,
        fake_script_path=args.fake_llm_script,
        model_override=args.model,
    )
    report = runner.run()
    _print_run_summary(report, Path(args.out))
    return 0 if report.get("status") == "ok" else 1


def _cmd_batch(args: argparse.Namespace) -> int:
    overrides: dict[str, Any] = {}
    if args.config is not None:
        overrides["config_path"] = args.config
    if args.llm_mode is not None:
        overrides["llm_mode"] = args.llm_mode
    if args.fake_llm_script is not None:
        overrides["fake_llm_script"] = args.fake_llm_script
    if args.max_iters is not None:
        overrides["max_iters"] = args.max_iters
    if args.token_budget is not None:
        overrides["token_budget"] = args.token_budget
    if args.timeout_seconds is not None:
        overrides["timeout_seconds"] = args.timeout_seconds
    summary = run_batch(args.manifest, args.out, cli_overrides=overrides, env=os.environ)
    return 0 if summary["totals"]["error"] == 0 else 1


def _cmd_report(args: argparse.Namespace) -> int:
    result = regenerate_report(args.run, html=args.html)
    print(f"report: {result['json']}")
    print(f"markdown: {result['markdown']}")
    if result.get("html"):
        print(f"html: {result['html']}")
    return 0


def _cmd_diagnose(args: argparse.Namespace) -> int:
    fixture_dir = Path(args.fixture)
    if not fixture_dir.is_dir():
        print(f"testgen-agent: error: fixture not found: {args.fixture}", file=sys.stderr)
        return 1
    from .diagnosis.pipeline import run_diagnosis

    out_dir = Path(args.out)
    diagnosis = run_diagnosis(
        fixture_dir,
        out_dir,
        run_id=args.run_id,
        round_no=args.round,
        timeout_s=args.timeout_seconds,
    )
    for entry in diagnosis.get("results") or []:
        print(
            f"{entry.get('test_id')}  {entry.get('sample_id')}  {entry.get('rule')}  "
            f"{entry.get('status')}  {entry.get('diagnosis')}"
        )
    patch_list = diagnosis.get("patches") or []
    detected = sum(1 for item in patch_list if item.get("detected"))
    print(f"patches: {len(patch_list)} detected {detected}")
    print(f"diagnosis.json: {out_dir / 'diagnosis.json'}")
    print(f"diagnosis.md: {out_dir / 'diagnosis.md'}")
    print(f"evidence.jsonl: {out_dir / 'evidence.jsonl'}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            result = run_doctor(env=os.environ, json_output=args.json)
            return 0 if result["ok"] else 1
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "batch":
            return _cmd_batch(args)
        if args.command == "report":
            return _cmd_report(args)
        if args.command == "diagnose":
            return _cmd_diagnose(args)
    except TestgenError as exc:
        print(f"testgen-agent: error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"testgen-agent: error: {exc}", file=sys.stderr)
        return 1
    parser.error(f"unknown command: {args.command}")
    return 2


__all__ = ["build_parser", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
