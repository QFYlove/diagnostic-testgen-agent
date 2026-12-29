"""Minimal Python pure-function sample adapter for the offline diagnostic prototype.

This is a minimal sample adapter for one simple pure function used by the
offline diagnostic prototype. It is NOT a general Python LanguageBackend and
is NOT registered in ``backends.get_backend``. It only supports a module with a
single pure function and a pytest-free test file with a single test function,
executed in an isolated subprocess via ``testgen_agent.diagnosis.runner``.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from .. import sandbox

_SRC_DIR = Path(__file__).resolve().parents[2]


def _scrub(text: str, replacements: list[tuple[str, str]]) -> str:
    out = str(text or "")
    for old, new in sorted(replacements, key=lambda p: len(p[0]), reverse=True):
        if old:
            out = out.replace(old, new)
    return out


class PythonPureFunctionSampleAdapter:
    """Run one test function against one module in a fresh subprocess."""

    language = "python"

    def __init__(self, timeout_s: float = 5.0, python_exe: str | None = None) -> None:
        self.timeout_s = float(timeout_s)
        self.python_exe = python_exe or sys.executable

    def run(
        self,
        version: str,
        module_name: str,
        function_name: str,
        module_source: str,
        test_file: Path,
        test_name: str,
        workdir: Path,
        instrumented: bool,
    ) -> dict[str, Any]:
        """Execute ``test_file::test_name`` against ``module_source`` in a subprocess.

        Returns ``{"status": "ok"|"timeout"|"error", "reason", "duration_ms",
        "result", [stderr_tail]}``. A failing test is a valid ``ok`` outcome; it
        never raises for a failed test.
        """
        base = Path(workdir)
        base.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix=f"{version}-", dir=str(base)))
        scrubber = [(str(run_dir), "<workdir>"), (str(base), "<workdir>")]

        if not isinstance(module_name, str) or not module_name.isidentifier():
            return {
                "status": "error",
                "reason": "invalid module name for python sample adapter",
                "duration_ms": 0.0,
                "result": None,
            }
        source_test = Path(test_file)
        if not source_test.is_file():
            return {
                "status": "error",
                "reason": "test file does not exist",
                "duration_ms": 0.0,
                "result": None,
            }

        module_path = run_dir / f"{module_name}.py"
        module_path.write_text(module_source, encoding="utf-8")
        copied_test = run_dir / source_test.name
        shutil.copy2(source_test, copied_test)
        out_json = run_dir / "out.json"

        env = sandbox.clean_env()
        env["PYTHONPATH"] = str(_SRC_DIR)
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        cmd = [
            self.python_exe,
            "-m",
            "testgen_agent.diagnosis.runner",
            "--module",
            module_name,
            "--function",
            function_name,
            "--test-file",
            str(copied_test),
            "--test-name",
            test_name,
            "--out",
            str(out_json),
            "--version",
            version,
            "--instrumented" if instrumented else "--no-probe",
        ]
        try:
            result = sandbox.run_command(
                cmd, cwd=run_dir, timeout_s=self.timeout_s, env=env
            )
        except Exception as exc:  # noqa: BLE001 - adapter reports errors, never raises
            return {
                "status": "error",
                "reason": _scrub(f"failed to run driver: {type(exc).__name__}: {exc}", scrubber)[:500],
                "duration_ms": 0.0,
                "result": None,
            }

        duration_ms = round(result.duration_s * 1000.0, 3)
        stderr_tail = _scrub(result.stderr or "", scrubber)[-500:]

        if result.timed_out:
            return {
                "status": "timeout",
                "reason": f"subprocess timeout after {self.timeout_s:g} s",
                "duration_ms": duration_ms,
                "result": None,
                "stderr_tail": stderr_tail,
            }

        parsed: dict[str, Any] | None = None
        parse_error = ""
        if out_json.is_file():
            try:
                import json

                data = json.loads(out_json.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    parsed = data
                else:
                    parse_error = "runner output JSON is not an object"
            except (OSError, ValueError) as exc:
                parse_error = f"runner output JSON is invalid: {type(exc).__name__}"
        else:
            parse_error = "runner produced no output JSON"

        if result.exit_code != 0:
            detail = ""
            if parsed is not None and parsed.get("ok") is not True and parsed.get("error"):
                detail = ": " + _scrub(str(parsed.get("error")), scrubber)[:300]
            return {
                "status": "error",
                "reason": f"runner exited with code {result.exit_code}{detail}",
                "duration_ms": duration_ms,
                "result": None,
                "stderr_tail": stderr_tail,
            }
        if parsed is None:
            return {
                "status": "error",
                "reason": parse_error or "runner produced no output JSON",
                "duration_ms": duration_ms,
                "result": None,
                "stderr_tail": stderr_tail,
            }
        if parsed.get("ok") is not True:
            detail = _scrub(str(parsed.get("error", "unknown driver error")), scrubber)[:300]
            return {
                "status": "error",
                "reason": f"driver error: {detail}",
                "duration_ms": duration_ms,
                "result": None,
                "stderr_tail": stderr_tail,
            }
        return {
            "status": "ok",
            "reason": "",
            "duration_ms": duration_ms,
            "result": parsed,
        }


__all__ = ["PythonPureFunctionSampleAdapter"]
