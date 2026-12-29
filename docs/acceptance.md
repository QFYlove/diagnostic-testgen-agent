# F1 acceptance record

This document records the acceptance verification actually performed for the
F1 engineering base, with the exact commands and their results. The raw
evidence is in `docs/acceptance-evidence.md`; the run artifacts are under
`runs/acceptance/`. Nothing here is a model-quality result: every agent run
used the deterministic fake LLM (`llm.mode = "fake"`, `is_real_api = false`) on
the toy project, and no API key was available or used.

## 0. Environment

| Item | Value |
| --- | --- |
| Date of runs | 2026-12-27 local time (Asia/Shanghai); report `created_at` values are UTC `2026-12-27T01:19Z` – `01:21Z` |
| OS | macOS (Darwin 25.5.0, arm64) |
| Python | 3.13.14 at `/opt/homebrew/bin/python3.13` (used for every Python command) |
| Java | 17.0.21.1 (Amazon Corretto 17) via `/Users/suzuya/.local/bin/java` |
| Maven | Apache Maven 3.9.16 via `/Users/suzuya/.local/bin/mvn` |
| Homebrew paths | `/opt/homebrew/opt/openjdk@17/bin/java` and `/opt/homebrew/bin/mvn` were not present; no `brew` install was running. Doctor and the Java backend resolved the toolchain above via `PATH` / `~/.local/bin`. |
| Maven cache | `/Users/suzuya/.m2/repository` has `org/junit/jupiter`, `org/jacoco`, `org/pitest` |
| Runtime dependencies | Python stdlib only (`dependencies = []`; AST import audit: non-stdlib `[]`) |
| LLM env | `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` all unset |

## 1. Unit + integration test suite

Command:

```bash
cd /Users/suzuya/Desktop/sad && PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest discover -s tests -v 2>&1 | tee /tmp/testgen_unittest.log
```

Result:

```text
----------------------------------------------------------------------
Ran 349 tests in 124.291s

OK (skipped=1)
```

- Tests run: **349**; failures: **0**; errors: **0**; skipped: **1**; exit code **0**.
- The skipped test is `test_java_backend.ToyJavaIntegrationTests.test_toy_repo_end_to_end`
  (`set TESTGEN_JAVA_INTEGRATION=1 to run the real Maven/JaCoCo/PIT integration test`).
- The suite was run after the post-audit fixes (§12); this is the final
  `Ran 349 tests ... OK (skipped=1)` result.

Tests per module (349 total):

| Test module | Tests |
| --- | --- |
| `tests/test_agent.py` | 42 |
| `tests/test_config.py` | 41 |
| `tests/test_java_backend.py` | 41 |
| `tests/test_tools.py` | 30 |
| `tests/test_doctor_cli.py` | 28 |
| `tests/test_parsers.py` | 22 |
| `tests/test_agent_loop.py` | 20 |
| `tests/test_path_security.py` | 20 |
| `tests/test_mutation_labels.py` | 17 |
| `tests/test_sandbox.py` | 17 |
| `tests/test_cli.py` | 16 |
| `tests/test_metrics.py` | 14 |
| `tests/test_llm_client.py` | 13 |
| `tests/test_report.py` | 12 |
| `tests/test_batch.py` | 10 |
| `tests/test_fake_llm_integration.py` | 6 |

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

Exit code 0. It verifies probe → `mvn test` (3 G0 tests) → JaCoCo (partial
line/branch coverage) → PIT (some mutants killed, some survived, some no
coverage) on a temporary copy of `examples/toy-java`. Its assertions are
relational/structural (no golden metric literals).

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
The single warning is expected: no LLM credentials were configured.

## 3. Fresh acceptance runs (B0 / B1 / M0 / M1)

`runs/acceptance` was removed before these runs. All four commands exited **0**;
every run used `--max-iters 2`. B0 used the default config (no LLM call); B1,
M0 and M1 used `--llm-mode fake` with the scripts under `examples/`.

```bash
./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition B0 --out runs/acceptance/b0 --max-iters 2

./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition B1 --out runs/acceptance/b1 --max-iters 2 --llm-mode fake --fake-llm-script examples/fake_llm_script.json

./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition M0 --out runs/acceptance/m0 --max-iters 2 --llm-mode fake --fake-llm-script examples/fake_llm_script.json

./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition M1 --out runs/acceptance/m1 --max-iters 2 --llm-mode fake --fake-llm-script examples/fake_llm_script_m1.json
```

### 3.1 Results

| Condition | stop_reason | rounds | line_cov | branch_cov | mutation_score | killed / survived / no_coverage | tests | tokens_used (model / tool calls) | elapsed_s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B0 | `b0_completed` | 1 | 47.1% | 38.5% | 0.450 | 18 / 6 / 16 | 3/3 | 0 (0 / 0) | 6.8 |
| B1 | `max_iters` | 2 | 100.0% | 100.0% | 0.925 | 37 / 3 / 0 | 21/21 | 6180 (6 / 6) | 23.6 |
| M0 | `max_iters` | 2 | 100.0% | 100.0% | 0.925 | 37 / 3 / 0 | 21/21 | 6180 (6 / 6) | 23.8 |
| M1 | `max_iters` | 2 | 100.0% | 100.0% | 0.925 | 37 / 3 / 0 | 21/21 | 7210 (7 / 7) | 24.7 |

Exact values from `report.json`:

- B0: `line_coverage = 47.05882352941177`, `branch_coverage = 38.46153846153846`,
  `mutation_score = 0.45`, `mutation_counts = {total: 40, killed: 18, survived: 6,
  no_coverage: 16, timeout: 0, other: 0, effective_total: 40}`, tests total 3,
  passed 3, failed 0, errors 0, skipped 0; `initial.iteration = 0`.
- B1 / M0 / M1: `line_coverage = 100.0`, `branch_coverage = 100.0`,
  `mutation_score = 0.925`, `mutation_counts = {total: 40, killed: 37, survived: 3,
  no_coverage: 0, timeout: 0, other: 0, effective_total: 40}`, tests total 21,
  passed 21, failed 0, errors 0, skipped 0; `initial.iteration = -1`,
  `final.iteration = 1`, `evaluation_set = "all"`, `uses_holdout = false`.
- Initial evaluation (iteration -1, before the agent wrote any test) for
  B1/M0/M1: tests 3/3, line 47.0588%, branch 38.4615%, killed 18, survived 6,
  no_coverage 16, mutation score 0.45.
- `is_real_api = false` and `model.is_real_api = false` for all four runs;
  `model.llm_kind` = `none` (B0), `fake` (B1/M0/M1); `model.model` = `""` (B0),
  `"fake"` (B1/M0/M1).
- `repo.unchanged = true`, `repo.changed_paths = []`,
  `repo.sandbox_changed_outside_generated = []` for all four runs;
  `repo.hash_before == repo.hash_after ==
  45077f34e15b705be9a029f66be2e39fbeabfb918864589175a165b5e1da88fb`.

CLI output for B0 (the other runs have the same format):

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

B1: `stop_reason: max_iters`, `line_coverage: 100.0%`,
`branch_coverage: 100.0%`, `mutation_score: 0.925`,
`mutation_counts: killed=37, survived=3, no_coverage=0, timeout=0, other=0`,
`tests: total=21 passed=21 failed=0 errors=0 skipped=0`,
`tokens_used: 6180 (model_calls=6, tool_calls=6, elapsed_s=23.6)`. M0:
`6180 (6 / 6, 23.8s)`. M1: `7210 (7 / 7, 24.7s)`.

The fake LLM reports a fixed per-call usage (`prompt_tokens = 1000`,
`completion_tokens = 10 + 20 * len(tool_calls)`), so `tokens_used` is
`1030 * model_calls`: B1/M0 have 6 model calls (6180) and M1 has 7 (7210).

### 3.2 Run IDs and artifacts

| Artifact | B0 | B1 | M0 | M1 |
| --- | --- | --- | --- | --- |
| `run_id` | `20261227-091937-b0-toy-java-pricecalculator` | `20261227-091954-b1-toy-java-pricecalculator` | `20261227-092027-m0-toy-java-pricecalculator` | `20261227-092101-m1-toy-java-pricecalculator` |
| `report.json` | 23417 B | 15910 B | 15910 B | 16510 B |
| `report.md` | 3110 B | 3348 B | 3348 B | 3867 B |
| `report.html` | – | – | – | 6439 B (written by `report --html`) |
| `trace.jsonl` lines | 4 | 19 | 19 | 21 |
| `tests_patch.diff` | 0 B (empty by design) | 6958 B | 6958 B | 6958 B |
| `mutation_summary.json` | 23814 B (40 mutants) | 26845 B (40) | 26845 B (40) | 27750 B (40) |
| `config.json` | 1281 B | 1287 B | 1287 B | 1287 B |
| `prompts.json` | 195 B | 3268 B | 11131 B | 12524 B |
| `generated_tests/` | empty | 2 files | 2 files | 2 files |
| `hidden_tests/` | empty | empty | empty | empty |

`report.json` is larger for B0/M0/M1 because each round now carries the full
`surviving_mutants` list (22 entries for B0; 3 per round for B1/M0/M1; M1
entries add `label`). `prompts.json` grew with the updated system prompt
(1430 chars).

- B0 `tests_patch.diff` is 0 bytes because B0 generates no tests (asserted by
  `tests/test_fake_llm_integration.py::test_b0_no_llm_and_original_tests_only`).
- B1/M0/M1 `generated_tests/` contains
  `PriceCalculatorBoundaryTest.java` and `PriceCalculatorEdgeTest.java`,
  byte-equal to the `write_test` arguments in the fake scripts. The patch
  contains both files (`--- /dev/null`) and was dry-run applied to a fresh copy
  of `examples/toy-java` with `patch -p1 --dry-run` (exit 0).
- Trace events: B0 = `run_start`, `round_end`, `stop`, `run_end`. B1/M0 = same
  shape as each other: `run_start`, 2 × (`iteration_start`, 3 × `model_call`,
  3 × `tool_call`, `round_end`), `stop`, `run_end`; tool calls `write_test`,
  `run_tests`, `finish` twice. M1 adds one `model_call`/`tool_call` pair in
  iteration 1 for `list_survivors`.

### 3.3 Per-round records

| Run | Iter | Tests | Line cov | Branch cov | Mut score | Killed | Survived | No cov | Tokens Δ / cum | Dur (s) | Model / tool calls | round stop / iter stop |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B0 | 0 | 3/3 | 47.1% | 38.5% | 0.450 | 18 | 6 | 16 | 0 / 0 | 6.65 | 0 / 0 | `b0_completed` / `b0` |
| B1 | 0 | 14/14 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 3090 | 8.47 | 3 / 3 | `null` / `finish` |
| B1 | 1 | 21/21 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 6180 | 8.53 | 3 / 3 | `null` / `finish` |
| M0 | 0 | 14/14 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 3090 | 8.42 | 3 / 3 | `null` / `finish` |
| M0 | 1 | 21/21 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 6180 | 8.51 | 3 / 3 | `null` / `finish` |
| M1 | 0 | 14/14 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 3090 / 3090 | 8.80 | 3 / 3 | `null` / `finish` |
| M1 | 1 | 21/21 | 100.0% | 100.0% | 0.925 | 37 | 3 | 0 | 4120 / 7210 | 9.06 | 4 / 4 | `null` / `finish` |

Per-round `surviving_mutants` (new, post-audit): every round record lists the
feedback-set survivors with `id`, `file`, `line`, `operator`, `status`,
`description`, `diff_summary` (M1 adds `label`). B0 round 0 has 22 entries
(6 survived + 16 no coverage); B1/M0 rounds 0 and 1 each have 3 entries
(no `label` key); M1 rounds 0 and 1 each have 3 entries labelled
`EXECUTED_NOT_DETECTED`. `len(surviving_mutants) == mutation.survivors ==
mutation.survived + mutation.no_coverage` in every round. The trace `round_end`
events carry `survivors_detail_count` (22 for B0; 3 for B1/M0/M1) and the same
list as `survivors_detail`.

Per-round survivor counts are 3 after round 0 (the boundary test alone already
kills 37/40 mutants); the initial (iteration -1) survivor count was 22 (6
survived + 16 no coverage). Final `target_kill` (previous round's survivors
killed): B1 `0/3` (`UNKNOWN: 3`), M0 `0/3` (`UNKNOWN: 3`), M1 `0/3`
(`EXECUTED_NOT_DETECTED: 3`).

### 3.4 Condition-semantics checks

Shared skeleton / budgets (B1, M0, M1):

- `prompts.json.prompt_version = "f1.0"` and
  `prompt_hash = acde12e39158e5cafdb22ed8f92cab3c39bdc5fab3bec0636eead385bbe4b174`
  are identical across B1/M0/M1; the `system_prompt` string is identical
  (1430 chars). It lists exactly the seven base tools (`list_files`,
  `search_code`, `read_file`, `write_test`, `run_tests`, `get_coverage`,
  `finish`), describes `finish` as ending the current round (`stop=true` ends
  the run early), and mentions neither `list_symbols` nor any mutation tool.
- Same config across B1/M0/M1: `agent.max_iters = 2`,
  `agent.token_budget = 200000`, `agent.timeout_seconds = 1800`,
  `agent.max_model_calls_per_iter = 8`, `agent.max_model_calls_total = 40`,
  `agent.max_tool_calls_per_iter = 30`, `agent.no_improve_limit = 2`,
  `llm.mode = fake`, `llm.temperature = 0.0`, `llm.max_tokens = 2048`,
  `evaluation.holdout_fraction = 0.0`, `evaluation.split_seed = 0`.
- All three stop with `max_iters` after 2 rounds; each feedback message has the
  same sections (`## Iteration i of 2`, `### Budget`, `### Test results`,
  `### Coverage`) plus the condition-specific section only.

B0: `prompts.json` `used=false`, `system_prompt=""`, `feedback=[]`;
`budget.model_calls = 0`, `tokens_used = 0`, `tool_calls = 0`; no `model_call`
event in `trace.jsonl`; `model.llm_kind = "none"`; `generated_tests/` empty;
original tests only (3 tests).

B1: `prompts.json` (system prompt + both feedback messages) has **0** matches
for the regex `mutant|mutation|survivor|kill` (case-insensitive); no
`### Surviving mutants` section and no label wording; agent-facing trace events
(`model_call`, `tool_call`) have **0** matches (only `round_end` evaluation
records contain mutation metrics); no mutation tools offered or called (tool
calls: `write_test`, `run_tests`, `finish`; `tool_names("B1")` = `list_files,
search_code, read_file, write_test, run_tests, get_coverage, finish`);
`mutation_summary.json` mutants have no `label`/`evidence` keys, no
`labels_summary`; `metrics.survivors_by_label = {}`; rounds have no
`survivors_by_label`.

M0: feedback message 0 contains `### Surviving mutants`, the count
`surviving in the feedback set: 22`, and lines with `id=m-<12 hex>`, `file=`,
`line=`, `operator=`, `description=`, `diff=`; no `label=`, no legend, no
`UNCOVERED`/`EXECUTED_NOT_DETECTED` in the feedback; no `survivors_by_label` in
rounds; `mutation_summary.json` has no `label`/`evidence`/`labels_summary`.
Mutation tools are exposed: `tool_names("M0")` = the 7 base tools plus
`list_survivors`, `show_mutant` before `finish` (the M0 fake script does not
call them; unit/integration tests assert they are in the M0 schema).

M1: feedback message 0 contains `### Surviving mutants`,
`Label summary: UNCOVERED=16, EXECUTED_NOT_DETECTED=6, UNKNOWN=0`, per-survivor
`label=...` lines and the label legend; feedback message 1 has
`Label summary: UNCOVERED=0, EXECUTED_NOT_DETECTED=3, UNKNOWN=0`. The legend in
the prompt, `report.md` and `report.html` states that `EXECUTED_NOT_DETECTED`
means the mutated line was executed but the mutant was not detected, and that
this is an observation only: it does not by itself show that assertions are
weak — the defect may not propagate to an observable output, or the mutant may
be equivalent. Round records carry `survivors_by_label` and
`surviving_mutants` (3 entries per round, each with
`label=EXECUTED_NOT_DETECTED`); in every round
`sum(survivors_by_label) == mutation.survived + mutation.no_coverage` (3 in
round 0, 3 in round 1). Final `metrics.survivors_by_label = {"UNCOVERED": 0,
"EXECUTED_NOT_DETECTED": 3, "UNKNOWN": 0}`. The 3 final survivors (all
`status=survived`, `split=feedback`, `operator=ConditionalsBoundaryMutator`,
`label=EXECUTED_NOT_DETECTED`, `evidence.reason=jacoco_line_details`,
`ci > 0`) are `m-07e9e62b46c7` line 112 (ci=2), `m-0a7f18d68a57` line 115
(ci=3), `m-50b829fa3e84` line 75 (ci=3) — the same three boundary mutants that
`examples/toy-java/README.md` documents as equivalent on the tested domain.
`mutation_summary.json.labels_summary` equals the final
`metrics.survivors_by_label`; the 37 killed mutants have no `label` key.
`list_survivors` was called in iteration 1 (`ok=true`, summary `3 surviving
mutant(s) in the feedback set`); `tool_names("M1")` is the same as M0.

Wording check: no occurrence of the prohibited phrase for the
`EXECUTED_NOT_DETECTED` label in `src/`, `examples/`, `configs/` or the
generated prompts/reports; tests contain only negative assertions for it.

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

- `batch_summary.json`: 4 rows in `runs`; `totals = {"runs": 4, "ok": 4,
  "error": 0, "tokens_used": 19570, "elapsed_s": 76.898, "by_condition":
  {"B0": 1, "B1": 1, "M0": 1, "M1": 1}}`.
- `batch_summary.csv`: 27 columns, header + 4 data rows (`toy-b0`, `toy-b1`,
  `toy-m0`, `toy-m1`), all `status = ok`; `survivors_by_label` is `{}` for
  B0/B1/M0 and `{"EXECUTED_NOT_DETECTED": 3, "UNCOVERED": 0, "UNKNOWN": 0}` for
  M1.
- Per-run reports exist under `runs/acceptance/pilot/runs/<run_id>/report.json`
  (all 4).

## 5. HTML report regeneration

Command (exit code **0**):

```bash
./testgen-agent report --run runs/acceptance/m1 --html
```

```text
report: runs/acceptance/m1/report.json
markdown: runs/acceptance/m1/report.md
html: runs/acceptance/m1/report.html
```

- `runs/acceptance/m1/report.html` exists (6439 bytes).
- External-reference scan (`grep -c -iE 'https?://|www\.|<script|<link|<iframe|cdn|googleapis|@import|url\(' runs/acceptance/m1/report.html`)
  -> **0**. Inline CSS only, no scripts/links/fonts/URLs.
- `report.json` and `report.md` were re-written and remained byte-identical
  (sha256 check before/after).

## 6. API-key leakage and repository integrity

Leak scan over `runs/acceptance` after all runs:

| Check | Result |
| --- | --- |
| `grep -R "sk-" runs/acceptance` | 0 lines |
| `grep -RniE 'LLM_API_KEY\|bearer \|authorization' runs/acceptance` | 0 lines |
| `api_key` in `config.json` / `report.json` / `trace.jsonl` | only `"api_key_set": false` (in `config.json.env`); no key value |
| `env` summary in each `config.json` | `{"base_url_set": false, "base_url_host": "", "api_key_set": false, "model_set": false, "model": ""}` |

`LLM_API_KEY` was never set in this environment, so no key value existed to
leak; the checks confirm no key-like strings or credential fields were written.

Original `examples/toy-java` integrity:

- `shasum -a 256 -c` against hashes taken before any acceptance run: all 5
  source/config files **OK** (`README.md`, `pom.xml`, `PriceCalculator.java`,
  `PriceCalculatorTest.java`, `reference/PriceCalculatorReferenceTest.java`).
- No source/config file under `examples/toy-java` was modified during
  acceptance; the generated test directory
  `examples/toy-java/src/test/java/com/example/toy/generated` does not exist.
  The leftover build output `examples/toy-java/target/` was removed by fix F10,
  so the toy tree contains only the 5 source/config files and its tree digest
  is unchanged (`45077f34…`).
- All four `report.json` files record `repo.unchanged = true` with identical
  before/after tree hashes (`45077f34e15b705be9a029f66be2e39fbeabfb918864589175a165b5e1da88fb`).
- Pre-existing protected files were byte-identical before/after (10/10 OK):
  `sad.md`, `开题报告模板-转换版.docx`, `毕业设计任务计划书审计与重写要求.md`,
  `毕设任务计划书.md`, and the six pre-existing files under `docs/`
  (`开题报告-初稿.md`, `开题报告-修订稿.md`, `开题报告-最终稿.md`,
  `开题报告-四部分精简版.md`, `毕设任务计划书-v0.1审计.md`,
  `毕设任务计划书-v0.2.md`).
- `.gitignore` contains `runs/` and `.env`; no `.env` file exists; no `.git`
  directory exists (no `git init`).

## 7. Real API smoke

`LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` were checked in the environment
(names only; values never printed):

```text
LLM_API_KEY UNSET
LLM_BASE_URL UNSET
LLM_MODEL UNSET
```

**Real API smoke: NOT RUN (LLM_* environment variables not set).**

As an offline check of the error path, running `--llm-mode api` without the
environment variables exits **1** and writes a report with
`status = "error"`, `stop_reason = "llm_error"`, `rounds = 0`,
`repo.unchanged = true` and a clear message listing the three missing variable
names (no key printed). This probe was written to `/tmp/testgen_accept/api_no_env`,
not to `runs/acceptance`. The real HTTP client is covered by the committed
`tests/test_llm_client.py`, which starts a local `http.server.ThreadingHTTPServer`
on `127.0.0.1` (ephemeral port, retry backoff patched) and verifies the request
path (including a `base_url` already ending with `/chat/completions`), the
`Authorization: Bearer` header, body fields (`model`, `messages`, `tools`,
`tool_choice`, `temperature`, `max_tokens`), tool-call and usage parsing, 401
immediate `LLMError` without key leakage, 429 retry then success, and 5xx
retries then `LLMError`. No live provider was called and no external network
is used by the tests.

## 8. Extra verification probes

| Probe | Command / method | Result |
| --- | --- | --- |
| Hidden-test glob | `./testgen-agent run ... --condition B0 --out /tmp/testgen_accept/b0_hidden --hidden-test-glob '**/*ReferenceTest.java'` | exit 0; `tests.visible = [PriceCalculatorTest.java]`, `tests.hidden = [reference/PriceCalculatorReferenceTest.java]`, the file is moved to `out_dir/hidden_tests/...`, tests total 3, `repo.unchanged = true` |
| Holdout split | `./testgen-agent run ... --condition B0 --out /tmp/testgen_accept/b0_holdout --holdout-fraction 0.25 --split-seed 7` | exit 0; `feedback_count = 29`, `holdout_count = 11`, `evaluation_set = "holdout"`, `mutation_score = 6/11 = 0.5455`, `mutation_score_feedback = 12/29 = 0.4138`, `mutation_score_all = 0.45`; `mutation_summary.json` splits: 29 feedback / 11 holdout |
| Path safety: `out_dir` inside repo | `--out examples/toy-java/out` | exit 1, `testgen-agent: error: out_dir must not be inside the repository: ...`; no output directory created |
| Path safety: target outside repo | `--target ../outside.java` | exit 1, `testgen-agent: error: target source file not found: ...` |
| Invalid condition | `--condition Z9` | exit 2, `argument --condition: invalid condition: 'Z9' (choose from B0, B1, M0, M1)` |
| Missing run for `report` | `./testgen-agent report --run runs/does-not-exist` | exit 1, `testgen-agent: error: report not found: ...` |
| Generated tests vs fake script | compare `generated_tests/*.java` with `write_test` arguments | byte-identical for B1, M0, M1 |
| Patch applies cleanly | `patch -p1 --dry-run < runs/acceptance/m1/tests_patch.diff` on a fresh toy copy | exit 0, patches both generated test files |
| Runtime imports | AST scan of `src/testgen_agent/**/*.py` vs `sys.stdlib_module_names` | non-stdlib imports: `[]` |
| Tool schemas per condition | `tool_names(condition)` | B0/B1: base 7 tools; M0/M1: base + `list_survivors`, `show_mutant` (with `finish` last) |

## 9. Fix applied during the first acceptance pass

Before the post-audit fixes in §12, one minor defect was found and fixed: the
LLM-configuration error message in `src/testgen_agent/llm.py` referred to a
`.env.example` file that does not exist in the repository. The parenthetical
was changed from `(see .env.example; .env is not auto-loaded)` to
`(.env files are not auto-loaded)`. That first pass ran 322 tests. All numbers
in §§1–8 and §11 of this document are from the **post-audit re-run** (§12):
349 tests, fresh `runs/acceptance`, batch and HTML report.

## 10. Known limitations of this acceptance

- **Fake LLM only.** All runs use the deterministic fake LLM on the toy
  project; `is_real_api = false`. These runs validate the engineering loop and
  the condition semantics, not model quality. Do not cite them as experimental
  results.
- **Real API smoke was not run** because `LLM_API_KEY`, `LLM_BASE_URL` and
  `LLM_MODEL` were unset. The `api` path is covered offline by the missing-env
  error-path probe, the committed `tests/test_llm_client.py` (local
  `ThreadingHTTPServer`: path, headers, body, tool-call/usage parsing, 401
  without key leak, 429 retry, 5xx retries, connection errors), and the
  `FakeLLM`/error tests.
- **No `.env.example` file is committed.** The local permission system denies
  writes to that filename, so it was not created and the denial was not
  bypassed. The three required variables (`LLM_BASE_URL`, `LLM_API_KEY`,
  `LLM_MODEL`) and the three-line example content are documented inline in the
  README; see `docs/decisions.md` D-40.
- **Toolchain location deviation.** The expected Homebrew paths
  (`/opt/homebrew/opt/openjdk@17`, `/opt/homebrew/bin/mvn`) were absent; the
  doctor and Java backend resolved Java 17.0.21.1 and Maven 3.9.16 from
  `~/.local` via `PATH` / `~/.local/bin`. `doctor` reports both as `ok`.
- **B0 patch is empty by design** (0 bytes); B1/M0/M1 patches are 6958 bytes.
- **The 3 remaining survivors are equivalent boundary mutants** on the toy
  domain and are labelled `EXECUTED_NOT_DETECTED` in M1. The label is an
  observation only: the line was executed but the mutant was not detected; it
  does not by itself show that assertions are weak — the defect may not
  propagate to an observable output, or the mutant may be equivalent.
- **A single transient PIT failure** (`mvn` exit 1 after ~26 s, no
  `mutations.xml`) was observed once during earlier development and was not
  reproducible (the M1 re-run and three manual PIT repetitions succeeded in
  ~2.4 s each). No retry was added; `run_mutation` records `available = false`
  with a note when no report is produced.
- **Hidden tests and holdout were probed with B0** (in `/tmp`, not in
  `runs/acceptance`): hidden tests are moved out but not executed; holdout
  mutants are excluded from feedback and the final score is computed on the
  holdout set.
- **Toy pom deviation.** The reference test is excluded from the default
  Maven/PIT run by `pom.xml` so G0 stays weak (3 tests); `-Preference-tests`
  re-enables it (17 tests, PIT 37/3). See `examples/toy-java/README.md` and
  `docs/decisions.md` D-34.
- **Timing varies between runs** (e.g. B1 elapsed 23.5–23.6 s and M1
  23.2–24.7 s across the acceptance and batch runs); the numbers in this
  document are from the acceptance runs.

## 11. Evidence index

| Path | Content |
| --- | --- |
| `docs/acceptance-evidence.md` | full raw acceptance evidence |
| `/tmp/postfix_tests.log` | verbose unittest log after the post-audit fixes (349 tests) |
| `/tmp/baseline_tests.log` | pre-audit baseline unittest log (322 tests, 1 skipped) |
| `/tmp/testgen_integration.log` | gated Maven/JaCoCo/PIT integration test log |
| `/tmp/testgen_accept/{b0,b1,m0,m1}.log` | CLI stdout of the four acceptance runs |
| `/tmp/testgen_accept/batch.log`, `report_html.log`, `doctor.log`, `doctor.json` | batch, report, doctor outputs |
| `/tmp/testgen_accept/verify.py`, `verify.log` | artifact + condition-semantics verification script (`ALL CHECKS PASSED`) |
| `/tmp/testgen_accept/toy_java_before.sha256`, `immutable_before.sha256` | sha256 snapshots for the integrity checks |
| `runs/acceptance/{b0,b1,m0,m1}/` | run artifacts (`report.json`, `report.md`, `trace.jsonl`, `tests_patch.diff`, `mutation_summary.json`, `config.json`, `prompts.json`, `generated_tests/`, `hidden_tests/`; M1 also `report.html`) |
| `runs/acceptance/pilot/` | `batch_summary.json`, `batch_summary.csv`, `runs/toy-{b0,b1,m0,m1}/` |

## 12. Post-audit fixes (F1–F11) and re-run results

An independent audit of the F1 base found eleven P1/P2 issues. All were fixed
before this re-run; no pre-existing protected file was modified.

| Fix | Change |
| --- | --- |
| **F1** (P1) | `report.json.rounds[i]` now carries `surviving_mutants` for every condition (B0/B1/M0/M1): a list over the feedback-set survivors with `id`, `file`, `line`, `operator`, `status`, `description`, `diff_summary`; M1 only adds `label` (from the label pass, fallback `UNKNOWN`). `mutation.survivors` is kept. Trace `round_end` carries `survivors_detail_count` and `survivors_detail`. `docs/architecture.md` §3.3/§8/§9/§10 and `docs/experiments.md` §1/§7 updated. |
| **F2** (P2) | `SYSTEM_PROMPT_TEMPLATE` now lists the real base tools (`list_files`, `search_code`, `read_file`, `write_test`, `run_tests`, `get_coverage`, `finish`), removes the nonexistent `list_symbols`, describes `finish` as "end the current round and report a short summary (set stop=true to end the run early)", and mentions no mutation tools. Prompt hash changed from `a413941d…` to `acde12e3…`. |
| **F3** (P2) | `FakeLLM` default usage is now a fixed per-call value independent of message content: `prompt_tokens = 1000`, `completion_tokens = 10 + 20 * len(tool_calls)`, `total = sum` (explicit script `usage` still overrides). Two identical fake B1 runs now report identical `tokens_used` (covered by `tests/test_agent_loop.py`). |
| **F4** (P2) | `read_file` checks `stat().st_size` against `limits.max_file_bytes` first (`ok=false`, `file too large`) and streams the file incrementally, keeping at most `max_read_lines` lines / `max_read_chars` chars without loading the whole file. Unit tests added in `tests/test_tools.py`. |
| **F5** (P2) | `validate_config` now requires every `limits.*` value to be an integer >= 1 (0 and negative raise `ConfigError`); `ToolExecutor._limit` keeps the same invariant defensively (non-positive -> default). Test added in `tests/test_config.py`. |
| **F6** (P2) | `batch.py` module docstring precedence corrected to base config < CLI overrides < manifest defaults < run entry (matches the code, README and D-31). |
| **F7** (P2) | `AgentRunner` now requires an explicit `backend` (`ConfigError` if `None`); CLI and batch construct `get_backend("java")`. `RepoProbe.test_file_suffix` / `LanguageBackend.test_file_suffix` (Java: `".java"`) and `tools.resolve_test_file_suffix` replace the `.java` default; `AgentRunner` raises `BackendError` when no suffix is advertised. The `write_test` schema description is language-neutral. D-03 and `docs/architecture.md` §7 updated. |
| **F8** (P2) | Hardcoded golden metric literals removed from `tests/test_java_backend.py::ToyJavaIntegrationTests` and `tests/test_fake_llm_integration.py`; they now use relational/structural assertions (e.g. `killed > 0`, `survived > 0`, `no_coverage > 0`, `0 < score < 1`, killed round 1 >= round 0, `sum(survivors_by_label) == survived + no_coverage`, test totals grow, generated tests non-empty, `repo.unchanged`). The 3-test G0 structural assertion is kept. |
| **F9** (P2) | New committed `tests/test_llm_client.py` (13 tests) using stdlib `http.server.ThreadingHTTPServer` on `127.0.0.1` with an ephemeral port: path (`/chat/completions`, and a `base_url` already ending with it), `Authorization: Bearer`, body fields (`model`, `messages`, `tools`, `tool_choice=auto`, `temperature`, `max_tokens`), tool-call/usage parsing, 401 immediate `LLMError` without key leak, 429 then success, 5xx retries then `LLMError`, connection-error retries. No external network; backoff patched. |
| **F10** | Removed the leftover build output `examples/toy-java/target/`; `.gitignore` contains `target/` and `runs/`. `examples/toy-java` now contains only its 5 source/config files and its tree hash is unchanged (`45077f34…`). |
| **F11** | `.env.example` is absent because the local permission system denies writes to that filename; the denial was not bypassed. Documented in `docs/decisions.md` D-40 and in §10; README states the three required variables and shows the three-line example block inline. |

Re-run results after the fixes (all commands exited 0):

| Item | Result |
| --- | --- |
| Full suite | `Ran 349 tests in 124.291s — OK (skipped=1)` (was 322 tests); 13 new tests in `test_llm_client.py`, plus new tests for F1–F5/F7 in `test_agent.py`, `test_agent_loop.py`, `test_tools.py`, `test_config.py` |
| Gated real-Maven test | `Ran 1 test in 6.750s — OK` (relational assertions) |
| `doctor` | 6 ok, 1 warn (llm_env unset), 0 fail |
| B0 | `b0_completed`, 1 round, 47.1% / 38.5%, score 0.450, 18/6/16, 3/3 tests, 0 tokens, 6.8 s; round 0 `surviving_mutants`: 22 entries |
| B1 | `max_iters`, 2 rounds, 100% / 100%, score 0.925, 37/3/0, 21/21 tests, 6180 tokens (6/6 calls), 23.6 s; 3 survivors per round, no labels |
| M0 | `max_iters`, 2 rounds, 100% / 100%, score 0.925, 37/3/0, 21/21 tests, 6180 tokens (6/6 calls), 23.8 s; 3 survivors per round, no labels |
| M1 | `max_iters`, 2 rounds, 100% / 100%, score 0.925, 37/3/0, 21/21 tests, 7210 tokens (7/7 calls), 24.7 s; 3 survivors per round labelled `EXECUTED_NOT_DETECTED` |
| Prompt | `prompt_hash = acde12e39158e5cafdb22ed8f92cab3c39bdc5fab3bec0636eead385bbe4b174`, system prompt 1430 chars |
| Batch (`pilot`) | 4 runs, 4 ok, 0 error, tokens=19570, elapsed=76.9 s; table rows B0 0 / B1 6180 / M0 6180 / M1 7210 |
| HTML report | `runs/acceptance/m1/report.html`, 6439 bytes, no external references |
| Integrity | `repo.unchanged = true` for all runs (hash `45077f34…`), 0 `sk-` strings in `runs/acceptance`, `examples/toy-java` unchanged with no `target/` directory |
