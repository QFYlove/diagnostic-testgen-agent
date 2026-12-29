# Experimental design reference (F1 implementation)

This document states the experimental semantics that the F1 code implements:
the four conditions, the metrics and their formulas, G0, hidden tests, the
feedback/holdout split, the M1 labels, budgets, stop reasons and what is
explicitly **not** implemented yet. It is the contract the code is tested
against; it is not a report of experimental results. The F1 validation runs in
`runs/acceptance/` use the deterministic fake LLM on `examples/toy-java` and
are engineering evidence only.

## 1. Conditions

The four conditions are fixed (`conditions.CONDITION_SPECS`):

| Condition | Definition |
| --- | --- |
| **B0** | Baseline: run the original tests only. No LLM call, no agent tools, no prompts. One evaluation (tests, coverage, mutation) is recorded. |
| **B1** | Agent feedback = test execution results + coverage only. No mutation information anywhere in the prompt, the tool results or the tool list, and no mutation tools. |
| **M0** | B1 + surviving mutants of the feedback split (`id`, `file`, `line`, `operator`, `description`, `diff_summary`), plus the `list_survivors` and `show_mutant` tools. |
| **M1** | M0 + a per-survivor coverage label (`UNCOVERED` \| `EXECUTED_NOT_DETECTED` \| `UNKNOWN`), a label summary and the label legend in the feedback; tool results carry the same labels and evidence. |

Apart from the condition-specific feedback content and the mutation tools,
B1/M0/M1 share the same model, prompt skeleton (`SYSTEM_PROMPT_TEMPLATE` +
`FEEDBACK_TEMPLATE`, same `prompt_hash`), budgets, iteration limit and
termination rules.

### Feedback matrix

| Content shown to the agent | B0 | B1 | M0 | M1 |
| --- | --- | --- | --- | --- |
| Test execution results (status, counts, failures, stdout/stderr tails) | — | yes | yes | yes |
| Coverage (line/branch %, uncovered lines, partial branches) | — | yes | yes | yes |
| Surviving mutants of the feedback split (id, file, line, operator, description, diff summary) | — | **no** | yes | yes |
| Per-survivor label + label summary + legend | — | no | no | yes |
| `list_survivors`, `show_mutant` tools | no | **no** | yes | yes |
| Base tools (`list_files`, `search_code`, `read_file`, `write_test`, `run_tests`, `get_coverage`, `finish`) | no | yes | yes | yes |
| Mutation metrics recorded per round in `report.json` / `trace.jsonl` `round_end` | yes | yes | yes | yes |

Notes:

- The round record (`report.json.rounds[i].mutation`, `trace.jsonl`
  `round_end`) always contains mutation counts and scores for **all**
  conditions, because "every round records: test results, coverage, mutation
  score, surviving mutants, tokens, duration, stop reason". These records are
  not agent-facing content. For B1, the agent-facing content (`prompts.json`
  system prompt + feedback, and every `model_call` / `tool_call` trace event)
  is checked to contain no `mutant|mutation|survivor|kill` wording and no
  mutation tools.
- In M0/M1 the feedback and the mutation tools only ever expose mutants of the
  **feedback split**; holdout mutants (when configured) are never visible.
- For M1, `rounds[i].survivors_by_label`, `metrics.survivors_by_label` and
  `mutation_summary.json.labels_summary` are present; for B0/B1/M0 they are
  absent or `{}`.
- **Per-round surviving mutants (all conditions).** Every `rounds[i]` record
  carries `surviving_mutants`: a list over the feedback-set survivors
  (`ev.feedback_survivors`) with `id`, `file`, `line`, `operator`, `status`,
  `description`, `diff_summary`; M1 (only) adds `label` (from the label pass,
  fallback `UNKNOWN`). The existing `mutation.survivors` count is kept and
  equals `len(surviving_mutants)` = `mutation.survived + mutation.no_coverage`.
  The trace `round_end` event carries the same list as `survivors_detail`
  with `survivors_detail_count`. This is an evaluation record, not feedback:
  B1 still never shows survivors to the agent.

## 2. Metrics and formulas

Let, for one evaluation:

- `L_cov`, `L_tot` = covered lines, total lines of the target file (JaCoCo
  `line_details` entries with `ci > 0` are covered).
- `B_cov`, `B_tot` = covered branches, total branches of the target file.
- Mutant statuses: `killed`, `survived`, `no_coverage`, `timeout`, `other`.
- `total = killed + survived + no_coverage + timeout + other`.
- `effective_total = killed + survived + no_coverage + timeout` (`other` is
  excluded).

| Metric | Formula | Source |
| --- | --- | --- |
| Line coverage | `L_cov / L_tot` (null when `L_tot == 0`) | `CoverageResult.line_coverage` |
| Branch coverage | `B_cov / B_tot` (null when `B_tot == 0`) | `CoverageResult.branch_coverage` |
| Mutation score | `(killed + timeout) / effective_total` (null when `effective_total == 0`) | `MutationSummary.score(include_timeout=True)` |
| Mutation score, killed only | `killed / effective_total` | `MutationSummary.score(include_timeout=False)` |
| Status counts | `total = killed + survived + no_coverage + timeout + other`; `effective_total = killed + survived + no_coverage + timeout` (`other` excluded) | `metrics.mutation_counts` / `MutationSummary` |
| Survivors | `survived + no_coverage` (`Mutant.is_survivor()`) | `metrics.survivors` |
| Survivors by label (M1) | counts of `UNCOVERED`, `EXECUTED_NOT_DETECTED`, `UNKNOWN` over the feedback survivors; all three keys are always present | `mutation_labels.summarize_labels` |
| Target kill rate | `killed_targets / total_targets`, where targets = the previous evaluation's feedback survivors and a target is killed when its current status is `killed` or `timeout`; reported as `{total, killed, by_label}` | `metrics.target_kill_stats` |
| Test counts | `total`, `passed`, `failed`, `errors`, `skipped`; `ok = suites_parsed > 0 and not timed_out and failed == 0 and errors == 0` | `TestRunResult` (Java backend) |
| Cost | `tokens_used` (`prompt_tokens`, `completion_tokens`), `model_calls`, `tool_calls`, `elapsed_s`; per round: `tokens_delta`, `tokens_cumulative`, `duration_s` | `report.json.budget`, `rounds[i]` |

Split-aware scores recorded in `report.json`:

- `mutation_score_feedback` = score on the feedback split.
- `mutation_score_holdout` = score on the holdout split (null if no holdout).
- `mutation_score_all` = score over all mutants.
- `metrics.mutation_score` = score on the **evaluated set**: the holdout split
  when holdout mutants exist (`evaluation_set = "holdout"`), otherwise all
  mutants (`evaluation_set = "all"`). `metrics.mutation_counts` refers to the
  same evaluated set; `metrics.mutation_counts_all` holds the counts over all
  mutants.

Worked example (toy-java G0 baseline, B0 acceptance run): `L_cov = 16`,
`L_tot = 34` -> line coverage `47.0588%`; `B_cov = 10`, `B_tot = 26` -> branch
coverage `38.4615%`; `killed = 18`, `survived = 6`, `no_coverage = 16`,
`timeout = 0`, `other = 0`, `effective_total = 40` -> mutation score
`18 / 40 = 0.45`, killed-only `0.45`. After the fake-LLM runs: `killed = 37`,
`survived = 3`, `no_coverage = 0` -> `37 / 40 = 0.925`.

Holdout probe (B0, `--holdout-fraction 0.25 --split-seed 7`, 40 mutants): 29
feedback / 11 holdout; `mutation_score = 6/11 = 0.5455`,
`mutation_score_feedback = 12/29 = 0.4138`, `mutation_score_all = 0.45`.

`target_kill` on the toy acceptance runs: B1 `0/3` (`UNKNOWN: 3`, labels are
not computed for B1), M0 `0/3` (`UNKNOWN: 3`), M1 `0/3`
(`EXECUTED_NOT_DETECTED: 3`); the 3 remaining survivors were not killed by the
additional tests.

## 3. G0

**G0 is the initial test set that is present in the target repository before
the agent acts.** In F1:

- B0 evaluates exactly G0 (original tests only) once.
- B1/M0/M1 start with an initial evaluation of G0 at iteration `-1`
  (`report.initial.iteration = -1`) and then run up to `agent.max_iters`
  iterations. The initial evaluation is recorded but is not a round and not a
  feedback iteration.

For `examples/toy-java`, G0 is
`src/test/java/com/example/toy/PriceCalculatorTest.java`: 3 happy-path tests
with no boundary or exception cases. Baseline metrics: 3/3 tests, line 16/34
(47.1%), branch 10/26 (38.5%), PIT 40 mutants: 18 killed, 6 survived, 16 no
coverage, mutation score 0.45.

The stronger `PriceCalculatorReferenceTest` (14 tests) is kept out of the
default Maven run by `pom.xml` (Surefire `<excludes>**/reference/**</excludes>`
and PIT `<excludedTestClasses>com.example.toy.reference.*</excludedTestClasses>`)
so that G0 stays weak; the `reference-tests` profile re-enables it (17 tests
total; PIT 37 killed / 3 survived).

**Not the same as the plan's paired G0.** The research plan describes a paired
design in which each repetition first generates a common initial test set G0
(round 0, no mutation information) and then branches into B1 and M1. F1 does
**not** implement that generation round; F1's G0 is the repository's existing
test suite. See `docs/next-steps.md`.

## 4. Hidden tests

`evaluation.hidden_test_globs` is a list of glob patterns (default `[]`).
Matching is `fnmatch` against each test file's repo-relative path **or** its
basename (`probe.existing_test_files`).

- **Usage mode (implemented in F1).** At PREPARE, matching test files are moved
  out of the sandbox copy to `out_dir/hidden_tests/<repo-relative path>`. The
  agent can neither read nor run them; `report.tests.hidden` lists them and
  `report.tests.visible` lists the remaining test files. The original
  repository is untouched. Example (verified probe): B0 with
  `--hidden-test-glob '**/*ReferenceTest.java'` moves
  `src/test/java/com/example/toy/reference/PriceCalculatorReferenceTest.java`
  to `out_dir/hidden_tests/...`; visible = `[PriceCalculatorTest.java]`, tests
  total 3, `repo.unchanged = true`.
- **Evaluation mode (NOT implemented in F1).** Running the hidden tests against
  the final generated tests (and combining them for a hidden-test pass rate)
  is not implemented. F1 evaluation runs only what remains in the sandbox
  (visible original tests + generated tests) for `run_tests`, coverage and
  mutation. The hidden tests are archived so a later evaluation step can use
  them.
- Default: `hidden_test_globs = []`, so nothing is hidden unless requested.
  `configs/default.toml` deliberately keeps it empty; the toy reference test is
  therefore visible by default and is only hidden when the glob is passed.

## 5. Feedback / holdout split

`metrics.split_mutants(mutants, holdout_fraction, seed)` splits mutant ids
deterministically:

- `holdout_fraction <= 0` -> all ids in feedback, holdout empty.
- `holdout_fraction >= 1` -> all ids in holdout, feedback empty.
- otherwise, for each mutant id:
  `bucket = int(sha256(f"{seed}:{id}").hexdigest()[:16], 16) / 2**64`; the
  mutant goes to holdout if `bucket < holdout_fraction`, else to feedback.
  Order is preserved; the same seed and ids always give the same split.

Defaults: `evaluation.holdout_fraction = 0.0`, `evaluation.split_seed = 0`
(all mutants in feedback; no holdout). When holdout mutants exist:

- feedback and tools (`list_survivors`, `show_mutant`, feedback text) only
  expose feedback-split mutants; a holdout or unknown id returns `mutant <id>
  not found in feedback set`;
- M1 labels are computed only for feedback survivors;
- `metrics.mutation_score` is the holdout score (`evaluation_set = "holdout"`);
  `mutation_score_feedback` and `mutation_score_all` are also recorded;
- `mutation_summary.json` marks every mutant with `split` =
  `feedback` / `holdout` / `unassigned`, and `mutation_split` /
  `split` record `feedback_count`, `holdout_count`, `holdout_fraction`,
  `split_seed`, `uses_holdout`.

The split is stable because mutant ids are deterministic
(`m-<sha1(...)[:12]>`, see `docs/architecture.md` §7). In F1 mutation testing
is re-run at each evaluation; freezing the mutant set D once and scoring
per-round snapshots offline against the frozen holdout is a next step.

## 6. M1 label rules

For each **feedback survivor** (`status` is `survived` or `no_coverage`),
`mutation_labels.compute_coverage_label(mutant, coverage)` applies these rules
in order:

| # | Condition | Label | Evidence `reason` |
| --- | --- | --- | --- |
| 1 | coverage is missing or `available == False` | `UNKNOWN` | `coverage_unavailable` |
| 2 | `mutant.status == "no_coverage"` | `UNCOVERED` | `pit_status` |
| 3a | `survived` and the line is in `coverage.line_details` with `ci > 0` | `EXECUTED_NOT_DETECTED` | `jacoco_line_details` (evidence includes the JaCoCo line record `{mi, ci, mb, cb}`) |
| 3b | `survived` and the line is in `line_details` with `ci == 0` | `UNCOVERED` | `jacoco_line_details` |
| 3c | `survived`, line not in `line_details`, line in `covered_lines` | `EXECUTED_NOT_DETECTED` | `covered_lines` |
| 3d | `survived`, line not in `line_details`, line in `uncovered_lines` | `UNCOVERED` | `uncovered_lines` |
| 3e | `survived`, line not in any coverage data | `UNKNOWN` | `line_not_in_coverage_report` |
| 4 | any other mutant status | `UNKNOWN` | `mutant_not_survived` |

Definitions:

- `UNCOVERED` — no test executed the mutated line.
- `EXECUTED_NOT_DETECTED` — the mutated line was executed (covered
  instructions `ci > 0` / line in `covered_lines`), but the mutant was not
  detected (it survived).
- `UNKNOWN` — the label could not be determined reliably (for example the
  line is not in the coverage report, or coverage was unavailable). The label
  is never guessed.

**Mandatory caveat.** `EXECUTED_NOT_DETECTED` is an **observation only**: the
line was executed but the mutant was not detected. It does **not** by itself
show that assertions are weak — the defect may not propagate to an observable
output, or the mutant may be equivalent. This caveat is part of the label
legend in the M1 feedback prompt (`prompts.M1_LABEL_LEGEND`), `report.md` and
`report.html`, and `EXECUTED_NOT_DETECTED` must never be presented as proof of
insufficient assertions. The label must always be accompanied by this caveat.

This is not a theoretical concern in the toy: the 3 final survivors in the M1
acceptance run (`m-07e9e62b46c7` line 112, `m-0a7f18d68a57` line 115,
`m-50b829fa3e84` line 75; `operator = ConditionalsBoundaryMutator`) are
labelled `EXECUTED_NOT_DETECTED` (`evidence.reason = jacoco_line_details`,
`ci > 0`), and `examples/toy-java/README.md` documents exactly these three
boundary mutants as equivalent on the tested domain (lines 112 and 115 in
`clampRating`, line 75 in `shippingFee`).

## 7. Budget definition

| Budget | Config key | Default | Meaning |
| --- | --- | --- | --- |
| Iterations | `agent.max_iters` | 2 | feedback iterations for B1/M0/M1; each iteration = one feedback message + one bounded model/tool loop + one evaluation. The initial evaluation at iteration -1 does not count. |
| Model calls per iteration | `agent.max_model_calls_per_iter` | 8 | `llm.chat` calls inside one iteration |
| Model calls total | `agent.max_model_calls_total` | 40 | `llm.chat` calls in the whole run |
| Tool calls per iteration | `agent.max_tool_calls_per_iter` | 30 | tool executions inside one iteration |
| Tokens | `agent.token_budget` | 200000 | hard cap on cumulative `usage.total_tokens` (prompt + completion) |
| Wall clock | `agent.timeout_seconds` | 1800 | hard wall-clock cap for the run (`time.monotonic`) |

- **Token counting.** For `llm.mode = "api"`, tokens come from the server's
  `usage` block (`prompt_tokens`, `completion_tokens`, `total_tokens`; total is
  derived as prompt + completion when absent). For the fake LLM, when the
  script item has no `usage`, tokens are a fixed deterministic per-call value
  independent of the message content: `prompt_tokens = 1000`,
  `completion_tokens = 10 + 20 * len(tool_calls)`,
  `total_tokens = prompt_tokens + completion_tokens`. An explicit script
  `usage` still overrides these values, so two identical fake runs report
  identical `tokens_used`.
- **`token_budget` is hard.** It is checked before each iteration, before each
  model call and after tool execution; a run can overshoot by at most the tokens
  of the last model call. `token_budget <= 0` is exhausted immediately.
- **Mutation execution time is cost, not model budget.** The execution timeouts
  (`execution.test_timeout_s = 300`, `coverage_timeout_s = 300`,
  `mutation_timeout_s = 900`) bound the backend subprocesses. They do not
  consume tokens, model calls or iterations. Their duration appears in
  `elapsed_s`, `rounds[i].duration_s`, `tests.duration_s` and tool timings; it
  is reported as part of run cost.
- **Cost reporting.** `report.json.budget` records `tokens_used`,
  `prompt_tokens`, `completion_tokens`, `model_calls`, `tool_calls`,
  `elapsed_s`; each round records `tokens_delta`, `tokens_cumulative`,
  `model_calls`, `tool_calls`, `duration_s`. Mutation counts and scores are
  recorded per round in `rounds[i].mutation`, and the per-round feedback-set
  survivor details in `rounds[i].surviving_mutants` (see §1; `label` only for
  M1).

## 8. Stop reasons

`report.json.stop_reason` (and `trace.jsonl` `stop`/`run_end`) is one of:

| Stop reason | Status | Trigger |
| --- | --- | --- |
| `b0_completed` | ok | B0 finished its single evaluation (only B0) |
| `max_iters` | ok | the loop completed `agent.max_iters` iterations |
| `budget_exhausted` | ok | `total_tokens >= token_budget` (or `token_budget <= 0`) |
| `timeout` | ok | `elapsed >= agent.timeout_seconds` |
| `model_call_limit` | ok | `total_model_calls >= agent.max_model_calls_total` |
| `no_progress` | ok | `no_improve_limit` consecutive iterations without improvement, with iterations remaining |
| `agent_stop` | ok | the agent called `finish(stop=true)` |
| `llm_error` | error | an `LLMError` (missing env, HTTP error after retries, fake script exhausted, invalid response) |
| `error` | error | any other unexpected exception during the run |

Details:

- **Progress** is defined as: branch coverage strictly increases, or the
  feedback-set mutation score strictly increases (`cur > prev + 1e-9`; a
  numeric current with a `null` previous counts as improvement). The signal is
  identical for B1/M0/M1 and is never shown to the agent.
- `no_progress` is only set when `iteration + 1 < max_iters`; if the
  `no_improve_limit` is reached on the last iteration, the run ends with
  `max_iters`. Setting `no_improve_limit = 0` disables the check.
- `timeout` inside the model/tool loop stops the run without an extra
  evaluation. `llm_error` with zero tool calls in the iteration also stops
  without re-evaluating; an `llm_error` after at least one tool call in the
  iteration is evaluated first (the round is recorded with
  `iteration_stop_reason = "llm_error"`, `stop_reason = "llm_error"`).
- `finish` with `stop=false` only ends the current iteration
  (`iteration_stop_reason = "finish"`); the loop continues to the next
  iteration.
- After an evaluated iteration the round stop precedence is: `llm_error` >
  `agent_stop` > `timeout` > `budget_exhausted` > `model_call_limit` >
  `no_progress`.
- `report.status` is `"error"` exactly for `stop_reason` in `{error,
  llm_error}`; the CLI exits 1 for those and 0 otherwise.

## 9. What is NOT implemented yet

The F1 engineering base stops at the validated single-target loop on the toy
project. The following are **not** implemented (see `docs/next-steps.md` for
the concrete plan):

- **Repetitions and statistics.** The batch manifest has a `repeats` field
  (runs are named `<id>-r<n>` when `repeats > 1`), but there is no aggregation
  across repeats, no median/range reporting, no Wilcoxon signed-rank test and
  no Vargha–Delaney A12 effect size.
- **External baselines.** No one-shot LLM baseline, no Pynguin baseline, no
  other non-agent generator.
- **Formal multi-repo evaluation.** Only `examples/toy-java` exists; there is
  no target/repository selection, no frozen commits list, no per-repository
  reporting.
- **Paired G0 generation round.** The plan's shared model-generated G0 (round
  0, no mutation information) before branching B1/M1 is not implemented; F1's
  initial baseline is the repository's existing test suite.
- **Hidden-test evaluation mode.** Hidden tests are removed from the agent
  workspace but not executed against the generated tests; there is no
  hidden-test pass rate.
- **Frozen mutant set and offline per-round scoring.** Mutation testing
  (PIT) is re-run at every evaluation; the mutant set is not frozen once and
  scored offline against per-round test snapshots (the plan's `D` set and
  offline round curves).
- **Second language backend.** Python (pytest + coverage.py + mutmut) is not
  implemented; the CLI has no `--language` flag.
- **API exploration extension.** The plan's API-level exploratory system
  testing extension is not implemented.
- **Per-mutant apply/revert.** `supports_apply_mutant = False`; no backend
  applies a single mutant to source.
- **Prompt/version control beyond `PROMPT_VERSION = "f1.0"` and `prompt_hash`.**
  No prompt registry, diff review or change protocol is implemented.
- **Data contamination checks.** No similarity check between generated tests
  and hidden tests, no model-version/date policy beyond recording the model
  name.
- **Ablations** (e.g. location-only vs location + diff + label feedback) and
  **formal cost model** (cost per killed mutant).
- **Real API validation at scale.** The real API path was not exercised
  against a live endpoint during F1 acceptance; the HTTP client is covered by
  committed tests against a local `ThreadingHTTPServer`
  (`tests/test_llm_client.py`).
