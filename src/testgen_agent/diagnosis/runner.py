"""Subprocess driver: ``python -m testgen_agent.diagnosis.runner``.

Runs ONE pytest-free test function against ONE already-written module in the
current working directory. In instrumented mode it installs
``probe_runtime.tg_probe`` as the module's ``__tg_probe__`` global and wraps
the target function so every call/probe/outcome is recorded. In ``--no-probe``
mode it only records the test outcome (used to verify the original test
behaviour without instrumentation).

The driver never prints secrets and replaces the working directory / test
paths with placeholders in its JSON output. Absolute paths never reach the
output file.
"""

from __future__ import annotations

import argparse
import functools
import importlib
import importlib.util
import inspect
import json
import sys
from pathlib import Path
from typing import Any, Sequence

_TEST_MODULE_NAME = "_tg_diag_test_case"


def _build_scrubber(replacements: list[tuple[str, str]]):
    pairs = sorted(
        [(old, new) for old, new in replacements if old],
        key=lambda item: len(item[0]),
        reverse=True,
    )

    def scrub(text: str) -> str:
        out = str(text)
        for old, new in pairs:
            out = out.replace(old, new)
        return out

    return scrub


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _run_test(test_file: Path, test_name: str, scrub) -> dict[str, Any]:
    outcome: dict[str, Any] = {
        "name": test_name,
        "passed": False,
        "error_type": None,
        "error_message": None,
    }
    try:
        spec = importlib.util.spec_from_file_location(_TEST_MODULE_NAME, str(test_file))
        if spec is None or spec.loader is None:
            raise RuntimeError("cannot load test module from file")
        module = importlib.util.module_from_spec(spec)
        sys.modules[_TEST_MODULE_NAME] = module
        spec.loader.exec_module(module)
        fn = getattr(module, test_name)
        fn()
    except BaseException as exc:  # noqa: BLE001 - any test failure is a valid outcome
        outcome["passed"] = False
        outcome["error_type"] = type(exc).__name__
        outcome["error_message"] = scrub(str(exc))[:400]
        return outcome
    outcome["passed"] = True
    return outcome


def _run(args: argparse.Namespace) -> dict[str, Any]:
    test_file = Path(args.test_file).resolve()
    cwd = Path.cwd().resolve()
    scrub = _build_scrubber(
        [
            (str(test_file), "<test-file>"),
            (str(test_file.parent), "<test-dir>"),
            (str(cwd), "<workdir>"),
        ]
    )
    search_dirs = [str(cwd), str(test_file.parent)]
    for directory in reversed(search_dirs):
        if directory not in sys.path:
            sys.path.insert(0, directory)

    module = importlib.import_module(args.module)
    module_file = getattr(module, "__file__", None)
    if module_file:
        module_dir = str(Path(module_file).resolve().parent)
        if module_dir not in sys.path:
            sys.path.insert(0, module_dir)

    instrumented = not args.no_probe
    probe_runtime = None
    if instrumented:
        from testgen_agent.diagnosis import probe_runtime as _probe_runtime

        probe_runtime = _probe_runtime
        probe_runtime.reset()
        setattr(module, "__tg_probe__", probe_runtime.tg_probe)
        original_fn = getattr(module, args.function)
        if (
            inspect.isgeneratorfunction(original_fn)
            or inspect.iscoroutinefunction(original_fn)
            or inspect.isasyncgenfunction(original_fn)
        ):
            probe_runtime.add_issue("unsupported_function_kind", function=args.function)

        @functools.wraps(original_fn)
        def _wrapped(*call_args: Any, **call_kwargs: Any) -> Any:
            probe_runtime.begin_call(call_args, call_kwargs)
            try:
                value = original_fn(*call_args, **call_kwargs)
            except BaseException as exc:  # noqa: BLE001 - re-raised unchanged
                probe_runtime.end_exception(exc)
                raise
            probe_runtime.end_return(value)
            return value

        setattr(module, args.function, _wrapped)

    test_outcome = _run_test(test_file, args.test_name, scrub)

    calls: list[dict[str, Any]] = []
    runtime_issues: list[dict[str, Any]] = []
    probe_count = 0
    if probe_runtime is not None:
        snap = probe_runtime.snapshot()
        calls = snap["calls"]
        runtime_issues = snap["runtime_issues"]
        probe_count = snap["probe_count"]
        for call in calls:
            call["version"] = args.version
    return {
        "ok": True,
        "instrumented": instrumented,
        "module": args.module,
        "function": args.function,
        "test": test_outcome,
        "calls": calls,
        "runtime_issues": runtime_issues,
        "probe_count": probe_count,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="testgen_agent.diagnosis.runner")
    parser.add_argument("--module", required=True)
    parser.add_argument("--function", required=True)
    parser.add_argument("--test-file", required=True)
    parser.add_argument("--test-name", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", choices=["original", "mutant"], default="original")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--no-probe", action="store_true", help="run the test without probes/wrapper")
    mode.add_argument("--instrumented", action="store_true", help="run with probes (default)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    out_path = Path(args.out)
    try:
        payload = _run(args)
    except BaseException as exc:  # noqa: BLE001 - driver must report errors as JSON
        text = f"{type(exc).__name__}: {exc}"
        try:
            cwd = str(Path.cwd().resolve())
            text = text.replace(cwd, "<workdir>")
            test_file = str(Path(args.test_file).resolve())
            text = text.replace(test_file, "<test-file>")
            text = text.replace(str(Path(args.test_file).resolve().parent), "<test-dir>")
        except Exception:  # noqa: BLE001 - best effort scrubbing only
            pass
        payload = {"ok": False, "error": text[:500]}
        try:
            _write_json(out_path, payload)
        except OSError:
            pass
        return 1
    try:
        _write_json(out_path, payload)
    except OSError:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
