"""Environment doctor: checks Python, Java 17+, Maven, toy repo, Maven cache, config, LLM env.

``run_doctor(env=None, json_output=False)`` returns
``{"checks": [{"name", "status", "detail", "hint"}], "ok": bool}`` where
``status`` is one of ``ok`` / ``warn`` / ``fail`` and ``ok`` is True when no
check failed. The API key value is never printed or returned; only whether it
is set.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

from .config import llm_env, llm_env_summary, load_config, validate_config
from .errors import ConfigError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIN_JAVA_MAJOR = 17
MIN_PYTHON = (3, 11)

_JAVA_VERSION_RE = re.compile(r'version\s+"([^"]+)"')
_MVN_VERSION_RE = re.compile(r"Apache Maven\s+([0-9][0-9A-Za-z.\-]*)")
_TOY_POM_TOKENS = ("junit-jupiter", "jacoco-maven-plugin", "pitest-maven", "pitest-junit5-plugin")
_LLM_ENV_VARS = ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")


def _check(name: str, status: str, detail: str, hint: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail, "hint": hint}


def _subprocess_env(env: Mapping[str, str], java_home: str | None = None) -> dict[str, str]:
    """Minimal subprocess env: PATH/HOME, no LLM secrets, optional JAVA_HOME."""
    result: dict[str, str] = {}
    for key in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "USER"):
        value = env.get(key)
        if value:
            result[key] = value
    if "PATH" not in result:
        result["PATH"] = os.defpath
    if "HOME" not in result:
        result["HOME"] = str(Path.home())
    if java_home:
        result["JAVA_HOME"] = java_home
        java_bin = str(Path(java_home) / "bin")
        result["PATH"] = java_bin + os.pathsep + result["PATH"]
    return result


def _run(cmd: list[str], env: Mapping[str, str], timeout: float = 30.0) -> tuple[int | None, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=dict(env),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)
    return proc.returncode, (proc.stdout or "") + "\n" + (proc.stderr or "")


def _parse_major(version: str) -> int | None:
    parts = version.split(".")
    try:
        if parts[0] == "1" and len(parts) > 1:
            return int(parts[1])
        match = re.match(r"\d+", parts[0])
        return int(match.group(0)) if match else None
    except (ValueError, IndexError):
        return None


def _is_exec(path: Path) -> bool:
    try:
        return path.is_file() and os.access(str(path), os.X_OK)
    except OSError:
        return False


def _java_candidates(env: Mapping[str, str]) -> list[Path]:
    out: list[Path] = []
    java_home = str(env.get("JAVA_HOME", "") or "").strip()
    if java_home:
        out.append(Path(java_home) / "bin" / "java")
    path_env = str(env.get("PATH", "") or "")
    which = shutil.which("java", path=path_env) if path_env else None
    if not which:
        which = shutil.which("java")
    if which:
        out.append(Path(which))
    out.append(Path("/opt/homebrew/opt/openjdk@17/bin/java"))
    out.append(Path("/opt/homebrew/opt/openjdk/bin/java"))
    jvm_root = Path("/Library/Java/JavaVirtualMachines")
    try:
        if jvm_root.is_dir():
            for entry in sorted(jvm_root.iterdir()):
                out.append(entry / "Contents" / "Home" / "bin" / "java")
    except OSError:
        pass
    helper = Path("/usr/libexec/java_home")
    if helper.exists():
        code, output = _run([str(helper)], _subprocess_env(env), timeout=10)
        home = output.strip().splitlines()[0].strip() if code == 0 and output.strip() else ""
        if home:
            out.append(Path(home) / "bin" / "java")
    out.append(Path.home() / ".local" / "bin" / "java")
    return out


def _check_python() -> dict[str, str]:
    version = sys.version.split()[0]
    ok = sys.version_info >= MIN_PYTHON
    detail = f"Python {version} ({sys.executable})"
    if ok:
        return _check("python", "ok", detail)
    return _check(
        "python",
        "fail",
        detail + f" is older than Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}",
        f"Install Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ and run testgen-agent with it "
        "(the launcher looks for python3.13/3.12/3.11; TESTGEN_PYTHON overrides it).",
    )


def _check_java(env: Mapping[str, str]) -> tuple[dict[str, str], str | None, str | None]:
    """Return (check, java_home, java_path) for the first Java 17+ found."""
    seen: set[str] = set()
    too_old: list[str] = []
    for candidate in _java_candidates(env):
        try:
            key = str(candidate.resolve())
        except OSError:
            key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if not _is_exec(candidate):
            continue
        code, output = _run([str(candidate), "-version"], _subprocess_env(env), timeout=15)
        match = _JAVA_VERSION_RE.search(output or "")
        if not match:
            continue
        version = match.group(1).strip()
        major = _parse_major(version)
        if major is None:
            continue
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        home = str(resolved.parent.parent) if resolved.parent.name == "bin" else str(resolved.parent)
        if major >= MIN_JAVA_MAJOR:
            detail = f"Java {version} at {candidate} (JAVA_HOME={home})"
            return _check("java", "ok", detail), home, str(candidate)
        too_old.append(f"{candidate} (Java {version})")
    hint = (
        "Install OpenJDK 17 (for example 'brew install openjdk@17') or set JAVA_HOME to a "
        "JDK 17+ home directory. The Java backend needs 'java' 17+ and 'mvn' on PATH."
    )
    if too_old:
        detail = f"Java {MIN_JAVA_MAJOR}+ required, but only older Java was found: " + ", ".join(too_old)
        return _check("java", "fail", detail, hint), None, None
    detail = f"no Java runtime found (looked at JAVA_HOME, PATH, /opt/homebrew/opt/openjdk@17, /Library/Java/JavaVirtualMachines)"
    return _check("java", "fail", detail, hint), None, None


def _mvn_candidates(env: Mapping[str, str]) -> list[Path]:
    candidates: list[Path] = []
    path_env = str(env.get("PATH", "") or "")
    which = shutil.which("mvn", path=path_env) if path_env else None
    if not which:
        which = shutil.which("mvn")
    if which:
        candidates.append(Path(which))
    candidates.append(Path("/opt/homebrew/bin/mvn"))
    candidates.append(Path.cwd() / "mvnw")
    candidates.append(Path.home() / ".local" / "bin" / "mvn")
    return candidates


def _check_maven(env: Mapping[str, str], java_home: str | None) -> dict[str, str]:
    candidates = _mvn_candidates(env)
    seen: set[str] = set()
    hint = (
        "Install Maven (for example 'brew install maven') or add an executable mvnw wrapper "
        "to the repository root; 'mvn -version' must succeed with JAVA_HOME pointing at JDK 17+."
    )
    found_non_exec: str | None = None
    for candidate in candidates:
        try:
            key = str(candidate.resolve())
        except OSError:
            key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        try:
            exists = candidate.exists()
        except OSError:
            exists = False
        if not exists:
            continue
        if not _is_exec(candidate):
            if candidate.name == "mvnw" and candidate.is_file():
                found_non_exec = str(candidate)
            continue
        code, output = _run([str(candidate), "-version"], _subprocess_env(env, java_home), timeout=30)
        if code is None:
            return _check("maven", "fail", f"{candidate}: cannot execute ({output.strip()})", hint)
        if code != 0:
            tail = " ".join(output.split())[-300:]
            return _check(
                "maven",
                "fail",
                f"{candidate} -version exited with code {code}: {tail}",
                hint,
            )
        match = _MVN_VERSION_RE.search(output)
        version = match.group(1) if match else "unknown"
        java_note = f", JAVA_HOME={java_home}" if java_home else ""
        return _check("maven", "ok", f"Apache Maven {version} at {candidate}{java_note}")
    if found_non_exec:
        return _check(
            "maven",
            "fail",
            f"{found_non_exec} exists but is not executable",
            f"Run 'chmod +x {found_non_exec}' or install Maven.",
        )
    return _check("maven", "fail", "Maven executable not found (PATH, /opt/homebrew/bin/mvn, ./mvnw)", hint)


def _check_toy_repo() -> dict[str, str]:
    pom = PROJECT_ROOT / "examples" / "toy-java" / "pom.xml"
    hint = "The toy project should live at examples/toy-java with its pom.xml committed."
    if not pom.is_file():
        return _check("toy_repo", "fail", f"missing {pom}", hint)
    try:
        text = pom.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return _check("toy_repo", "fail", f"cannot read {pom}: {exc}", hint)
    missing = [token for token in _TOY_POM_TOKENS if token not in text]
    if missing:
        return _check(
            "toy_repo",
            "fail",
            f"{pom} is missing plugin/dependency entries: {', '.join(missing)}",
            hint,
        )
    return _check(
        "toy_repo",
        "ok",
        f"{pom.relative_to(PROJECT_ROOT)} has junit-jupiter, jacoco-maven-plugin, pitest-maven, pitest-junit5-plugin",
    )


def _check_maven_cache(env: Mapping[str, str]) -> dict[str, str]:
    home = str(env.get("HOME", "") or "") or str(Path.home())
    repo = Path(home) / ".m2" / "repository"
    markers = ("org/junit/jupiter", "org/jacoco", "org/pitest")
    hint = (
        "Run 'mvn -B test' once in examples/toy-java (network required) to populate "
        "~/.m2/repository with JUnit 5, JaCoCo and PIT artifacts."
    )
    if not repo.is_dir():
        return _check("maven_cache", "warn", f"{repo} does not exist yet; dependencies are not downloaded", hint)
    present: list[str] = []
    missing: list[str] = []
    for marker in markers:
        target = repo / marker
        try:
            ok = target.is_dir() and any(target.iterdir())
        except OSError:
            ok = False
        (present if ok else missing).append(marker)
    if missing:
        return _check(
            "maven_cache",
            "warn",
            f"{repo}: present={present or 'none'}, not yet downloaded={missing}",
            hint,
        )
    return _check("maven_cache", "ok", f"{repo} has org/junit/jupiter, org/jacoco, org/pitest")


def _check_config() -> dict[str, str]:
    path = PROJECT_ROOT / "configs" / "default.toml"
    hint = "Restore configs/default.toml (it mirrors DEFAULT_CONFIG in src/testgen_agent/config.py)."
    if not path.is_file():
        return _check("config", "fail", f"missing {path}", hint)
    try:
        cfg = load_config(config_path=path, project_root=PROJECT_ROOT)
        validate_config(cfg)
    except ConfigError as exc:
        return _check("config", "fail", f"{path}: {exc}", hint)
    return _check("config", "ok", f"{path} loads and validates (llm.mode={cfg['llm']['mode']})")


def _check_llm_env(env: Mapping[str, str]) -> dict[str, str]:
    values = llm_env(env)
    summary = llm_env_summary(env)
    present: list[str] = []
    missing: list[str] = []
    for key in _LLM_ENV_VARS:
        if key == "LLM_BASE_URL":
            is_set = bool(values["base_url"])
        elif key == "LLM_MODEL":
            is_set = bool(values["model"])
        else:
            is_set = bool(values["api_key"])
        (present if is_set else missing).append(key)
    parts = []
    if summary["base_url_set"]:
        host = summary.get("base_url_host") or ""
        parts.append(f"LLM_BASE_URL: set ({host})" if host else "LLM_BASE_URL: set")
    else:
        parts.append("LLM_BASE_URL: not set")
    if summary["model_set"]:
        parts.append(f"LLM_MODEL: set ({summary['model']})")
    else:
        parts.append("LLM_MODEL: not set")
    parts.append("LLM_API_KEY: set" if summary["api_key_set"] else "LLM_API_KEY: not set")
    detail = ", ".join(parts)
    hint = (
        "Export LLM_BASE_URL, LLM_API_KEY and LLM_MODEL in your shell (.env is not auto-loaded) "
        "for llm.mode=api, or run with --llm-mode fake --fake-llm-script PATH for offline runs. "
        "Never commit API keys."
    )
    if missing:
        return _check("llm_env", "warn", detail + f" (missing: {', '.join(missing)})", hint)
    return _check("llm_env", "ok", detail)


def run_doctor(env: Mapping[str, str] | None = None, json_output: bool = False) -> dict[str, Any]:
    """Run all environment checks, print the result and return it as a dict."""
    source: Mapping[str, str] = os.environ if env is None else env
    checks: list[dict[str, str]] = []
    checks.append(_check_python())
    java_check, java_home, _java_path = _check_java(source)
    checks.append(java_check)
    checks.append(_check_maven(source, java_home))
    checks.append(_check_toy_repo())
    checks.append(_check_maven_cache(source))
    checks.append(_check_config())
    checks.append(_check_llm_env(source))
    ok = all(check["status"] != "fail" for check in checks)
    result: dict[str, Any] = {"checks": checks, "ok": ok}
    if json_output:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        for check in checks:
            print(f"[{check['status']}] {check['name']}: {check['detail']}")
            if check.get("hint"):
                print(f"       hint: {check['hint']}")
        ok_count = sum(1 for c in checks if c["status"] == "ok")
        warn_count = sum(1 for c in checks if c["status"] == "warn")
        fail_count = sum(1 for c in checks if c["status"] == "fail")
        print(f"\ndoctor: {ok_count} ok, {warn_count} warn, {fail_count} fail")
    return result


__all__ = ["run_doctor", "PROJECT_ROOT"]
