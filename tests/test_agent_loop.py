"""AgentRunner loop tests with a callable FakeLLM and a stub LanguageBackend.

No Java, Maven or network is needed: a tiny temp repository and an in-memory
``LanguageBackend`` subclass drive the whole loop.
"""

from __future__ import annotations

import copy
import json
import re
import sys
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from helpers import (  # noqa: E402
    MUTATION_WORD_RE,
    all_messages_text,
    finish_item,
    get_coverage_item,
    make_callable_fake_llm,
    make_tiny_repo,
    read_json,
    read_jsonl,
    run_tests_item,
    script_item,
    temp_dir,
    tool_call,
    tool_item,
    write_test_item,
    write_text,
)

from testgen_agent.agent import AgentRunner  # noqa: E402
from testgen_agent.backends.base import LanguageBackend, RepoProbe  # noqa: E402
from testgen_agent.config import DEFAULT_CONFIG  # noqa: E402
from testgen_agent.errors import UnsupportedTargetError  # noqa: E402
from testgen_agent.metrics import split_mutants  # noqa: E402
from testgen_agent.models import (  # noqa: E402
    CoverageResult,
    Mutant,
    MutationSummary,
    TestRunResult,
)

GEN_ROOT = "src/test/java/demo/generated"
TARGET = "src/main/java/demo/Calc.java"
EXISTING_REL = "src/test/java/demo/CalcTest.java"

REPORT_KEYS = {
    "schema_version",
    "run_id",
    "created_at",
    "condition",
    "target",
    "status",
    "stop_reason",
    "error",
    "repo",
    "model",
    "prompt",
    "config",
    "budget",
    "mutation_split",
    "tests",
    "rounds",
    "initial",
    "final",
    "metrics",
    "artifacts",
    "is_real_api",
    "uses_holdout",
    "probe",
    "sandbox",
}
ROUND_KEYS = {
    "iteration",
    "tests",
    "coverage",
    "mutation",
    "surviving_mutants",
    "tokens_delta",
    "tokens_cumulative",
    "model_calls",
    "tool_calls",
    "duration_s",
    "generated_test_files",
    "stop_reason",
    "iteration_stop_reason",
}


def default_mutants() -> list[Mutant]:
    return [
        Mutant(id="m-01", file=TARGET, line=3, operator="NegateConditionalsMutator", description="negated conditional", diff_summary="line 3 [NegateConditionalsMutator] negated conditional | source: if (a < b)", status="killed"),
        Mutant(id="m-02", file=TARGET, line=3, operator="ConditionalsBoundaryMutator", description="changed boundary", diff_summary="line 3 [ConditionalsBoundaryMutator] changed boundary | source: if (a < b)", status="survived"),
        Mutant(id="m-03", file=TARGET, line=4, operator="MathMutator", description="replaced addition", diff_summary="line 4 [MathMutator] replaced addition | source: return a + b;", status="survived"),
        Mutant(id="m-04", file=TARGET, line=4, operator="PrimitiveReturnsMutator", description="returns zero", diff_summary="line 4 [PrimitiveReturnsMutator] returns zero | source: return a + b;", status="no_coverage"),
        Mutant(id="m-05", file=TARGET, line=99, operator="MathMutator", description="unmapped line", diff_summary="line 99 [MathMutator] unmapped line | source: (source line not available)", status="survived"),
        Mutant(id="m-06", file=TARGET, line=2, operator="NegateConditionalsMutator", description="negated condition", diff_summary="line 2 [NegateConditionalsMutator] negated condition | source: // header", status="killed"),
        Mutant(id="m-07", file=TARGET, line=2, operator="MathMutator", description="math on header", diff_summary="line 2 [MathMutator] math on header | source: // header", status="survived"),
        Mutant(id="m-08", file=TARGET, line=9, operator="PrimitiveReturnsMutator", description="returns fallback", diff_summary="line 9 [PrimitiveReturnsMutator] returns fallback | source: return 0;", status="no_coverage"),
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
        report_path="target/pit-reports/mutations.xml",
    )


class StubBackend(LanguageBackend):
    """In-memory backend: metrics improve once a generated test file exists."""

    name = "stub"
    language = "java"

    def __init__(self, dynamic: bool = True) -> None:
        self.dynamic = dynamic
        self.probe_calls: list[tuple[str, str]] = []
        self.run_tests_calls: list[str] = []
        self.coverage_calls: list[str] = []
        self.mutation_calls: list[str] = []

    def _improved(self, repo_dir: Any) -> bool:
        if not self.dynamic:
            return False
        gen = Path(repo_dir) / GEN_ROOT
        return gen.is_dir() and any(gen.rglob("*.java"))

    def probe(self, repo_dir, target_path):
        repo = Path(repo_dir)
        rel = str(target_path).replace("\\", "/")
        self.probe_calls.append((str(repo), rel))
        if not (repo / rel).is_file():
            raise UnsupportedTargetError(
                f"target source file not found: {target_path} (repository: {repo_dir})"
            )
        return RepoProbe(
            language="java",
            build_tool="stub",
            build_command=["stub", "build"],
            test_command=["stub", "test"],
            target_path=rel,
            target_class="demo.Calc",
            package="demo",
            test_root="src/test/java",
            generated_test_root=GEN_ROOT,
            test_file_suffix=".java",
            existing_test_files=[EXISTING_REL] if (repo / EXISTING_REL).is_file() else [],
            main_source_files=[TARGET],
            notes="stub backend for loop tests",
        )

    def list_test_files(self, repo_dir):
        root = Path(repo_dir) / "src/test/java"
        if not root.is_dir():
            return []
        return sorted(p.relative_to(repo_dir).as_posix() for p in root.rglob("*.java"))

    def run_tests(self, repo_dir, timeout_s):
        self.run_tests_calls.append(str(repo_dir))
        if self._improved(repo_dir):
            return TestRunResult(ok=True, exit_code=0, total=6, passed=6, duration_s=0.1)
        return TestRunResult(ok=True, exit_code=0, total=2, passed=2, duration_s=0.1)

    def coverage(self, repo_dir, target_path, timeout_s):
        self.coverage_calls.append(str(repo_dir))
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
                covered_lines=[2, 3, 4, 9],
                line_details={
                    2: {"mi": 0, "ci": 2, "mb": 0, "cb": 0},
                    3: {"mi": 0, "ci": 1, "mb": 0, "cb": 1},
                    4: {"mi": 0, "ci": 2, "mb": 0, "cb": 0},
                    9: {"mi": 0, "ci": 2, "mb": 0, "cb": 0},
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
        self.mutation_calls.append(str(repo_dir))
        improved = self._improved(repo_dir)
        mutants: list[Mutant] = []
        for mutant in default_mutants():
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
                    method="add",
                )
            )
        return summary_from(mutants)

    def read_mutation_report(self, repo_dir, target_path):
        return None

    def mutant_detail(self, repo_dir, mutant_id):
        return None

    def read_mutant_status(self, repo_dir, mutant_id):
        return None


class FakeClock:
    """Deterministic monotonic clock: each call advances by ``step``."""

    def __init__(self, start: float = 0.0, step: float = 1.0) -> None:
        self.now = start
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


def sequence_handler(items: list[dict[str, Any]]):
    """Build a FakeLLM callable that returns ``items`` in order."""
    state = {"index": 0}

    def handler(messages, tools):
        if state["index"] >= len(items):
            raise AssertionError("callable script exhausted")
        item = items[state["index"]]
        state["index"] += 1
        return item

    return handler


def write_then_finish_handler(messages, tools):
    """Callable that writes a test at the start of each iteration, then finishes."""
    last = messages[-1]
    if last.get("role") == "user":
        return write_test_item(
            f"{GEN_ROOT}/GeneratedTest.java", "package demo.generated;\nclass GeneratedTest {}\n"
        )
    if last.get("role") == "tool" and last.get("name") == "write_test":
        return finish_item(summary="wrote GeneratedTest")
    return finish_item(summary="nothing else to do")


class LoopTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir(self)
        self.repo = make_tiny_repo(self.tmp)
        self.out = self.tmp / "out"

    def config(self, **sections: Any) -> dict[str, Any]:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        for section, values in sections.items():
            cfg[section].update(values)
        return cfg

    def run_agent(
        self,
        condition: str,
        handler=None,
        *,
        backend: StubBackend | None = None,
        config: dict[str, Any] | None = None,
        out_dir: Path | None = None,
        run_id: str = "loop-test",
        **kwargs: Any,
    ):
        llm = make_callable_fake_llm(handler)
        runner = AgentRunner(
            repo_path=kwargs.pop("repo_path", self.repo),
            target=kwargs.pop("target", TARGET),
            condition=condition,
            out_dir=out_dir or self.out,
            config=config if config is not None else self.config(),
            backend=backend if backend is not None else StubBackend(),
            llm=llm,
            env={},
            run_id=run_id,
            **kwargs,
        )
        return runner, llm


class B0AndTerminationTests(LoopTestBase):
    def test_b0_does_not_call_llm_and_evaluates_original_tests(self) -> None:
        backend = StubBackend()
        runner, llm = self.run_agent("B0", handler=write_then_finish_handler, backend=backend)
        report = runner.run()
        self.assertEqual(llm.requests, [])
        self.assertEqual(report["stop_reason"], "b0_completed")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(report["rounds"][0]["iteration"], 0)
        self.assertEqual(report["rounds"][0]["stop_reason"], "b0_completed")
        self.assertEqual(report["rounds"][0]["model_calls"], 0)
        self.assertEqual(report["rounds"][0]["tool_calls"], 0)
        self.assertEqual(report["budget"]["model_calls"], 0)
        self.assertEqual(report["budget"]["tokens_used"], 0)
        self.assertEqual(report["metrics"]["line_coverage"], 50.0)
        self.assertEqual(report["metrics"]["branch_coverage"], 40.0)
        self.assertEqual(report["metrics"]["mutation_score"], 0.25)  # 2 killed of 8
        self.assertEqual(report["metrics"]["test_total"], 2)
        self.assertEqual(report["model"]["llm_kind"], "none")
        self.assertFalse(report["is_real_api"])
        self.assertEqual(len(backend.run_tests_calls), 1)
        self.assertEqual(len(backend.coverage_calls), 1)
        self.assertEqual(len(backend.mutation_calls), 1)

    def test_max_iters_termination_and_report_fields(self) -> None:
        backend = StubBackend()
        cfg = self.config(agent={"max_iters": 2, "no_improve_limit": 5})
        runner, llm = self.run_agent(
            "B1", handler=write_then_finish_handler, backend=backend, config=cfg
        )
        report = runner.run()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertEqual([r["iteration"] for r in report["rounds"]], [0, 1])
        self.assertEqual([r["model_calls"] for r in report["rounds"]], [2, 2])
        self.assertEqual([r["tool_calls"] for r in report["rounds"]], [2, 2])
        self.assertEqual(len(llm.requests), 4)
        self.assertEqual(report["initial"]["iteration"], -1)
        self.assertEqual(report["final"]["iteration"], 1)
        self.assertEqual(report["initial"]["mutation"]["killed"], 2)
        self.assertEqual(report["rounds"][0]["mutation"]["killed"], 8)
        self.assertEqual(report["rounds"][0]["mutation"]["survivors"], 0)
        self.assertEqual(report["metrics"]["mutation_score"], 1.0)
        self.assertEqual(report["metrics"]["line_coverage"], 100.0)
        self.assertEqual(report["metrics"]["test_total"], 6)
        self.assertEqual(report["budget"]["model_calls"], 4)
        self.assertEqual(report["budget"]["tool_calls"], 4)
        self.assertGreater(report["budget"]["tokens_used"], 0)

        # Report fields and invariants.
        self.assertTrue(REPORT_KEYS <= set(report), REPORT_KEYS - set(report))
        self.assertEqual(report["schema_version"], "f1.0")
        self.assertEqual(report["run_id"], "loop-test")
        self.assertEqual(report["condition"], "B1")
        self.assertEqual(report["target"], TARGET)
        self.assertEqual(report["model"]["llm_kind"], "fake")
        self.assertEqual(report["model"]["model"], "fake")
        self.assertFalse(report["is_real_api"])
        self.assertFalse(report["uses_holdout"])
        self.assertEqual(len(report["prompt"]["hash"]), 64)
        self.assertTrue(report["prompt"]["used"])
        self.assertTrue(report["repo"]["unchanged"])
        self.assertEqual(report["repo"]["hash_before"], report["repo"]["hash_after"])
        self.assertEqual(report["repo"]["changed_paths"], [])
        self.assertEqual(report["repo"]["sandbox_changed_outside_generated"], [])
        self.assertEqual(report["tests"]["visible"], [EXISTING_REL])
        self.assertEqual(report["tests"]["hidden"], [])
        self.assertEqual(report["tests"]["generated"], [f"{GEN_ROOT}/GeneratedTest.java"])
        self.assertEqual(
            report["mutation_split"],
            {"feedback_count": 8, "holdout_count": 0, "holdout_fraction": 0.0, "split_seed": 0, "uses_holdout": False},
        )
        for record in report["rounds"]:
            self.assertTrue(ROUND_KEYS <= set(record), ROUND_KEYS - set(record))
            self.assertEqual(record["iteration_stop_reason"], "finish")
            self.assertEqual(record["generated_test_files"], [f"{GEN_ROOT}/GeneratedTest.java"])
            self.assertIn("tokens_delta", record)
            self.assertIn("tokens_cumulative", record)
            self.assertNotIn("survivors_by_label", record)
            # After the generated test, every mutant is killed -> no survivors.
            self.assertEqual(record["mutation"]["survivors"], 0)
            self.assertEqual(record["surviving_mutants"], [])
        self.assertEqual(report["metrics"]["evaluation_set"], "all")
        self.assertEqual(report["metrics"]["mutation_counts"]["killed"], 8)
        self.assertEqual(report["metrics"]["mutation_counts"]["effective_total"], 8)
        self.assertEqual(report["metrics"]["survivors_by_label"], {})
        self.assertEqual(
            set(report["artifacts"]),
            {"report_json", "report_md", "config", "trace", "tests_patch", "mutation_summary", "prompts", "generated_tests", "hidden_tests"},
        )

        # Artifacts on disk.
        for name in ("report.json", "report.md", "config.json", "trace.jsonl", "tests_patch.diff", "mutation_summary.json", "prompts.json"):
            self.assertTrue((self.out / name).is_file(), name)
        self.assertTrue((self.out / "generated_tests" / "GeneratedTest.java").is_file())
        self.assertTrue((self.out / "hidden_tests").is_dir())
        patch = (self.out / "tests_patch.diff").read_text(encoding="utf-8")
        self.assertIn("--- /dev/null", patch)
        self.assertIn(f"+++ b/{GEN_ROOT}/GeneratedTest.java", patch)
        self.assertIn("+class GeneratedTest", patch)
        # The original repository is untouched (no generated test dir).
        self.assertFalse((self.repo / GEN_ROOT).exists())
        self.assertEqual(read_json(self.out / "report.json")["run_id"], "loop-test")
        # 3 evaluations: initial + one per iteration.
        self.assertEqual(len(backend.run_tests_calls), 3)
        self.assertEqual(len(backend.coverage_calls), 3)
        self.assertEqual(len(backend.mutation_calls), 3)


class BudgetAndStopTests(LoopTestBase):
    def test_token_budget_exhaustion(self) -> None:
        cfg = self.config(agent={"max_iters": 3, "token_budget": 100})
        usage_item = script_item(
            [
                tool_call(
                    "write_test",
                    {"path": f"{GEN_ROOT}/BudgetTest.java", "content": "class BudgetTest {}"},
                )
            ],
            content="Writing BudgetTest",
            usage={"prompt_tokens": 70, "completion_tokens": 40, "total_tokens": 110},
        )
        runner, llm = self.run_agent("B1", handler=sequence_handler([usage_item, finish_item()]), config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "budget_exhausted")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(len(llm.requests), 1)  # the second script item is never requested
        self.assertEqual(report["budget"]["model_calls"], 1)
        self.assertEqual(report["budget"]["tokens_used"], 110)
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(report["rounds"][0]["stop_reason"], "budget_exhausted")
        self.assertEqual(report["rounds"][0]["iteration_stop_reason"], "budget_exhausted")
        self.assertEqual(report["rounds"][0]["tokens_delta"]["total_tokens"], 110)

    def test_zero_token_budget_stops_before_first_iteration(self) -> None:
        cfg = self.config(agent={"max_iters": 3, "token_budget": 0})
        runner, llm = self.run_agent("B1", handler=sequence_handler([finish_item()]), config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "budget_exhausted")
        self.assertEqual(llm.requests, [])
        self.assertEqual(report["rounds"], [])
        self.assertEqual(report["final"]["iteration"], -1)

    def test_timeout_with_fake_clock_before_first_iteration(self) -> None:
        clock = FakeClock(start=0.0, step=5.0)
        cfg = self.config(agent={"max_iters": 3, "timeout_seconds": 3.0})
        runner, llm = self.run_agent(
            "B1", handler=sequence_handler([finish_item()]), config=cfg, clock=clock, sleep=lambda s: None
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "timeout")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(llm.requests, [])
        self.assertEqual(report["rounds"], [])
        self.assertEqual(report["final"]["iteration"], -1)
        self.assertGreaterEqual(report["budget"]["elapsed_s"], 3.0)
        self.assertEqual(report["budget"]["model_calls"], 0)

    def test_timeout_mid_iteration_with_fake_clock(self) -> None:
        clock = FakeClock(start=0.0, step=0.1)

        def handler(messages, tools):
            clock.advance(10.0)  # the model call itself "takes" 10 seconds
            return write_test_item(f"{GEN_ROOT}/SlowTest.java", "class SlowTest {}")

        cfg = self.config(agent={"max_iters": 3, "timeout_seconds": 3.0})
        runner, llm = self.run_agent("B1", handler=handler, config=cfg, clock=clock)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "timeout")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(len(llm.requests), 1)
        self.assertEqual(report["rounds"], [])
        self.assertEqual(report["budget"]["model_calls"], 1)
        self.assertGreaterEqual(report["budget"]["elapsed_s"], 3.0)

    def test_no_progress_stops_early(self) -> None:
        backend = StubBackend(dynamic=False)  # metrics never improve
        cfg = self.config(agent={"max_iters": 4, "no_improve_limit": 2})
        runner, llm = self.run_agent(
            "B1", handler=sequence_handler([finish_item()] * 4), backend=backend, config=cfg
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "no_progress")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertEqual(len(llm.requests), 2)
        self.assertIsNone(report["rounds"][0]["stop_reason"])
        self.assertEqual(report["rounds"][1]["stop_reason"], "no_progress")
        # No generated test -> the same 6 feedback survivors are recorded in every round.
        for record in report["rounds"]:
            self.assertEqual(record["mutation"]["survivors"], 6)
            self.assertEqual(
                [m["id"] for m in record["surviving_mutants"]],
                ["m-02", "m-03", "m-04", "m-05", "m-07", "m-08"],
            )
            for item in record["surviving_mutants"]:
                self.assertEqual(
                    set(item.keys()),
                    {"id", "file", "line", "operator", "status", "description", "diff_summary"},
                )
                self.assertIn(item["status"], ("survived", "no_coverage"))

    def test_no_progress_does_not_override_max_iters_on_last_round(self) -> None:
        backend = StubBackend(dynamic=False)
        cfg = self.config(agent={"max_iters": 2, "no_improve_limit": 2})
        runner, llm = self.run_agent(
            "B1", handler=sequence_handler([finish_item()] * 2), backend=backend, config=cfg
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertIsNone(report["rounds"][1]["stop_reason"])

    def test_agent_stop_via_finish_stop_true(self) -> None:
        def handler(messages, tools):
            last = messages[-1]
            if last.get("role") == "user":
                return write_test_item(f"{GEN_ROOT}/StopTest.java", "class StopTest {}")
            if last.get("role") == "tool" and last.get("name") == "write_test":
                return finish_item(summary="stopping now", stop=True)
            return finish_item()

        cfg = self.config(agent={"max_iters": 5, "no_improve_limit": 0})
        runner, llm = self.run_agent("B1", handler=handler, config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "agent_stop")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(len(llm.requests), 2)
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(report["rounds"][0]["stop_reason"], "agent_stop")
        self.assertEqual(report["rounds"][0]["iteration_stop_reason"], "agent_stop")
        self.assertEqual(report["final"]["iteration"], 0)

    def test_max_model_calls_total(self) -> None:
        counter = {"n": 0}

        def handler(messages, tools):
            counter["n"] += 1
            return write_test_item(f"{GEN_ROOT}/Many{counter['n']}.java", f"class Many{counter['n']} {{}}")

        cfg = self.config(agent={"max_iters": 3, "max_model_calls_total": 2, "no_improve_limit": 5})
        runner, llm = self.run_agent("B1", handler=handler, config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "model_call_limit")
        self.assertEqual(report["budget"]["model_calls"], 2)
        self.assertEqual(len(llm.requests), 2)
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(report["rounds"][0]["model_calls"], 2)
        self.assertEqual(report["rounds"][0]["iteration_stop_reason"], "model_call_limit")
        self.assertEqual(report["rounds"][0]["stop_reason"], "model_call_limit")

    def test_max_model_calls_per_iter(self) -> None:
        counter = {"n": 0}

        def handler(messages, tools):
            counter["n"] += 1
            return write_test_item(f"{GEN_ROOT}/Iter{counter['n']}.java", f"class Iter{counter['n']} {{}}")

        cfg = self.config(agent={"max_iters": 2, "max_model_calls_per_iter": 1, "no_improve_limit": 5})
        runner, llm = self.run_agent("B1", handler=handler, config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(llm.requests), 2)
        self.assertEqual(len(report["rounds"]), 2)
        for record in report["rounds"]:
            self.assertEqual(record["iteration_stop_reason"], "max_model_calls_per_iter")
            self.assertEqual(record["model_calls"], 1)


class TraceTests(LoopTestBase):
    def test_trace_jsonl_written_with_expected_events(self) -> None:
        cfg = self.config(agent={"max_iters": 1})
        runner, _ = self.run_agent(
            "B1", handler=write_then_finish_handler, config=cfg, run_id="trace-test"
        )
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        trace_path = self.out / "trace.jsonl"
        self.assertTrue(trace_path.is_file())
        records = read_jsonl(trace_path)
        self.assertGreater(len(records), 5)
        for record in records:
            self.assertEqual(set(["ts", "run_id", "event"]) - set(record), set())
            self.assertEqual(record["run_id"], "trace-test")
            parsed = datetime.fromisoformat(record["ts"])
            self.assertIsNotNone(parsed.tzinfo)
            self.assertEqual(parsed.utcoffset().total_seconds(), 0.0)
        events = [r["event"] for r in records]
        self.assertEqual(events[0], "run_start")
        self.assertEqual(events[-2:], ["stop", "run_end"])
        for expected in ("iteration_start", "model_call", "tool_call", "round_end"):
            self.assertIn(expected, events)
        run_start = records[0]
        self.assertEqual(run_start["condition"], "B1")
        self.assertEqual(run_start["llm_kind"], "fake")
        self.assertEqual(run_start["model"], "fake")
        model_calls = [r for r in records if r["event"] == "model_call"]
        self.assertEqual(len(model_calls), 2)
        for call in model_calls:
            self.assertIn("usage", call)
            self.assertGreater(call["usage"]["total_tokens"], 0)
        tool_calls = [r for r in records if r["event"] == "tool_call"]
        self.assertEqual([t["name"] for t in tool_calls], ["write_test", "finish"])
        self.assertTrue(all(t["ok"] for t in tool_calls))
        round_end = [r for r in records if r["event"] == "round_end"]
        self.assertEqual(len(round_end), 1)
        self.assertEqual(round_end[0]["iteration"], 0)
        self.assertIsNone(round_end[0]["stop_reason"])  # the run ended by max_iters, not early
        self.assertEqual(round_end[0]["iteration_stop_reason"], "finish")
        self.assertEqual(round_end[0]["mutation"]["killed"], 8)
        self.assertEqual(round_end[0]["survivors_detail_count"], 0)
        self.assertEqual(round_end[0]["survivors_detail"], [])
        stop = records[-2]
        self.assertEqual(stop["stop_reason"], "max_iters")
        self.assertEqual(stop["status"], "ok")
        run_end = records[-1]
        self.assertEqual(run_end["rounds"], 1)
        self.assertEqual(run_end["model_calls"], 2)
        self.assertEqual(run_end["tool_calls"], 2)


class FeedbackConditionTests(LoopTestBase):
    def test_b1_feedback_contains_no_mutation_words(self) -> None:
        script = [
            write_test_item(f"{GEN_ROOT}/GeneratedTest.java", "class GeneratedTest {}"),
            run_tests_item(),
            get_coverage_item(),
            finish_item(),
        ]
        cfg = self.config(agent={"max_iters": 1})
        runner, llm = self.run_agent("B1", handler=sequence_handler(script), config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(llm.requests), 4)
        blob = all_messages_text(llm)
        self.assertIsNone(MUTATION_WORD_RE.search(blob), MUTATION_WORD_RE.findall(blob)[:5])
        for request in llm.requests:
            names = [t["function"]["name"] for t in (request["tools"] or [])]
            self.assertEqual(
                names,
                ["list_files", "search_code", "read_file", "write_test", "run_tests", "get_coverage", "finish"],
            )
            self.assertNotIn("list_survivors", names)
            self.assertNotIn("show_mutant", names)
        prompts = read_json(self.out / "prompts.json")
        self.assertIsNone(MUTATION_WORD_RE.search(prompts["system_prompt"]))
        self.assertEqual(len(prompts["feedback"]), 1)
        feedback = prompts["feedback"][0]["text"]
        self.assertIsNone(MUTATION_WORD_RE.search(feedback))
        self.assertIn("### Test results", feedback)
        self.assertIn("### Coverage", feedback)
        self.assertIn("Line coverage: 50.0%", feedback)
        self.assertIn("Tests: total=2, passed=2, failed=0, errors=0, skipped=0", feedback)
        self.assertNotIn("### Surviving mutants", feedback)
        self.assertNotIn("Label legend", feedback)
        # The first user message sent to the model is the same feedback text.
        self.assertEqual(llm.requests[0]["messages"][1]["content"], feedback)
        # Mutation data is still evaluated and recorded in the report (not in feedback).
        self.assertEqual(report["rounds"][0]["mutation"]["killed"], 8)
        self.assertNotIn("survivors_by_label", report["rounds"][0])
        self.assertEqual(report["metrics"]["survivors_by_label"], {})
        # Tool results sent to the model carry no mutation words either. The last
        # request contains the results of the first three tool calls; the finish
        # result is never sent back because the iteration ends on finish.
        tool_msgs = [
            m for m in llm.requests[-1]["messages"] if m.get("role") == "tool"
        ]
        self.assertEqual(len(tool_msgs), 3)
        self.assertEqual(
            [m["name"] for m in tool_msgs], ["write_test", "run_tests", "get_coverage"]
        )
        for msg in tool_msgs:
            self.assertIsNone(MUTATION_WORD_RE.search(msg["content"]), msg["name"])

    def test_m0_feedback_contains_survivors_without_labels(self) -> None:
        script = [
            tool_item("list_survivors"),
            tool_item("show_mutant", {"mutant_id": "m-02"}),
            finish_item(),
        ]
        cfg = self.config(agent={"max_iters": 1})
        runner, llm = self.run_agent("M0", handler=sequence_handler(script), config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        prompts = read_json(self.out / "prompts.json")
        feedback = prompts["feedback"][0]["text"]
        self.assertIn("### Surviving mutants", feedback)
        self.assertIn("Feedback-set mutants: 8 (total mutants: 8); surviving in the feedback set: 6", feedback)
        for mid in ("m-02", "m-03", "m-04", "m-05", "m-07", "m-08"):
            self.assertIn(f"id={mid}", feedback)
        self.assertIn("operator=ConditionalsBoundaryMutator", feedback)
        self.assertIn("description=changed boundary", feedback)
        self.assertIn("diff=line 3 [ConditionalsBoundaryMutator] changed boundary", feedback)
        self.assertNotIn("id=m-01", feedback)
        self.assertNotIn("label=", feedback)
        self.assertNotIn("Label legend", feedback)
        for word in ("EXECUTED_NOT_DETECTED", "UNCOVERED", "UNKNOWN"):
            self.assertNotIn(word, feedback)

        tool_names = [t["function"]["name"] for t in llm.requests[0]["tools"]]
        self.assertIn("list_survivors", tool_names)
        self.assertIn("show_mutant", tool_names)
        self.assertEqual(tool_names[-1], "finish")

        list_msg = llm.requests[1]["messages"][-1]
        self.assertEqual(list_msg["role"], "tool")
        self.assertEqual(list_msg["name"], "list_survivors")
        payload = json.loads(list_msg["content"])
        self.assertTrue(payload["ok"])
        survivors = payload["data"]["survivors"]
        # Sorted by (file, line, id): line 2, 3, 4, 4, 9, 99.
        self.assertEqual(
            [s["id"] for s in survivors], ["m-07", "m-02", "m-03", "m-04", "m-08", "m-05"]
        )
        for item in survivors:
            self.assertEqual(
                set(item), {"id", "file", "line", "operator", "description", "diff_summary"}
            )
            self.assertNotIn("label", item)
            self.assertNotIn("evidence", item)
        self.assertNotIn("labels_summary", payload["data"])
        self.assertEqual(payload["data"]["count"], 6)
        self.assertEqual(payload["data"]["feedback_total"], 8)
        self.assertEqual(payload["data"]["total_mutants"], 8)

        show_msg = llm.requests[2]["messages"][-1]
        self.assertEqual(show_msg["name"], "show_mutant")
        show_payload = json.loads(show_msg["content"])
        self.assertTrue(show_payload["ok"])
        self.assertEqual(show_payload["data"]["id"], "m-02")
        self.assertEqual(show_payload["data"]["status"], "survived")
        self.assertNotIn("label", show_payload["data"])
        self.assertNotIn("evidence", show_payload["data"])

        self.assertNotIn("survivors_by_label", report["rounds"][0])
        self.assertEqual(report["metrics"]["survivors_by_label"], {})
        ms = read_json(self.out / "mutation_summary.json")
        for mutant in ms["mutants"]:
            self.assertNotIn("label", mutant)
            self.assertNotIn("evidence", mutant)
        self.assertNotIn("labels_summary", ms)

    def test_m1_feedback_contains_labels_and_caveat(self) -> None:
        script = [tool_item("list_survivors"), finish_item()]
        cfg = self.config(agent={"max_iters": 1})
        runner, llm = self.run_agent("M1", handler=sequence_handler(script), config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        prompts = read_json(self.out / "prompts.json")
        feedback = prompts["feedback"][0]["text"]
        self.assertIn("Label summary: UNCOVERED=3, EXECUTED_NOT_DETECTED=2, UNKNOWN=1", feedback)
        self.assertIn("id=m-02 | file=", feedback)
        self.assertIn("label=EXECUTED_NOT_DETECTED", feedback)
        self.assertIn("label=UNCOVERED", feedback)
        self.assertIn("label=UNKNOWN", feedback)
        self.assertIn("Label legend:", feedback)
        self.assertIn(
            "EXECUTED_NOT_DETECTED = the mutated line was executed but the mutant survived", feedback
        )
        self.assertIn("does not by itself show that assertions are weak", feedback)
        self.assertIn("the mutant may be equivalent", feedback)
        self.assertNotIn("weak assertions", feedback.lower())
        self.assertNotIn("断言不足", feedback)

        expected_labels = {"UNCOVERED": 3, "EXECUTED_NOT_DETECTED": 2, "UNKNOWN": 1}
        self.assertEqual(report["rounds"][0]["survivors_by_label"], expected_labels)
        self.assertEqual(report["metrics"]["survivors_by_label"], expected_labels)

        list_payload = json.loads(llm.requests[1]["messages"][-1]["content"])
        self.assertTrue(list_payload["ok"])
        by_id = {s["id"]: s for s in list_payload["data"]["survivors"]}
        self.assertEqual(
            {mid: s["label"] for mid, s in by_id.items()},
            {
                "m-02": "EXECUTED_NOT_DETECTED",
                "m-03": "UNCOVERED",
                "m-04": "UNCOVERED",
                "m-05": "UNKNOWN",
                "m-07": "EXECUTED_NOT_DETECTED",
                "m-08": "UNCOVERED",
            },
        )
        self.assertEqual(by_id["m-02"]["evidence"]["reason"], "jacoco_line_details")
        self.assertEqual(by_id["m-02"]["evidence"]["jacoco"]["ci"], 1)
        self.assertEqual(by_id["m-03"]["evidence"]["reason"], "jacoco_line_details")
        self.assertEqual(by_id["m-04"]["evidence"]["reason"], "pit_status")
        self.assertEqual(by_id["m-05"]["evidence"]["reason"], "line_not_in_coverage_report")
        self.assertEqual(by_id["m-07"]["evidence"]["jacoco"]["ci"], 2)
        self.assertEqual(by_id["m-08"]["evidence"]["reason"], "pit_status")
        self.assertEqual(list_payload["data"]["labels_summary"], expected_labels)

        ms = read_json(self.out / "mutation_summary.json")
        labelled = {m["id"]: m for m in ms["mutants"] if "label" in m}
        self.assertEqual(
            set(labelled), {"m-02", "m-03", "m-04", "m-05", "m-07", "m-08"}
        )
        self.assertEqual(labelled["m-02"]["label"], "EXECUTED_NOT_DETECTED")
        self.assertEqual(labelled["m-05"]["label"], "UNKNOWN")
        self.assertEqual(labelled["m-05"]["evidence"]["reason"], "line_not_in_coverage_report")
        self.assertEqual(ms["labels_summary"], expected_labels)
        for mutant in ms["mutants"]:
            if mutant["id"] in ("m-01", "m-06"):
                self.assertNotIn("label", mutant)

    def test_holdout_mutants_never_appear_in_feedback(self) -> None:
        feedback_ids, holdout_ids = split_mutants(default_mutants(), 0.5, 7)
        self.assertTrue(feedback_ids)
        self.assertTrue(holdout_ids)
        self.assertEqual(
            feedback_ids, ["m-03", "m-05", "m-06"]
        )  # deterministic split for seed 7
        self.assertEqual(holdout_ids, ["m-01", "m-02", "m-04", "m-07", "m-08"])

        script = [
            tool_item("show_mutant", {"mutant_id": holdout_ids[0]}),
            tool_item("list_survivors"),
            finish_item(),
        ]
        cfg = self.config(
            agent={"max_iters": 1}, evaluation={"holdout_fraction": 0.5, "split_seed": 7}
        )
        runner, llm = self.run_agent("M1", handler=sequence_handler(script), config=cfg)
        report = runner.run()
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertTrue(report["uses_holdout"])
        self.assertEqual(report["mutation_split"]["feedback_count"], 3)
        self.assertEqual(report["mutation_split"]["holdout_count"], 5)
        self.assertEqual(report["mutation_split"]["holdout_fraction"], 0.5)
        self.assertEqual(report["mutation_split"]["split_seed"], 7)
        self.assertEqual(report["metrics"]["evaluation_set"], "holdout")

        prompts = read_json(self.out / "prompts.json")
        feedback = prompts["feedback"][0]["text"]
        first_user = llm.requests[0]["messages"][1]["content"]
        self.assertEqual(first_user, feedback)
        for mid in holdout_ids:
            self.assertNotIn(f"id={mid}", feedback)
            self.assertNotIn(f"id={mid}", first_user)
        # Feedback survivors are m-03 (UNCOVERED) and m-05 (UNKNOWN); m-06 is killed.
        self.assertIn("id=m-03", feedback)
        self.assertIn("id=m-05", feedback)
        self.assertIn("Feedback-set mutants: 3 (total mutants: 8); surviving in the feedback set: 2", feedback)
        self.assertIn("Label summary: UNCOVERED=1, EXECUTED_NOT_DETECTED=0, UNKNOWN=1", feedback)

        show_payload = json.loads(llm.requests[1]["messages"][-1]["content"])
        self.assertFalse(show_payload["ok"])
        self.assertIn("not found in feedback set", show_payload["summary"])
        self.assertIsNone(show_payload["data"])

        list_payload = json.loads(llm.requests[2]["messages"][-1]["content"])
        self.assertTrue(list_payload["ok"])
        shown_ids = {s["id"] for s in list_payload["data"]["survivors"]}
        self.assertEqual(shown_ids, {"m-03", "m-05"})
        self.assertFalse(shown_ids & set(holdout_ids))
        self.assertTrue(shown_ids <= set(feedback_ids))
        self.assertEqual(list_payload["data"]["feedback_total"], 3)
        self.assertEqual(list_payload["data"]["total_mutants"], 8)

        ms = read_json(self.out / "mutation_summary.json")
        holdout_mutants = [m for m in ms["mutants"] if m["split"] == "holdout"]
        self.assertEqual({m["id"] for m in holdout_mutants}, set(holdout_ids))
        for mutant in holdout_mutants:
            self.assertNotIn("label", mutant)
            self.assertNotIn("evidence", mutant)
        feedback_labelled = [m for m in ms["mutants"] if m["split"] == "feedback" and "label" in m]
        self.assertEqual({m["id"] for m in feedback_labelled}, {"m-03", "m-05"})

        # The evaluated metric is the holdout score: 1 killed (m-01) of 5 holdout mutants.
        self.assertAlmostEqual(report["metrics"]["mutation_score"], 1 / 5)
        self.assertAlmostEqual(report["metrics"]["mutation_score_holdout"], 1 / 5)
        self.assertEqual(report["metrics"]["mutation_counts"]["total"], 5)
        self.assertEqual(report["metrics"]["mutation_counts"]["killed"], 1)
        self.assertEqual(report["metrics"]["mutation_counts_all"]["total"], 8)
        # Feedback score is computed on the feedback split only: m-06 killed of 3.
        self.assertAlmostEqual(report["metrics"]["mutation_score_feedback"], 1 / 3)


class SandboxSafetyTests(LoopTestBase):
    def test_agent_cannot_write_outside_generated_test_root(self) -> None:
        escaped_tmp = Path("/tmp/testgen-evil-loop-test.java")
        if escaped_tmp.exists():
            escaped_tmp.unlink()
        script = [
            tool_item("write_test", {"path": TARGET, "content": "hacked"}),
            tool_item("write_test", {"path": f"{GEN_ROOT}/../Evil.java", "content": "x"}),
            tool_item("write_test", {"path": str(escaped_tmp), "content": "x"}),
            tool_item("write_test", {"path": EXISTING_REL, "content": "x"}),
            finish_item(),
        ]
        cfg = self.config(agent={"max_iters": 1})
        runner, llm = self.run_agent("B1", handler=sequence_handler(script), config=cfg)
        report = runner.run()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertTrue(report["repo"]["unchanged"])
        self.assertEqual(report["repo"]["changed_paths"], [])
        self.assertEqual(report["repo"]["sandbox_changed_outside_generated"], [])
        self.assertEqual(report["tests"]["generated"], [])
        self.assertEqual((self.out / "tests_patch.diff").read_text(encoding="utf-8"), "")

        tool_results = [
            json.loads(m["content"])
            for m in llm.requests[-1]["messages"]
            if m.get("role") == "tool"
        ]
        self.assertEqual(len(tool_results), 4)
        self.assertTrue(all(not r["ok"] for r in tool_results))
        self.assertIn("outside the allowed write dirs", tool_results[0]["summary"])
        self.assertIn("..", tool_results[1]["summary"])
        self.assertIn("must be relative", tool_results[2]["summary"])
        self.assertIn("outside the allowed write dirs", tool_results[3]["summary"])
        # Nothing in the repository or outside it was modified.
        self.assertEqual(
            (self.repo / TARGET).read_text(encoding="utf-8"),
            "package demo;\n\nclass Calc {\n    int add(int a, int b) {\n        return a + b;\n    }\n}\n",
        )
        self.assertEqual(
            (self.repo / EXISTING_REL).read_text(encoding="utf-8"),
            "package demo;\nclass CalcTest {}\n",
        )
        self.assertFalse(escaped_tmp.exists())


class FakeUsageTests(unittest.TestCase):
    def test_default_usage_is_fixed_per_call_and_independent_of_messages(self) -> None:
        from testgen_agent.llm import FakeLLM
        from testgen_agent.models import LLMUsage

        llm = FakeLLM(
            [
                {"content": "no tool calls"},
                {
                    "content": "one tool call",
                    "tool_calls": [{"name": "finish", "arguments": {"summary": "s"}}],
                },
                {
                    "content": "two tool calls",
                    "tool_calls": [
                        {"name": "list_files", "arguments": {}},
                        {"name": "read_file", "arguments": {"path": "a"}},
                    ],
                },
                {
                    "content": "explicit",
                    "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
                },
                {
                    "content": "explicit without total",
                    "tool_calls": [{"name": "finish", "arguments": {}}],
                    "usage": {"prompt_tokens": 4, "completion_tokens": 6},
                },
            ]
        )
        first = llm.chat([{"role": "user", "content": "short"}])
        second = llm.chat(
            [{"role": "user", "content": "a much longer message " * 500}],
            tools=[{"type": "function", "function": {"name": "finish", "description": "x" * 1000}}],
        )
        third = llm.chat([{"role": "user", "content": "x"}])
        fourth = llm.chat([{"role": "user", "content": "y"}])
        fifth = llm.chat([])
        self.assertEqual(first.usage, LLMUsage(1000, 10, 1010))
        self.assertEqual(second.usage, LLMUsage(1000, 30, 1030))
        self.assertEqual(third.usage, LLMUsage(1000, 50, 1050))
        # An explicit script "usage" still overrides the deterministic default.
        self.assertEqual(fourth.usage, LLMUsage(7, 3, 10))
        self.assertEqual(fifth.usage, LLMUsage(4, 6, 10))


class FakeRunDeterminismTests(LoopTestBase):
    def test_identical_fake_b1_runs_have_identical_tokens_used(self) -> None:
        cfg = self.config(agent={"max_iters": 2, "no_improve_limit": 5})
        reports = []
        for index in range(2):
            runner, _ = self.run_agent(
                "B1",
                handler=write_then_finish_handler,
                config=cfg,
                out_dir=self.tmp / f"out-{index}",
                run_id=f"det-{index}",
            )
            reports.append(runner.run())
        self.assertEqual(
            reports[0]["budget"]["tokens_used"], reports[1]["budget"]["tokens_used"]
        )
        # 4 model calls in total, each with one tool call -> 4 * (1000 + 30).
        self.assertEqual(reports[0]["budget"]["tokens_used"], 4 * 1030)
        self.assertEqual(
            [r["tokens_delta"]["total_tokens"] for r in reports[0]["rounds"]],
            [r["tokens_delta"]["total_tokens"] for r in reports[1]["rounds"]],
        )
        self.assertEqual(reports[0]["rounds"][0]["tokens_delta"]["total_tokens"], 2 * 1030)


class FakeScriptLoadingTests(LoopTestBase):
    def test_load_fake_script_errors_raise_config_error(self) -> None:
        from testgen_agent.errors import ConfigError
        from testgen_agent.llm import load_fake_script

        with self.assertRaises(ConfigError):
            load_fake_script(self.tmp / "missing.json")
        bad_json = write_text(self.tmp / "bad.json", "{not json")
        with self.assertRaises(ConfigError):
            load_fake_script(bad_json)
        not_list = write_text(self.tmp / "object.json", '{"content": "hi"}')
        with self.assertRaises(ConfigError):
            load_fake_script(not_list)
        not_objects = write_text(self.tmp / "numbers.json", "[1, 2]")
        with self.assertRaises(ConfigError):
            load_fake_script(not_objects)
        # Regression: a non-UTF-8 script raises ConfigError, not UnicodeDecodeError.
        binary = self.tmp / "binary.json"
        binary.write_bytes(b"\xff\xfe not utf-8")
        with self.assertRaises(ConfigError):
            load_fake_script(binary)
        ok = write_text(self.tmp / "ok.json", '[{"content": "hi"}]')
        self.assertEqual(load_fake_script(ok), [{"content": "hi"}])


if __name__ == "__main__":
    unittest.main()
