# F1 Acceptance Evidence (testgen-agent)

Raw evidence recorded during acceptance verification of the F1 engineering base
(`src/testgen_agent`, `./testgen-agent`, `examples/toy-java`, `tests/`).

- Date of runs: 2026-12-27 (local time, Asia/Shanghai); run `created_at`
  timestamps in `report.json` are UTC (2026-12-27T01:19Z - 01:21Z). These are
  the post-audit re-runs after fixes F1–F11 (see `docs/acceptance.md` §12).
- Project root: `/Users/suzuya/Desktop/sad` (not a git repository; no `git init`).
- Scope note: the toy-java runs below are **engineering validation runs with the
  deterministic fake LLM**. They are not experimental data and must not be
  reported as benchmark results.
- No API key was available or used. `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`
  were all unset during every run recorded here.

## 0. Environment and toolchain

| Item | Value |
| --- | --- |
| OS | macOS (Darwin 25.5.0, arm64) |
| Python | 3.13.14 at `/opt/homebrew/bin/python3.13` (used for every Python command) |
| Java | 17.0.21.1 (Amazon Corretto 17) via `/Users/suzuya/.local/bin/java` → `/Users/suzuya/.local/testgen-tools/jdk-extract/amazon-corretto-17.jdk/Contents/Home/bin/java` |
| Maven | Apache Maven 3.9.16 via `/Users/suzuya/.local/bin/mvn` → `/Users/suzuya/.local/testgen-tools/apache-maven-3.9.16/bin/mvn` |
| Homebrew paths | `/opt/homebrew/opt/openjdk@17/bin/java` and `/opt/homebrew/bin/mvn` were **not present**; no `brew` install process was running. The doctor and Java backend fall back to `PATH` / `~/.local/bin` and resolved the toolchain above (no install was performed by acceptance). |
| Maven cache | `/Users/suzuya/.m2/repository` has `org/junit/jupiter`, `org/jacoco`, `org/pitest` |
| Runtime deps | Python stdlib only (`pyproject.toml` `dependencies = []`; AST import audit: non-stdlib = `[]`) |

## 1. Unit + integration test suite

Command:

```bash
cd /Users/suzuya/Desktop/sad && PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest discover -s tests -v 2>&1 | tee /tmp/testgen_unittest.log
```

Result (tail of `/tmp/testgen_unittest.log`):

```text
----------------------------------------------------------------------
Ran 349 tests in 124.291s

OK (skipped=1)
```

- Tests run: **349**
- Failures: **0**
- Errors: **0**
- Skipped: **1** — `test_toy_repo_end_to_end (test_java_backend.ToyJavaIntegrationTests.test_toy_repo_end_to_end) ... skipped 'set TESTGEN_JAVA_INTEGRATION=1 to run the real Maven/JaCoCo/PIT integration test'`
- Exit code: **0** (post-audit suite; the pre-audit baseline was `Ran 322 tests in 121.572s — OK (skipped=1)`).
- New test module since the audit: `tests/test_llm_client.py` (13 tests, local
  `ThreadingHTTPServer` on `127.0.0.1`); new tests were also added in
  `test_agent.py`, `test_agent_loop.py`, `test_tools.py` and `test_config.py`.

The gated real-Maven integration test was also run explicitly:

```bash
PYTHONPATH=src TESTGEN_JAVA_INTEGRATION=1 /opt/homebrew/bin/python3.13 -m unittest tests.test_java_backend.ToyJavaIntegrationTests -v
```

```text
test_toy_repo_end_to_end (tests.test_java_backend.ToyJavaIntegrationTests.test_toy_repo_end_to_end) ... ok

----------------------------------------------------------------------
Ran 1 test in 6.750s

OK
```

Exit code: **0**. It verifies probe → `mvn test` (3 G0 tests) → JaCoCo
(partial line/branch coverage) → PIT (some mutants killed, some survived, some
no coverage) on a temporary copy of `examples/toy-java`. Its assertions are
relational/structural (no golden metric literals; see F8).

## 2. `./testgen-agent doctor`

Command: `./testgen-agent doctor` — exit code **0**.

```text
[ok] python: Python 3.13.14 (/opt/homebrew/opt/python@3.13/bin/python3.13)
[ok] java: Java 17.0.21.1 at /Users/suzuya/.local/bin/java (JAVA_HOME=/Users/suzuya/.local/testgen-tools/jdk-extract/amazon-corretto-17.jdk/Contents/Home)
[ok] maven: Apache Maven 3.9.16 at /Users/suzuya/.local/bin/mvn, JAVA_HOME=/Users/suzuya/.local/testgen-tools/jdk-extract/amazon-corretto-17.jdk/Contents/Home
[ok] toy_repo: examples/toy-java/pom.xml has junit-jupiter, jacoco-maven-plugin, pitest-maven, pitest-junit5-plugin
[ok] maven_cache: /Users/suzuya/.m2/repository has org/junit/jupiter, org/jacoco, org/pitest
[ok] config: /Users/suzuya/Desktop/sad/configs/default.toml loads and validates (llm.mode=api)
[warn] llm_env: LLM_BASE_URL: not set, LLM_MODEL: not set, LLM_API_KEY: not set (missing: LLM_BASE_URL, LLM_MODEL, LLM_API_KEY)
       hint: Export LLM_BASE_URL, LLM_API_KEY and LLM_MODEL in your shell (.env is not auto-loaded) for llm.mode=api, or run with --llm-mode fake --fake-llm-script PATH for offline runs. Never commit API keys.

doctor: 6 ok, 1 warn, 0 fail
```

`./testgen-agent doctor --json` also exits 0 and prints the same checks as JSON.
The single warning is expected: no LLM credentials are configured.

## 3. Fresh acceptance runs (B0 / B1 / M0 / M1)

`runs/acceptance` was removed before these runs. All four commands exited **0**.
Every run used `--max-iters 2`; B0 uses the default config (no LLM call); B1, M0
and M1 used `--llm-mode fake` with the scripts under `examples/`.

### 3.1 One-line summaries (printed by the CLI)

| Condition | stop_reason | rounds | line_cov | branch_cov | mutation_score | killed / survived / no_coverage | tests | tokens_used (model_calls / tool_calls) | elapsed_s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B0 | `b0_completed` | 1 | 47.1% | 38.5% | 0.450 | 18 / 6 / 16 | 3/3 | 0 (0 / 0) | 6.8 |
| B1 | `max_iters` | 2 | 100.0% | 100.0% | 0.925 | 37 / 3 / 0 | 21/21 | 6180 (6 / 6) | 23.6 |
| M0 | `max_iters` | 2 | 100.0% | 100.0% | 0.925 | 37 / 3 / 0 | 21/21 | 6180 (6 / 6) | 23.8 |
| M1 | `max_iters` | 2 | 100.0% | 100.0% | 0.925 | 37 / 3 / 0 | 21/21 | 7210 (7 / 7) | 24.7 |

Exact metric values from `report.json` (`metrics`):

- B0: `line_coverage=47.05882352941177`, `branch_coverage=38.46153846153846`,
  `mutation_score=0.45`, `mutation_counts={total:40, killed:18, survived:6,
  no_coverage:16, timeout:0, other:0, effective_total:40}`, tests total=3,
  passed=3, failed=0, errors=0, skipped=0; `initial.iteration=0`.
- B1 / M0 / M1: `line_coverage=100.0`, `branch_coverage=100.0`,
  `mutation_score=0.925`, `mutation_counts={total:40, killed:37, survived:3,
  no_coverage:0, timeout:0, other:0, effective_total:40}`, tests total=21,
  passed=21, failed=0, errors=0, skipped=0; `initial.iteration=-1`,
  `final.iteration=1`, `evaluation_set="all"`, `uses_holdout=false`.
- Initial evaluation (iteration -1, before the agent wrote any test) for B1/M0/M1:
  tests 3/3, line 47.0588%, branch 38.4615%, killed 18, survived 6,
  no_coverage 16, mutation score 0.45.
- `is_real_api=false` and `model.is_real_api=false` for all four runs;
  `model.llm_kind` = `none` (B0), `fake` (B1/M0/M1); `model.model` = `""` (B0),
  `"fake"` (B1/M0/M1).
- `repo.unchanged=true`, `repo.changed_paths=[]`,
  `repo.sandbox_changed_outside_generated=[]` for all four runs;
  `repo.hash_before == repo.hash_after ==
  45077f34e15b705be9a029f66be2e39fbeabfb918864589175a165b5e1da88fb`
  for all four runs.

### 3.2 Commands and exit codes

```bash
./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition B0 --out runs/acceptance/b0 --max-iters 2
# exit 0

./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition B1 --out runs/acceptance/b1 --max-iters 2 --llm-mode fake --fake-llm-script examples/fake_llm_script.json
# exit 0

./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition M0 --out runs/acceptance/m0 --max-iters 2 --llm-mode fake --fake-llm-script examples/fake_llm_script.json
# exit 0

./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition M1 --out runs/acceptance/m1 --max-iters 2 --llm-mode fake --fake-llm-script examples/fake_llm_script_m1.json
# exit 0
```

CLI output for B0:

```text
condition: B0
target: src/main/java/com/example/toy/PriceCalculator.java
status: ok
stop_reason: b0_completed
line_coverage: 47.1%
branch_coverage: 38.5%
mutation_score: 0.450
mutation_counts: killed=18, survived=6, no_coverage=16, timeout=0, other=0
tests: total=3 passed=3 failed=0 errors=0 skipped=0
tokens_used: 0 (model_calls=0, tool_calls=0, elapsed_s=6.8)
report: runs/acceptance/b0/report.json
```

CLI output for B1:

```text
condition: B1
target: src/main/java/com/example/toy/PriceCalculator.java
status: ok
stop_reason: max_iters
line_coverage: 100.0%
branch_coverage: 100.0%
mutation_score: 0.925
mutation_counts: killed=37, survived=3, no_coverage=0, timeout=0, other=0
tests: total=21 passed=21 failed=0 errors=0 skipped=0
tokens_used: 6180 (model_calls=6, tool_calls=6, elapsed_s=23.6)
report: runs/acceptance/b1/report.json
```

CLI output for M0:

```text
condition: M0
target: src/main/java/com/example/toy/PriceCalculator.java
status: ok
stop_reason: max_iters
line_coverage: 100.0%
branch_coverage: 100.0%
mutation_score: 0.925
mutation_counts: killed=37, survived=3, no_coverage=0, timeout=0, other=0
tests: total=21 passed=21 failed=0 errors=0 skipped=0
tokens_used: 6180 (model_calls=6, tool_calls=6, elapsed_s=23.8)
report: runs/acceptance/m0/report.json
```

CLI output for M1:

```text
condition: M1
target: src/main/java/com/example/toy/PriceCalculator.java
status: ok
stop_reason: max_iters
line_coverage: 100.0%
branch_coverage: 100.0%
mutation_score: 0.925
mutation_counts: killed=37, survived=3, no_coverage=0, timeout=0, other=0
tests: total=21 passed=21 failed=0 errors=0 skipped=0
tokens_used: 7210 (model_calls=7, tool_calls=7, elapsed_s=24.7)
report: runs/acceptance/m1/report.json
```

### 3.3 Run IDs and artifact table

| Artifact | B0 | B1 | M0 | M1 |
| --- | --- | --- | --- | --- |
| `run_id` | `20261227-091937-b0-toy-java-pricecalculator` | `20261227-091954-b1-toy-java-pricecalculator` | `20261227-092027-m0-toy-java-pricecalculator` | `20261227-092101-m1-toy-java-pricecalculator` |
| `report.json` | 23417 B | 15910 B | 15910 B | 16510 B |
| `report.md` | 3110 B | 3348 B | 3348 B | 3867 B |
| `report.html` | – | – | – | 6439 B (written by `report --html`, §5) |
| `trace.jsonl` lines | 4 | 19 | 19 | 21 |
| `tests_patch.diff` | 0 B (empty by design, see note) | 6958 B | 6958 B | 6958 B |
| `mutation_summary.json` | 23814 B (40 mutants) | 26845 B (40 mutants) | 26845 B (40 mutants) | 27750 B (40 mutants) |
| `config.json` | 1281 B | 1287 B | 1287 B | 1287 B |
| `prompts.json` | 195 B | 3268 B | 11131 B | 12524 B |
| `generated_tests/` | empty | 2 files | 2 files | 2 files |
| `hidden_tests/` | empty (no hidden glob configured) | empty | empty | empty |

Note on `tests_patch.diff` for B0: B0 runs the original tests only and generates
no tests, so the patch is intentionally empty (0 bytes); this is asserted by
`tests/test_fake_llm_integration.py::test_b0_no_llm_and_original_tests_only`.
For B1/M0/M1 the patch is 6958 bytes and contains both generated test files
(`+++ b/src/test/java/com/example/toy/generated/PriceCalculatorBoundaryTest.java`
and `.../PriceCalculatorEdgeTest.java`, each with `--- /dev/null`). The patch
was dry-run applied to a fresh copy of `examples/toy-java` with
`patch -p1 --dry-run` → exit 0.

`generated_tests/` in B1/M0/M1 contains
`PriceCalculatorBoundaryTest.java` and `PriceCalculatorEdgeTest.java`, byte-equal
to the `write_test` contents in the fake scripts.

Trace events:

- B0 (4 lines): `run_start`, `round_end`, `stop`, `run_end`.
- B1 (19 lines): `run_start`, 2 × (`iteration_start`, 3 × `model_call`,
  3 × `tool_call`, `round_end`), `stop`, `run_end`. Tool calls:
  `write_test`, `run_tests`, `finish`, `write_test`, `run_tests`, `finish`.
- M0 (19 lines): same event shape as B1; tool calls identical to B1.
- M1 (21 lines): same shape plus one extra `model_call`/`tool_call` pair in
  iteration 1 for `list_survivors`. Tool calls:
  `write_test`, `run_tests`, `finish`, `list_survivors`, `write_test`,
  `run_tests`, `finish`.

### 3.4 Per-round records

Every round records tests, coverage, mutation score, surviving-mutant count
and the full `surviving_mutants` list, tokens (delta + cumulative), duration,
model/tool calls and stop reason(s).
(`stop_reason` on a round is the reason that round ended the whole run; it is
`null` when the loop simply proceeds to the next iteration, while
`iteration_stop_reason` records why the model/tool loop of that iteration
ended. `report.json.stop_reason` is the overall reason.)

| Run | Iter | Tests | Line cov | Branch cov | Mut score | Killed | Survived | No cov | Tokens Δ / cum | Dur (s) | Model / tool calls | round stop / iter stop |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B0 | 0 | 3/3 | 47.1% | 38.5% | 0.450 | 18 | 6 | 16 | 0 / 0 | 6.65 | 0 / 0 | `b0_completed` / `b0` |
| B1 | 0 | 14/14 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 3090 | 8.47 | 3 / 3 | `null` / `finish` |
| B1 | 1 | 21/21 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 6180 | 8.53 | 3 / 3 | `null` / `finish` |
| M0 | 0 | 14/14 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 3090 | 8.42 | 3 / 3 | `null` / `finish` |
| M0 | 1 | 21/21 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 6180 | 8.51 | 3 / 3 | `null` / `finish` |
| M1 | 0 | 14/14 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 3090 | 8.80 | 3 / 3 | `null` / `finish` |
| M1 | 1 | 21/21 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 4120 / 7210 | 9.06 | 4 / 4 | `null` / `finish` |

Per-round `surviving_mutants`: B0 round 0 has 22 entries (6 survived + 16 no
coverage); B1/M0 rounds 0 and 1 each have 3 entries with keys `id`, `file`,
`line`, `operator`, `status`, `description`, `diff_summary` (no `label`); M1
rounds 0 and 1 each have 3 entries that additionally carry `label =
EXECUTED_NOT_DETECTED`. `len(surviving_mutants) == mutation.survivors ==
mutation.survived + mutation.no_coverage` in every round. The trace
`round_end` events carry `survivors_detail_count` (22 for B0; 3 for
B1/M0/M1) and the same list as `survivors_detail`.

Per-round survivor counts are 3 after round 0 (the boundary test alone already
kills 37/40 mutants); the initial (iteration -1) survivor count was 22
(6 survived + 16 no coverage). Final `target_kill` (previous round's survivors
killed): B1 `0/3` (by label `UNKNOWN: 3` because labels are not computed for
B1/M0), M0 `0/3` (by label `UNKNOWN: 3`), M1 `0/3` (by label
`EXECUTED_NOT_DETECTED: 3`).

### 3.5 Condition-semantics checks

Shared skeleton / budgets (B1, M0, M1):

- `prompts.json.prompt_version = "f1.0"` and
  `prompt_hash = acde12e39158e5cafdb22ed8f92cab3c39bdc5fab3bec0636eead385bbe4b174`
  are identical across B1/M0/M1; the `system_prompt` string is identical
  (1430 chars) and lists exactly the seven base tools (`list_files`,
  `search_code`, `read_file`, `write_test`, `run_tests`, `get_coverage`,
  `finish`), with `finish` described as ending the current round
  (`stop=true` ends the run early) and no mention of `list_symbols` or
  mutation tools.
- Same config across B1/M0/M1: `agent.max_iters=2`,
  `agent.token_budget=200000`, `agent.timeout_seconds=1800`,
  `agent.max_model_calls_per_iter=8`, `agent.max_model_calls_total=40`,
  `agent.max_tool_calls_per_iter=30`, `agent.no_improve_limit=2`,
  `llm.mode=fake`, `llm.temperature=0.0`, `llm.max_tokens=2048`,
  `evaluation.holdout_fraction=0.0`, `evaluation.split_seed=0`.
- All three stop with `max_iters` after 2 rounds; each feedback message contains
  the same sections (`## Iteration i of 2`, `### Budget`, `### Test results`,
  `### Coverage`) plus the condition-specific section only.

B0:

- `prompts.json`: `used=false`, `system_prompt=""`, `feedback=[]`.
- `budget.model_calls=0`, `budget.tokens_used=0`, `budget.tool_calls=0`.
- No `model_call` event in `trace.jsonl`; `model.llm_kind="none"`.
- `generated_tests/` is empty; original tests only (3 tests).

B1:

- `prompts.json` (system prompt + both feedback messages) contains **0** matches
  for the regex `mutant|mutation|survivor|kill` (case-insensitive).
- `prompts.json` feedback has `### Test results` and `### Coverage` and no
  `### Surviving mutants` section and no label wording.
- `trace.jsonl` agent-facing events (`model_call`, `tool_call`) contain **0**
  matches for that regex; only the `round_end` evaluation records contain
  mutation metrics (required by "every round records mutation score and
  surviving mutants").
- No mutation tools were offered or called: B1 tool calls are only `write_test`,
  `run_tests`, `finish`; `tool_names("B1")` =
  `list_files, search_code, read_file, write_test, run_tests, get_coverage, finish`.
- `mutation_summary.json` mutants have no `label`/`evidence` keys and there is
  no `labels_summary`; `report.metrics.survivors_by_label = {}`;
  rounds have no `survivors_by_label` key. Rounds do carry
  `surviving_mutants` (3 entries in each round; keys `id`, `file`, `line`,
  `operator`, `status`, `description`, `diff_summary`, no `label`), and
  `round_end` carries `survivors_detail_count = 3` plus the same list; this is
  evaluation data only (agent-facing messages contain 0 mutation words).

M0:

- Feedback message 0 contains `### Surviving mutants`, the count
  `surviving in the feedback set: 22`, and lines with `id=m-<12 hex>`,
  `file=`, `line=`, `operator=`, `description=`, `diff=` (diff summary built
  from the PIT description and the original source line; PIT XML has no mutated
  source text, so it is not a real source diff — recorded in
  `mutation_summary.json.note`).
- No `label=`, no `Label legend`, no `UNCOVERED` / `EXECUTED_NOT_DETECTED` in
  the feedback text; no `survivors_by_label` in rounds;
  `metrics.survivors_by_label = {}`; `mutation_summary.json` has no
  `label`/`evidence`/`labels_summary`. Rounds carry `surviving_mutants` (3
  entries per round, no `label` key).
- Mutation tools are exposed for M0: `tool_names("M0")` =
  `list_files, search_code, read_file, write_test, run_tests, get_coverage, list_survivors, show_mutant, finish`.
  (The M0 fake script does not call them; the unit/integration tests assert
  they are present in the M0 tool schemas.)

M1:

- Feedback message 0 contains `### Surviving mutants` and
  `Label summary: UNCOVERED=16, EXECUTED_NOT_DETECTED=6, UNKNOWN=0`, with each
  survivor line ending in `label=UNCOVERED` or `label=EXECUTED_NOT_DETECTED`,
  followed by the label legend. Feedback message 1 has
  `Label summary: UNCOVERED=0, EXECUTED_NOT_DETECTED=3, UNKNOWN=0`.
- The label legend in the prompt, `report.md` and `report.html` states that
  `EXECUTED_NOT_DETECTED` means the mutated line was executed but the mutant
  survived, and that this is an observation only: it does not by itself show
  that assertions are weak — the defect may not propagate to an observable
  output, or the mutant may be equivalent. `UNCOVERED` = no test executed the
  mutated line; `UNKNOWN` = could not be determined reliably.
- Round records carry `survivors_by_label`; in every round
  `sum(survivors_by_label) == mutation.survived + mutation.no_coverage`
  (round 0: 3; round 1: 3). Round records also carry `surviving_mutants` (3
  entries per round, each with `label = EXECUTED_NOT_DETECTED`); the label
  counts match `survivors_by_label`. Final `metrics.survivors_by_label =
  {"UNCOVERED": 0, "EXECUTED_NOT_DETECTED": 3, "UNKNOWN": 0}`.
- Final survivors (all `status=survived`, `split=feedback`,
  `operator=ConditionalsBoundaryMutator`, `label=EXECUTED_NOT_DETECTED`,
  `evidence.reason=jacoco_line_details`, `evidence.jacoco.ci > 0`):
  - `m-07e9e62b46c7` line 112 (ci=2)
  - `m-0a7f18d68a57` line 115 (ci=3)
  - `m-50b829fa3e84` line 75 (ci=3)
  These are the same three boundary mutants that `examples/toy-java/README.md`
  documents as equivalent on the tested domain. This is exactly why
  `EXECUTED_NOT_DETECTED` is recorded as an observation only: it does not by
  itself show that assertions are weak; the defect may not propagate to an
  observable output, or the mutant may be equivalent.
- `mutation_summary.json` has `labels_summary` equal to the final
  `metrics.survivors_by_label`, and the 3 labelled mutants match the final
  survivors; the remaining 37 killed mutants have no `label` key.
- Mutation tools were exposed and `list_survivors` was called in iteration 1
  (`ok=true`, summary `3 surviving mutant(s) in the feedback set`);
  `tool_names("M1")` is the same as M0.

Wording check: no occurrence of the prohibited phrase for this label in
`src/`, `examples/`, `configs/` or the generated prompts/reports; tests contain
only negative assertions for it.

## 4. Batch run (`configs/pilot.yaml`)

Command (exit code **0**):

```bash
./testgen-agent batch --manifest configs/pilot.yaml --out runs/acceptance/pilot --llm-mode fake
```

Output:

```text
run_id  condition  status  stop_reason   line_cov  branch_cov  mutation  tests  tokens  elapsed_s
------  ---------  ------  ------------  --------  ----------  --------  -----  ------  ---------
toy-b0  B0         ok      b0_completed  47.1%     38.5%       0.450     3/3    0       6.9
toy-b1  B1         ok      max_iters     100.0%    100.0%      0.925     21/21  6180    23.5
toy-m0  M0         ok      max_iters     100.0%    100.0%      0.925     21/21  6180    23.4
toy-m1  M1         ok      max_iters     100.0%    100.0%      0.925     21/21  7210    23.2
batch 'pilot': 4 run(s), 4 ok, 0 error, tokens=19570, elapsed=76.9s
summary: runs/acceptance/pilot/batch_summary.json
```

- `runs/acceptance/pilot/batch_summary.json`: 4 rows in `runs`; `totals =
  {"runs": 4, "ok": 4, "error": 0, "tokens_used": 19570, "elapsed_s": 76.898,
  "by_condition": {"B0": 1, "B1": 1, "M0": 1, "M1": 1}}`.
- `runs/acceptance/pilot/batch_summary.csv`: 27 columns, header + **4 data rows**
  (`toy-b0`, `toy-b1`, `toy-m0`, `toy-m1`), all `status=ok`.
- Per-run status: `toy-b0 ok/b0_completed`, `toy-b1 ok/max_iters`,
  `toy-m0 ok/max_iters`, `toy-m1 ok/max_iters`. CSV `survivors_by_label`:
  `{}` for B0/B1/M0 and `{"EXECUTED_NOT_DETECTED": 3, "UNCOVERED": 0, "UNKNOWN": 0}`
  for M1.
- Per-run reports live under `runs/acceptance/pilot/runs/<run_id>/report.json`
  (all 4 exist).

## 5. HTML report regeneration

Command (exit code **0**):

```bash
./testgen-agent report --run runs/acceptance/m1 --html
```

Output:

```text
report: runs/acceptance/m1/report.json
markdown: runs/acceptance/m1/report.md
html: runs/acceptance/m1/report.html
```

- `runs/acceptance/m1/report.html` exists (6439 bytes).
- External-reference scan:
  `grep -c -iE 'https?://|www\.|<script|<link|<iframe|cdn|googleapis|@import|url\(' runs/acceptance/m1/report.html`
  → **0**. The HTML has inline CSS only, no scripts/links/fonts/URLs.
- `report.json` and `report.md` were re-written by the command and remained
  byte-identical (sha256 check OK before/after).

## 6. API-key leakage and repository integrity

Leak scan over `runs/acceptance` (after all runs):

| Check | Result |
| --- | --- |
| `grep -R "sk-" runs/acceptance` | 0 lines |
| `grep -RniE 'LLM_API_KEY|bearer |authorization' runs/acceptance` | 0 lines |
| `api_key` in `config.json`/`report.json`/`trace.jsonl` | only `"api_key_set": false` (in `config.json.env`); no key value |
| `env` summary in each `config.json` | `{"base_url_set": false, "base_url_host": "", "api_key_set": false, "model_set": false, "model": ""}` |

`LLM_API_KEY` was never set in this environment, so no key value existed to
leak; the checks confirm no key-like strings or credential fields were written.

Original `examples/toy-java` integrity:

- `shasum -a 256 -c` against hashes taken before any acceptance run: all 5
  source/config files **OK**:
  - `examples/toy-java/README.md` `cce2cc84…`
  - `examples/toy-java/pom.xml` `9257706e…`
  - `examples/toy-java/src/main/java/com/example/toy/PriceCalculator.java` `719d5059…`
  - `examples/toy-java/src/test/java/com/example/toy/PriceCalculatorTest.java` `1cfafa36…`
  - `examples/toy-java/src/test/java/com/example/toy/reference/PriceCalculatorReferenceTest.java` `f38a0498…`
- No source/config file under `examples/toy-java` was modified (newest source
  mtime is 02:45, before the 09:19+ acceptance runs); the generated test
  directory `examples/toy-java/src/test/java/com/example/toy/generated` does not
  exist. The leftover build output directory `examples/toy-java/target/` was
  removed by fix F10, so the tree contains only the 5 source/config files and
  its tree digest is unchanged (`45077f34…`).
- All four `report.json` files record `repo.unchanged=true` with identical
  before/after tree hashes (`45077f34e15b705be9a029f66be2e39fbeabfb918864589175a165b5e1da88fb`).
- Pre-existing protected files were also verified byte-identical before/after
  (`sad.md`, `开题报告模板-转换版.docx`, `毕业设计任务计划书审计与重写要求.md`,
  `毕设任务计划书.md`, and the six files already under `docs/`): 10/10 OK.
- `.gitignore` contains `runs/` and `.env`; no `.env` file exists; no `.git`
  directory exists (no `git init` was run).

## 7. Real API smoke

`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` were checked in the environment
(names only; values never printed):

```text
LLM_API_KEY UNSET
LLM_BASE_URL UNSET
LLM_MODEL UNSET
```

**real API smoke: NOT RUN (LLM_* environment variables not set)**

As an offline check of the error path, running `--llm-mode api` without the
environment variables exits **1** and writes a report with
`status="error"`, `stop_reason="llm_error"`, `rounds=0`, `repo.unchanged=true`
and a clear message listing the three missing variable names (no key printed).
This probe was written to `/tmp/testgen_accept/api_no_env`, not to
`runs/acceptance`.

The real HTTP client is covered by the committed `tests/test_llm_client.py`
(13 tests): a local `http.server.ThreadingHTTPServer` on `127.0.0.1` with an
ephemeral port verifies the request path (`/chat/completions`, and a
`base_url` already ending with it), `Authorization: Bearer` header, body
fields (`model`, `messages`, `tools`, `tool_choice`, `temperature`,
`max_tokens`), tool-call and usage parsing, 401 immediate `LLMError` with no
key leak, 429 retry then success, 5xx retries then `LLMError`, and
connection-error retries. Retry backoff is patched; no external network is
used.

## 8. Extra verification probes (beyond the required steps)

| Probe | Command / method | Result |
| --- | --- | --- |
| Hidden-test glob | `./testgen-agent run … --condition B0 --out /tmp/testgen_accept/b0_hidden --hidden-test-glob '**/*ReferenceTest.java'` | exit 0; `tests.visible` = `[PriceCalculatorTest.java]`, `tests.hidden` = `[reference/PriceCalculatorReferenceTest.java]`, the file is moved to `out_dir/hidden_tests/...`, tests total 3, `repo.unchanged=true` |
| Holdout split | `./testgen-agent run … --condition B0 --out /tmp/testgen_accept/b0_holdout --holdout-fraction 0.25 --split-seed 7` | exit 0; `feedback_count=29`, `holdout_count=11`, `evaluation_set="holdout"`, `mutation_score=6/11=0.5455`, `mutation_score_feedback=12/29=0.4138`, `mutation_score_all=0.45`; `mutation_summary.json` splits: 29 feedback / 11 holdout |
| Path safety: out_dir inside repo | `--out examples/toy-java/out` | exit 1, `testgen-agent: error: out_dir must not be inside the repository: …`; no output directory created |
| Path safety: target outside repo | `--target ../outside.java` | exit 1, `testgen-agent: error: target source file not found: …` |
| Invalid condition | `--condition Z9` | exit 2, `argument --condition: invalid condition: 'Z9' (choose from B0, B1, M0, M1)` |
| Missing run for `report` | `./testgen-agent report --run runs/does-not-exist` | exit 1, `testgen-agent: error: report not found: …` |
| Generated tests vs fake script | compare `generated_tests/*.java` with `write_test` arguments | byte-identical for B1, M0, M1 |
| Patch applies cleanly | `patch -p1 --dry-run < runs/acceptance/m1/tests_patch.diff` on a copy | exit 0, patches both generated test files |
| Runtime imports | AST scan of `src/testgen_agent/**/*.py` vs `sys.stdlib_module_names` | non-stdlib imports: `[]` |
| Tool schemas per condition | `tool_names(condition)` | B0/B1: base 7 tools; M0/M1: base + `list_survivors`, `show_mutant` (with `finish` last) |

## 9. Fix applied during the first acceptance pass

Before the post-audit fixes (F1–F11), one minor defect was found and fixed: the
LLM-configuration error message in `src/testgen_agent/llm.py` referred to a
`.env.example` file that does not exist in the repository. The parenthetical
was changed from `(see .env.example; .env is not auto-loaded)` to
`(.env files are not auto-loaded)`. That first pass ran 322 tests
(`Ran 322 tests in 116.608s — OK (skipped=1)`). After the post-audit fixes the
full suite was re-run (`Ran 349 tests in 124.291s — OK (skipped=1)`, exit 0),
the gated integration test was re-run (1 test OK), and all acceptance runs, the
batch run and the HTML report were regenerated from scratch; every number in
this document is from those final runs.

## 10. Notes and caveats for citation

- These runs use the deterministic fake LLM (`llm.mode=fake`) on the toy
  project; `is_real_api=false`. They validate the engineering loop and the
  condition semantics, not model quality. Do not cite them as experimental
  results.
- The toy project baseline G0 is deliberately small (3 tests); PIT generates 40
  mutants, 18 killed / 6 survived / 16 no coverage, line coverage 16/34
  (47.1%), branch coverage 10/26 (38.5%), mutation score 0.45.
- With the fake scripts, B1, M0 and M1 all end with the same final numbers
  (21/21 tests, 100% line/branch, 37 killed / 3 survived, score 0.925) because
  the scripted tests are fixed; the conditions differ only in the feedback
  content and tools exposed (verified above). Token usage is a fixed per-call
  fake value (`prompt_tokens = 1000`, `completion_tokens = 10 + 20 *
  len(tool_calls)`), so B1 and M0 (6 model calls each) report 6180 and M1
  (7 calls, one extra `list_survivors`) reports 7210.
- The 3 remaining survivors are labelled `EXECUTED_NOT_DETECTED` in M1. This
  label is an observation only: the line was executed but the mutant was not
  detected. It does not by itself show that assertions are weak — the defect
  may not propagate to an observable output, or the mutant may be equivalent.
  In this toy, `examples/toy-java/README.md` documents these three boundary
  mutants (lines 112, 115, 75) as equivalent on the tested domain.
- `tests_patch.diff` is empty for B0 by design (no tests generated in the
  baseline); non-empty (6958 bytes) for B1/M0/M1.
- Java/Maven were resolved from `~/.local/testgen-tools` via
  `~/.local/bin/{java,mvn}`, not from Homebrew (`/opt/homebrew/opt/openjdk@17`
  and `/opt/homebrew/bin/mvn` were absent). `doctor` reports both as `ok`.

## 11. Evidence index

| Path | Content |
| --- | --- |
| `/tmp/postfix_tests.log` | full verbose unittest log after the post-audit fixes (349 tests) |
| `/tmp/baseline_tests.log` | pre-audit baseline unittest log (322 tests, 1 skipped) |
| `/tmp/testgen_integration.log` | gated Maven/JaCoCo/PIT integration test log |
| `/tmp/testgen_accept/{b0,b1,m0,m1}.log` | CLI stdout of the four acceptance runs |
| `/tmp/testgen_accept/batch.log` | CLI stdout of the pilot batch |
| `/tmp/testgen_accept/report_html.log` | CLI stdout of `report --html` |
| `/tmp/testgen_accept/doctor.log`, `/tmp/testgen_accept/doctor.json` | doctor output (text + JSON) |
| `/tmp/testgen_accept/verify.py`, `/tmp/testgen_accept/verify.log` | artifact + condition-semantics verification script and its output (`ALL CHECKS PASSED`) |
| `/tmp/testgen_accept/toy_java_before.sha256`, `/tmp/testgen_accept/immutable_before.sha256` | sha256 snapshots used for the integrity checks |
| `runs/acceptance/{b0,b1,m0,m1}/` | run artifacts (`report.json`, `report.md`, `trace.jsonl`, `tests_patch.diff`, `mutation_summary.json`, `config.json`, `prompts.json`, `generated_tests/`, `hidden_tests/`; M1 also `report.html`) |
| `runs/acceptance/pilot/` | `batch_summary.json`, `batch_summary.csv`, `runs/toy-{b0,b1,m0,m1}/` |
