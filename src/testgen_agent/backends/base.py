"""LanguageBackend interface and RepoProbe dataclass.

Concrete backends (for example the Java 17 / Maven / JUnit 5 / JaCoCo / PIT
backend) implement the abstract methods below.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..models import CoverageResult, Mutant, MutationSummary, TestRunResult


@dataclass
class RepoProbe:
    """What a backend learned about a repository and its target."""

    language: str
    build_tool: str
    build_command: list[str]
    test_command: list[str]
    target_path: str
    target_class: str
    package: str
    test_root: str
    generated_test_root: str
    test_file_suffix: str = ""
    existing_test_files: list[str] = field(default_factory=list)
    main_source_files: list[str] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "build_tool": self.build_tool,
            "build_command": list(self.build_command),
            "test_command": list(self.test_command),
            "target_path": self.target_path,
            "target_class": self.target_class,
            "package": self.package,
            "test_root": self.test_root,
            "generated_test_root": self.generated_test_root,
            "test_file_suffix": self.test_file_suffix,
            "existing_test_files": list(self.existing_test_files),
            "main_source_files": list(self.main_source_files),
            "notes": self.notes,
        }


class LanguageBackend(ABC):
    """Abstract interface implemented by each language backend."""

    name: str = ""
    language: str = ""
    #: Suffix of test source files for this language (e.g. ``".java"``).
    #: ``RepoProbe.test_file_suffix`` may override it per repository.
    test_file_suffix: str = ""

    @abstractmethod
    def probe(self, repo_dir: "str | Path", target_path: "str | Path") -> RepoProbe:
        """Inspect the repo/target and describe how to build, test and mutate."""

    @abstractmethod
    def list_test_files(self, repo_dir: "str | Path") -> list[str]:
        """List existing test files (repo-relative paths)."""

    @abstractmethod
    def run_tests(self, repo_dir: "str | Path", timeout_s: float) -> TestRunResult:
        """Run the test suite and return a structured result."""

    @abstractmethod
    def coverage(
        self, repo_dir: "str | Path", target_path: "str | Path", timeout_s: float
    ) -> CoverageResult:
        """Run coverage collection and return coverage for the target file."""

    @abstractmethod
    def run_mutation(
        self, repo_dir: "str | Path", target_path: "str | Path", timeout_s: float
    ) -> MutationSummary:
        """Run mutation testing for the target and return the summary."""

    @abstractmethod
    def read_mutation_report(
        self, repo_dir: "str | Path", target_path: "str | Path"
    ) -> MutationSummary | None:
        """Read an existing mutation report without re-running mutation testing."""

    @abstractmethod
    def mutant_detail(self, repo_dir: "str | Path", mutant_id: str) -> Mutant | None:
        """Return full details for one mutant id, or None if unknown."""

    @abstractmethod
    def read_mutant_status(self, repo_dir: "str | Path", mutant_id: str) -> str | None:
        """Return the current status of one mutant id, or None if unknown."""

    @property
    def supports_apply_mutant(self) -> bool:
        """Whether this backend can apply/revert a mutant in place."""
        return False

    def apply_mutant(self, repo_dir: "str | Path", mutant: "Mutant | str") -> None:
        raise NotImplementedError(
            f"{type(self).__name__} does not support applying mutants in place"
        )

    def revert_mutant(
        self, repo_dir: "str | Path", mutant: "Mutant | str | None" = None
    ) -> None:
        raise NotImplementedError(
            f"{type(self).__name__} does not support reverting mutants in place"
        )

    def cleanup(self, repo_dir: "str | Path") -> None:
        """Optional cleanup hook; no-op by default."""
        return None


__all__ = ["RepoProbe", "LanguageBackend"]
