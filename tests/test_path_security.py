"""Path-safety tests: PathGuard write/read policy and sandbox copy isolation.

Hermetic (stdlib unittest, temp dirs only).
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402
from helpers import temp_dir, write_text  # noqa: E402

from testgen_agent.errors import PathSecurityError, SandboxError  # noqa: E402
from testgen_agent.sandbox import (  # noqa: E402
    PathGuard,
    copy_repo,
    hash_tree,
    tree_digest,
)

GEN_ROOT = "src/test/java/demo/generated"
TARGET = "src/main/java/demo/Calc.java"
EXISTING_TEST = "src/test/java/demo/CalcTest.java"


def make_workspace(root: Path) -> Path:
    """Create a small repository workspace under ``root`` and return it."""
    repo = root / "repo"
    write_text(
        repo / TARGET,
        "package demo;\n\nclass Calc {\n    int add(int a, int b) {\n        return a + b;\n    }\n}\n",
    )
    write_text(repo / EXISTING_TEST, "package demo;\nclass CalcTest {}\n")
    (repo / GEN_ROOT).mkdir(parents=True)
    write_text(repo / "README.md", "demo\n")
    return repo


class PathGuardWriteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir(self)
        self.repo = make_workspace(self.tmp)
        self.guard = PathGuard(self.repo, [GEN_ROOT], [".java"])

    def test_accepts_valid_generated_test_path(self) -> None:
        rel = f"{GEN_ROOT}/CalcGeneratedTest.java"
        resolved = self.guard.resolve_write(rel)
        self.assertEqual(resolved, (self.repo / rel).resolve())
        self.assertTrue(resolved.is_absolute())

    def test_accepts_nested_new_file_and_uppercase_suffix(self) -> None:
        nested = self.guard.resolve_write(f"{GEN_ROOT}/sub/deep/NestedTest.java")
        self.assertEqual(nested, (self.repo / GEN_ROOT / "sub/deep/NestedTest.java").resolve())
        self.assertFalse(nested.parent.exists())  # resolution must not create dirs
        upper = self.guard.resolve_write(f"{GEN_ROOT}/UpperTest.JAVA")
        self.assertEqual(upper.name, "UpperTest.JAVA")

    def test_rejects_absolute_paths(self) -> None:
        absolute_cases = [
            "/tmp/evil.java",
            "/etc/passwd",
            str((self.repo / GEN_ROOT / "AbsTest.java").resolve()),
            str(self.repo / TARGET),
        ]
        for path in absolute_cases:
            with self.subTest(path=path):
                with self.assertRaises(PathSecurityError):
                    self.guard.resolve_write(path)

    def test_rejects_parent_traversal(self) -> None:
        cases = [
            "../evil.java",
            "../../evil.java",
            f"{GEN_ROOT}/../evil.java",
            f"{GEN_ROOT}/../../../evil.java",
            f"{GEN_ROOT}/../../demo/CalcTest.java",
            f"{GEN_ROOT}/../../../main/java/demo/Calc.java",
            f"{GEN_ROOT}/..\\..\\evil.java",
            "..\\evil.java",
        ]
        for path in cases:
            with self.subTest(path=path):
                with self.assertRaises(PathSecurityError):
                    self.guard.resolve_write(path)
        self.assertFalse((self.tmp / "evil.java").exists())
        self.assertFalse((self.repo / "evil.java").exists())

    def test_rejects_symlink_escape(self) -> None:
        outside = self.tmp / "outside"
        outside.mkdir()
        link_dir = self.repo / GEN_ROOT / "linkdir"
        os.symlink(outside, link_dir)
        with self.assertRaises(PathSecurityError):
            self.guard.resolve_write(f"{GEN_ROOT}/linkdir/EscapeTest.java")
        self.assertFalse((outside / "EscapeTest.java").exists())

        # A symlink file inside the generated root pointing outside is rejected too.
        outside_file = outside / "target.txt"
        outside_file.write_text("x", encoding="utf-8")
        link_file = self.repo / GEN_ROOT / "LinkTest.java"
        os.symlink(outside_file, link_file)
        with self.assertRaises(PathSecurityError):
            self.guard.resolve_write(f"{GEN_ROOT}/LinkTest.java")

        # A symlink to an in-repo file outside the generated root is rejected.
        link_to_target = self.repo / GEN_ROOT / "ToTarget.java"
        os.symlink(self.repo / TARGET, link_to_target)
        with self.assertRaises(PathSecurityError):
            self.guard.resolve_write(f"{GEN_ROOT}/ToTarget.java")

    def test_rejects_write_outside_allowed_dir(self) -> None:
        cases = [
            TARGET,
            EXISTING_TEST,
            "README.md",
            "NewFile.java",
            f"{GEN_ROOT}2/PrefixTrapTest.java",  # sibling dir sharing the prefix
            "src/test/java/demo/generated.txt",  # sibling file sharing the prefix
            f"{GEN_ROOT}/../generated2/X.java",
        ]
        for path in cases:
            with self.subTest(path=path):
                with self.assertRaises(PathSecurityError):
                    self.guard.resolve_write(path)

    def test_rejects_wrong_suffix(self) -> None:
        cases = [
            f"{GEN_ROOT}/notes.txt",
            f"{GEN_ROOT}/NoExt",
            f"{GEN_ROOT}/CalcTest.java.bak",
            f"{GEN_ROOT}/CalcTest.class",
            f"{GEN_ROOT}/.java",  # dotfile: Path('.java').suffix == ''
        ]
        for path in cases:
            with self.subTest(path=path):
                with self.assertRaises(PathSecurityError):
                    self.guard.resolve_write(path)

    def test_rejects_tilde_nul_empty_and_non_string(self) -> None:
        cases = [
            "~/evil.java",
            "~",
            "",
            "   ",
            f"{GEN_ROOT}/a\x00b.java",
            123,
            None,
            b"src/test/java/demo/generated/X.java",
            ["src/test/java/demo/generated/X.java"],
        ]
        for path in cases:
            with self.subTest(path=path):
                with self.assertRaises(PathSecurityError):
                    self.guard.resolve_write(path)

    def test_rejects_root_and_existing_directory(self) -> None:
        with self.assertRaises(PathSecurityError):
            self.guard.resolve_write(".")
        with self.assertRaises(PathSecurityError):
            self.guard.resolve_write(GEN_ROOT)
        (self.repo / GEN_ROOT / "Dir.java").mkdir()
        with self.assertRaises(PathSecurityError):
            self.guard.resolve_write(f"{GEN_ROOT}/Dir.java")

    def test_allowed_dir_cannot_escape_root(self) -> None:
        with self.assertRaises(PathSecurityError):
            PathGuard(self.repo, ["../outside"], [".java"])
        with self.assertRaises(PathSecurityError):
            PathGuard(self.repo, [str(self.tmp / "outside")], [".java"])
        with self.assertRaises(PathSecurityError):
            PathGuard(self.repo, [""], [".java"])
        with self.assertRaises(PathSecurityError):
            PathGuard(self.repo, [GEN_ROOT], [""])
        with self.assertRaises(PathSecurityError):
            PathGuard(self.tmp / "missing-root", [GEN_ROOT], [".java"])

    def test_suffix_without_dot_is_normalized(self) -> None:
        guard = PathGuard(self.repo, [GEN_ROOT], ["java"])
        self.assertEqual(guard.allowed_write_suffixes, (".java",))
        self.assertTrue(str(guard.resolve_write(f"{GEN_ROOT}/OkTest.java")).endswith("OkTest.java"))


class PathGuardReadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir(self)
        self.repo = make_workspace(self.tmp)
        self.guard = PathGuard(self.repo, [GEN_ROOT], [".java"])

    def test_resolve_read_accepts_in_repo_paths(self) -> None:
        self.assertEqual(self.guard.resolve_read(TARGET), (self.repo / TARGET).resolve())
        self.assertEqual(self.guard.resolve_read("."), self.repo.resolve())
        self.assertEqual(self.guard.resolve_read("README.md"), (self.repo / "README.md").resolve())

    def test_resolve_read_rejects_escapes(self) -> None:
        for path in ("../outside.txt", "/etc/passwd", "~/x", "a\x00b", 5, ""):
            with self.subTest(path=path):
                with self.assertRaises(PathSecurityError):
                    self.guard.resolve_read(path)

    def test_resolve_read_rejects_symlink_escape(self) -> None:
        outside = self.tmp / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        os.symlink(outside, self.repo / "leak.txt")
        with self.assertRaises(PathSecurityError):
            self.guard.resolve_read("leak.txt")
        # An internal symlink stays readable.
        os.symlink(self.repo / TARGET, self.repo / "internal.java")
        self.assertEqual(self.guard.resolve_read("internal.java"), (self.repo / TARGET).resolve())

    def test_to_rel(self) -> None:
        abs_path = self.repo / GEN_ROOT / "X.java"
        self.assertEqual(self.guard.to_rel(abs_path), f"{GEN_ROOT}/X.java")
        self.assertEqual(self.guard.to_rel(f"{GEN_ROOT}/X.java"), f"{GEN_ROOT}/X.java")
        self.assertEqual(self.guard.to_rel(self.repo), "")
        with self.assertRaises(PathSecurityError):
            self.guard.to_rel(self.tmp / "outside.txt")


class CopyRepoSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir(self)
        self.src = self.tmp / "source"
        write_text(self.src / "src/main/java/demo/Calc.java", "class Calc {}\n")
        write_text(self.src / "src/test/java/demo/CalcTest.java", "class CalcTest {}\n")
        write_text(self.src / "README.md", "readme\n")
        write_text(self.src / "pom.xml", "<project/>\n")

    def test_copy_does_not_modify_source(self) -> None:
        before_hashes = hash_tree(self.src)
        before_digest = tree_digest(before_hashes)
        dst = self.tmp / "copy"
        result = copy_repo(self.src, dst)
        self.assertEqual(hash_tree(self.src), before_hashes)
        self.assertEqual(tree_digest(hash_tree(self.src)), before_digest)
        self.assertEqual(hash_tree(dst), before_hashes)
        self.assertIsInstance(result["copied_files"], int)
        self.assertEqual(result["copied_files"], 4)
        self.assertEqual(result["skipped_symlinks"], [])

        # Mutating the copy must never touch the source.
        (dst / "README.md").write_text("changed\n", encoding="utf-8")
        (dst / "src/main/java/demo/Calc.java").write_text("class Calc { int x; }\n", encoding="utf-8")
        self.assertEqual((self.src / "README.md").read_text(encoding="utf-8"), "readme\n")
        self.assertEqual(
            (self.src / "src/main/java/demo/Calc.java").read_text(encoding="utf-8"),
            "class Calc {}\n",
        )
        self.assertEqual(hash_tree(self.src), before_hashes)

    def test_copy_excludes_git_target_and_build_dirs(self) -> None:
        for rel in (
            ".git/config",
            ".git/objects/ab/cdef",
            "target/classes/Calc.class",
            "target/surefire-reports/TEST-x.xml",
            "build/out.txt",
            ".gradle/cache.bin",
            "__pycache__/module.cpython-313.pyc",
            "src/__pycache__/nested.pyc",
            "node_modules/pkg/index.js",
            ".idea/workspace.xml",
            ".pytest_cache/v/cache",
            ".mvn/wrapper.properties",
        ):
            write_text(self.src / rel, "excluded\n")
        dst = self.tmp / "copy"
        result = copy_repo(self.src, dst)
        for rel in (
            ".git",
            "target",
            "build",
            ".gradle",
            "__pycache__",
            "node_modules",
            ".idea",
            ".pytest_cache",
            ".mvn",
            "src/__pycache__",
        ):
            self.assertFalse((dst / rel).exists(), rel)
        self.assertEqual(result["copied_files"], 4)
        self.assertEqual(
            sorted(hash_tree(dst)),
            [
                "README.md",
                "pom.xml",
                "src/main/java/demo/Calc.java",
                "src/test/java/demo/CalcTest.java",
            ],
        )

    def test_copy_custom_exclude_dirs(self) -> None:
        write_text(self.src / "generated/Keep.java", "x\n")
        write_text(self.src / "other/Keep.java", "x\n")
        dst = self.tmp / "copy"
        result = copy_repo(self.src, dst, exclude_dirs=["generated"])
        self.assertFalse((dst / "generated").exists())
        self.assertTrue((dst / "other/Keep.java").is_file())
        self.assertEqual(result["copied_files"], 5)

    def test_copy_skips_escaping_and_broken_symlinks_preserves_internal(self) -> None:
        outside = self.tmp / "outside.txt"
        outside.write_text("outside\n", encoding="utf-8")
        os.symlink(outside, self.src / "escape.txt")
        os.symlink(self.tmp / "does-not-exist", self.src / "broken.txt")
        os.symlink("README.md", self.src / "internal_link.md")
        os.symlink("src", self.src / "internal_dir_link")
        dst = self.tmp / "copy"
        result = copy_repo(self.src, dst)
        self.assertEqual(result["skipped_symlinks"], ["broken.txt", "escape.txt"])
        self.assertFalse((dst / "escape.txt").exists())
        self.assertFalse((dst / "escape.txt").is_symlink())
        self.assertFalse((dst / "broken.txt").exists())
        self.assertTrue((dst / "internal_link.md").is_symlink())
        self.assertEqual(os.readlink(dst / "internal_link.md"), "README.md")
        self.assertEqual((dst / "internal_link.md").read_text(encoding="utf-8"), "readme\n")
        self.assertTrue((dst / "internal_dir_link").is_symlink())
        self.assertTrue((dst / "internal_dir_link/main/java/demo/Calc.java").is_file())
        # Source symlinks are untouched.
        self.assertTrue((self.src / "escape.txt").is_symlink())
        self.assertTrue((self.src / "broken.txt").is_symlink())

    def test_copy_rejects_bad_destinations_and_missing_source(self) -> None:
        with self.assertRaises(SandboxError):
            copy_repo(self.src, self.src / "inside")
        self.assertFalse((self.src / "inside").exists())
        with self.assertRaises(SandboxError):
            copy_repo(self.tmp / "missing", self.tmp / "copy")
        non_empty = self.tmp / "non-empty"
        write_text(non_empty / "file.txt", "x")
        with self.assertRaises(SandboxError):
            copy_repo(self.src, non_empty)
        file_dst = write_text(self.tmp / "a-file", "x")
        with self.assertRaises(SandboxError):
            copy_repo(self.src, file_dst)
        # An empty existing destination directory is accepted.
        empty_dst = self.tmp / "empty-dst"
        empty_dst.mkdir()
        result = copy_repo(self.src, empty_dst)
        self.assertEqual(result["copied_files"], 4)


if __name__ == "__main__":
    unittest.main()
