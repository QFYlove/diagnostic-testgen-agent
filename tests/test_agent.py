"""Tests for AgentRunner (hermetic: fake backend + FakeLLM, no Maven)."""

from __future__ import annotations

import copy
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from testgen_agent.agent import AgentRunner  # noqa: E402
from testgen_agent.backends.base import LanguageBackend, RepoProbe  # noqa: E402
from testgen_agent.config import DEFAULT_CONFIG  # noqa: E402
from testgen_agent.errors import BackendError, ConfigError, UnsupportedTargetError  # noqa: E402
from testgen_agent.llm import FakeLLM  # noqa: E402
from testgen_agent.models import (  # noqa: E402
    CoverageResult,
    Mutant,
    MutationSummary,
    TestRunResult,
)

GEN_ROOT = "src/test/java/demo/generated"
TARGET = "src/main/java/demo/Calc.java"
EXISTING_REL = "src/test/java/demo/CalcTest.java"
HIDDEN_REL = "src/test/java/demo/ReferenceTest.java"
MUTANT_RE = re.compile(r"mutant|mutation|survivor", re.I)


def default_mutants() -> list[Mutant]:
    return [
        Mutant(id="m-01", file=TARGET, line=3, operator="NegateConditionalsMutator", description="negated", diff_summary="line 3", status="killed"),
        Mutant(id="m-02", file=TARGET, line=3, operator="ConditionalsBoundaryMutator", description="boundary", diff_summary="line 3", status="survived"),
        Mutant(id="m-03", file=TARGET, line=4, operator="MathMutator", description="math", diff_summary="line 4", status="survived"),
        Mutant(id="m-04", file=TARGET, line=4, operator="PrimitiveReturnsMutator", description="returns", diff_summary="line 4", status="no_coverage"),
        Mutant(id="m-05", file=TARGET, line=99, operator="MathMutator", description="unmapped", diff_summary="line 99", status="survived"),
        Mutant(id="m-06", file=TARGET, line=2, operator="NegateConditionalsMutator", description="negated", diff_summary="line 2", status="killed"),
        Mutant(id="m-07", file=TARGET, line=9, operator="MathMutator", description="math", diff_summary="line 9", status="survived"),
        Mutant(id="m-08", file=TARGET, line=9, operator="PrimitiveReturnsMutator", description="returns", diff_summary="line 9", status="no_coverage"),
    ]


def summary_from(mutants: list[Mutant]) -> MutationSummary:
    counts = {"killed": 0, "survived": 0, "no_coverage": 0, "timeout": 0, "other": 0}
    for mutant in mutants:
        counts[mutant.status] = counts.get(mutant.status, 0) + 1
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


def make_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    (repo / "src/main/java/demo").mkdir(parents=True)
    (repo / "src/test/java/demo").mkdir(parents=True)
    (repo / TARGET).write_text(
        "package demo;\n\nclass Calc {\n    int add(int a, int b) {\n        return a + b;\n    }\n}\n",
        encoding="utf-8",
    )
    (repo / EXISTING_REL).write_text("package demo;\nclass CalcTest {}\n", encoding="utf-8")
    (repo / HIDDEN_REL).write_text("package demo;\nclass ReferenceTest {}\n", encoding="utf-8")
    (repo / "LICENSE").write_text("MIT\n", encoding="utf-8")
    return repo


class FakeBackend(LanguageBackend):
    """Deterministic in-memory backend whose metrics improve once a generated test exists."""

    name = "fake"
    language = "java"

    def __init__(self, mutants: list[Mutant] | None = None, dynamic: bool = True) -> None:
        self.mutants = list(mutants) if mutants is not None else default_mutants()
        self.dynamic = dynamic
        self.probe_calls: list[tuple] = []
        self.run_tests_calls: list[str] = []
        self.coverage_calls: list[tuple] = []
        self.mutation_calls: list[tuple] = []
        self.seen_hidden: list[bool] = []
        self.write_stray = False
        self._stray_written = False

    def _improved(self, repo_dir: Any) -> bool:
        gen = Path(repo_dir) / GEN_ROOT
        return bool(self.dynamic and gen.is_dir() and any(gen.glob("*.java")))

    def probe(self, repo_dir, target_path):
        self.probe_calls.append((str(repo_dir), target_path))
        repo = Path(repo_dir)
        tests = [rel for rel in (EXISTING_REL, HIDDEN_REL) if (repo / rel).is_file()]
        target_str = str(target_path).replace("\\", "/")
        if not (repo / target_str).is_file():
            raise UnsupportedTargetError(
                f"target source file not found: {target_path} (repository: {repo_dir})"
            )
        target_rel = target_str
        return RepoProbe(
            language="java",
            build_tool="fake",
            build_command=["fake", "build"],
            test_command=["fake", "test"],
            target_path=target_rel,
            target_class="demo.Calc",
            package="demo",
            test_root="src/test/java",
            generated_test_root=GEN_ROOT,
            test_file_suffix=".java",
            existing_test_files=sorted(tests),
            main_source_files=[TARGET],
            notes="fake backend",
        )

    def list_test_files(self, repo_dir):
        root = Path(repo_dir) / "src/test/java"
        if not root.is_dir():
            return []
        return sorted(p.relative_to(repo_dir).as_posix() for p in root.rglob("*.java"))

    def run_tests(self, repo_dir, timeout_s):
        repo = Path(repo_dir)
        self.run_tests_calls.append(str(repo))
        self.seen_hidden.append((repo / HIDDEN_REL).exists())
        if self.write_stray and not self._stray_written:
            (repo / "stray.txt").write_text("stray", encoding="utf-8")
            self._stray_written = True
        if self._improved(repo):
            return TestRunResult(ok=True, exit_code=0, total=6, passed=6, duration_s=0.1)
        return TestRunResult(ok=True, exit_code=0, total=2, passed=2, duration_s=0.1)

    def coverage(self, repo_dir, target_path, timeout_s):
        self.coverage_calls.append((str(repo_dir), target_path))
        if self._improved(repo_dir):
            return CoverageResult(
                available=True,
                source_file=target_path,
                line_coverage=100.0,
                branch_coverage=100.0,
                lines_covered=10,
                lines_total=10,
                branches_covered=10,
                branches_total=10,
                covered_lines=[2, 3, 4],
                line_details={
                    2: {"mi": 0, "ci": 2, "mb": 0, "cb": 0},
                    3: {"mi": 0, "ci": 2, "mb": 0, "cb": 0},
                    4: {"mi": 0, "ci": 2, "mb": 0, "cb": 0},
                },
            )
        return CoverageResult(
            available=True,
            source_file=target_path,
            line_coverage=50.0,
            branch_coverage=40.0,
            lines_covered=5,
            lines_total=10,
            branches_covered=4,
            branches_total=10,
            uncovered_lines=[4, 9],
            covered_lines=[2, 3],
            partial_branches=[{"line": 3, "covered": 1, "missed": 1}],
            line_details={
                2: {"mi": 0, "ci": 2, "mb": 0, "cb": 0},
                3: {"mi": 0, "ci": 1, "mb": 1, "cb": 1},
                4: {"mi": 2, "ci": 0, "mb": 0, "cb": 0},
                9: {"mi": 2, "ci": 0, "mb": 0, "cb": 0},
            },
        )

    def run_mutation(self, repo_dir, target_path, timeout_s):
        self.mutation_calls.append((str(repo_dir), target_path))
        improved = self._improved(repo_dir)
        mutants: list[Mutant] = []
        for mutant in self.mutants:
            status = mutant.status
            if improved and status in ("survived", "no_coverage"):
                status = "killed"
            mutants.append(
                Mutant(
                    id=mutant.id,
                    file=mutant.file,
                    line=mutant.line,
                    operator=mutant.operator,
                    description=mutant.description,
                    diff_summary=mutant.diff_summary,
                    status=status,
                    raw_status=status.upper(),
                )
            )
        return summary_from(mutants)

    def read_mutation_report(self, repo_dir, target_path):
        return None

    def mutant_detail(self, repo_dir, mutant_id):
        return None

    def read_mutant_status(self, repo_dir, mutant_id):
        return None


def write_test_item(name: str = "GeneratedTest", path: str | None = None, content: str | None = None) -> dict:
    return {
        "content": f"Writing {name}",
        "tool_calls": [
            {
                "name": "write_test",
                "arguments": {
                    "path": path or f"{GEN_ROOT}/{name}.java",
                    "content": content or f"package demo.generated;\nclass {name} {{}}\n",
                },
            }
        ],
    }


def run_tests_item() -> dict:
    return {"content": "Running tests", "tool_calls": [{"name": "run_tests", "arguments": {}}]}


def finish_item(stop: bool = False, summary: str = "done") -> dict:
    return {
        "content": summary,
        "tool_calls": [{"name": "finish", "arguments": {"summary": summary, "stop": stop}}],
    }


def tool_item(name: str, arguments: dict | None = None) -> dict:
    return {"content": f"Calling {name}", "tool_calls": [{"name": name, "arguments": arguments or {}}]}


class AgentTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = make_repo(self.tmp)
        self.out = self.tmp / "out"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def config(self, **sections: Any) -> dict[str, Any]:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        for section, values in sections.items():
            cfg[section].update(values)
        return cfg

    def make_runner(
        self,
        condition: str,
        script: list[dict] | None = None,
        config: dict[str, Any] | None = None,
        backend: FakeBackend | None = None,
        llm: Any = None,
        env: dict[str, str] | None = None,
        out_dir: Path | None = None,
        **kwargs: Any,
    ) -> tuple[AgentRunner, FakeLLM | None]:
        fake_llm = None
        if llm is None and script is not None:
            fake_llm = FakeLLM(script)
            llm = fake_llm
        runner = AgentRunner(
            repo_path=kwargs.pop("repo_path", self.repo),
            target=kwargs.pop("target", TARGET),
            condition=condition,
            out_dir=out_dir or self.out,
            config=config if config is not None else self.config(),
            backend=backend or FakeBackend(),
            llm=llm,
            env=env if env is not None else {},
            **kwargs,
        )
        return runner, fake_llm

    def all_messages_text(self, llm: FakeLLM) -> str:
        return json.dumps(llm.requests, ensure_ascii=False, default=str)


class B0Tests(AgentTestBase):
    def test_b0_runs_without_llm_and_records_one_round(self) -> None:
        backend = FakeBackend()
        llm = FakeLLM([finish_item()])
        runner, _ = self.make_runner("B0", llm=llm, backend=backend)
        report = runner.run()
        self.assertEqual(llm.requests, [])
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["stop_reason"], "b0_completed")
        self.assertEqual(report["condition"], "B0")
        self.assertEqual(report["schema_version"], "f1.0")
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(report["rounds"][0]["iteration"], 0)
        self.assertEqual(report["rounds"][0]["stop_reason"], "b0_completed")
        self.assertEqual(report["rounds"][0]["model_calls"], 0)
        self.assertEqual(report["rounds"][0]["tool_calls"], 0)
        self.assertEqual(report["rounds"][0]["tokens_delta"]["total_tokens"], 0)
        self.assertEqual(report["initial"]["iteration"], 0)
        self.assertEqual(report["final"]["iteration"], 0)
        self.assertEqual(report["model"]["llm_kind"], "none")
        self.assertFalse(report["is_real_api"])
        self.assertEqual(report["budget"]["model_calls"], 0)
        self.assertEqual(report["metrics"]["mutation_score"], 0.25)  # 2 killed of 8
        self.assertEqual(report["metrics"]["line_coverage"], 50.0)
        self.assertEqual(report["metrics"]["branch_coverage"], 40.0)
        self.assertEqual(report["metrics"]["test_total"], 2)
        self.assertEqual(len(backend.run_tests_calls), 1)
        self.assertEqual(len(backend.coverage_calls), 1)
        self.assertEqual(len(backend.mutation_calls), 1)
        self.assertEqual(report["tests"]["generated"], [])
        self.assertEqual(report["repo"]["license"], "LICENSE")
        self.assertIsNone(report["repo"]["commit"])
        self.assertTrue(report["repo"]["unchanged"])
        self.assertEqual(report["repo"]["sandbox_changed_outside_generated"], [])
        for name in ("report.json", "report.md", "config.json", "trace.jsonl", "tests_patch.diff", "mutation_summary.json", "prompts.json"):
            self.assertTrue((self.out / name).is_file(), name)
        self.assertEqual((self.out / "tests_patch.diff").read_text(encoding="utf-8"), "")

    def test_b0_round_record_lists_surviving_mutants(self) -> None:
        runner, _ = self.make_runner("B0")
        report = runner.run()
        record = report["rounds"][0]
        self.assertEqual(record["mutation"]["survivors"], 6)
        survivors = record["surviving_mutants"]
        self.assertEqual(len(survivors), 6)
        self.assertEqual(len(survivors), record["mutation"]["survivors"])
        self.assertEqual(
            [m["id"] for m in survivors], ["m-02", "m-03", "m-04", "m-05", "m-07", "m-08"]
        )
        for item in survivors:
            self.assertEqual(
                set(item.keys()),
                {"id", "file", "line", "operator", "status", "description", "diff_summary"},
            )
            self.assertIn(item["status"], ("survived", "no_coverage"))
            self.assertEqual(item["file"], TARGET)
            self.assertNotIn("label", item)
        # The same detail list is emitted in the round_end trace event.
        events = [
            json.loads(line)
            for line in (self.out / "trace.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        round_end = [e for e in events if e["event"] == "round_end"][0]
        self.assertEqual(round_end["survivors_detail_count"], 6)
        self.assertEqual(round_end["survivors_detail"], survivors)


class B1Tests(AgentTestBase):
    def test_b1_feedback_has_no_mutation_wording_anywhere(self) -> None:
        script = [
            write_test_item("BoundaryTest"),
            run_tests_item(),
            finish_item(),
            finish_item(stop=True, summary="stop now"),
        ]
        runner, llm = self.make_runner("B1", script=script)
        report = runner.run()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["stop_reason"], "agent_stop")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertIsNotNone(llm)
        # Everything the model saw (system, feedback, tool results, tool schemas)
        # is free of mutation wording for B1.
        blob = self.all_messages_text(llm)
        self.assertIsNone(MUTANT_RE.search(blob), MUTANT_RE.findall(blob)[:5])
        for request in llm.requests:
            tool_names = [t["function"]["name"] for t in (request["tools"] or [])]
            self.assertNotIn("list_survivors", tool_names)
            self.assertNotIn("show_mutant", tool_names)
            self.assertEqual(tool_names[-1], "finish")
        # The feedback messages and prompts.json are clean as well.
        prompts = json.loads((self.out / "prompts.json").read_text(encoding="utf-8"))
        self.assertIsNone(MUTANT_RE.search(prompts["system_prompt"]))
        for entry in prompts["feedback"]:
            self.assertIsNone(MUTANT_RE.search(entry["text"]), entry["text"])
        # Mutation info is still recorded in the report (evaluation only).
        self.assertEqual(report["rounds"][0]["mutation"]["score"], 1.0)
        self.assertNotIn("survivors_by_label", report["rounds"][0])
        self.assertEqual(report["metrics"]["survivors_by_label"], {})

    def test_b1_round_record_lists_surviving_mutants_without_labels(self) -> None:
        backend = FakeBackend(dynamic=False)  # metrics never improve -> survivors stay
        runner, llm = self.make_runner(
            "B1", script=[finish_item()], backend=backend, config=self.config(agent={"max_iters": 1})
        )
        report = runner.run()
        record = report["rounds"][0]
        survivors = record["surviving_mutants"]
        self.assertEqual(len(survivors), record["mutation"]["survivors"])
        self.assertEqual(len(survivors), 6)
        for item in survivors:
            self.assertEqual(
                set(item.keys()),
                {"id", "file", "line", "operator", "status", "description", "diff_summary"},
            )
            self.assertNotIn("label", item)
        # The round record is an evaluation artifact: the B1 agent messages stay clean.
        self.assertIsNone(MUTANT_RE.search(self.all_messages_text(llm)))
        self.assertIsNone(MUTANT_RE.search(json.dumps(record["surviving_mutants"])))

    def test_b1_rounds_and_progress(self) -> None:
        script = [write_test_item("BoundaryTest"), finish_item(), finish_item()]
        backend = FakeBackend()
        runner, llm = self.make_runner("B1", script=script, backend=backend, config=self.config(agent={"max_iters": 2, "no_improve_limit": 5}))
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertEqual(len(llm.requests), 3)
        r0, r1 = report["rounds"]
        self.assertEqual(r0["iteration"], 0)
        self.assertEqual(r0["tests"]["total"], 6)
        self.assertEqual(r0["coverage"]["line_coverage"], 100.0)
        self.assertEqual(r0["mutation"]["killed"], 8)
        self.assertEqual(r0["mutation"]["survivors"], 0)
        self.assertEqual(r0["model_calls"], 2)
        self.assertEqual(r0["tool_calls"], 2)
        self.assertEqual(r0["iteration_stop_reason"], "finish")
        self.assertEqual(r0["generated_test_files"], [f"{GEN_ROOT}/BoundaryTest.java"])
        self.assertEqual(r1["iteration"], 1)
        self.assertEqual(r1["model_calls"], 1)
        self.assertEqual(r1["tool_calls"], 1)
        self.assertGreater(r0["tokens_delta"]["total_tokens"], 0)
        self.assertEqual(r1["tokens_cumulative"]["total_tokens"], r0["tokens_delta"]["total_tokens"] + r1["tokens_delta"]["total_tokens"])
        self.assertEqual(report["initial"]["iteration"], -1)
        self.assertEqual(report["initial"]["tests"]["total"], 2)
        self.assertEqual(report["final"]["iteration"], 1)
        self.assertEqual(report["budget"]["model_calls"], 3)
        self.assertEqual(report["budget"]["tool_calls"], 3)
        self.assertEqual(report["budget"]["tokens_used"], r1["tokens_cumulative"]["total_tokens"])
        # 3 evaluations: initial + 2 iterations, each test+coverage+mutation.
        self.assertEqual(len(backend.run_tests_calls), 3)
        self.assertEqual(len(backend.coverage_calls), 3)
        self.assertEqual(len(backend.mutation_calls), 3)
        self.assertEqual(report["metrics"]["target_kill"]["total"], 0)
        self.assertEqual(report["metrics"]["target_kill"]["killed"], 0)

    def test_b1_no_progress_stops_early(self) -> None:
        backend = FakeBackend(dynamic=False)  # metrics never improve
        script = [finish_item(), finish_item(), finish_item()]
        runner, _ = self.make_runner(
            "B1", script=script, backend=backend, config=self.config(agent={"max_iters": 3, "no_improve_limit": 2})
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "no_progress")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertEqual(report["rounds"][0]["stop_reason"], None)
        self.assertEqual(report["rounds"][1]["stop_reason"], "no_progress")

    def test_b1_no_progress_does_not_override_max_iters(self) -> None:
        backend = FakeBackend(dynamic=False)
        script = [finish_item(), finish_item()]
        runner, _ = self.make_runner(
            "B1", script=script, backend=backend, config=self.config(agent={"max_iters": 2, "no_improve_limit": 2})
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertEqual(report["rounds"][1]["stop_reason"], None)

    def test_no_tool_calls_ends_iteration(self) -> None:
        script = [{"content": "I have no tools to call."}, finish_item()]
        runner, _ = self.make_runner("B1", script=script, config=self.config(agent={"max_iters": 2, "no_improve_limit": 5}))
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertEqual(report["rounds"][0]["iteration_stop_reason"], "no_tool_calls")
        self.assertEqual(report["rounds"][0]["model_calls"], 1)

    def test_agent_stop_ends_run_early(self) -> None:
        script = [write_test_item(), finish_item(stop=True), finish_item()]
        runner, _ = self.make_runner("B1", script=script, config=self.config(agent={"max_iters": 5, "no_improve_limit": 0}))
        report = runner.run()
        self.assertEqual(report["stop_reason"], "agent_stop")
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(report["rounds"][0]["stop_reason"], "agent_stop")
        self.assertEqual(report["rounds"][0]["iteration_stop_reason"], "agent_stop")
        self.assertEqual(report["final"]["iteration"], 0)

    def test_max_model_calls_total(self) -> None:
        script = [write_test_item(), finish_item()]
        runner, llm = self.make_runner(
            "B1", script=script, config=self.config(agent={"max_iters": 3, "max_model_calls_total": 1})
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "model_call_limit")
        self.assertEqual(len(llm.requests), 1)
        self.assertEqual(report["budget"]["model_calls"], 1)
        self.assertEqual(len(report["rounds"]), 1)

    def test_max_model_calls_per_iter(self) -> None:
        script = [write_test_item("A"), write_test_item("B"), finish_item()]
        runner, llm = self.make_runner(
            "B1",
            script=script,
            config=self.config(agent={"max_iters": 2, "max_model_calls_per_iter": 1, "no_improve_limit": 5}),
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(llm.requests), 2)
        self.assertEqual(report["rounds"][0]["iteration_stop_reason"], "max_model_calls_per_iter")
        self.assertEqual(report["rounds"][0]["model_calls"], 1)
        self.assertEqual(report["rounds"][0]["generated_test_files"], [f"{GEN_ROOT}/A.java"])
        self.assertEqual(report["rounds"][1]["generated_test_files"], [f"{GEN_ROOT}/A.java", f"{GEN_ROOT}/B.java"])

    def test_max_tool_calls_per_iter(self) -> None:
        script = [
            {
                "content": "three calls",
                "tool_calls": [
                    {"name": "write_test", "arguments": {"path": f"{GEN_ROOT}/A.java", "content": "class A {}"}},
                    {"name": "write_test", "arguments": {"path": f"{GEN_ROOT}/B.java", "content": "class B {}"}},
                    {"name": "write_test", "arguments": {"path": f"{GEN_ROOT}/C.java", "content": "class C {}"}},
                ],
            },
            finish_item(),
        ]
        runner, llm = self.make_runner(
            "B1", script=script, config=self.config(agent={"max_iters": 1, "max_tool_calls_per_iter": 2})
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(report["rounds"][0]["iteration_stop_reason"], "max_tool_calls_per_iter")
        self.assertEqual(report["rounds"][0]["tool_calls"], 2)
        self.assertEqual(report["rounds"][0]["model_calls"], 1)
        self.assertEqual(report["rounds"][0]["generated_test_files"], [f"{GEN_ROOT}/A.java", f"{GEN_ROOT}/B.java"])
        self.assertEqual(len(llm.requests), 1)

class FakeClock:
    def __init__(self, step: float = 1.0) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


class M0M1Tests(AgentTestBase):
    def test_m0_feedback_lists_survivors_without_labels(self) -> None:
        script = [
            tool_item("list_survivors"),
            tool_item("show_mutant", {"mutant_id": "m-02"}),
            finish_item(),
        ]
        runner, llm = self.make_runner("M0", script=script, config=self.config(agent={"max_iters": 1}))
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        prompts = json.loads((self.out / "prompts.json").read_text(encoding="utf-8"))
        feedback = prompts["feedback"][0]["text"]
        self.assertIn("### Surviving mutants", feedback)
        self.assertIn("id=m-02", feedback)
        self.assertIn("Feedback-set mutants: 8 (total mutants: 8); surviving in the feedback set: 6", feedback)
        self.assertNotIn("label=", feedback)
        self.assertNotIn("Label legend", feedback)
        self.assertNotIn("EXECUTED_NOT_DETECTED", feedback)
        self.assertNotIn("UNCOVERED", feedback)
        self.assertNotIn("survivors_by_label", report["rounds"][0])

        tool_names = [t["function"]["name"] for t in llm.requests[0]["tools"]]
        self.assertIn("list_survivors", tool_names)
        self.assertIn("show_mutant", tool_names)

        list_msg = llm.requests[1]["messages"][-1]
        self.assertEqual(list_msg["role"], "tool")
        self.assertEqual(list_msg["name"], "list_survivors")
        payload = json.loads(list_msg["content"])
        self.assertTrue(payload["ok"])
        survivors = payload["data"]["survivors"]
        self.assertEqual([s["id"] for s in survivors], ["m-02", "m-03", "m-04", "m-07", "m-08", "m-05"])
        for item in survivors:
            self.assertEqual(set(item.keys()), {"id", "file", "line", "operator", "description", "diff_summary"})
            self.assertNotIn("label", item)
            self.assertNotIn("evidence", item)
        self.assertNotIn("labels_summary", payload["data"])

        show_msg = llm.requests[2]["messages"][-1]
        self.assertEqual(show_msg["name"], "show_mutant")
        show_payload = json.loads(show_msg["content"])
        self.assertTrue(show_payload["ok"])
        self.assertEqual(show_payload["data"]["id"], "m-02")
        self.assertNotIn("label", show_payload["data"])
        self.assertNotIn("evidence", show_payload["data"])

    def test_m1_feedback_has_labels_legend_and_caveat(self) -> None:
        script = [
            tool_item("list_survivors"),
            tool_item("show_mutant", {"mutant_id": "m-03"}),
            finish_item(),
        ]
        runner, llm = self.make_runner("M1", script=script, config=self.config(agent={"max_iters": 1}))
        report = runner.run()
        prompts = json.loads((self.out / "prompts.json").read_text(encoding="utf-8"))
        feedback = prompts["feedback"][0]["text"]
        self.assertIn("Label summary: UNCOVERED=4, EXECUTED_NOT_DETECTED=1, UNKNOWN=1", feedback)
        self.assertIn("label=EXECUTED_NOT_DETECTED", feedback)
        self.assertIn("label=UNCOVERED", feedback)
        self.assertIn("label=UNKNOWN", feedback)
        self.assertIn("Label legend:", feedback)
        self.assertIn("does not by itself show that assertions are weak", feedback)
        self.assertNotIn("weak assertions", feedback.lower())
        self.assertNotIn("断言不足", feedback)
        self.assertEqual(
            report["rounds"][0]["survivors_by_label"],
            {"UNCOVERED": 4, "EXECUTED_NOT_DETECTED": 1, "UNKNOWN": 1},
        )
        self.assertEqual(
            report["metrics"]["survivors_by_label"],
            {"UNCOVERED": 4, "EXECUTED_NOT_DETECTED": 1, "UNKNOWN": 1},
        )

        list_payload = json.loads(llm.requests[1]["messages"][-1]["content"])
        by_id = {s["id"]: s for s in list_payload["data"]["survivors"]}
        self.assertEqual(by_id["m-02"]["label"], "EXECUTED_NOT_DETECTED")
        self.assertEqual(by_id["m-02"]["evidence"]["reason"], "jacoco_line_details")
        self.assertEqual(by_id["m-03"]["label"], "UNCOVERED")
        self.assertEqual(by_id["m-04"]["label"], "UNCOVERED")
        self.assertEqual(by_id["m-04"]["evidence"]["reason"], "pit_status")
        self.assertEqual(by_id["m-05"]["label"], "UNKNOWN")
        self.assertEqual(by_id["m-05"]["evidence"]["reason"], "line_not_in_coverage_report")
        self.assertEqual(
            list_payload["data"]["labels_summary"],
            {"UNCOVERED": 4, "EXECUTED_NOT_DETECTED": 1, "UNKNOWN": 1},
        )

        show_payload = json.loads(llm.requests[2]["messages"][-1]["content"])
        self.assertTrue(show_payload["ok"])
        self.assertEqual(show_payload["data"]["id"], "m-03")
        self.assertEqual(show_payload["data"]["label"], "UNCOVERED")
        self.assertEqual(show_payload["data"]["evidence"]["jacoco"]["ci"], 0)

    def test_m1_initial_labels_match_expected_counts(self) -> None:
        runner, _ = self.make_runner("M1", script=[finish_item()], config=self.config(agent={"max_iters": 1}))
        report = runner.run()
        prompts = json.loads((self.out / "prompts.json").read_text(encoding="utf-8"))
        self.assertIn("Label summary: UNCOVERED=4, EXECUTED_NOT_DETECTED=1, UNKNOWN=1", prompts["feedback"][0]["text"])
        ms = json.loads((self.out / "mutation_summary.json").read_text(encoding="utf-8"))
        labelled = {m["id"]: m for m in ms["mutants"] if "label" in m}
        self.assertEqual(set(labelled.keys()), {"m-02", "m-03", "m-04", "m-05", "m-07", "m-08"})
        self.assertEqual(labelled["m-02"]["label"], "EXECUTED_NOT_DETECTED")
        self.assertEqual(labelled["m-05"]["label"], "UNKNOWN")
        self.assertEqual(ms["labels_summary"], {"UNCOVERED": 4, "EXECUTED_NOT_DETECTED": 1, "UNKNOWN": 1})
        for mutant in ms["mutants"]:
            self.assertIn(mutant["split"], ("feedback", "holdout"))
            self.assertEqual(set(["id", "status", "raw_status", "operator", "line", "diff_summary"]) - set(mutant.keys()), set())

    def test_round_surviving_mutants_carry_labels_only_for_m1(self) -> None:
        m0_runner, _ = self.make_runner(
            "M0", script=[finish_item()], config=self.config(agent={"max_iters": 1})
        )
        m0_report = m0_runner.run()
        m0_record = m0_report["rounds"][0]
        m0_survivors = m0_record["surviving_mutants"]
        self.assertEqual(len(m0_survivors), m0_record["mutation"]["survivors"])
        self.assertEqual(len(m0_survivors), 6)
        for item in m0_survivors:
            self.assertEqual(
                set(item.keys()),
                {"id", "file", "line", "operator", "status", "description", "diff_summary"},
            )
            self.assertNotIn("label", item)
        self.assertNotIn("survivors_by_label", m0_record)

        m1_out = self.tmp / "out-m1"
        m1_runner, _ = self.make_runner(
            "M1",
            script=[finish_item()],
            config=self.config(agent={"max_iters": 1}),
            out_dir=m1_out,
        )
        m1_report = m1_runner.run()
        m1_record = m1_report["rounds"][0]
        m1_survivors = m1_record["surviving_mutants"]
        self.assertEqual(len(m1_survivors), m1_record["mutation"]["survivors"])
        self.assertEqual(len(m1_survivors), 6)
        for item in m1_survivors:
            self.assertEqual(
                set(item.keys()),
                {"id", "file", "line", "operator", "status", "description", "diff_summary", "label"},
            )
            self.assertIn(item["label"], ("UNCOVERED", "EXECUTED_NOT_DETECTED", "UNKNOWN"))
        label_counts: dict[str, int] = {}
        for item in m1_survivors:
            label_counts[item["label"]] = label_counts.get(item["label"], 0) + 1
        self.assertEqual(label_counts, m1_record["survivors_by_label"])
        self.assertEqual(
            {m["id"]: m["label"] for m in m1_survivors},
            {
                "m-02": "EXECUTED_NOT_DETECTED",
                "m-03": "UNCOVERED",
                "m-04": "UNCOVERED",
                "m-05": "UNKNOWN",
                "m-07": "UNCOVERED",
                "m-08": "UNCOVERED",
            },
        )
        # M1 round_end trace carries the labelled detail list as well.
        events = [
            json.loads(line)
            for line in (m1_out / "trace.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        round_end = [e for e in events if e["event"] == "round_end"][0]
        self.assertEqual(round_end["survivors_detail_count"], 6)
        self.assertEqual(round_end["survivors_detail"], m1_survivors)

    def test_holdout_split_hides_mutants_and_scores_on_holdout(self) -> None:
        from testgen_agent import metrics as metrics_mod

        mutants = default_mutants()
        feedback_ids, holdout_ids = metrics_mod.split_mutants(mutants, 0.5, 7)
        self.assertTrue(feedback_ids)
        self.assertTrue(holdout_ids)
        script = [
            tool_item("show_mutant", {"mutant_id": holdout_ids[0]}),
            tool_item("list_survivors"),
            finish_item(),
        ]
        cfg = self.config(agent={"max_iters": 1}, evaluation={"holdout_fraction": 0.5, "split_seed": 7})
        runner, llm = self.make_runner("M1", script=script, config=cfg)
        report = runner.run()
        self.assertTrue(report["uses_holdout"])
        self.assertEqual(report["mutation_split"]["feedback_count"], len(feedback_ids))
        self.assertEqual(report["mutation_split"]["holdout_count"], len(holdout_ids))
        self.assertEqual(report["mutation_split"]["holdout_fraction"], 0.5)
        self.assertEqual(report["mutation_split"]["split_seed"], 7)
        self.assertEqual(report["metrics"]["evaluation_set"], "holdout")

        show_payload = json.loads(llm.requests[1]["messages"][-1]["content"])
        self.assertFalse(show_payload["ok"])
        self.assertIn("not found in feedback set", show_payload["summary"])

        list_payload = json.loads(llm.requests[2]["messages"][-1]["content"])
        shown_ids = {s["id"] for s in list_payload["data"]["survivors"]}
        self.assertTrue(shown_ids)
        self.assertFalse(shown_ids & set(holdout_ids))
        self.assertTrue(shown_ids <= set(feedback_ids))

        prompts = json.loads((self.out / "prompts.json").read_text(encoding="utf-8"))
        feedback = prompts["feedback"][0]["text"]
        for mid in holdout_ids:
            self.assertNotIn(f"id={mid}", feedback)

        ms = json.loads((self.out / "mutation_summary.json").read_text(encoding="utf-8"))
        holdout_mutants = [m for m in ms["mutants"] if m["split"] == "holdout"]
        self.assertEqual({m["id"] for m in holdout_mutants}, set(holdout_ids))
        for mutant in holdout_mutants:
            self.assertNotIn("label", mutant)
        killed = sum(1 for m in holdout_mutants if m["status"] in ("killed", "timeout"))
        self.assertAlmostEqual(report["metrics"]["mutation_score"], killed / len(holdout_mutants))
        self.assertEqual(report["metrics"]["mutation_score_holdout"], report["metrics"]["mutation_score"])

    def test_all_holdout_means_empty_feedback(self) -> None:
        script = [tool_item("list_survivors"), finish_item()]
        cfg = self.config(agent={"max_iters": 1}, evaluation={"holdout_fraction": 1.0})
        runner, llm = self.make_runner("M1", script=script, config=cfg)
        report = runner.run()
        self.assertTrue(report["uses_holdout"])
        self.assertEqual(report["mutation_split"]["feedback_count"], 0)
        self.assertEqual(report["mutation_split"]["holdout_count"], 8)
        payload = json.loads(llm.requests[1]["messages"][-1]["content"])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["count"], 0)
        self.assertEqual(payload["data"]["survivors"], [])
        prompts = json.loads((self.out / "prompts.json").read_text(encoding="utf-8"))
        self.assertIn("No surviving mutants in the feedback set.", prompts["feedback"][0]["text"])


class StopConditionTests(AgentTestBase):
    def test_token_budget_exhausted(self) -> None:
        script = [write_test_item(), finish_item()]
        cfg = self.config(agent={"max_iters": 3, "token_budget": 50})
        runner, llm = self.make_runner("B1", script=script, config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "budget_exhausted")
        self.assertEqual(report["status"], "ok")
        self.assertGreaterEqual(report["budget"]["tokens_used"], 50)
        self.assertEqual(len(llm.requests), 1)
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(report["rounds"][0]["stop_reason"], "budget_exhausted")
        self.assertEqual(report["rounds"][0]["iteration_stop_reason"], "budget_exhausted")

    def test_wall_clock_timeout(self) -> None:
        script = [write_test_item(), finish_item()]
        clock = FakeClock(step=1.0)
        cfg = self.config(agent={"max_iters": 3, "timeout_seconds": 3.0})
        runner, llm = self.make_runner("B1", script=script, config=cfg, clock=clock)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "timeout")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(llm.requests, [])
        self.assertEqual(report["rounds"], [])
        self.assertEqual(report["final"]["iteration"], -1)
        self.assertEqual(report["budget"]["model_calls"], 0)
        self.assertGreaterEqual(report["budget"]["elapsed_s"], 3.0)

    def test_llm_error_after_tool_call_is_recorded(self) -> None:
        script = [write_test_item()]  # second call: "fake LLM script exhausted"
        runner, llm = self.make_runner("B1", script=script, config=self.config(agent={"max_iters": 1}))
        report = runner.run()
        self.assertEqual(report["stop_reason"], "llm_error")
        self.assertEqual(report["status"], "error")
        self.assertIn("exhausted", report["error"])
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(report["rounds"][0]["stop_reason"], "llm_error")
        self.assertEqual(report["rounds"][0]["iteration_stop_reason"], "llm_error")
        self.assertEqual(report["rounds"][0]["model_calls"], 1)
        self.assertEqual(report["rounds"][0]["tool_calls"], 1)

    def test_llm_error_before_any_tool_call_skips_evaluation(self) -> None:
        runner, _ = self.make_runner("B1", script=[], config=self.config(agent={"max_iters": 2}))
        report = runner.run()
        self.assertEqual(report["stop_reason"], "llm_error")
        self.assertEqual(report["status"], "error")
        self.assertIn("exhausted", report["error"])
        self.assertEqual(report["rounds"], [])
        self.assertEqual(report["final"]["iteration"], -1)
        self.assertEqual(report["metrics"]["line_coverage"], 50.0)
        self.assertEqual(report["metrics"]["test_total"], 2)

    def test_llm_mode_none_with_agent_condition(self) -> None:
        cfg = self.config(llm={"mode": "none"})
        runner, _ = self.make_runner("B1", llm=None, config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "llm_error")
        self.assertEqual(report["status"], "error")
        self.assertIn("llm.mode", report["error"])
        self.assertIsNone(report["final"])
        self.assertIsNone(report["metrics"]["mutation_score"])
        self.assertEqual(report["metrics"]["test_total"], 0)
        self.assertEqual(report["model"]["llm_kind"], "none")

    def test_api_mode_without_env_is_llm_error(self) -> None:
        cfg = self.config(llm={"mode": "api"})
        runner, _ = self.make_runner(
            "B1", config=cfg, env={"LLM_BASE_URL": "", "LLM_API_KEY": "", "LLM_MODEL": ""}
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "llm_error")
        self.assertEqual(report["status"], "error")
        self.assertIn("LLM_API_KEY", report["error"])
        self.assertIn("LLM_BASE_URL", report["error"])
        self.assertEqual(report["model"]["llm_kind"], "api")
        self.assertFalse(report["is_real_api"])

    def test_max_iters_zero_stops_after_initial_evaluation(self) -> None:
        runner, llm = self.make_runner("B1", script=[finish_item()], config=self.config(agent={"max_iters": 0}))
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(report["rounds"], [])
        self.assertEqual(llm.requests, [])
        self.assertEqual(report["final"]["iteration"], -1)


class ArtifactAndSandboxTests(AgentTestBase):
    def test_artifacts_and_no_secret_leak(self) -> None:
        secret = "sk-supersecret1234567890"
        env = {"LLM_API_KEY": secret, "LLM_BASE_URL": "https://api.example.com/v1", "LLM_MODEL": "demo-model"}
        script = [write_test_item("BoundaryTest"), finish_item()]
        cfg = self.config(agent={"max_iters": 1}, llm={"mode": "fake"})
        runner, _ = self.make_runner("B1", script=script, config=cfg, env=env)
        report = runner.run()
        self.assertEqual(report["status"], "ok")
        for name in (
            "report.json",
            "report.md",
            "config.json",
            "trace.jsonl",
            "tests_patch.diff",
            "mutation_summary.json",
            "prompts.json",
        ):
            self.assertTrue((self.out / name).is_file(), name)
        gen_copy = self.out / "generated_tests" / "BoundaryTest.java"
        self.assertTrue(gen_copy.is_file())
        self.assertIn("class BoundaryTest", gen_copy.read_text(encoding="utf-8"))
        patch = (self.out / "tests_patch.diff").read_text(encoding="utf-8")
        self.assertIn("--- /dev/null", patch)
        self.assertIn(f"+++ b/{GEN_ROOT}/BoundaryTest.java", patch)
        self.assertIn("+class BoundaryTest", patch)
        for path in self.out.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn(secret, text, str(path))
        cfg_json = json.loads((self.out / "config.json").read_text(encoding="utf-8"))
        self.assertTrue(cfg_json["env"]["api_key_set"])
        self.assertEqual(cfg_json["env"]["base_url_host"], "api.example.com")
        self.assertEqual(cfg_json["env"]["model"], "demo-model")
        self.assertNotIn("api_key", json.dumps(cfg_json["config"]))
        self.assertEqual(cfg_json["llm"]["mode"], "fake")
        self.assertFalse(cfg_json["llm"]["is_real_api"])
        self.assertEqual(cfg_json["config"]["agent"]["max_iters"], 1)

        events = [json.loads(line)["event"] for line in (self.out / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(events[0], "run_start")
        self.assertEqual(events[-2:], ["stop", "run_end"])
        for expected in ("iteration_start", "model_call", "tool_call", "round_end"):
            self.assertIn(expected, events)

        prompts = json.loads((self.out / "prompts.json").read_text(encoding="utf-8"))
        self.assertEqual(prompts["prompt_version"], "f1.0")
        self.assertEqual(prompts["prompt_hash"], report["prompt"]["hash"])
        self.assertEqual(len(prompts["feedback"]), 1)
        self.assertIn("Generated test root", prompts["system_prompt"])
        self.assertTrue(prompts["used"])

    def test_hidden_tests_are_moved_out_of_the_sandbox(self) -> None:
        cfg = self.config(agent={"max_iters": 1}, evaluation={"hidden_test_globs": ["ReferenceTest.java"]})
        backend = FakeBackend()
        runner, _ = self.make_runner("B0", backend=backend, config=cfg)
        report = runner.run()
        self.assertEqual(report["tests"]["hidden"], [HIDDEN_REL])
        self.assertEqual(report["tests"]["visible"], [EXISTING_REL])
        self.assertTrue((self.out / "hidden_tests" / HIDDEN_REL).is_file())
        self.assertEqual(backend.seen_hidden, [False])
        # The source repository still contains the hidden test.
        self.assertTrue((self.repo / HIDDEN_REL).is_file())

    def test_changed_outside_generated_is_reported(self) -> None:
        backend = FakeBackend()
        backend.write_stray = True
        runner, _ = self.make_runner(
            "B1", script=[finish_item()], backend=backend, config=self.config(agent={"max_iters": 1})
        )
        report = runner.run()
        self.assertEqual(report["repo"]["sandbox_changed_outside_generated"], ["stray.txt"])
        self.assertTrue(report["repo"]["unchanged"])
        self.assertEqual(report["repo"]["changed_paths"], [])

    def test_keep_sandbox(self) -> None:
        runner, _ = self.make_runner(
            "B1", script=[write_test_item(), finish_item()], config=self.config(agent={"max_iters": 1}), keep_sandbox=True
        )
        report = runner.run()
        self.assertTrue(report["sandbox"]["kept"])
        sandbox_path = Path(report["sandbox"]["path"])
        self.assertTrue(sandbox_path.is_dir())
        self.assertTrue((sandbox_path / "repo" / GEN_ROOT / "GeneratedTest.java").is_file())
        shutil.rmtree(sandbox_path, ignore_errors=True)

    def test_sandbox_is_cleaned_up_by_default(self) -> None:
        runner, _ = self.make_runner(
            "B1", script=[write_test_item(), finish_item()], config=self.config(agent={"max_iters": 1})
        )
        report = runner.run()
        self.assertFalse(report["sandbox"]["kept"])
        self.assertIsNone(report["sandbox"]["path"])
        self.assertFalse(Path(runner.sandbox_root).exists())
        # The original repository never receives the generated test directory.
        self.assertFalse((self.repo / GEN_ROOT).exists())

    def test_repository_metadata(self) -> None:
        runner, _ = self.make_runner("B0")
        report = runner.run()
        self.assertEqual(report["repo"]["path"], str(self.repo.resolve()))
        self.assertIsNone(report["repo"]["commit"])
        self.assertEqual(report["repo"]["license"], "LICENSE")
        self.assertEqual(report["repo"]["hash_before"], report["repo"]["hash_after"])
        self.assertTrue(report["repo"]["unchanged"])

    def test_initial_and_final_shapes(self) -> None:
        runner, _ = self.make_runner(
            "B1", script=[write_test_item(), finish_item()], config=self.config(agent={"max_iters": 1})
        )
        report = runner.run()
        for block in ("initial", "final"):
            self.assertEqual(set(report[block].keys()), {"iteration", "tests", "coverage", "mutation"})
        self.assertEqual(report["initial"]["iteration"], -1)
        self.assertEqual(report["final"]["iteration"], 0)
        self.assertEqual(report["final"]["mutation"]["killed"], 8)
        self.assertEqual(report["final"]["mutation"]["survivors"], 0)


class ErrorTests(AgentTestBase):
    def test_out_dir_inside_repo_raises_config_error(self) -> None:
        runner, _ = self.make_runner("B0", out_dir=self.repo / "out")
        with self.assertRaises(ConfigError):
            runner.run()
        self.assertFalse((self.repo / "out").exists())

    def test_unknown_condition_raises_config_error(self) -> None:
        with self.assertRaises(ConfigError):
            self.make_runner("X9")

    def test_missing_repo_raises_config_error(self) -> None:
        runner, _ = self.make_runner("B0", repo_path=self.tmp / "nope")
        with self.assertRaises(ConfigError):
            runner.run()

    def test_missing_target_raises_unsupported_target(self) -> None:
        runner, _ = self.make_runner("B0", target="src/main/java/demo/Nope.java")
        with self.assertRaises(UnsupportedTargetError) as ctx:
            runner.run()
        message = str(ctx.exception)
        self.assertIn("Nope.java", message)
        self.assertIn(str(self.repo.resolve()), message)
        self.assertNotIn("testgen-sandbox-", message)

    def test_invalid_config_raises_config_error(self) -> None:
        cfg = self.config(agent={"max_iters": -1})
        with self.assertRaises(ConfigError):
            self.make_runner("B0", config=cfg)

    def test_fake_mode_without_script_is_error_report(self) -> None:
        cfg = self.config(llm={"mode": "fake"})
        runner, _ = self.make_runner("B1", llm=None, config=cfg)
        report = runner.run()
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["stop_reason"], "error")
        self.assertIn("fake_script_path", report["error"])

    def test_backend_is_required(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            AgentRunner(
                repo_path=self.repo,
                target=TARGET,
                condition="B0",
                out_dir=self.out,
                config=self.config(),
                backend=None,
                env={},
            )
        self.assertIn("backend", str(ctx.exception).lower())

    def test_backend_without_test_file_suffix_is_rejected(self) -> None:
        class NoSuffixBackend(FakeBackend):
            test_file_suffix = ""

            def probe(self, repo_dir, target_path):
                probe = super().probe(repo_dir, target_path)
                probe.test_file_suffix = ""
                return probe

        runner = AgentRunner(
            repo_path=self.repo,
            target=TARGET,
            condition="B0",
            out_dir=self.out,
            config=self.config(),
            backend=NoSuffixBackend(),
            env={},
        )
        with self.assertRaises(BackendError) as ctx:
            runner.run()
        self.assertIn("test file suffix", str(ctx.exception))


class PromptTemplateTests(unittest.TestCase):
    def test_system_prompt_lists_the_real_base_tools(self) -> None:
        from testgen_agent.prompts import build_system_prompt
        from testgen_agent.tools import tool_names

        prompt = build_system_prompt(
            "src/main/java/demo/Calc.java",
            "src/test/java/demo/generated",
            "src/test/java",
        )
        base = tool_names("B1")
        self.assertEqual(
            base,
            ["list_files", "search_code", "read_file", "write_test", "run_tests", "get_coverage", "finish"],
        )
        # Every tool documented in the prompt is offered, and every offered base tool is documented.
        mentioned = re.findall(r"^- ([a-z_]+):", prompt, re.MULTILINE)
        self.assertEqual(mentioned, base)
        self.assertNotIn("list_symbols", prompt)
        self.assertNotIn("end your work", prompt)
        self.assertIn(
            "- finish: end the current round and report a short summary (set stop=true to end the run early)",
            prompt,
        )
        # The shared system prompt never mentions mutation tools.
        self.assertNotIn("list_survivors", prompt)
        self.assertNotIn("show_mutant", prompt)
        self.assertIsNone(re.search(r"mutant|mutation|survivor", prompt, re.I))

    def test_system_prompt_is_identical_for_b1_m0_m1(self) -> None:
        from testgen_agent.prompts import SYSTEM_PROMPT_TEMPLATE

        self.assertIsInstance(SYSTEM_PROMPT_TEMPLATE, str)
        rendered = SYSTEM_PROMPT_TEMPLATE.format(
            target_path="T", generated_test_root="G", test_root="R"
        )
        self.assertIn("- list_files:", rendered)
        self.assertIn("- get_coverage:", rendered)


if __name__ == "__main__":
    unittest.main()
