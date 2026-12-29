"""Java 17 language backend: Maven + JUnit 5 + JaCoCo + PIT.

The backend drives an existing Maven project through the sandboxed command
runner (:func:`testgen_agent.sandbox.run_command`) and parses the standard
reports written by Surefire, JaCoCo and PIT.

Design notes and documented limitations
---------------------------------------
* Tool discovery looks for a Java 17+ runtime (``$JAVA_HOME/bin/java``, ``java``
  on ``PATH``, Homebrew ``openjdk@17``, ``/Library/Java/JavaVirtualMachines``,
  ``/usr/libexec/java_home``) and a Maven executable (``mvn`` on ``PATH``,
  ``/opt/homebrew/bin/mvn``, a repo ``./mvnw``). The subprocess environment is
  ``clean_env()`` (no LLM secrets) plus ``JAVA_HOME`` and a prepended JDK
  ``bin`` directory on ``PATH``.
* ``run_mutation`` passes ``-DtargetClasses`` / ``-DtargetTests`` on the
  command line; this was verified to override the PIT configuration in
  ``pom.xml`` on the development machine. If a project's pom ignores those
  user properties, PIT falls back to the pom configuration and this backend
  documents that limitation instead of guessing.
* PIT's ``mutations.xml`` does not contain the exact mutated source text.
  ``Mutant.diff_summary`` is therefore built from the PIT description, the
  mutator short name and the ORIGINAL source line read from the repository.
  It is a human-readable summary, NOT a real source diff.
* ``supports_apply_mutant`` stays ``False``: PIT mutates bytecode, so mutants
  cannot be applied to the Java sources in place. ``apply_mutant`` and
  ``revert_mutant`` keep the inherited ``NotImplementedError``.
* Mutant ids are deterministic:
  ``"m-" + sha1("sourceFile|mutatedClass|mutatedMethod|lineNumber|operator|description|indexes_joined")[:12]``
  where ``operator`` is the short mutator name (last dot segment) and
  ``indexes_joined`` is the comma-joined list of PIT ``<index>`` values.
* ``Mutant.file`` is the repository-relative path of the source file when it
  can be located reliably (target path hint, class-to-path derivation, or a
  unique basename match); otherwise it falls back to PIT's ``sourceFile``
  basename. No path is guessed when several files share the same basename.
* ``TestRunResult.ok`` is True only when at least one Surefire testsuite XML
  was parsed, the run did not time out, and no test failed or errored.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from ..errors import BackendError, UnsupportedTargetError
from ..models import CoverageResult, Mutant, MutationSummary, TestFailure, TestRunResult
from ..sandbox import clean_env, run_command
from .base import LanguageBackend, RepoProbe

MIN_JAVA_VERSION = 17
TEST_ROOT = "src/test/java"
MAIN_ROOT = "src/main/java"
SUREFIRE_REPORTS_DIR = "target/surefire-reports"
JACOCO_REPORT_REL = "target/site/jacoco/jacoco.xml"
JACOCO_REPORT_GOAL = "org.jacoco:jacoco-maven-plugin:0.8.12:report"
PIT_GOAL = "org.pitest:pitest-maven:mutationCoverage"
PIT_REPORTS_DIR = "target/pit-reports"
PIT_REPORT_NAME = "mutations.xml"
PIT_REPORT_REL = f"{PIT_REPORTS_DIR}/{PIT_REPORT_NAME}"

_BUILD_COMMAND = ["mvn", "-B", "test"]
_TEST_COMMAND = ["mvn", "-B", "-Dstyle.color=never", "test"]
_COMMAND_OUTPUT_CHARS = 8000
_MAX_FAILURE_MESSAGE_CHARS = 1000
_MAX_SOURCE_LINE_CHARS = 120

_PIT_STATUS_MAP = {
    "KILLED": "killed",
    "SURVIVED": "survived",
    "NO_COVERAGE": "no_coverage",
    "TIMED_OUT": "timeout",
}

_JAVA_VERSION_RE = re.compile(r'version\s+"([^"]+)"')
_PACKAGE_RE = re.compile(
    r"^\s*package\s+([A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*)\s*;",
    re.MULTILINE,
)

# ---------------------------------------------------------------------------
# Toolchain discovery
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class JavaToolchain:
    """Resolved Java/Maven executables used by the backend."""

    java_path: str
    java_home: str
    java_version: str
    java_major: int
    mvn_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "java_path": self.java_path,
            "java_home": self.java_home,
            "java_version": self.java_version,
            "java_major": self.java_major,
            "mvn_path": self.mvn_path,
        }


def _is_executable_file(path: Path) -> bool:
    try:
        return path.is_file() and os.access(str(path), os.X_OK)
    except OSError:
        return False


def parse_java_version(output: str) -> tuple[int, str] | None:
    """Return ``(major, version_string)`` from ``java -version`` output."""
    if not output:
        return None
    match = _JAVA_VERSION_RE.search(output)
    if match is None:
        return None
    version = match.group(1).strip()
    parts = version.split(".")
    try:
        if parts[0] == "1" and len(parts) > 1:
            major = int(parts[1])
        else:
            digits = re.match(r"\d+", parts[0])
            if digits is None:
                return None
            major = int(digits.group(0))
    except ValueError:
        return None
    return major, version


def _java_candidates() -> list[Path]:
    candidates: list[Path] = []
    java_home = os.environ.get("JAVA_HOME", "").strip()
    if java_home:
        candidates.append(Path(java_home) / "bin" / "java")
    which_java = shutil.which("java")
    if which_java:
        candidates.append(Path(which_java))
    candidates.append(Path("/opt/homebrew/opt/openjdk@17/bin/java"))
    candidates.append(Path("/opt/homebrew/opt/openjdk/bin/java"))
    jvm_root = Path("/Library/Java/JavaVirtualMachines")
    try:
        if jvm_root.is_dir():
            for entry in sorted(jvm_root.iterdir()):
                candidates.append(entry / "Contents" / "Home" / "bin" / "java")
    except OSError:
        pass
    # macOS helper: resolves the default JDK, including per-user installs that
    # are registered with /usr/libexec/java_home but not in the standard dirs.
    java_home_helper = Path("/usr/libexec/java_home")
    if java_home_helper.exists():
        try:
            proc = subprocess.run(
                [str(java_home_helper)],
                capture_output=True,
                text=True,
                timeout=10,
                env=clean_env(),
            )
            home = (proc.stdout or "").strip()
            if proc.returncode == 0 and home:
                candidates.append(Path(home) / "bin" / "java")
        except (OSError, subprocess.SubprocessError):
            pass
    candidates.append(Path.home() / ".local" / "bin" / "java")
    return candidates


def _jdk_home_from_java(java_path: Path) -> Path:
    try:
        resolved = java_path.resolve()
    except OSError:
        resolved = java_path
    if resolved.parent.name == "bin":
        return resolved.parent.parent
    return resolved.parent


def find_java() -> tuple[Path, Path, int, str]:
    """Locate a Java 17+ runtime.

    Returns ``(java_executable, java_home, major, version_string)`` or raises
    :class:`BackendError` with an actionable message.
    """
    seen: set[str] = set()
    too_old: list[str] = []
    for candidate in _java_candidates():
        try:
            key = str(candidate.resolve())
        except OSError:
            key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if not _is_executable_file(candidate):
            continue
        try:
            proc = subprocess.run(
                [str(candidate), "-version"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
                env=clean_env(),
            )
        except (OSError, subprocess.SubprocessError):
            continue
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        parsed = parse_java_version(output)
        if parsed is None:
            continue
        major, version = parsed
        if major >= MIN_JAVA_VERSION:
            return candidate, _jdk_home_from_java(candidate), major, version
        too_old.append(f"{candidate} (Java {version})")
    if too_old:
        raise BackendError(
            f"Java {MIN_JAVA_VERSION}+ is required by the Java backend, but only older "
            f"Java was found: {', '.join(too_old)}. Install OpenJDK 17 (for example "
            "'brew install openjdk@17') or set JAVA_HOME to a JDK 17+ home directory."
        )
    raise BackendError(
        f"No Java runtime found (Java {MIN_JAVA_VERSION}+ is required). Install OpenJDK 17 "
        "(for example 'brew install openjdk@17') or set JAVA_HOME to a JDK 17+ home directory."
    )


def _mvn_candidates(repo_dir: "str | Path | None") -> list[Path]:
    candidates: list[Path] = []
    which_mvn = shutil.which("mvn")
    if which_mvn:
        candidates.append(Path(which_mvn))
    candidates.append(Path("/opt/homebrew/bin/mvn"))
    if repo_dir is not None:
        candidates.append(Path(repo_dir) / "mvnw")
    candidates.append(Path.home() / ".local" / "bin" / "mvn")
    return candidates


def find_mvn(repo_dir: "str | Path | None" = None) -> Path:
    """Locate a Maven executable (or a repo ``mvnw`` wrapper)."""
    non_executable_mvnw: Path | None = None
    for candidate in _mvn_candidates(repo_dir):
        try:
            exists = candidate.exists()
        except OSError:
            exists = False
        if not exists:
            continue
        if _is_executable_file(candidate):
            return candidate
        if candidate.name == "mvnw" and candidate.is_file():
            non_executable_mvnw = candidate
    message = (
        "Maven executable not found (looked for `mvn` on PATH, /opt/homebrew/bin/mvn, "
        "./mvnw). Install Maven (for example 'brew install maven') or add an executable "
        "mvnw wrapper to the repository root."
    )
    if non_executable_mvnw is not None:
        message += f" Note: {non_executable_mvnw} exists but is not executable."
    raise BackendError(message)


def discover_toolchain(repo_dir: "str | Path | None" = None) -> JavaToolchain:
    """Resolve Java 17+ and Maven, raising :class:`BackendError` when missing."""
    java_path, java_home, major, version = find_java()
    mvn_path = find_mvn(repo_dir)
    return JavaToolchain(
        java_path=str(java_path),
        java_home=str(java_home),
        java_version=version,
        java_major=major,
        mvn_path=str(mvn_path),
    )


def build_java_env(toolchain: JavaToolchain) -> dict[str, str]:
    """Return a clean subprocess env with ``JAVA_HOME`` and JDK ``bin`` on PATH."""
    env = clean_env()
    env["JAVA_HOME"] = toolchain.java_home
    java_bin = str(Path(toolchain.java_home) / "bin")
    old_path = env.get("PATH", "")
    env["PATH"] = java_bin + (os.pathsep + old_path if old_path else "")
    return env


# ---------------------------------------------------------------------------
# Small text / filesystem helpers
# ---------------------------------------------------------------------------


def _collapse_ws(text: Any) -> str:
    return " ".join(str(text if text is not None else "").split())


def _tail_excerpt(text: str, max_chars: int = 300) -> str:
    collapsed = _collapse_ws(text or "")
    if len(collapsed) <= max_chars:
        return collapsed
    return "..." + collapsed[-(max_chars - 3):]


def _remove_path(path: Path) -> None:
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    except OSError as exc:
        raise BackendError(f"failed to remove {path}: {exc}") from exc


def _int_attr(elem: ET.Element, name: str) -> int | None:
    raw = elem.get(name)
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except (TypeError, ValueError):
        return None


def _child_text(elem: ET.Element, tag: str) -> str:
    child = elem.find(tag)
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def parse_package(source_text: str) -> str:
    """Return the Java package declared in ``source_text`` (or ``""``)."""
    if not source_text:
        return ""
    match = _PACKAGE_RE.search(source_text)
    if match is None:
        return ""
    return re.sub(r"\s+", "", match.group(1))


def _list_java_files(repo: Path, subdir: str) -> list[str]:
    root = repo / subdir
    if not root.is_dir():
        return []
    out: list[str] = []
    try:
        for path in root.rglob("*.java"):
            if not path.is_file():
                continue
            try:
                out.append(path.relative_to(repo).as_posix())
            except ValueError:
                continue
    except OSError:
        return []
    return sorted(out)


# ---------------------------------------------------------------------------
# Surefire parsing
# ---------------------------------------------------------------------------


def _failure_message(elem: ET.Element) -> str:
    type_ = (elem.get("type") or "").strip()
    message = (elem.get("message") or "").strip()
    body = (elem.text or "").strip()
    if not message and body:
        message = body.splitlines()[0].strip()
    if type_ and message and not message.startswith(type_):
        text = f"{type_}: {message}"
    elif message:
        text = message
    elif type_:
        text = type_
    else:
        text = "test failed"
    text = _collapse_ws(text)
    if len(text) > _MAX_FAILURE_MESSAGE_CHARS:
        text = text[: _MAX_FAILURE_MESSAGE_CHARS - 3] + "..."
    return text


def parse_surefire_reports(reports_dir: "str | Path") -> dict[str, Any]:
    """Parse all ``TEST-*.xml`` files in ``reports_dir``.

    Returns a dict with ``files_found``, ``suites_parsed``, ``total``,
    ``failed``, ``errors``, ``skipped``, ``tests`` (per-testcase rows
    ``{"name", "classname", "time", "status"}``), ``failures``
    (:class:`TestFailure` objects) and ``parse_errors``.
    """
    reports = Path(reports_dir)
    out: dict[str, Any] = {
        "files_found": 0,
        "suites_parsed": 0,
        "total": 0,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
        "tests": [],
        "failures": [],
        "parse_errors": [],
    }
    if not reports.is_dir():
        return out
    try:
        xml_files = sorted(reports.glob("TEST-*.xml"))
    except OSError as exc:
        out["parse_errors"].append(f"cannot list {reports}: {exc}")
        return out
    out["files_found"] = len(xml_files)
    for xml_path in xml_files:
        try:
            root = ET.parse(xml_path).getroot()
        except (ET.ParseError, OSError) as exc:
            out["parse_errors"].append(f"{xml_path.name}: {exc}")
            continue
        if root.tag == "testsuite":
            suites = [root]
        elif root.tag == "testsuites":
            suites = list(root.findall("testsuite"))
        else:
            out["parse_errors"].append(f"{xml_path.name}: unexpected root element <{root.tag}>")
            continue
        for suite in suites:
            out["suites_parsed"] += 1
            testcases = suite.findall("testcase")
            suite_failed = 0
            suite_errors = 0
            suite_skipped = 0
            for tc in testcases:
                name = (tc.get("name") or "").strip()
                classname = (tc.get("classname") or "").strip()
                try:
                    time_s = float(tc.get("time") or 0.0)
                except (TypeError, ValueError):
                    time_s = 0.0
                failure_el = tc.find("failure")
                error_el = tc.find("error")
                skipped_el = tc.find("skipped")
                if error_el is not None:
                    status = "error"
                    suite_errors += 1
                    out["failures"].append(
                        TestFailure(
                            test_name=name,
                            test_file=classname,
                            kind="error",
                            message=_failure_message(error_el),
                        )
                    )
                elif failure_el is not None:
                    status = "failed"
                    suite_failed += 1
                    out["failures"].append(
                        TestFailure(
                            test_name=name,
                            test_file=classname,
                            kind="failure",
                            message=_failure_message(failure_el),
                        )
                    )
                elif skipped_el is not None:
                    status = "skipped"
                    suite_skipped += 1
                else:
                    status = "passed"
                out["tests"].append(
                    {"name": name, "classname": classname, "time": time_s, "status": status}
                )
            total = _int_attr(suite, "tests")
            failed = _int_attr(suite, "failures")
            errors = _int_attr(suite, "errors")
            skipped = _int_attr(suite, "skipped")
            out["total"] += total if total is not None else len(testcases)
            out["failed"] += failed if failed is not None else suite_failed
            out["errors"] += errors if errors is not None else suite_errors
            out["skipped"] += skipped if skipped is not None else suite_skipped
    return out


# ---------------------------------------------------------------------------
# JaCoCo parsing
# ---------------------------------------------------------------------------


def parse_jacoco_report(
    xml_path: "str | Path", source_basename: str, package: str = ""
) -> CoverageResult:
    """Parse ``jacoco.xml`` and return coverage for one source file.

    The ``<sourcefile name=...>`` element is looked up by basename; when the
    basename occurs in several packages, the one matching ``package`` wins.
    """
    path = Path(xml_path)
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as exc:
        return CoverageResult(
            available=False,
            source_file=source_basename,
            note=f"failed to parse JaCoCo report {path.name}: {exc}",
        )
    if root.tag != "report":
        return CoverageResult(
            available=False,
            source_file=source_basename,
            note=f"unexpected root element <{root.tag}> in JaCoCo report {path.name}",
        )
    package_slash = package.replace(".", "/") if package else ""
    chosen: ET.Element | None = None
    first_match: ET.Element | None = None
    for pkg in root.findall("package"):
        pkg_name = pkg.get("name") or ""
        for sourcefile in pkg.findall("sourcefile"):
            if sourcefile.get("name") != source_basename:
                continue
            if first_match is None:
                first_match = sourcefile
            if package_slash and pkg_name == package_slash:
                chosen = sourcefile
                break
        if chosen is not None:
            break
    if chosen is None:
        chosen = first_match
    if chosen is None:
        return CoverageResult(
            available=False,
            source_file=source_basename,
            note=f"source file {source_basename!r} not found in JaCoCo report {path.name}",
        )

    line_details: dict[int, dict[str, int]] = {}
    covered_lines: list[int] = []
    uncovered_lines: list[int] = []
    partial_branches: list[dict[str, Any]] = []
    branches_covered = 0
    branches_total = 0
    for line_el in chosen.findall("line"):
        try:
            nr = int(line_el.get("nr"))
        except (TypeError, ValueError):
            continue
        mi = _int_attr(line_el, "mi") or 0
        ci = _int_attr(line_el, "ci") or 0
        mb = _int_attr(line_el, "mb") or 0
        cb = _int_attr(line_el, "cb") or 0
        line_details[nr] = {"mi": mi, "ci": ci, "mb": mb, "cb": cb}
        branches_covered += cb
        branches_total += cb + mb
        if ci > 0:
            covered_lines.append(nr)
        elif mi > 0:
            uncovered_lines.append(nr)
        if mb > 0:
            partial_branches.append({"line": nr, "covered": cb, "missed": mb})

    line_details = dict(sorted(line_details.items()))
    covered_lines.sort()
    uncovered_lines.sort()
    partial_branches.sort(key=lambda item: item["line"])
    lines_total = sum(1 for d in line_details.values() if d["mi"] + d["ci"] > 0)
    lines_covered = sum(1 for d in line_details.values() if d["ci"] > 0)
    line_coverage = (100.0 * lines_covered / lines_total) if lines_total > 0 else None
    branch_coverage = (
        (100.0 * branches_covered / branches_total) if branches_total > 0 else None
    )
    return CoverageResult(
        available=True,
        source_file=source_basename,
        line_coverage=line_coverage,
        branch_coverage=branch_coverage,
        lines_covered=lines_covered,
        lines_total=lines_total,
        branches_covered=branches_covered,
        branches_total=branches_total,
        uncovered_lines=uncovered_lines,
        covered_lines=covered_lines,
        partial_branches=partial_branches,
        line_details=line_details,
    )


# ---------------------------------------------------------------------------
# PIT parsing
# ---------------------------------------------------------------------------


def map_pit_status(raw_status: str) -> str:
    """Map a PIT status string to the Mutant status vocabulary."""
    return _PIT_STATUS_MAP.get((raw_status or "").strip().upper(), "other")


def build_mutant_id(
    source_file: str,
    mutated_class: str,
    mutated_method: str,
    line_number: int,
    operator: str,
    description: str,
    indexes: Iterable[Any],
) -> str:
    """Return the deterministic mutant id ``m-<sha1(...)[:12]>``.

    The hashed payload is
    ``sourceFile|mutatedClass|mutatedMethod|lineNumber|operator|description|indexes``
    with the indexes joined by commas.
    """
    payload = "|".join(
        [
            str(source_file or ""),
            str(mutated_class or ""),
            str(mutated_method or ""),
            str(int(line_number)),
            str(operator or ""),
            str(description or ""),
            ",".join(str(i) for i in (indexes or [])),
        ]
    )
    return "m-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def build_diff_summary(line: int, operator: str, description: str, source_line: str = "") -> str:
    """Build the human-readable summary shown instead of a real source diff.

    PIT's XML report does not include the mutated source text, so this is the
    PIT description plus the ORIGINAL source line, not a real diff.
    """
    desc = _collapse_ws(description) or "(no description)"
    src = _collapse_ws(source_line)
    if src:
        if len(src) > _MAX_SOURCE_LINE_CHARS:
            src = src[: _MAX_SOURCE_LINE_CHARS - 3] + "..."
    else:
        src = "(source line not available)"
    return f"line {line} [{operator}] {desc} | source: {src}"


def _class_matches(mutated_class: str, target_class: str) -> bool:
    return mutated_class == target_class or mutated_class.startswith(target_class + "$")


def _locate_source_file(
    repo: Path | None,
    source_file: str,
    mutated_class: str,
    target_rel: str | None = None,
) -> str | None:
    """Return the repo-relative path of a mutant's source file, or None."""
    if repo is None or not source_file:
        return None
    if target_rel:
        candidate = repo / target_rel
        try:
            if candidate.is_file() and candidate.name == source_file:
                return Path(target_rel).as_posix()
        except OSError:
            pass
    outer = (mutated_class or "").split("$", 1)[0]
    if outer:
        class_rel = outer.replace(".", "/") + ".java"
        for base in (MAIN_ROOT, ""):
            candidate = (repo / base / class_rel) if base else (repo / class_rel)
            try:
                if candidate.is_file() and candidate.name == source_file:
                    return candidate.relative_to(repo).as_posix()
            except (OSError, ValueError):
                continue
    root = repo / MAIN_ROOT
    if root.is_dir():
        try:
            matches = sorted(p for p in root.rglob(source_file) if p.is_file())
        except OSError:
            matches = []
        if len(matches) == 1:
            try:
                return matches[0].relative_to(repo).as_posix()
            except ValueError:
                return None
        if len(matches) > 1 and outer and "." in outer:
            suffix = outer.rsplit(".", 1)[0].replace(".", "/") + "/" + source_file
            filtered: list[str] = []
            for match in matches:
                try:
                    rel = match.relative_to(repo).as_posix()
                except ValueError:
                    continue
                if rel.endswith(suffix):
                    filtered.append(rel)
            if len(filtered) == 1:
                return filtered[0]
    return None


def _read_source_line(
    repo: Path | None, rel_file: str | None, line: int, cache: dict[str, list[str]]
) -> str:
    if repo is None or not rel_file or line <= 0:
        return ""
    if rel_file not in cache:
        try:
            cache[rel_file] = (repo / rel_file).read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
        except OSError:
            cache[rel_file] = []
    lines = cache[rel_file]
    if 0 < line <= len(lines):
        return lines[line - 1]
    return ""


def parse_pit_report(
    xml_path: "str | Path",
    repo_dir: "str | Path | None" = None,
    target_rel: str | None = None,
    target_class: str | None = None,
) -> list[Mutant]:
    """Parse a PIT ``mutations.xml`` file into :class:`Mutant` objects.

    When ``target_class`` is given, only mutants of that class (including its
    nested classes) are returned.
    """
    path = Path(xml_path)
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as exc:
        raise BackendError(f"failed to parse PIT report {path}: {exc}") from exc
    if root.tag != "mutations":
        raise BackendError(f"unexpected root element <{root.tag}> in PIT report {path}")
    repo = Path(repo_dir) if repo_dir is not None else None
    source_cache: dict[str, list[str]] = {}
    mutants: list[Mutant] = []
    for el in root.findall("mutation"):
        source_file = _child_text(el, "sourceFile")
        mutated_class = _child_text(el, "mutatedClass")
        mutated_method = _child_text(el, "mutatedMethod")
        line_raw = _child_text(el, "lineNumber")
        try:
            line = int(line_raw)
        except ValueError:
            line = 0
        mutator_full = _child_text(el, "mutator")
        operator = mutator_full.rsplit(".", 1)[-1] if mutator_full else ""
        description = _child_text(el, "description")
        killing_test = _child_text(el, "killingTest")
        indexes = [(i.text or "").strip() for i in el.findall("indexes/index")]
        # <blocks> is parsed for completeness but is not part of the mutant id.
        _blocks = [(b.text or "").strip() for b in el.findall("blocks/block")]
        raw_status = (el.get("status") or "").strip()
        if target_class and not _class_matches(mutated_class, target_class):
            continue
        mutant_id = build_mutant_id(
            source_file, mutated_class, mutated_method, line, operator, description, indexes
        )
        rel_file = _locate_source_file(repo, source_file, mutated_class, target_rel=target_rel)
        source_line = _read_source_line(repo, rel_file, line, source_cache)
        mutants.append(
            Mutant(
                id=mutant_id,
                file=rel_file or source_file,
                line=line,
                operator=operator,
                description=description,
                diff_summary=build_diff_summary(line, operator, description, source_line),
                status=map_pit_status(raw_status),
                raw_status=raw_status,
                killing_test=killing_test,
                method=mutated_method,
            )
        )
    return mutants


# ---------------------------------------------------------------------------
# Backend
# ---------------------------------------------------------------------------


class JavaBackend(LanguageBackend):
    """Java 17 backend: Maven + JUnit 5 + JaCoCo + PIT."""

    name = "java"
    language = "java"
    test_file_suffix = ".java"

    # -- toolchain ---------------------------------------------------------

    def discover_tools(self, repo_dir: "str | Path | None" = None) -> JavaToolchain:
        """Return the resolved Java/Maven toolchain (raises BackendError)."""
        return discover_toolchain(repo_dir)

    def build_env(self, repo_dir: "str | Path | None" = None) -> dict[str, str]:
        """Return a clean subprocess env with ``JAVA_HOME`` and JDK bin on PATH."""
        return build_java_env(discover_toolchain(repo_dir))

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _require_repo(repo_dir: "str | Path") -> Path:
        try:
            repo = Path(repo_dir)
        except TypeError as exc:
            raise BackendError(f"invalid repository path: {repo_dir!r}") from exc
        if not repo.is_dir():
            raise BackendError(f"repository directory does not exist: {repo}")
        return repo

    @staticmethod
    def _resolve_target(repo: Path, target_path: "str | Path") -> dict[str, Any]:
        if not isinstance(target_path, (str, Path)) or not str(target_path).strip():
            raise UnsupportedTargetError(f"invalid target path: {target_path!r}")
        raw = Path(target_path)
        candidates: list[Path] = []
        if raw.is_absolute():
            candidates.append(raw)
        else:
            candidates.append(repo / raw)
            candidates.append(Path.cwd() / raw)
        found: Path | None = None
        for candidate in candidates:
            try:
                if candidate.is_file():
                    found = candidate
                    break
            except OSError:
                continue
        if found is None:
            raise UnsupportedTargetError(
                f"target source file not found: {target_path} (repository: {repo})"
            )
        try:
            resolved = found.resolve()
            rel = resolved.relative_to(repo.resolve()).as_posix()
        except ValueError as exc:
            raise UnsupportedTargetError(
                f"target source file is outside the repository: {target_path}"
            ) from exc
        except OSError as exc:
            raise BackendError(f"cannot resolve target source file {target_path}: {exc}") from exc
        if resolved.suffix.lower() != ".java":
            raise UnsupportedTargetError(
                f"target source file must be a .java file: {target_path}"
            )
        try:
            text = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise BackendError(f"cannot read target source file {target_path}: {exc}") from exc
        package = parse_package(text)
        class_name = resolved.stem
        target_class = f"{package}.{class_name}" if package else class_name
        declaration = re.compile(
            r"\b(?:class|interface|enum|record)\s+" + re.escape(class_name) + r"\b"
        )
        return {
            "path": resolved,
            "rel": rel,
            "package": package,
            "class_name": class_name,
            "target_class": target_class,
            "class_declared": bool(declaration.search(text)),
        }

    def _read_report(
        self,
        repo: Path,
        target_rel: str | None = None,
        target_class: str | None = None,
    ) -> MutationSummary:
        xml_path = repo / PIT_REPORTS_DIR / PIT_REPORT_NAME
        mutants = parse_pit_report(
            xml_path, repo_dir=repo, target_rel=target_rel, target_class=target_class
        )
        counts = {"killed": 0, "survived": 0, "no_coverage": 0, "timeout": 0, "other": 0}
        for mutant in mutants:
            counts[mutant.status] = counts.get(mutant.status, 0) + 1
        note = (
            "diff_summary is built from the PIT description and the original source line; "
            "PIT XML has no mutated source text, so it is not a real source diff."
        )
        if target_class and not mutants:
            note = f"no mutants for target class {target_class!r} found in {PIT_REPORT_REL}; " + note
        return MutationSummary(
            available=True,
            total=len(mutants),
            killed=counts["killed"],
            survived=counts["survived"],
            no_coverage=counts["no_coverage"],
            timeout=counts["timeout"],
            other=counts["other"],
            mutants=mutants,
            note=note,
            report_path=PIT_REPORT_REL,
        )

    def _load_all_mutants(self, repo: Path) -> list[Mutant]:
        xml_path = repo / PIT_REPORTS_DIR / PIT_REPORT_NAME
        if not xml_path.is_file():
            return []
        return parse_pit_report(xml_path, repo_dir=repo)

    # -- LanguageBackend API ----------------------------------------------

    def probe(self, repo_dir: "str | Path", target_path: "str | Path") -> RepoProbe:
        repo = self._require_repo(repo_dir)
        pom = repo / "pom.xml"
        if not pom.is_file():
            if (repo / "build.gradle").is_file() or (repo / "build.gradle.kts").is_file():
                raise BackendError(
                    "Gradle build is not supported by the F1 Java backend; Maven pom.xml is required"
                )
            raise BackendError(
                f"no Maven pom.xml found in {repo}; the F1 Java backend requires a Maven project"
            )
        target = self._resolve_target(repo, target_path)
        toolchain = discover_toolchain(repo)
        package = target["package"]
        class_name = target["class_name"]
        if package:
            generated_test_root = f"{TEST_ROOT}/{package.replace('.', '/')}/generated"
        else:
            generated_test_root = f"{TEST_ROOT}/generated"
        note_parts = [
            f"java {toolchain.java_version} ({toolchain.java_home})",
            f"mvn {toolchain.mvn_path}",
        ]
        if not target["class_declared"]:
            note_parts.append(f"class declaration '{class_name}' not found in target file")
        return RepoProbe(
            language=self.language,
            build_tool="maven",
            build_command=list(_BUILD_COMMAND),
            test_command=list(_TEST_COMMAND),
            target_path=target["rel"],
            target_class=target["target_class"],
            package=package,
            test_root=TEST_ROOT,
            generated_test_root=generated_test_root,
            test_file_suffix=".java",
            existing_test_files=_list_java_files(repo, TEST_ROOT),
            main_source_files=_list_java_files(repo, MAIN_ROOT),
            notes="; ".join(note_parts),
        )

    def list_test_files(self, repo_dir: "str | Path") -> list[str]:
        repo = self._require_repo(repo_dir)
        return _list_java_files(repo, TEST_ROOT)

    def run_tests(self, repo_dir: "str | Path", timeout_s: float) -> TestRunResult:
        repo = self._require_repo(repo_dir)
        env = self.build_env(repo)
        mvn = str(find_mvn(repo))
        reports_dir = repo / SUREFIRE_REPORTS_DIR
        _remove_path(reports_dir)
        cmd = [mvn, "-B", "-Dstyle.color=never", "test"]
        res = run_command(
            cmd, cwd=repo, timeout_s=timeout_s, env=env, max_output_chars=_COMMAND_OUTPUT_CHARS
        )
        parsed = parse_surefire_reports(reports_dir)
        total = int(parsed["total"])
        failed = int(parsed["failed"])
        errors = int(parsed["errors"])
        skipped = int(parsed["skipped"])
        passed = max(total - failed - errors - skipped, 0)
        notes: list[str] = []
        if res.timed_out:
            notes.append(f"mvn test timed out after {float(timeout_s):g}s")
        if parsed["suites_parsed"] == 0:
            notes.append(
                "no Surefire test reports were produced (build or compilation failure?); "
                f"mvn exit code {res.exit_code}"
            )
        elif res.exit_code != 0 and failed == 0 and errors == 0:
            notes.append(f"tests passed but Maven exited with code {res.exit_code}")
        for parse_error in parsed["parse_errors"]:
            notes.append(f"surefire report parse error: {parse_error}")
        ok = (
            parsed["suites_parsed"] > 0
            and not res.timed_out
            and failed == 0
            and errors == 0
        )
        return TestRunResult(
            ok=ok,
            exit_code=res.exit_code,
            total=total,
            passed=passed,
            failed=failed,
            errors=errors,
            skipped=skipped,
            failures=list(parsed["failures"]),
            tests=list(parsed["tests"]),
            duration_s=res.duration_s,
            stdout_tail=res.stdout,
            stderr_tail=res.stderr,
            command=list(res.command),
            timed_out=res.timed_out,
            note="; ".join(notes),
        )

    def coverage(
        self, repo_dir: "str | Path", target_path: "str | Path", timeout_s: float
    ) -> CoverageResult:
        repo = self._require_repo(repo_dir)
        target = self._resolve_target(repo, target_path)
        env = self.build_env(repo)
        mvn = str(find_mvn(repo))
        _remove_path(repo / "target" / "site" / "jacoco")
        xml_path = repo / JACOCO_REPORT_REL
        notes: list[str] = []
        cmd = [mvn, "-B", "-Dstyle.color=never", "test"]
        res = run_command(
            cmd, cwd=repo, timeout_s=timeout_s, env=env, max_output_chars=_COMMAND_OUTPUT_CHARS
        )
        if res.timed_out:
            return CoverageResult(
                available=False,
                source_file=target["rel"],
                note=f"mvn test timed out after {float(timeout_s):g}s; coverage not collected",
            )
        if not xml_path.is_file():
            notes.append(
                f"jacoco.xml missing after 'mvn test' (exit code {res.exit_code}); "
                "ran jacoco:report directly"
            )
            report_cmd = [mvn, "-B", JACOCO_REPORT_GOAL]
            res2 = run_command(
                report_cmd,
                cwd=repo,
                timeout_s=timeout_s,
                env=env,
                max_output_chars=_COMMAND_OUTPUT_CHARS,
            )
            if res2.timed_out:
                notes.append(f"jacoco report goal timed out after {float(timeout_s):g}s")
            if not xml_path.is_file():
                tail = _tail_excerpt(res2.stderr or res2.stdout or res.stderr or res.stdout)
                note = "; ".join(notes) + f"; JaCoCo report not found at {JACOCO_REPORT_REL}"
                if tail:
                    note += f"; output tail: {tail}"
                return CoverageResult(
                    available=False, source_file=target["rel"], note=note
                )
        result = parse_jacoco_report(
            xml_path, target["path"].name, package=target["package"]
        )
        result.source_file = target["rel"]
        result.raw_report_path = JACOCO_REPORT_REL
        if notes:
            result.note = "; ".join(part for part in [result.note] + notes if part)
        return result

    def run_mutation(
        self, repo_dir: "str | Path", target_path: "str | Path", timeout_s: float
    ) -> MutationSummary:
        repo = self._require_repo(repo_dir)
        target = self._resolve_target(repo, target_path)
        env = self.build_env(repo)
        mvn = str(find_mvn(repo))
        _remove_path(repo / PIT_REPORTS_DIR)
        target_tests = f"{target['package']}.**" if target["package"] else "*"
        cmd = [
            mvn,
            "-B",
            PIT_GOAL,
            f"-DtargetClasses={target['target_class']}",
            f"-DtargetTests={target_tests}",
            "-DoutputFormats=XML",
            "-DtimestampedReports=false",
            "-DfailWhenNoMutations=false",
            f"-DreportsDirectory={PIT_REPORTS_DIR}",
        ]
        res = run_command(
            cmd, cwd=repo, timeout_s=timeout_s, env=env, max_output_chars=_COMMAND_OUTPUT_CHARS
        )
        xml_path = repo / PIT_REPORTS_DIR / PIT_REPORT_NAME
        if not xml_path.is_file():
            notes: list[str] = []
            if res.timed_out:
                notes.append(f"PIT mutation run timed out after {float(timeout_s):g}s")
            else:
                notes.append(f"mvn exited with code {res.exit_code}")
            notes.append(f"PIT report not found at {PIT_REPORT_REL}")
            tail = _tail_excerpt(res.stdout or res.stderr)
            if tail:
                notes.append(f"output tail: {tail}")
            return MutationSummary(available=False, note="; ".join(notes))
        try:
            summary = self._read_report(
                repo, target_rel=target["rel"], target_class=target["target_class"]
            )
        except BackendError as exc:
            return MutationSummary(available=False, note=str(exc))
        if res.timed_out:
            extra = f"PIT run timed out after {float(timeout_s):g}s; the report may be partial"
            summary.note = f"{summary.note}; {extra}" if summary.note else extra
        return summary

    def read_mutation_report(
        self, repo_dir: "str | Path", target_path: "str | Path"
    ) -> MutationSummary | None:
        repo = self._require_repo(repo_dir)
        xml_path = repo / PIT_REPORTS_DIR / PIT_REPORT_NAME
        if not xml_path.is_file():
            return None
        target_rel: str | None = None
        target_class: str | None = None
        try:
            target = self._resolve_target(repo, target_path)
            target_rel = target["rel"]
            target_class = target["target_class"]
        except BackendError:
            # The report can still be read without the target file; do not filter.
            target_rel = None
            target_class = None
        return self._read_report(repo, target_rel=target_rel, target_class=target_class)

    def mutant_detail(self, repo_dir: "str | Path", mutant_id: str) -> Mutant | None:
        repo = self._require_repo(repo_dir)
        if not isinstance(mutant_id, str) or not mutant_id:
            return None
        for mutant in self._load_all_mutants(repo):
            if mutant.id == mutant_id:
                return mutant
        return None

    def read_mutant_status(self, repo_dir: "str | Path", mutant_id: str) -> str | None:
        mutant = self.mutant_detail(repo_dir, mutant_id)
        return mutant.status if mutant is not None else None


__all__ = [
    "MIN_JAVA_VERSION",
    "TEST_ROOT",
    "MAIN_ROOT",
    "SUREFIRE_REPORTS_DIR",
    "JACOCO_REPORT_REL",
    "PIT_REPORTS_DIR",
    "PIT_REPORT_REL",
    "JavaToolchain",
    "JavaBackend",
    "discover_toolchain",
    "find_java",
    "find_mvn",
    "build_java_env",
    "parse_java_version",
    "parse_package",
    "parse_surefire_reports",
    "parse_jacoco_report",
    "parse_pit_report",
    "map_pit_status",
    "build_mutant_id",
    "build_diff_summary",
]
