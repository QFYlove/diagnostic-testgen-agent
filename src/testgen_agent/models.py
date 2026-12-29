"""Plain data models shared across testgen-agent modules.

Every model is a dataclass with a ``to_dict()`` method that returns a
JSON-friendly representation (nested dataclasses are converted recursively).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# Mutant status vocabulary (PIT-style).
MUTANT_STATUSES = ("killed", "survived", "no_coverage", "timeout", "other")


@dataclass
class LLMUsage:
    """Token usage for one or more LLM calls."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def add(self, other: "LLMUsage") -> "LLMUsage":
        """Accumulate ``other`` into this instance and return ``self``."""
        if other is None:
            return self
        self.prompt_tokens += int(getattr(other, "prompt_tokens", 0) or 0)
        self.completion_tokens += int(getattr(other, "completion_tokens", 0) or 0)
        self.total_tokens += int(getattr(other, "total_tokens", 0) or 0)
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


@dataclass
class ToolCall:
    """A single tool call requested by the model."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "arguments": dict(self.arguments) if isinstance(self.arguments, dict) else self.arguments,
        }


@dataclass
class LLMResponse:
    """Normalized model response."""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: LLMUsage = field(default_factory=LLMUsage)
    finish_reason: str = ""
    raw: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "tool_calls": [
                tc.to_dict() if isinstance(tc, ToolCall) else tc for tc in self.tool_calls
            ],
            "usage": self.usage.to_dict() if isinstance(self.usage, LLMUsage) else self.usage,
            "finish_reason": self.finish_reason,
            "raw": self.raw,
        }


@dataclass
class TestFailure:
    """One failed or errored test case."""

    test_name: str
    test_file: str = ""
    kind: str = "failure"
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "test_name": self.test_name,
            "test_file": self.test_file,
            "kind": self.kind,
            "message": self.message,
        }


@dataclass
class TestRunResult:
    """Outcome of one test-suite execution."""

    ok: bool
    exit_code: int
    total: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    failures: list[TestFailure] = field(default_factory=list)
    tests: list[dict[str, Any]] = field(default_factory=list)
    duration_s: float = 0.0
    stdout_tail: str = ""
    stderr_tail: str = ""
    command: list[str] = field(default_factory=list)
    timed_out: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "exit_code": self.exit_code,
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "errors": self.errors,
            "skipped": self.skipped,
            "failures": [
                f.to_dict() if isinstance(f, TestFailure) else f for f in self.failures
            ],
            "tests": [dict(t) if isinstance(t, dict) else t for t in self.tests],
            "duration_s": self.duration_s,
            "stdout_tail": self.stdout_tail,
            "stderr_tail": self.stderr_tail,
            "command": list(self.command),
            "timed_out": self.timed_out,
            "note": self.note,
        }


@dataclass
class CoverageResult:
    """Line/branch coverage for one target source file (JaCoCo-style).

    ``line_details`` maps a 1-based line number to a JaCoCo line record with
    keys ``mi`` (missed instructions), ``ci`` (covered instructions),
    ``mb`` (missed branches) and ``cb`` (covered branches).
    """

    available: bool = False
    source_file: str = ""
    line_coverage: Optional[float] = None
    branch_coverage: Optional[float] = None
    lines_covered: int = 0
    lines_total: int = 0
    branches_covered: int = 0
    branches_total: int = 0
    uncovered_lines: list[int] = field(default_factory=list)
    covered_lines: list[int] = field(default_factory=list)
    partial_branches: list[dict[str, Any]] = field(default_factory=list)
    line_details: dict[int, dict[str, int]] = field(default_factory=dict)
    raw_report_path: Optional[str] = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "source_file": self.source_file,
            "line_coverage": self.line_coverage,
            "branch_coverage": self.branch_coverage,
            "lines_covered": self.lines_covered,
            "lines_total": self.lines_total,
            "branches_covered": self.branches_covered,
            "branches_total": self.branches_total,
            "uncovered_lines": list(self.uncovered_lines),
            "covered_lines": list(self.covered_lines),
            "partial_branches": [
                dict(p) if isinstance(p, dict) else p for p in self.partial_branches
            ],
            "line_details": {
                int(k): dict(v) if isinstance(v, dict) else v
                for k, v in self.line_details.items()
            },
            "raw_report_path": self.raw_report_path,
            "note": self.note,
        }


@dataclass
class Mutant:
    """One mutation-testing mutant.

    ``status`` is one of ``killed``, ``survived``, ``no_coverage``,
    ``timeout`` or ``other``.
    """

    id: str
    file: str
    line: int
    operator: str
    description: str = ""
    diff_summary: str = ""
    status: str = "other"
    raw_status: str = ""
    killing_test: str = ""
    method: str = ""

    def is_survivor(self) -> bool:
        """Return True for mutants that survived (detected by no test)."""
        return self.status in ("survived", "no_coverage")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "file": self.file,
            "line": self.line,
            "operator": self.operator,
            "description": self.description,
            "diff_summary": self.diff_summary,
            "status": self.status,
            "raw_status": self.raw_status,
            "killing_test": self.killing_test,
            "method": self.method,
        }


@dataclass
class MutationSummary:
    """Aggregate mutation-testing result for a target."""

    available: bool = False
    total: int = 0
    killed: int = 0
    survived: int = 0
    no_coverage: int = 0
    timeout: int = 0
    other: int = 0
    mutants: list[Mutant] = field(default_factory=list)
    note: str = ""
    report_path: Optional[str] = None

    def effective_total(self) -> int:
        """Mutants that count toward the mutation score (excludes ``other``)."""
        return int(self.killed) + int(self.survived) + int(self.no_coverage) + int(self.timeout)

    def score(self, include_timeout: bool = True) -> Optional[float]:
        """Mutation score in [0, 1], or None when there is no effective mutant.

        With ``include_timeout=True`` (the default) timeouts count as killed.
        """
        denom = self.effective_total()
        if denom <= 0:
            return None
        numer = int(self.killed) + (int(self.timeout) if include_timeout else 0)
        return numer / denom

    def to_dict(self, include_mutants: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "available": self.available,
            "total": self.total,
            "killed": self.killed,
            "survived": self.survived,
            "no_coverage": self.no_coverage,
            "timeout": self.timeout,
            "other": self.other,
            "effective_total": self.effective_total(),
            "score": self.score(),
            "score_killed_only": self.score(include_timeout=False),
            "note": self.note,
            "report_path": self.report_path,
        }
        if include_mutants:
            data["mutants"] = [
                m.to_dict() if isinstance(m, Mutant) else m for m in self.mutants
            ]
        return data


__all__ = [
    "MUTANT_STATUSES",
    "LLMUsage",
    "ToolCall",
    "LLMResponse",
    "TestFailure",
    "TestRunResult",
    "CoverageResult",
    "Mutant",
    "MutationSummary",
]
