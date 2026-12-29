# From F1 to pilot and formal experiment

F1 delivers the validated engineering loop on one toy Java project with the
deterministic fake LLM. **Nothing in this document is implemented yet**
(except one sub-item of step 1, noted there as done in the post-audit fixes).
The items below are the concrete steps needed before a pilot and a formal
experiment; each lists the code touchpoints, the work and the exit criterion.
The research plan (`毕设任务计划书.md`, `docs/毕设任务计划书-v0.2.md`) provides the
protocol context; tool versions and cost figures quoted from the plan were
checked on 2026-12-17 and must be re-verified at pilot time.

Suggested order: 1 → 2 → 3 → 4 (pilot prerequisites) → 9 (small real-API
smoke) → 8 (pilot and cost caps) → 10 (prompt freeze) → 5 → 6 → 7 → protocol
freeze → formal runs (including larger-scale real-API runs).

## 1. Second language backend (Python: pytest + coverage.py + mutmut)

**Status: not started.** The core is language-agnostic but only
`backends/java.py` exists.

- Implement `src/testgen_agent/backends/python.py` with
  `class PythonBackend(LanguageBackend)` (`name = "python"`, `language =
  "python"`, `test_file_suffix = ".py"`): `probe` (detect `pyproject.toml` /
  `setup.cfg` / `setup.py`, resolve the target `.py` module, set `test_root`,
  `generated_test_root` and `test_file_suffix = ".py"`), `list_test_files`,
  `run_tests` (pytest with a machine-readable report), `coverage` (coverage.py
  branch mode on the target file only; fill `line_details` as far as
  available), `run_mutation` (mutmut; deterministic mutant ids),
  `read_mutation_report`, `mutant_detail`, `read_mutant_status`.
- Register `"python"` in `backends/__init__.py` (`SUPPORTED_LANGUAGES` and a
  lazy-import branch in `get_backend`).
- Add backend selection: `AgentRunner(..., backend=...)` now requires an
  explicit backend instance (the CLI and batch runner pass
  `get_backend("java")`), but the CLI has no `--language` flag and the batch
  manifest has no `language` key. Add one (or auto-detection in `get_backend`).
- Done in the post-audit fixes: the `write_test` tool description is
  language-neutral ("end with the test file suffix required by the language
  backend") and the suffix is resolved from
  `probe.test_file_suffix` / `backend.test_file_suffix` by
  `tools.resolve_test_file_suffix`; `AgentRunner` raises `BackendError` when
  neither advertises one. Prompts only use `generated_test_root` and are
  otherwise neutral.
- Candidate toolchain from the plan (re-verify versions): Python 3.13, pytest
  9.2.0, coverage.py 7.18.0, mutmut 3.10.0, pytest-socket 0.8.1; cosmic-ray
  8.9.0 as mutation-tool fallback. A sandbox network block (`pytest-socket`) is
  consistent with the no-network rule.
- Exit criterion: unit tests with a fake toolchain, an opt-in integration test
  on a small Python target, and a full fake-LLM B0/B1/M0/M1 loop on a Python
  toy with real pytest/coverage.py/mutmut.

## 2. G0 generation round (paired design)

**Status: not started.** F1's G0 is the repository's existing test suite (see
`docs/experiments.md` §3). The plan's paired design generates a common initial
test set G0 per repetition (round 0, no mutation information) and then branches
into B1 and M1 from that same G0.

- Define the G0 round prompt (same system prompt, no mutation wording; B1-like
  feedback only), a fixed G0 budget and a snapshot format.
- Implement snapshot/restore of the generated test directory so that the B1
  and M1 arms of one repetition start from byte-identical G0; record the G0
  snapshot hash in both reports.
- Decide whether the G0 round consumes the shared budget (it should be
  identical across arms) and record G0 metrics as round 0 / initial state.
- Keep B0 as the original-test baseline evaluated separately.
- Exit criterion: one repetition on the toy produces identical G0 in B1 and
  M1 (same hash, same initial metrics) and the paired reports link to it.

## 3. Hidden test partition rules and evaluation mode

**Status: partly started.** Hiding works (`evaluation.hidden_test_globs`,
`_split_hidden_tests`, files moved to `out_dir/hidden_tests/`); running hidden
tests against the generated tests (evaluation mode) is not implemented.

- Freeze a hidden test set H per target (e.g. the plan's rule: target-related
  original tests; the toy reference test is the example). Define inclusion
  rules and exclusions (no tests that leak through prompts/tool results, no
  tests the agent can read or run).
- Extend the run with an evaluation step after the final iteration: copy H
  into a separate evaluation copy (never the agent sandbox), run H + generated
  tests together, and record a hidden-test pass rate (tests passed / total,
  failures). Do not expose H to the agent or to the feedback loop.
- Record which tests were hidden, their hashes, and the evaluation result in
  `report.json` (new fields, e.g. `hidden_evaluation`).
- Keep the default `hidden_test_globs = []` for engineering runs; formal
  configurations set H explicitly.
- Exit criterion: a run on the toy with `--hidden-test-glob
  "**/*ReferenceTest.java"` reports hidden-test results for the final
  generated tests, while the agent's prompts/tool results contain no hidden
  test content.

## 4. Holdout split validation and frozen mutant set

**Status: split implemented (`split_mutants`, `holdout_fraction`,
`split_seed`), frozen set and offline per-round scoring not implemented.**

- Run a pilot on the target set to choose `holdout_fraction` and
  `split_seed`, and check that split counts and holdout scores are stable and
  that no holdout id appears in any agent-facing content (existing tests check
  this for the toy).
- Freeze the mutant set D once per target (e.g. a new `evaluate.py` module as
  in the plan): store the mutant list, statuses and ids; split into feedback
  and holdout once; reuse the frozen split for every run and repetition.
- Implement offline per-round scoring: snapshot the generated tests after each
  round and score each snapshot against the frozen mutant set, so B1's
  per-round mutation scores (used for RQ3 curves) are computed without ever
  showing mutation information to B1.
- Decide the equivalence handling: the plan's primary score is
  `(killed + timeout) / (|D| - invalid - build_failed - confirmed_equivalent)`
  with killed-only reported separately and status counts listed. F1 currently
  excludes only `other`; add explicit invalid/build-failed/equivalent
  bookkeeping.
- Exit criterion: a documented split (counts, seed, fraction), a frozen mutant
  file per target, and identical holdout scores when re-scoring a snapshot
  twice.

## 5. Repetitions and statistics

**Status: not started.** The batch manifest has `repeats` (runs named
`<id>-r<n>`), but there is no aggregation or statistical analysis.

- Protocol from the plan: pilot first, then freeze the protocol; at least 3
  repetitions per target per group, 5 if feasible; report all runs plus the
  median and range of the paired differences.
- Pair by target and repetition (B1 vs M1, and M1 vs M0 as a label ablation):
  the primary difference is Δ = M1 holdout mutation score − B1 holdout mutation
  score, with the same model, budget, G0 and termination rules.
- Wilcoxon signed-rank test only when there are at least 6 paired target
  modules (the minimum two-sided p-value for n pairs is 2^(1−n), so n ≤ 5
  cannot reach p < 0.05); otherwise descriptive statistics only. Effect size:
  Vargha–Delaney Â12.
- For the formal comparison, disable the `no_progress` early stop
  (`no_improve_limit = 0`) so both arms are bounded only by the same hard
  limits; "all mutants killed" early stop, if added, applies to M1 only and is
  recorded separately.
- Add an analysis script/module that reads `batch_summary.json` + per-run
  `report.json` and emits the comparison table, per-round curves and
  statistics; keep raw rows for every run.
- Exit criterion: a dry run of the analysis on synthetic or pilot data with
  documented formulas and a reproducibility check (same inputs → same
  statistics).

## 6. External baselines

**Status: not started.**

- **One-shot LLM baseline**: a single prompt (same model, temperature,
  max_tokens) asking for unit tests for the target; no tools, no iteration.
  Record tests, coverage, mutation score (same frozen D / holdout) and cost.
- **Pynguin** (optional non-LLM baseline): the plan lists Pynguin 0.48.0; it
  requires pytest < 9 and a separate Python 3.10 environment and
  `PYNGUIN_DANGER_AWARE`. Re-verify the version and license (MIT) at pilot
  time. Run it in a sandbox copy and evaluate with the same frozen mutant set.
- Define the shared evaluation harness: run the baseline's tests against the
  target, compute coverage, mutation score on the same D/holdout, and pass
  rate; report per-target rows.
- Exit criterion: baseline rows in the same `batch_summary` schema so they can
  be compared without ad-hoc scripts.

## 7. API exploration extension

**Status: not started.** F1 is unit-test only: the agent's tool set has no
HTTP tool and there is no service-under-test harness. (The sandbox is not
network-isolated; Maven may reach Maven Central on the first build.)

- Scope the extension separately from the unit-test comparison (the plan
  treats API-level exploratory system testing as an extension, not part of the
  unit-test main line).
- Define a harness for a local service under test (start/stop, base URL, reset
  state, deterministic seed), a restricted HTTP tool (allowlist to the local
  service only), and safety limits (timeouts, request caps).
- Define its own metrics (endpoint coverage, status/contract violations, test
  pass rate) and keep them separate from line/branch/mutation metrics.
- Exit criterion: a design document and a spike on a toy service; no claim of
  integration into the unit-test experiments.

## 8. Cost control and pilot

**Status: not started.**

- Run a pilot (the plan: try each project once with the original-test
  baseline plus one M1 round, record mutant counts and timings; only then
  freeze the commit) to measure tokens, model calls, tool calls, wall time and
  mutation time per run.
- Recompute budget caps from measured values: `agent.token_budget`,
  `agent.max_model_calls_per_iter`, `agent.max_model_calls_total`,
  `agent.max_tool_calls_per_iter`, `agent.timeout_seconds`,
  `execution.mutation_timeout_s`.
- Report cost per run and per killed mutant: tokens (prompt/completion),
  model calls, tool calls, elapsed time, mutation execution time. Remember:
  mutation execution time is cost, not model budget; `token_budget` is hard.
- The plan's rough estimate (to be replaced by measured values): at most ~180
  calls per repetition (G0 + B1 and M1 × 3 rounds), ~0.07 CNY per call at peak
  prices -> up to ~13 CNY per repetition, up to ~380 CNY for 6 targets × 5
  repetitions at peak, about half off-peak.
- Exit criterion: measured per-run cost table and frozen caps for the pilot
  protocol.

## 9. Real API smoke and scale-up

**Status: not run.** F1 acceptance had no key; the real API path was not
exercised against a live endpoint.

- Export `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` in the shell (never in a
  file; `.env` is not auto-loaded).
- First run a single small real-API smoke on `examples/toy-java` with B1 (and
  M1) and `--max-iters 1`: verify `is_real_api = true`, `llm_kind = "api"`,
  token accounting from the API `usage`, retry behavior, cost, and that no key
  appears in any artifact (`grep -R "sk-" runs/...`, check `config.json`).
- Then run the pilot batch with the real model, recording model version/date
  in the report metadata (the report currently records `model.model`; add a
  version/date field if the provider exposes it).
- Exit criterion: one green real-API smoke run, cost within the pilot cap, no
  secret leakage, and a reproducible batch summary.

## 10. Prompt and version control

**Status: partly started.** `PROMPT_VERSION = "f1.0"` and `prompt_hash` are
recorded in `report.json.prompt` and `prompts.json`; there is no registry or
change process.

- Freeze prompt version `f1.0` for the pilot; any change bumps the version and
  records the reason in a changelog.
- Add a prompt review checklist: condition-specific wording (no mutation words
  in B1), the M1 label legend/caveat, output format instructions, token size.
- Keep the prompt hash check in the run report and add a check that all runs
  in a comparison share the same `prompt_hash` (fail/flag otherwise).
- Exit criterion: a frozen prompt changelog and an automated hash-consistency
  check across a batch.

## 11. Data contamination checks

**Status: not started.**

- Record the model name/version and run date per run; report per repository.
- Check similarity between generated tests and the hidden tests H (e.g.
  normalized text similarity / test-name overlap) and flag suspicious cases.
- Include a self-built control project (not public) in the evaluation to
  detect memorization.
- Keep the conclusion anchored on the M1 vs B1 difference within the same
  model, prompt skeleton and budget.
- Exit criterion: a contamination report per target and a documented rule for
  excluding or flagging a run.

## Optional ablation (time permitting)

The plan suggests one ablation: feedback with mutation locations only vs
locations + diff summary + coverage label. The `ConditionSpec` structure
(`shows_mutants`, `shows_labels`) already parameterizes this; a new condition
would need a spec, feedback builder branch, tool schema gate and tests. Not
required for the main comparison.

## Not planned as part of the unit-test main line

- Gradle support, single-mutant apply/revert, and a full YAML parser remain
  out of scope unless a target repository requires them.
- Batch execution remains sequential; parallelism is a convenience, not an
  experimental requirement.
