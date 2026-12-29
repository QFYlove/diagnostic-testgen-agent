"""Unit tests for manual preset patch application (no subprocesses)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import helpers  # noqa: E402

from testgen_agent.diagnosis import patches  # noqa: E402
from testgen_agent.errors import ConfigError  # noqa: E402


class ApplyOpsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = helpers.temp_dir(self)
        self.fixture = self.tmp / "fixture"
        helpers.write_text(self.fixture / "samples" / "m.py", "def f(x):\n    return x >= 1\n")
        helpers.write_text(self.fixture / "samples" / "tests" / "test_a.py", "def test_a():\n    assert f(1) >= 0\n")
        helpers.write_text(self.fixture / "fixture.json", '{"schema": "diag-fixture/1"}\n')

    def test_add_file_and_replace_apply_without_touching_fixture(self) -> None:
        dest = self.tmp / "patched"
        ops = [
            {"op": "add_file", "path": "samples/tests/test_new.py", "content": "def test_new():\n    assert True\n"},
            {"op": "replace", "path": "samples/tests/test_a.py", "search": "assert f(1) >= 0", "replace": "assert f(1) == 1"},
        ]
        applied = patches.apply_ops(self.fixture, ops, dest)
        self.assertEqual(applied, ["samples/tests/test_new.py", "samples/tests/test_a.py"])
        self.assertTrue((dest / "samples" / "tests" / "test_new.py").is_file())
        self.assertIn("assert f(1) == 1", (dest / "samples" / "tests" / "test_a.py").read_text(encoding="utf-8"))
        self.assertIn("assert f(1) >= 0", (self.fixture / "samples" / "tests" / "test_a.py").read_text(encoding="utf-8"))
        self.assertTrue((dest / "fixture.json").is_file())

    def test_replace_missing_search_fails(self) -> None:
        dest = self.tmp / "patched"
        ops = [{"op": "replace", "path": "samples/tests/test_a.py", "search": "assert f(1) == 999", "replace": "x"}]
        with self.assertRaises(ConfigError):
            patches.apply_ops(self.fixture, ops, dest)

    def test_escaping_paths_rejected(self) -> None:
        bad_ops = [
            [{"op": "add_file", "path": "../escape.py", "content": "x = 1\n"}],
            [{"op": "add_file", "path": "/etc/escape.py", "content": "x = 1\n"}],
            [{"op": "replace", "path": "samples/../../escape.py", "search": "a", "replace": "b"}],
        ]
        for index, ops in enumerate(bad_ops):
            with self.subTest(index=index):
                dest = self.tmp / f"patched-{index}"
                with self.assertRaises(ConfigError):
                    patches.apply_ops(self.fixture, ops, dest)
                self.assertFalse((self.tmp / "escape.py").exists())

    def test_unknown_op_rejected(self) -> None:
        dest = self.tmp / "patched"
        with self.assertRaises(ConfigError):
            patches.apply_ops(self.fixture, [{"op": "delete", "path": "samples/m.py"}], dest)


if __name__ == "__main__":
    unittest.main()
