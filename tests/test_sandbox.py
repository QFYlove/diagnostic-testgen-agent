"""Tests for sandbox.py: copy_repo, hashing, changed_paths, run_command, clean_env, truncate_tail.

Hermetic (stdlib unittest, temp dirs only).
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from helpers import temp_dir, write_text  # noqa: E402

from testgen_agent.errors import SandboxError  # noqa: E402
from testgen_agent.sandbox import (  # noqa: E402
    changed_paths,
    clean_env,
    copy_repo,
    hash_tree,
    run_command,
    tree_digest,
    truncate_tail,
)


class HashTreeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir(self)
        self.root = self.tmp / "tree"
        write_text(self.root / "a.txt", "alpha\n")
        write_text(self.root / "dir/b.txt", "beta\n")
        write_text(self.root / "dir/sub/c.bin", "\x00\x01\x02")
        write_text(self.root / "target/ignored.class", "nope")
        write_text(self.root / "__pycache__/ignored.pyc", "nope")
        write_text(self.root / "dir/.git/ignored", "nope")

    def test_hash_tree_hashes_regular_files_and_prunes_excluded_dirs(self) -> None:
        hashes = hash_tree(self.root)
        self.assertEqual(
            list(hashes),
            ["a.txt", "dir/b.txt", "dir/sub/c.bin"],
        )
        self.assertEqual(hashes["a.txt"], hashlib.sha256(b"alpha\n").hexdigest())
        self.assertEqual(hashes["dir/b.txt"], hashlib.sha256(b"beta\n").hexdigest())
        self.assertEqual(hashes["dir/sub/c.bin"], hashlib.sha256(b"\x00\x01\x02").hexdigest())
        for rel in hashes:
            self.assertNotIn("\\", rel)

    def test_hash_tree_custom_exclude_and_symlinks(self) -> None:
        os.symlink(self.root / "a.txt", self.root / "link.txt")
        # A custom exclude list replaces the default EXCLUDED_DIRS set.
        hashes = hash_tree(self.root, exclude_dirs=["dir", "target", "__pycache__"])
        self.assertEqual(list(hashes), ["a.txt"])
        with_dir = hash_tree(self.root, exclude_dirs=["dir"])
        self.assertEqual(list(with_dir), ["__pycache__/ignored.pyc", "a.txt", "target/ignored.class"])
        # Symlinks are skipped even without exclusions.
        all_hashes = hash_tree(self.root)
        self.assertNotIn("link.txt", all_hashes)
        self.assertNotIn("target/ignored.class", all_hashes)

    def test_hash_tree_missing_root_raises(self) -> None:
        with self.assertRaises(SandboxError):
            hash_tree(self.tmp / "missing")

    def test_hash_tree_detects_changes(self) -> None:
        before = hash_tree(self.root)
        write_text(self.root / "a.txt", "changed\n")
        write_text(self.root / "new.txt", "new\n")
        after = hash_tree(self.root)
        self.assertEqual(changed_paths(before, after), ["a.txt", "new.txt"])
        self.assertNotEqual(tree_digest(before), tree_digest(after))


class TreeDigestTests(unittest.TestCase):
    def test_digest_matches_documented_formula_and_is_order_independent(self) -> None:
        hashes = {"b.txt": "2" * 64, "a.txt": "1" * 64}
        payload = b"a.txt\x00" + b"1" * 64 + b"\n" + b"b.txt\x00" + b"2" * 64 + b"\n"
        expected = hashlib.sha256(payload).hexdigest()
        self.assertEqual(tree_digest(hashes), expected)
        reordered = {"a.txt": "1" * 64, "b.txt": "2" * 64}
        self.assertEqual(tree_digest(reordered), expected)
        self.assertEqual(tree_digest({}), hashlib.sha256(b"").hexdigest())

    def test_digest_changes_with_path_or_hash(self) -> None:
        base = {"a.txt": "1" * 64}
        self.assertNotEqual(tree_digest(base), tree_digest({"a.txt": "2" * 64}))
        self.assertNotEqual(tree_digest(base), tree_digest({"b.txt": "1" * 64}))


class ChangedPathsTests(unittest.TestCase):
    def test_added_removed_modified_sorted(self) -> None:
        before = {"a": "1", "b": "2", "c": "3", "same": "x"}
        after = {"a": "1-changed", "c": "3", "same": "x", "z": "new", "b2": "new"}
        self.assertEqual(changed_paths(before, after), ["a", "b", "b2", "z"])
        self.assertEqual(changed_paths(before, before), [])
        self.assertEqual(changed_paths({}, {"x": "1"}), ["x"])
        self.assertEqual(changed_paths({"x": "1"}, {}), ["x"])


class CopyRepoBasicsTests(unittest.TestCase):
    def test_copy_repo_copies_nested_tree_and_reports_counts(self) -> None:
        tmp = temp_dir(self)
        src = tmp / "src-repo"
        write_text(src / "README.md", "hi\n")
        write_text(src / "a/b/c.txt", "c\n")
        write_text(src / "target/x.class", "x")
        dst = tmp / "dst"
        result = copy_repo(src, dst)
        self.assertEqual(result, {"copied_files": 2, "skipped_symlinks": []})
        self.assertEqual((dst / "a/b/c.txt").read_text(encoding="utf-8"), "c\n")
        self.assertFalse((dst / "target").exists())
        self.assertEqual(hash_tree(src), hash_tree(dst))


class RunCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir(self)

    def test_exit_code_stdout_stderr_and_command(self) -> None:
        code = "import sys; print('out-line'); print('err-line', file=sys.stderr); sys.exit(3)"
        result = run_command([sys.executable, "-c", code], cwd=self.tmp, timeout_s=30)
        self.assertEqual(result.exit_code, 3)
        self.assertFalse(result.timed_out)
        self.assertEqual(result.stdout.strip(), "out-line")
        self.assertEqual(result.stderr.strip(), "err-line")
        self.assertEqual(result.command, [sys.executable, "-c", code])
        self.assertGreaterEqual(result.duration_s, 0.0)

    def test_output_tail_truncation(self) -> None:
        code = "import sys; sys.stdout.write('a' * 500); sys.stderr.write('b' * 500)"
        result = run_command(
            [sys.executable, "-c", code], cwd=self.tmp, timeout_s=30, max_output_chars=10
        )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "a" * 10)
        self.assertEqual(result.stderr, "b" * 10)

    def test_timeout_kills_process_and_sets_timed_out(self) -> None:
        pid_file = self.tmp / "pid.txt"
        code = (
            "import os, sys, time\n"
            f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
            "sys.stdout.flush()\n"
            "time.sleep(60)\n"
        )
        start = time.monotonic()
        result = run_command([sys.executable, "-c", code], cwd=self.tmp, timeout_s=1.5)
        elapsed = time.monotonic() - start
        self.assertTrue(result.timed_out)
        self.assertLess(elapsed, 15.0)
        self.assertNotEqual(result.exit_code, 0)
        self.assertTrue(pid_file.is_file())
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_command_runs_in_its_own_session(self) -> None:
        code = "import os; print('session', os.getsid(0) == os.getpid())"
        result = run_command([sys.executable, "-c", code], cwd=self.tmp, timeout_s=30)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout.strip(), "session True")

    def test_env_is_passed_exactly(self) -> None:
        code = "import os; print(os.environ.get('SANDBOX_MARKER', 'missing')); print(os.environ.get('LLM_API_KEY', 'unset'))"
        env = clean_env()
        env["SANDBOX_MARKER"] = "hello"
        result = run_command([sys.executable, "-c", code], cwd=self.tmp, timeout_s=30, env=env)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout.splitlines(), ["hello", "unset"])

    def test_missing_command_raises_sandbox_error(self) -> None:
        with self.assertRaises(SandboxError):
            run_command([str(self.tmp / "no-such-binary")], cwd=self.tmp, timeout_s=5)

    def test_invalid_arguments_raise_sandbox_error(self) -> None:
        with self.assertRaises(SandboxError):
            run_command([], cwd=self.tmp, timeout_s=5)
        with self.assertRaises(SandboxError):
            run_command("echo hi", cwd=self.tmp, timeout_s=5)  # type: ignore[arg-type]
        with self.assertRaises(SandboxError):
            run_command([sys.executable, "-c", "print(1)"], cwd=self.tmp / "missing", timeout_s=5)


class CleanEnvTests(unittest.TestCase):
    def test_clean_env_removes_llm_secrets_and_keeps_others(self) -> None:
        fake_environ = {
            "PATH": "/usr/bin",
            "HOME": "/tmp/home",
            "LLM_API_KEY": "sk-secret-12345678",
            "LLM_BASE_URL": "https://api.example.com",
            "LLM_MODEL": "demo-model",
            "OPENAI_API_KEY": "sk-openai-12345678",
            "KEEP_ME": "yes",
        }
        with mock.patch.dict(os.environ, fake_environ, clear=True):
            cleaned = clean_env()
            self.assertNotIn("LLM_API_KEY", cleaned)
            self.assertNotIn("LLM_BASE_URL", cleaned)
            self.assertNotIn("LLM_MODEL", cleaned)
            self.assertNotIn("OPENAI_API_KEY", cleaned)
            self.assertEqual(cleaned.get("KEEP_ME"), "yes")
            self.assertEqual(cleaned.get("PATH"), "/usr/bin")
            # The process environment itself is not modified.
            self.assertEqual(os.environ.get("LLM_API_KEY"), "sk-secret-12345678")
            # A custom removal list only removes the named variables.
            custom = clean_env(["KEEP_ME"])
            self.assertNotIn("KEEP_ME", custom)
            self.assertEqual(custom.get("LLM_API_KEY"), "sk-secret-12345678")


class TruncateTailTests(unittest.TestCase):
    def test_truncate_tail(self) -> None:
        self.assertEqual(truncate_tail("abcdef", 10), "abcdef")
        self.assertEqual(truncate_tail("abcdef", 6), "abcdef")
        self.assertEqual(truncate_tail("abcdef", 3), "def")
        self.assertEqual(truncate_tail("abcdef", 1), "f")
        self.assertEqual(truncate_tail("", 5), "")
        self.assertEqual(truncate_tail(None, 5), "")
        self.assertEqual(truncate_tail("abcdef", 0), "")
        self.assertEqual(truncate_tail("abcdef", -3), "")
        self.assertEqual(truncate_tail("abcdef", None), "")


if __name__ == "__main__":
    unittest.main()
