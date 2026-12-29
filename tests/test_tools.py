"""Tests for tool schemas and ToolExecutor (stdlib unittest, hermetic)."""

from __future__ import annotations

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from testgen_agent.config import DEFAULT_CONFIG  # noqa: E402
from testgen_agent.conditions import Condition  # noqa: E402
from testgen_agent.models import (  # noqa: E402
    CoverageResult,
    Mutant,
    MutationSummary,
    TestFailure,
    TestRunResult,
)
from testgen_agent.sandbox import PathGuard  # noqa: E402
from testgen_agent.tools import (  # noqa: E402
    ToolExecutor,
    ToolState,
    resolve_test_file_suffix,
    tool_names,
    tool_schemas,
)

GEN_ROOT = "src/test/java/demo/generated"
TARGET = "src/main/java/demo/Calc.java"


class FakeBackend:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.test_result: TestRunResult | None = None
        self.coverage_result: CoverageResult | None = None
        self.raise_on: set[str] = set()

    def run_tests(self, repo_dir, timeout_s):
        self.calls.append(("run_tests", str(repo_dir), timeout_s))
        if "run_tests" in self.raise_on:
            raise RuntimeError("boom from run_tests")
        if self.test_result is not None:
            return self.test_result
        return TestRunResult(
            ok=True,
            exit_code=0,
            total=3,
            passed=3,
            duration_s=0.5,
            stdout_tail="x" * 50,
            command=["mvn", "test"],
        )

    def coverage(self, repo_dir, target_path, timeout_s):
        self.calls.append(("coverage", str(repo_dir), target_path, timeout_s))
        if "coverage" in self.raise_on:
            raise RuntimeError("boom from coverage")
        if self.coverage_result is not None:
            return self.coverage_result
        return CoverageResult(
            available=True,
            source_file=target_path,
            line_coverage=50.0,
            branch_coverage=25.0,
            lines_covered=1,
            lines_total=2,
            branches_covered=1,
            branches_total=4,
            uncovered_lines=[3],
            covered_lines=[2],
            partial_branches=[{"line": 3, "covered": 1, "missed": 1}],
        )


def make_sandbox(tmp: Path) -> tuple[Path, PathGuard]:
    repo = tmp / "repo"
    (repo / "src/main/java/demo").mkdir(parents=True)
    (repo / "src/test/java/demo/generated").mkdir(parents=True)
    (repo / "src/main/java/demo/Calc.java").write_text(
        "package demo;\n\nclass Calc {\n    int add(int a, int b) {\n        return a + b;\n    }\n}\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("demo repo\n", encoding="utf-8")
    (repo / "target").mkdir()
    (repo / "target" / "ignored.txt").write_text("build output\n", encoding="utf-8")
    guard = PathGuard(repo, allowed_write_dirs=[GEN_ROOT], allowed_write_suffixes=[".java"])
    return repo, guard


def make_mutants() -> list[Mutant]:
    return [
        Mutant(id="m-fb-killed", file=TARGET, line=4, operator="NegateConditionalsMutator", description="negated", diff_summary="d1", status="killed", raw_status="KILLED"),
        Mutant(id="m-fb-s1", file=TARGET, line=4, operator="ConditionalsBoundaryMutator", description="changed boundary", diff_summary="d2", status="survived", raw_status="SURVIVED"),
        Mutant(id="m-fb-s2", file=TARGET, line=5, operator="MathMutator", description="replaced +", diff_summary="d3", status="no_coverage", raw_status="NO_COVERAGE"),
        Mutant(id="m-ho-s1", file=TARGET, line=5, operator="MathMutator", description="holdout survivor", diff_summary="d4", status="survived", raw_status="SURVIVED"),
    ]


def make_summary(mutants: list[Mutant]) -> MutationSummary:
    counts = {"killed": 0, "survived": 0, "no_coverage": 0, "timeout": 0, "other": 0}
    for mutant in mutants:
        counts[mutant.status] += 1
    return MutationSummary(
        available=True,
        total=len(mutants),
        killed=counts["killed"],
        survived=counts["survived"],
        no_coverage=counts["no_coverage"],
        timeout=counts["timeout"],
        other=counts["other"],
        mutants=list(mutants),
    )


def make_state(repo: Path, guard: PathGuard, condition: str = "M0", **overrides):
    probe = SimpleNamespace(
        generated_test_root=GEN_ROOT,
        target_path=TARGET,
        test_root="src/test/java",
    )
    mutants = make_mutants()
    state = ToolState(
        guard=guard,
        backend=FakeBackend(),
        sandbox_dir=repo,
        target=TARGET,
        probe=probe,
        condition=Condition(condition),
        config=copy.deepcopy(DEFAULT_CONFIG),
        feedback_mutants=mutants,
        labels={
            "m-fb-s1": {"label": "EXECUTED_NOT_DETECTED", "evidence": {"reason": "jacoco_line_details", "line": 4}},
            "m-fb-s2": {"label": "UNCOVERED", "evidence": {"reason": "pit_status", "line": 5}},
        },
        mutation_summary=make_summary(mutants),
        feedback_ids=["m-fb-killed", "m-fb-s1", "m-fb-s2"],
        holdout_ids=["m-ho-s1"],
    )
    for key, value in overrides.items():
        setattr(state, key, value)
    return state


class ToolSchemaTests(unittest.TestCase):
    def test_tool_schemas_per_condition(self) -> None:
        base = ["list_files", "search_code", "read_file", "write_test", "run_tests", "get_coverage", "finish"]
        self.assertEqual(tool_names("B0"), base)
        self.assertEqual(tool_names("B1"), base)
        self.assertEqual(
            tool_names("M0"),
            ["list_files", "search_code", "read_file", "write_test", "run_tests", "get_coverage", "list_survivors", "show_mutant", "finish"],
        )
        self.assertEqual(tool_names("M1"), tool_names("M0"))
        self.assertEqual(tool_names("m1"), tool_names("M1"))
        for condition in ("B1", "M0", "M1"):
            schemas = tool_schemas(condition)
            self.assertEqual(schemas[-1]["function"]["name"], "finish")
            for schema in schemas:
                self.assertEqual(schema["type"], "function")
                fn = schema["function"]
                self.assertTrue(fn["name"])
                self.assertTrue(fn["description"])
                self.assertEqual(fn["parameters"]["type"], "object")
                self.assertIsInstance(fn["parameters"]["properties"], dict)

    def test_b1_schemas_contain_no_mutation_wording(self) -> None:
        import json
        import re

        blob = json.dumps(tool_schemas("B1"))
        self.assertIsNone(re.search(r"mutant|mutation|survivor", blob, re.I))
        m0_blob = json.dumps(tool_schemas("M0"))
        self.assertIn("list_survivors", m0_blob)
        self.assertIn("show_mutant", m0_blob)

    def test_unknown_condition_raises(self) -> None:
        with self.assertRaises(ValueError):
            tool_schemas("X9")

    def test_write_test_schema_description_is_language_neutral(self) -> None:
        schemas = {s["function"]["name"]: s for s in tool_schemas("B1")}
        description = schemas["write_test"]["function"]["description"]
        self.assertIn("test file suffix required by the language backend", description)
        self.assertNotIn(".java", description)

    def test_resolve_test_file_suffix_prefers_probe_then_backend(self) -> None:
        probe = SimpleNamespace(test_file_suffix=".java")
        self.assertEqual(resolve_test_file_suffix(probe, None), ".java")
        self.assertEqual(resolve_test_file_suffix(SimpleNamespace(test_file_suffix="py"), None), ".py")
        self.assertEqual(
            resolve_test_file_suffix(SimpleNamespace(), SimpleNamespace(test_file_suffix=".rs")),
            ".rs",
        )

        class MethodBackend:
            def test_file_suffix(self) -> str:
                return ".go"

        self.assertEqual(resolve_test_file_suffix(None, MethodBackend()), ".go")
        self.assertEqual(
            resolve_test_file_suffix(
                SimpleNamespace(test_file_suffix=""), SimpleNamespace(test_file_suffix=".java")
            ),
            ".java",
        )
        self.assertEqual(resolve_test_file_suffix(None, None), "")
        self.assertEqual(
            resolve_test_file_suffix(SimpleNamespace(test_file_suffix=""), SimpleNamespace()), ""
        )


class ToolExecutorFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo, self.guard = make_sandbox(self.tmp)
        self.state = make_state(self.repo, self.guard, "M0")
        self.executor = ToolExecutor(self.state)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_result_shape(self) -> None:
        result = self.executor.execute("list_files", {})
        self.assertEqual(set(result.keys()), {"ok", "summary", "data", "raw_tail"})
        self.assertIsInstance(result["ok"], bool)
        self.assertIsInstance(result["summary"], str)
        self.assertIsInstance(result["raw_tail"], str)

    def test_unknown_tool(self) -> None:
        result = self.executor.execute("nope", {})
        self.assertFalse(result["ok"])
        self.assertEqual(result["summary"], "unknown tool: nope")
        self.assertIsNone(result["data"])

    def test_list_files(self) -> None:
        result = self.executor.execute("list_files", {})
        self.assertTrue(result["ok"])
        entries = result["data"]["entries"]
        self.assertIn("src/main/java/demo/Calc.java", entries)
        self.assertIn("README.md", entries)
        self.assertNotIn("target/ignored.txt", entries)
        self.assertFalse(result["data"]["truncated"])
        limited = self.executor.execute("list_files", {"path": ".", "max_entries": 1})
        self.assertEqual(limited["data"]["count"], 1)
        self.assertTrue(limited["data"]["truncated"])
        bad = self.executor.execute("list_files", {"path": "../"})
        self.assertFalse(bad["ok"])
        missing = self.executor.execute("list_files", {"path": "no/such/dir"})
        self.assertFalse(missing["ok"])

    def test_search_code(self) -> None:
        result = self.executor.execute("search_code", {"query": "return a + b"})
        self.assertTrue(result["ok"])
        matches = result["data"]["matches"]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["file"], TARGET)
        self.assertEqual(matches[0]["line"], 5)
        self.assertIn("return a + b", matches[0]["text"])
        limited = self.executor.execute("search_code", {"query": "e", "max_results": 1})
        self.assertEqual(len(limited["data"]["matches"]), 1)
        self.assertTrue(limited["data"]["truncated"])
        empty = self.executor.execute("search_code", {"query": ""})
        self.assertFalse(empty["ok"])
        none = self.executor.execute("search_code", {"query": "zzzz-not-present"})
        self.assertTrue(none["ok"])
        self.assertEqual(none["data"]["count"], 0)

    def test_read_file(self) -> None:
        result = self.executor.execute("read_file", {"path": TARGET, "start_line": 4, "end_line": 5})
        self.assertTrue(result["ok"])
        data = result["data"]
        self.assertEqual(data["path"], TARGET)
        self.assertEqual(data["start_line"], 4)
        self.assertEqual(data["end_line"], 5)
        self.assertEqual(data["total_lines"], 7)
        self.assertEqual(data["content"], "    int add(int a, int b) {\n        return a + b;")
        self.assertFalse(data["truncated"])
        beyond = self.executor.execute("read_file", {"path": TARGET, "start_line": 100, "end_line": 120})
        self.assertTrue(beyond["ok"])
        self.assertEqual(beyond["data"]["content"], "")
        bad_range = self.executor.execute("read_file", {"path": TARGET, "start_line": 5, "end_line": 2})
        self.assertFalse(bad_range["ok"])
        bad_type = self.executor.execute("read_file", {"path": TARGET, "start_line": "x"})
        self.assertFalse(bad_type["ok"])
        dir_result = self.executor.execute("read_file", {"path": "src/main/java"})
        self.assertFalse(dir_result["ok"])
        escape = self.executor.execute("read_file", {"path": "../outside.txt"})
        self.assertFalse(escape["ok"])
        absolute = self.executor.execute("read_file", {"path": "/etc/passwd"})
        self.assertFalse(absolute["ok"])
        missing = self.executor.execute("read_file", {})
        self.assertFalse(missing["ok"])

    def test_read_file_truncation_limits(self) -> None:
        state = make_state(self.repo, self.guard, "M0")
        state.config["limits"]["max_read_chars"] = 10
        state.config["limits"]["max_read_lines"] = 2
        executor = ToolExecutor(state)
        result = executor.execute("read_file", {"path": TARGET, "start_line": 1, "end_line": 6})
        self.assertTrue(result["ok"])
        self.assertTrue(result["data"]["truncated"])
        self.assertLessEqual(len(result["data"]["content"]), 10)
        self.assertEqual(result["data"]["end_line"], 2)

    def test_read_file_rejects_file_larger_than_max_file_bytes(self) -> None:
        state = make_state(self.repo, self.guard, "M0")
        state.config["limits"]["max_file_bytes"] = 20
        executor = ToolExecutor(state)
        result = executor.execute("read_file", {"path": TARGET, "start_line": 1, "end_line": 1})
        self.assertFalse(result["ok"])
        self.assertIn("file too large", result["summary"])
        self.assertIn("max_file_bytes", result["summary"])
        self.assertIsNone(result["data"])

    def test_read_file_is_bounded_incrementally(self) -> None:
        big_rel = "big.txt"
        lines = [f"line {i:04d} " + "x" * 40 for i in range(1, 501)]
        (self.repo / big_rel).write_text("\n".join(lines) + "\n", encoding="utf-8")
        state = make_state(self.repo, self.guard, "M0")
        state.config["limits"]["max_read_lines"] = 3
        state.config["limits"]["max_read_chars"] = 25
        executor = ToolExecutor(state)
        result = executor.execute("read_file", {"path": big_rel, "start_line": 1, "end_line": 400})
        self.assertTrue(result["ok"])
        data = result["data"]
        self.assertEqual(data["start_line"], 1)
        self.assertEqual(data["end_line"], 3)  # capped by max_read_lines
        self.assertEqual(data["total_lines"], 500)
        self.assertLessEqual(len(data["content"]), 25)  # capped by max_read_chars
        self.assertTrue(data["truncated"])
        self.assertTrue(data["content"].startswith("line 0001 "))
        self.assertIn("truncated", result["summary"])
        # The char budget is applied per range, not to the file from line 1.
        later = self.executor.execute("read_file", {"path": big_rel, "start_line": 499, "end_line": 500})
        self.assertTrue(later["ok"])
        self.assertEqual(later["data"]["content"], lines[498] + "\n" + lines[499])
        self.assertEqual(later["data"]["total_lines"], 500)
        self.assertFalse(later["data"]["truncated"])
        # Lines beyond EOF still report the real total line count.
        beyond = self.executor.execute("read_file", {"path": big_rel, "start_line": 900, "end_line": 910})
        self.assertTrue(beyond["ok"])
        self.assertEqual(beyond["data"]["total_lines"], 500)
        self.assertEqual(beyond["data"]["content"], "")

    def test_write_test_success(self) -> None:
        rel = f"{GEN_ROOT}/CalcTest.java"
        result = self.executor.execute("write_test", {"path": rel, "content": "class CalcTest {}\n"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["path"], rel)
        self.assertTrue(result["data"]["created"])
        self.assertEqual((self.repo / rel).read_text(encoding="utf-8"), "class CalcTest {}\n")
        nested = self.executor.execute("write_test", {"path": f"{GEN_ROOT}/sub/MoreTest.java", "content": "class MoreTest {}"})
        self.assertTrue(nested["ok"])
        self.assertTrue((self.repo / GEN_ROOT / "sub" / "MoreTest.java").is_file())
        again = self.executor.execute("write_test", {"path": rel, "content": "class CalcTest { int x; }\n"})
        self.assertTrue(again["ok"])
        self.assertFalse(again["data"]["created"])
        self.assertEqual(self.executor.written_files, [rel, f"{GEN_ROOT}/sub/MoreTest.java"])

    def test_write_test_rejects_unsafe_paths(self) -> None:
        cases = [
            {"path": "../evil.java", "content": "x"},
            {"path": f"{GEN_ROOT}/../../../../evil.java", "content": "x"},
            {"path": "/tmp/evil.java", "content": "x"},
            {"path": "~/evil.java", "content": "x"},
            {"path": TARGET, "content": "x"},  # outside generated dir
            {"path": "src/test/java/demo/CalcTest.java", "content": "x"},  # not generated dir
            {"path": f"{GEN_ROOT}/notes.txt", "content": "x"},  # wrong suffix
            {"path": f"{GEN_ROOT}/noext", "content": "x"},
            {"path": f"{GEN_ROOT}/a\x00b.java", "content": "x"},
            {"path": 123, "content": "x"},
            {"path": f"{GEN_ROOT}/x.java", "content": 123},
            {"path": f"{GEN_ROOT}/x.java"},
        ]
        for args in cases:
            result = self.executor.execute("write_test", args)
            self.assertFalse(result["ok"], msg=f"should reject {args!r}")
            self.assertTrue(result["summary"], msg=f"missing summary for {args!r}")
        self.assertFalse((self.tmp / "evil.java").exists())
        self.assertFalse((self.repo / "evil.java").exists())
        # The target source file was never modified.
        self.assertIn("return a + b", (self.repo / TARGET).read_text(encoding="utf-8"))

    def test_write_test_rejects_oversized_and_symlink_escape(self) -> None:
        state = make_state(self.repo, self.guard, "M0")
        state.config["limits"]["max_file_bytes"] = 32
        executor = ToolExecutor(state)
        too_big = executor.execute("write_test", {"path": f"{GEN_ROOT}/BigTest.java", "content": "x" * 33})
        self.assertFalse(too_big["ok"])
        self.assertIn("too large", too_big["summary"])
        self.assertFalse((self.repo / GEN_ROOT / "BigTest.java").exists())

        outside = self.tmp / "outside"
        outside.mkdir()
        link = self.repo / GEN_ROOT / "link"
        os.symlink(outside, link)
        escape = executor.execute("write_test", {"path": f"{GEN_ROOT}/link/EscapeTest.java", "content": "x"})
        self.assertFalse(escape["ok"])
        self.assertFalse((outside / "EscapeTest.java").exists())

    def test_write_test_protects_preexisting_files(self) -> None:
        rel = f"{GEN_ROOT}/ExistingTest.java"
        (self.repo / rel).write_text("original\n", encoding="utf-8")
        state = make_state(self.repo, self.guard, "M0")
        state.protected_paths = [rel]
        executor = ToolExecutor(state)
        result = executor.execute("write_test", {"path": rel, "content": "changed\n"})
        self.assertFalse(result["ok"])
        self.assertEqual((self.repo / rel).read_text(encoding="utf-8"), "original\n")

    def test_run_tests_and_coverage(self) -> None:
        result = self.executor.execute("run_tests", {})
        self.assertTrue(result["ok"])
        self.assertIn("PASSED", result["summary"])
        self.assertEqual(result["data"]["total"], 3)
        self.assertEqual(result["data"]["passed"], 3)
        backend = self.state.backend
        self.assertEqual(backend.calls[0][0], "run_tests")
        self.assertEqual(backend.calls[0][1], str(self.repo))

        cov = self.executor.execute("get_coverage", {})
        self.assertTrue(cov["ok"])
        self.assertEqual(cov["data"]["line_coverage"], 50.0)
        self.assertEqual(cov["data"]["branch_coverage"], 25.0)
        self.assertEqual(cov["data"]["uncovered_lines"], [3])
        self.assertEqual(cov["data"]["partial_branches"], [{"line": 3, "covered": 1, "missed": 1}])
        self.assertIn("50.0%", cov["summary"])
        self.assertEqual(backend.calls[1][0], "coverage")
        self.assertEqual(backend.calls[1][2], TARGET)
        self.assertIsNotNone(self.state.coverage_result)
        self.assertTrue(self.state.coverage_result.available)

    def test_run_tests_failure_and_coverage_unavailable(self) -> None:
        backend = self.state.backend
        backend.test_result = TestRunResult(
            ok=False,
            exit_code=1,
            total=2,
            passed=1,
            failed=1,
            failures=[TestFailure(test_name="t1", kind="failure", message="expected 1 but was 2")],
        )
        result = self.executor.execute("run_tests", {})
        self.assertFalse(result["ok"])
        self.assertIn("FAILED", result["summary"])
        self.assertEqual(result["data"]["failed"], 1)
        self.assertEqual(result["data"]["failures"][0]["test_name"], "t1")
        backend.coverage_result = CoverageResult(available=False, note="jacoco.xml missing")
        cov = self.executor.execute("get_coverage", {})
        self.assertFalse(cov["ok"])
        self.assertIn("jacoco.xml missing", cov["summary"])
        self.assertFalse(cov["data"]["available"])

    def test_tool_exception_is_caught(self) -> None:
        self.state.backend.raise_on = {"run_tests", "coverage"}
        result = self.executor.execute("run_tests", {})
        self.assertFalse(result["ok"])
        self.assertEqual(result["summary"], "boom from run_tests")
        cov = self.executor.execute("get_coverage", {})
        self.assertFalse(cov["ok"])
        self.assertEqual(cov["summary"], "boom from coverage")
        # The executor keeps working afterwards.
        self.assertTrue(self.executor.execute("list_files", {})["ok"])

    def test_raw_tail_is_truncated(self) -> None:
        state = make_state(self.repo, self.guard, "M0")
        state.config["limits"]["raw_tail_chars"] = 10
        state.backend.test_result = TestRunResult(
            ok=True, exit_code=0, total=1, passed=1, stdout_tail="a" * 100, stderr_tail="b" * 100
        )
        executor = ToolExecutor(state)
        result = executor.execute("run_tests", {})
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["raw_tail"]), 10)
        self.assertEqual(result["raw_tail"], "b" * 10)

    def test_finish(self) -> None:
        self.assertFalse(self.executor.finished)
        result = self.executor.execute("finish", {"summary": "done", "stop": True})
        self.assertTrue(result["ok"])
        self.assertTrue(self.executor.finished)
        self.assertTrue(self.executor.finish_stop)
        self.assertEqual(self.executor.finish_summary, "done")
        self.assertEqual(result["data"], {"summary": "done", "stop": True})
        self.executor.reset_iteration()
        self.assertFalse(self.executor.finished)
        self.assertFalse(self.executor.finish_stop)
        result2 = self.executor.execute("finish", {"summary": "next"})
        self.assertTrue(self.executor.finished)
        self.assertFalse(self.executor.finish_stop)

    def test_dict_state_is_supported(self) -> None:
        state_dict = {
            "guard": self.guard,
            "backend": FakeBackend(),
            "sandbox_dir": self.repo,
            "target": TARGET,
            "probe": SimpleNamespace(generated_test_root=GEN_ROOT),
            "condition": "B1",
            "config": copy.deepcopy(DEFAULT_CONFIG),
            "feedback_mutants": [],
            "labels": {},
            "coverage_result": None,
            "mutation_summary": None,
            "feedback_ids": [],
            "holdout_ids": [],
        }
        executor = ToolExecutor(state_dict)
        self.assertTrue(executor.execute("list_files", {})["ok"])
        executor.set_evaluation_state(feedback_ids=["a"], holdout_ids=["b"])
        self.assertEqual(state_dict["feedback_ids"], ["a"])
        self.assertEqual(state_dict["holdout_ids"], ["b"])
        with self.assertRaises(ValueError):
            ToolExecutor({"guard": self.guard})


class ToolExecutorMutationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo, self.guard = make_sandbox(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_b1_has_no_mutation_tools(self) -> None:
        executor = ToolExecutor(make_state(self.repo, self.guard, "B1"))
        for name in ("list_survivors", "show_mutant"):
            result = executor.execute(name, {"mutant_id": "m-fb-s1"})
            self.assertFalse(result["ok"])
            self.assertEqual(result["summary"], f"unknown tool: {name}")

    def test_m0_list_survivors_no_labels_and_no_holdout(self) -> None:
        executor = ToolExecutor(make_state(self.repo, self.guard, "M0"))
        result = executor.execute("list_survivors", {})
        self.assertTrue(result["ok"])
        survivors = result["data"]["survivors"]
        self.assertEqual([s["id"] for s in survivors], ["m-fb-s1", "m-fb-s2"])
        self.assertEqual(result["data"]["count"], 2)
        self.assertEqual(result["data"]["feedback_total"], 3)
        self.assertEqual(result["data"]["total_mutants"], 4)
        for item in survivors:
            self.assertEqual(set(item.keys()), {"id", "file", "line", "operator", "description", "diff_summary"})
            self.assertNotIn("label", item)
            self.assertNotIn("evidence", item)
            self.assertNotIn("m-ho-s1", item["id"])
        self.assertNotIn("labels_summary", result["data"])

    def test_m1_list_survivors_has_labels_and_evidence(self) -> None:
        executor = ToolExecutor(make_state(self.repo, self.guard, "M1"))
        result = executor.execute("list_survivors", {})
        self.assertTrue(result["ok"])
        by_id = {s["id"]: s for s in result["data"]["survivors"]}
        self.assertEqual(set(by_id.keys()), {"m-fb-s1", "m-fb-s2"})
        self.assertEqual(by_id["m-fb-s1"]["label"], "EXECUTED_NOT_DETECTED")
        self.assertEqual(by_id["m-fb-s1"]["evidence"]["reason"], "jacoco_line_details")
        self.assertEqual(by_id["m-fb-s2"]["label"], "UNCOVERED")
        self.assertEqual(by_id["m-fb-s2"]["evidence"]["reason"], "pit_status")
        self.assertEqual(
            result["data"]["labels_summary"],
            {"UNCOVERED": 1, "EXECUTED_NOT_DETECTED": 1, "UNKNOWN": 0},
        )

    def test_m1_missing_label_falls_back_to_unknown(self) -> None:
        state = make_state(self.repo, self.guard, "M1", labels={})
        executor = ToolExecutor(state)
        result = executor.execute("list_survivors", {})
        labels = {s["id"]: s["label"] for s in result["data"]["survivors"]}
        self.assertEqual(labels, {"m-fb-s1": "UNKNOWN", "m-fb-s2": "UNKNOWN"})
        self.assertEqual(result["data"]["labels_summary"]["UNKNOWN"], 2)

    def test_show_mutant(self) -> None:
        executor = ToolExecutor(make_state(self.repo, self.guard, "M0"))
        found = executor.execute("show_mutant", {"mutant_id": "m-fb-s1"})
        self.assertTrue(found["ok"])
        self.assertEqual(found["data"]["id"], "m-fb-s1")
        self.assertEqual(found["data"]["status"], "survived")
        self.assertIn("diff_summary", found["data"])
        self.assertNotIn("label", found["data"])
        self.assertNotIn("evidence", found["data"])

        m1 = ToolExecutor(make_state(self.repo, self.guard, "M1"))
        found1 = m1.execute("show_mutant", {"mutant_id": "m-fb-s1"})
        self.assertTrue(found1["ok"])
        self.assertEqual(found1["data"]["label"], "EXECUTED_NOT_DETECTED")
        self.assertIn("evidence", found1["data"])

        for executor_ in (executor, m1):
            unknown = executor_.execute("show_mutant", {"mutant_id": "m-nope"})
            self.assertFalse(unknown["ok"])
            self.assertIn("not found in feedback set", unknown["summary"])
            holdout = executor_.execute("show_mutant", {"mutant_id": "m-ho-s1"})
            self.assertFalse(holdout["ok"])
            self.assertIn("not found in feedback set", holdout["summary"])
            missing = executor_.execute("show_mutant", {})
            self.assertFalse(missing["ok"])

    def test_set_evaluation_state_refreshes_tool_view(self) -> None:
        executor = ToolExecutor(make_state(self.repo, self.guard, "M1"))
        self.assertEqual(executor.execute("list_survivors", {})["data"]["count"], 2)
        new_mutants = [
            Mutant(id="m-new", file=TARGET, line=6, operator="MathMutator", description="d", diff_summary="x", status="survived"),
        ]
        executor.set_evaluation_state(
            feedback_mutants=new_mutants,
            labels={"m-new": {"label": "EXECUTED_NOT_DETECTED", "evidence": {"reason": "covered_lines"}}},
            feedback_ids=["m-new"],
            holdout_ids=[],
            mutation_summary=make_summary(new_mutants),
        )
        result = executor.execute("list_survivors", {})
        self.assertEqual(result["data"]["count"], 1)
        self.assertEqual(result["data"]["survivors"][0]["id"], "m-new")
        self.assertEqual(result["data"]["survivors"][0]["label"], "EXECUTED_NOT_DETECTED")
        shown = executor.execute("show_mutant", {"mutant_id": "m-new"})
        self.assertTrue(shown["ok"])
        self.assertEqual(shown["data"]["evidence"]["reason"], "covered_lines")
        # The old feedback id is gone.
        self.assertFalse(executor.execute("show_mutant", {"mutant_id": "m-fb-s1"})["ok"])

    def test_empty_feedback_set(self) -> None:
        state = make_state(self.repo, self.guard, "M1", feedback_mutants=[], feedback_ids=[], holdout_ids=["m-ho-s1"])
        executor = ToolExecutor(state)
        result = executor.execute("list_survivors", {})
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["count"], 0)
        self.assertEqual(result["data"]["survivors"], [])


if __name__ == "__main__":
    unittest.main()
