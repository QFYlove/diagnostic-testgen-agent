"""Slow end-to-end integration tests on examples/toy-java with the fake LLM.

Needs Java 17+ and Maven (skipped otherwise). Runs the real AgentRunner with
real Maven / JaCoCo / PIT inside a temporary sandbox copy; the original toy
repository is never modified (verified by hashing the source tree).
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from helpers import (  # noqa: E402
    FAKE_SCRIPT,
    FAKE_SCRIPT_M1,
    MUTATION_WORD_RE,
    ROOT,
    TOY_GENERATED_ROOT,
    TOY_REPO,
    TOY_TARGET,
    all_messages_text,
    java_mvn_available,
    java_mvn_skip_reason,
    read_json,
    read_jsonl,
)

from testgen_agent.agent import AgentRunner  # noqa: E402
from testgen_agent.backends import get_backend  # noqa: E402
from testgen_agent.config import load_config  # noqa: E402
from testgen_agent.llm import FakeLLM, load_fake_script  # noqa: E402
from testgen_agent.sandbox import hash_tree, tree_digest  # noqa: E402

TARGET = TOY_TARGET
GEN_ROOT = TOY_GENERATED_ROOT
VISIBLE_TEST = "src/test/java/com/example/toy/PriceCalculatorTest.java"
REFERENCE_TEST = "src/test/java/com/example/toy/reference/PriceCalculatorReferenceTest.java"
BOUNDARY_TEST = f"{GEN_ROOT}/PriceCalculatorBoundaryTest.java"
EDGE_TEST = f"{GEN_ROOT}/PriceCalculatorEdgeTest.java"

ARTIFACT_FILES = (
    "report.json",
    "report.md",
    "config.json",
    "trace.jsonl",
    "tests_patch.diff",
    "mutation_summary.json",
    "prompts.json",
)


def no_llm_handler(messages, tools):
    raise AssertionError("B0 must never call the LLM")


@unittest.skipUnless(java_mvn_available(), java_mvn_skip_reason())
class ToyJavaFakeLlmIntegrationTests(unittest.TestCase):
    """B0 / B1 / M0 / M1 on the toy Java repo, one real run per condition."""

    maxDiff = None
    _cache: dict[str, SimpleNamespace] = {}

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="testgen-integration-")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name).resolve()
        cls.repo_hash_before = tree_digest(hash_tree(TOY_REPO))
        cls._cache = {}

    # -- run helpers --------------------------------------------------------

    @classmethod
    def _config(cls) -> dict:
        cfg = load_config(project_root=ROOT)
        cfg["llm"]["mode"] = "fake"
        cfg["agent"]["max_iters"] = 2
        cfg["agent"]["no_improve_limit"] = 5
        return cfg

    @classmethod
    def get_result(cls, condition: str) -> SimpleNamespace:
        if condition not in cls._cache:
            cls._cache[condition] = cls._run_condition(condition)
        return cls._cache[condition]

    @classmethod
    def _run_condition(cls, condition: str) -> SimpleNamespace:
        out_dir = cls.tmp / f"run-{condition.lower()}"
        if condition == "B0":
            llm = FakeLLM(no_llm_handler)
        elif condition == "M1":
            llm = FakeLLM(load_fake_script(FAKE_SCRIPT_M1))
        else:
            llm = FakeLLM(load_fake_script(FAKE_SCRIPT))
        runner = AgentRunner(
            repo_path=TOY_REPO,
            target=TARGET,
            condition=condition,
            out_dir=out_dir,
            config=cls._config(),
            backend=get_backend("java"),
            llm=llm,
            env={},
            run_id=f"integration-{condition.lower()}",
        )
        report = runner.run()
        return SimpleNamespace(report=report, llm=llm, out_dir=out_dir)

    def assert_artifacts_and_repo(self, result: SimpleNamespace) -> None:
        report, out_dir = result.report, result.out_dir
        self.assertEqual(report["status"], "ok", report.get("error"))
        for name in ARTIFACT_FILES:
            self.assertTrue((out_dir / name).is_file(), name)
        self.assertTrue((out_dir / "generated_tests").is_dir())
        self.assertTrue((out_dir / "hidden_tests").is_dir())
        # The original toy repository is byte-for-byte unchanged.
        self.assertTrue(report["repo"]["unchanged"])
        self.assertEqual(report["repo"]["changed_paths"], [])
        self.assertEqual(report["repo"]["hash_before"], report["repo"]["hash_after"])
        self.assertEqual(report["repo"]["hash_before"], self.repo_hash_before)
        self.assertEqual(report["repo"]["sandbox_changed_outside_generated"], [])
        # Trace was written with start/stop/run_end events.
        records = read_jsonl(out_dir / "trace.jsonl")
        events = [r["event"] for r in records]
        self.assertEqual(events[0], "run_start")
        self.assertEqual(events[-2:], ["stop", "run_end"])
        self.assertIn("round_end", events)
        # config.json never contains an api_key field.
        cfg_json = read_json(out_dir / "config.json")
        self.assertNotIn("api_key", json.dumps(cfg_json["config"]))
        self.assertEqual(cfg_json["run_id"], f"integration-{report['condition'].lower()}")

    # -- B0 -----------------------------------------------------------------

    def test_b0_no_llm_and_original_tests_only(self) -> None:
        result = self.get_result("B0")
        report, llm = result.report, result.llm
        self.assertEqual(llm.requests, [])  # no LLM call at all
        self.assertEqual(report["condition"], "B0")
        self.assertEqual(report["stop_reason"], "b0_completed")
        self.assertEqual(report["model"]["llm_kind"], "none")
        self.assertEqual(report["budget"]["model_calls"], 0)
        self.assertEqual(report["budget"]["tokens_used"], 0)
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(report["rounds"][0]["stop_reason"], "b0_completed")
        self.assertEqual(report["rounds"][0]["model_calls"], 0)

        # Original G0 tests only: structural 3-test baseline, partial coverage and
        # a partial mutation score (no golden metric literals).
        # Both original test files are listed as visible (no hidden globs are set);
        # the pom excludes the reference test from the default Maven run.
        self.assertEqual(report["tests"]["visible"], [VISIBLE_TEST, REFERENCE_TEST])
        self.assertEqual(report["tests"]["generated"], [])
        self.assertEqual(report["metrics"]["test_total"], 3)
        self.assertEqual(report["metrics"]["test_passed"], 3)
        line_cov = report["metrics"]["line_coverage"]
        branch_cov = report["metrics"]["branch_coverage"]
        self.assertGreater(line_cov, 0.0)
        self.assertLess(line_cov, 100.0)
        self.assertGreater(branch_cov, 0.0)
        self.assertLess(branch_cov, 100.0)
        counts = report["metrics"]["mutation_counts"]
        self.assertGreater(counts["total"], 0)
        self.assertGreater(counts["killed"], 0)
        self.assertGreater(counts["survived"], 0)
        self.assertGreater(counts["no_coverage"], 0)
        self.assertEqual(counts["timeout"], 0)
        self.assertEqual(counts["other"], 0)
        self.assertEqual(
            counts["killed"] + counts["survived"] + counts["no_coverage"] + counts["timeout"] + counts["other"],
            counts["total"],
        )
        self.assertEqual(counts["effective_total"], counts["total"])
        score = report["metrics"]["mutation_score"]
        self.assertGreater(score, 0.0)
        self.assertLess(score, 1.0)
        self.assertAlmostEqual(score, counts["killed"] / counts["effective_total"])
        # Per-round surviving mutants are recorded for B0 as well.
        b0_record = report["rounds"][0]
        self.assertEqual(b0_record["mutation"]["survivors"], counts["survived"] + counts["no_coverage"])
        self.assertEqual(len(b0_record["surviving_mutants"]), counts["survived"] + counts["no_coverage"])
        self.assertEqual(
            {m["id"] for m in b0_record["surviving_mutants"]},
            {m["id"] for m in json.loads((result.out_dir / "mutation_summary.json").read_text(encoding="utf-8"))["mutants"] if m["status"] in ("survived", "no_coverage")},
        )
        for item in b0_record["surviving_mutants"]:
            self.assertEqual(
                set(item.keys()),
                {"id", "file", "line", "operator", "status", "description", "diff_summary"},
            )
            self.assertIn(item["status"], ("survived", "no_coverage"))

        # No generated tests -> generated_tests/ is empty and the patch is empty.
        self.assertEqual(list((result.out_dir / "generated_tests").iterdir()), [])
        self.assertEqual((result.out_dir / "tests_patch.diff").read_text(encoding="utf-8"), "")
        self.assert_artifacts_and_repo(result)

    # -- B1 -----------------------------------------------------------------

    def test_b1_two_rounds_feedback_clean_and_patch_written(self) -> None:
        result = self.get_result("B1")
        report, llm, out_dir = result.report, result.llm, result.out_dir
        self.assertEqual(report["condition"], "B1")
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertEqual(report["budget"]["model_calls"], 6)  # 3 per iteration
        self.assertGreater(report["budget"]["tokens_used"], 0)
        self.assertEqual(report["tests"]["generated"], [BOUNDARY_TEST, EDGE_TEST])

        # "saw survivors -> wrote tests -> re-evaluated" with killed count increasing.
        initial = report["initial"]
        initial_killed = initial["mutation"]["killed"]
        initial_survivors = initial["mutation"]["survivors"] + initial["mutation"]["no_coverage"]
        round0 = report["rounds"][0]
        round1 = report["rounds"][1]
        self.assertGreater(initial_survivors, 0)
        self.assertIn(BOUNDARY_TEST, round0["generated_test_files"])
        self.assertGreater(round0["mutation"]["killed"], initial_killed)
        self.assertLess(round0["mutation"]["survivors"], initial["mutation"]["survivors"])
        # The test suite grows after every round (structural, not a golden count).
        self.assertGreater(round0["tests"]["total"], initial["tests"]["total"])
        self.assertGreater(round1["tests"]["total"], round0["tests"]["total"])
        self.assertEqual(round1["tests"]["passed"], round1["tests"]["total"])
        # Killed mutants never decrease; surviving mutants are recorded per round.
        self.assertGreaterEqual(round1["mutation"]["killed"], round0["mutation"]["killed"])
        for record in report["rounds"]:
            mutation = record["mutation"]
            survivors_total = mutation["survived"] + mutation["no_coverage"]
            self.assertEqual(mutation["survivors"], survivors_total)
            self.assertEqual(len(record["surviving_mutants"]), survivors_total)
            for item in record["surviving_mutants"]:
                self.assertEqual(
                    set(item.keys()),
                    {"id", "file", "line", "operator", "status", "description", "diff_summary"},
                )
                self.assertNotIn("label", item)
        self.assertEqual(report["final"]["iteration"], 1)

        # B1: no mutation wording anywhere the model could see.
        blob = all_messages_text(llm)
        self.assertIsNone(MUTATION_WORD_RE.search(blob), MUTATION_WORD_RE.findall(blob)[:5])
        for request in llm.requests:
            names = [t["function"]["name"] for t in (request["tools"] or [])]
            self.assertNotIn("list_survivors", names)
            self.assertNotIn("show_mutant", names)
            self.assertEqual(names[-1], "finish")
        prompts = read_json(out_dir / "prompts.json")
        self.assertIsNone(MUTATION_WORD_RE.search(prompts["system_prompt"]))
        self.assertEqual(len(prompts["feedback"]), 2)
        for entry in prompts["feedback"]:
            self.assertIsNone(MUTATION_WORD_RE.search(entry["text"]), entry["text"])
            self.assertIn("### Test results", entry["text"])
            self.assertIn("### Coverage", entry["text"])
        self.assertNotIn("survivors_by_label", report["rounds"][0])
        self.assertEqual(report["metrics"]["survivors_by_label"], {})

        patch = (out_dir / "tests_patch.diff").read_text(encoding="utf-8")
        self.assertIn(f"+++ b/{BOUNDARY_TEST}", patch)
        self.assertIn(f"+++ b/{EDGE_TEST}", patch)
        self.assertIn("--- /dev/null", patch)
        self.assertTrue((out_dir / "generated_tests" / "PriceCalculatorBoundaryTest.java").is_file())
        self.assertTrue((out_dir / "generated_tests" / "PriceCalculatorEdgeTest.java").is_file())
        ms = read_json(out_dir / "mutation_summary.json")
        self.assertEqual(len(ms["mutants"]), report["metrics"]["mutation_counts_all"]["total"])
        self.assertGreater(len(ms["mutants"]), 0)
        for mutant in ms["mutants"]:
            self.assertNotIn("label", mutant)
        self.assert_artifacts_and_repo(result)

    # -- M0 -----------------------------------------------------------------

    def test_m0_two_rounds_survivors_without_labels(self) -> None:
        result = self.get_result("M0")
        report, llm, out_dir = result.report, result.llm, result.out_dir
        self.assertEqual(report["condition"], "M0")
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertGreater(report["budget"]["tokens_used"], 0)
        self.assertEqual(report["tests"]["generated"], [BOUNDARY_TEST, EDGE_TEST])

        prompts = read_json(out_dir / "prompts.json")
        feedback0 = prompts["feedback"][0]["text"]
        initial = report["initial"]["mutation"]
        initial_survivors = initial["survived"] + initial["no_coverage"]
        total_mutants = report["metrics"]["mutation_counts_all"]["total"]
        self.assertGreater(initial_survivors, 0)
        self.assertIn("### Surviving mutants", feedback0)
        self.assertIn(f"surviving in the feedback set: {initial_survivors}", feedback0)
        self.assertRegex(feedback0, r"id=m-[0-9a-f]{12}")
        self.assertNotIn("label=", feedback0)
        self.assertNotIn("Label legend", feedback0)
        self.assertNotIn("EXECUTED_NOT_DETECTED", feedback0)
        self.assertNotIn("UNCOVERED", feedback0)
        tool_names = [t["function"]["name"] for t in llm.requests[0]["tools"]]
        self.assertIn("list_survivors", tool_names)
        self.assertIn("show_mutant", tool_names)
        self.assertNotIn("survivors_by_label", report["rounds"][0])
        self.assertEqual(report["metrics"]["survivors_by_label"], {})
        ms = read_json(out_dir / "mutation_summary.json")
        self.assertEqual(len(ms["mutants"]), total_mutants)
        for mutant in ms["mutants"]:
            self.assertNotIn("label", mutant)
            self.assertNotIn("evidence", mutant)
        self.assertNotIn("labels_summary", ms)

        # Per-round surviving mutants carry no labels for M0.
        for record in report["rounds"]:
            mutation = record["mutation"]
            survivors_total = mutation["survived"] + mutation["no_coverage"]
            self.assertEqual(len(record["surviving_mutants"]), survivors_total)
            self.assertEqual(mutation["survivors"], survivors_total)
            for item in record["surviving_mutants"]:
                self.assertEqual(
                    set(item.keys()),
                    {"id", "file", "line", "operator", "status", "description", "diff_summary"},
                )

        initial_killed = report["initial"]["mutation"]["killed"]
        self.assertGreater(report["rounds"][0]["mutation"]["killed"], initial_killed)
        self.assertGreaterEqual(
            report["rounds"][1]["mutation"]["killed"], report["rounds"][0]["mutation"]["killed"]
        )
        patch = (out_dir / "tests_patch.diff").read_text(encoding="utf-8")
        self.assertIn(f"+++ b/{BOUNDARY_TEST}", patch)
        self.assert_artifacts_and_repo(result)

    # -- M1 -----------------------------------------------------------------

    def test_m1_two_rounds_labels_and_caveat(self) -> None:
        result = self.get_result("M1")
        report, llm, out_dir = result.report, result.llm, result.out_dir
        self.assertEqual(report["condition"], "M1")
        self.assertEqual(report["stop_reason"], "max_iters")
        self.assertEqual(len(report["rounds"]), 2)
        self.assertEqual(report["budget"]["model_calls"], 7)  # + list_survivors in iteration 1
        self.assertGreater(report["budget"]["tokens_used"], 0)
        self.assertEqual(report["tests"]["generated"], [BOUNDARY_TEST, EDGE_TEST])

        prompts = read_json(out_dir / "prompts.json")
        feedback0 = prompts["feedback"][0]["text"]
        initial = report["initial"]["mutation"]
        initial_survivors = initial["survived"] + initial["no_coverage"]
        total_mutants = report["metrics"]["mutation_counts_all"]["total"]
        # M1 feedback contains labels and at least one survivor.
        self.assertIn("UNCOVERED=", feedback0)
        self.assertIn("EXECUTED_NOT_DETECTED=", feedback0)
        label_match = re.search(
            r"Label summary: UNCOVERED=(\d+), EXECUTED_NOT_DETECTED=(\d+), UNKNOWN=(\d+)",
            feedback0,
        )
        self.assertIsNotNone(label_match)
        uncovered_n, executed_n, unknown_n = (int(g) for g in label_match.groups())
        self.assertEqual(uncovered_n + executed_n + unknown_n, initial_survivors)
        self.assertEqual(unknown_n, 0)
        self.assertGreater(executed_n, 0)
        self.assertGreater(initial_survivors, 0)
        self.assertRegex(feedback0, r"- id=m-[0-9a-f]{12} \| file=")
        self.assertIn("label=EXECUTED_NOT_DETECTED", feedback0)
        self.assertIn("label=UNCOVERED", feedback0)
        self.assertIn("Label legend:", feedback0)
        self.assertIn("does not by itself show that assertions are weak", feedback0)
        self.assertIn("the mutant may be equivalent", feedback0)
        self.assertNotIn("weak assertions", feedback0.lower())
        self.assertNotIn("断言不足", feedback0)

        # The list_survivors tool call in iteration 1 sees only the remaining survivors.
        tool_messages = [
            m for m in llm.requests[-1]["messages"] if m.get("role") == "tool" and m.get("name") == "list_survivors"
        ]
        self.assertEqual(len(tool_messages), 1)
        payload = json.loads(tool_messages[0]["content"])
        self.assertTrue(payload["ok"])
        remaining = payload["data"]["survivors"]
        self.assertGreaterEqual(len(remaining), 1)
        self.assertLess(len(remaining), initial_survivors)  # fewer than the initial survivors
        self.assertEqual(payload["data"]["count"], len(remaining))
        self.assertEqual(payload["data"]["feedback_total"], total_mutants)
        for item in remaining:
            self.assertEqual(item["label"], "EXECUTED_NOT_DETECTED")
            self.assertEqual(item["evidence"]["reason"], "jacoco_line_details")
        self.assertEqual(
            payload["data"]["labels_summary"],
            {"UNCOVERED": 0, "EXECUTED_NOT_DETECTED": len(remaining), "UNKNOWN": 0},
        )

        # Labels and per-round surviving mutants are consistent in every round.
        for record in report["rounds"]:
            mutation = record["mutation"]
            survivors_total = mutation["survived"] + mutation["no_coverage"]
            labels = record["survivors_by_label"]
            self.assertEqual(sum(labels.values()), survivors_total)
            self.assertEqual(labels["UNKNOWN"], 0)
            self.assertEqual(len(record["surviving_mutants"]), survivors_total)
            self.assertEqual(mutation["survivors"], survivors_total)
            detail_labels = {key: 0 for key in labels}
            for item in record["surviving_mutants"]:
                self.assertEqual(
                    set(item.keys()),
                    {"id", "file", "line", "operator", "status", "description", "diff_summary", "label"},
                )
                detail_labels[item["label"]] = detail_labels.get(item["label"], 0) + 1
            self.assertEqual(detail_labels, labels)
        final_labels = report["metrics"]["survivors_by_label"]
        final_counts = report["metrics"]["mutation_counts"]
        self.assertEqual(sum(final_labels.values()), final_counts["survived"] + final_counts["no_coverage"])
        self.assertGreaterEqual(final_labels["EXECUTED_NOT_DETECTED"], 1)
        # Round 0 killed more mutants than the initial evaluation; killed never drops.
        self.assertGreater(report["rounds"][0]["mutation"]["killed"], report["initial"]["mutation"]["killed"])
        self.assertGreaterEqual(
            report["rounds"][1]["mutation"]["killed"], report["rounds"][0]["mutation"]["killed"]
        )
        # Test totals grow after round 0.
        self.assertGreater(report["rounds"][0]["tests"]["total"], report["initial"]["tests"]["total"])
        self.assertGreater(report["rounds"][1]["tests"]["total"], report["rounds"][0]["tests"]["total"])
        # Target kill: the previous round's survivors (all EXECUTED_NOT_DETECTED) remained.
        target_kill = report["metrics"]["target_kill"]
        self.assertEqual(target_kill["total"], sum(final_labels.values()))
        self.assertEqual(target_kill["killed"], 0)
        self.assertEqual(
            sum(bucket["total"] for bucket in target_kill["by_label"].values()),
            target_kill["total"],
        )
        self.assertEqual(
            target_kill["by_label"]["EXECUTED_NOT_DETECTED"]["total"], sum(final_labels.values())
        )

        ms = read_json(out_dir / "mutation_summary.json")
        labelled = [m for m in ms["mutants"] if "label" in m]
        self.assertEqual(len(labelled), sum(final_labels.values()))
        for mutant in labelled:
            self.assertEqual(mutant["label"], "EXECUTED_NOT_DETECTED")
            self.assertEqual(mutant["split"], "feedback")
        self.assertEqual(ms["labels_summary"], final_labels)
        patch = (out_dir / "tests_patch.diff").read_text(encoding="utf-8")
        self.assertIn(f"+++ b/{BOUNDARY_TEST}", patch)
        self.assertIn(f"+++ b/{EDGE_TEST}", patch)
        self.assert_artifacts_and_repo(result)

    # -- cross-condition invariants ----------------------------------------

    def test_shared_prompt_skeleton_across_b1_m0_m1(self) -> None:
        prompts = {c: read_json(self.get_result(c).out_dir / "prompts.json") for c in ("B1", "M0", "M1")}
        system_prompts = {p["system_prompt"] for p in prompts.values()}
        self.assertEqual(len(system_prompts), 1)
        self.assertEqual(len({p["prompt_hash"] for p in prompts.values()}), 1)
        self.assertEqual(len({p["prompt_version"] for p in prompts.values()}), 1)
        for condition, p in prompts.items():
            self.assertTrue(p["used"])
            self.assertEqual(len(p["feedback"]), 2)
            for entry in p["feedback"]:
                text = entry["text"]
                for section in ("## Iteration ", "### Budget", "### Test results", "### Coverage"):
                    self.assertIn(section, text, f"{condition}: missing {section}")
        # B1 has no survivors section; M0/M1 have it (M1 with labels).
        self.assertNotIn("### Surviving mutants", prompts["B1"]["feedback"][0]["text"])
        self.assertIn("### Surviving mutants", prompts["M0"]["feedback"][0]["text"])
        self.assertIn("### Surviving mutants", prompts["M1"]["feedback"][0]["text"])
        self.assertNotIn("label=", prompts["M0"]["feedback"][0]["text"])
        self.assertIn("label=", prompts["M1"]["feedback"][0]["text"])

    def test_zz_original_repo_unchanged_after_all_runs(self) -> None:
        # Runs last (alphabetical order): the source tree hash must be identical.
        after = tree_digest(hash_tree(TOY_REPO))
        self.assertEqual(after, self.repo_hash_before)
        self.assertFalse((TOY_REPO / GEN_ROOT).exists())
        self.assertTrue((TOY_REPO / VISIBLE_TEST).is_file())


if __name__ == "__main__":
    unittest.main()
