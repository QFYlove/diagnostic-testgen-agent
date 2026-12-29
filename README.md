# testgen-agent

`testgen-agent` is a code-agent unit test generation toolkit. It drives a code
agent (an LLM with a small tool set) to write unit tests for one target source
file of a repository, evaluates the result with the test runner, coverage and
mutation testing, and feeds the result back to the agent for the next iteration.

This repository contains the **F1 engineering base**:

- a language-agnostic core (`src/testgen_agent`) written with the **Python 3.11+
  standard library only** (no third-party Python packages),
- a first **Java 17 backend** (Maven + JUnit 5 + JaCoCo + PIT) and a small toy
  Java project (`examples/toy-java`),
- the four experimental conditions **B0 / B1 / M0 / M1** with fixed feedback
  semantics,
- a deterministic **fake LLM** mode for offline runs and tests, and an
  OpenAI-compatible **chat/completions** client for real API runs,
- a CLI (`doctor`, `run`, `batch`, `report`), a test suite (349 tests) and
  documentation under `docs/`.

> **Scope note.** The toy-java runs shipped in `runs/acceptance/` are
> engineering validation runs with the deterministic fake LLM. They are not
> experimental data and must not be reported as benchmark results. The Java
> backend is the **first (pre-experiment) backend** chosen to validate the
> loop; the core is language-agnostic and a second language backend is planned
> (see `docs/next-steps.md`).

## Requirements

| Requirement | Notes |
| --- | --- |
| Python >= 3.11 | The launcher selects `python3.13`, `python3.12`, `python3.11` or `python3` from `PATH` and checks the version. No third-party Python packages are needed (`pyproject.toml` has `dependencies = []`). |
| JDK 17+ | Required by the Java backend. Discovered from `JAVA_HOME`, `PATH`, `/opt/homebrew/opt/openjdk@17`, `/opt/homebrew/opt/openjdk`, `/Library/Java/JavaVirtualMachines/*`, `/usr/libexec/java_home` and `~/.local/bin`. |
| Maven | Discovered from `mvn` on `PATH`, `/opt/homebrew/bin/mvn`, `./mvnw` in the repository, and `~/.local/bin/mvn`. Maven Central must be reachable on the first build (plugins are cached in `~/.m2/repository` afterwards). |
| LLM environment (optional) | Only for `llm.mode = "api"`: `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`. Read from the process environment only; `.env` files are **not** auto-loaded. Offline runs use `llm.mode = "fake"` and need no credentials. |

The API key is read only from the `LLM_API_KEY` environment variable. It is
never written to code, logs, `config.json`, `report.json`, `trace.jsonl` or
docs; `config.json` records only `api_key_set: true|false`.

## Quick start

```bash
# 1. Check the environment (Python, Java, Maven, toy repo, Maven cache, config, LLM env)
./testgen-agent doctor

# 2. Baseline B0: run the original tests only, no LLM call
./testgen-agent run --repo examples/toy-java \
  --target src/main/java/com/example/toy/PriceCalculator.java \
  --condition B0 --out runs/b0 --max-iters 2

# 3. Offline agent run with the deterministic fake LLM (B1, M0 or M1)
./testgen-agent run --repo examples/toy-java \
  --target src/main/java/com/example/toy/PriceCalculator.java \
  --condition M1 --out runs/m1 --max-iters 2 \
  --llm-mode fake --fake-llm-script examples/fake_llm_script_m1.json

# 4. All four conditions from the pilot manifest
./testgen-agent batch --manifest configs/pilot.yaml --out runs/pilot

# 5. Regenerate report.md and write a self-contained report.html
./testgen-agent report --run runs/m1 --html
```

Expected result on this machine (from `docs/acceptance-evidence.md`):

| Condition | stop_reason | line cov | branch cov | mutation score | killed / survived / no_cov | tests | tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| B0 | `b0_completed` | 47.1% | 38.5% | 0.450 | 18 / 6 / 16 | 3/3 | 0 |
| B1 | `max_iters` | 100.0% | 100.0% | 0.925 | 37 / 3 / 0 | 21/21 | 6180 |
| M0 | `max_iters` | 100.0% | 100.0% | 0.925 | 37 / 3 / 0 | 21/21 | 6180 |
| M1 | `max_iters` | 100.0% | 100.0% | 0.925 | 37 / 3 / 0 | 21/21 | 7210 |

The fake LLM scripts are fixed, so B1/M0/M1 end with the same metric numbers; the
conditions differ in what the agent sees and which tools it has (see
`docs/experiments.md`). The fake LLM uses a fixed per-call token count
(`prompt_tokens = 1000`, `completion_tokens = 10 + 20 * len(tool_calls)`), so
B1 and M0 (6 model calls each) report the same `tokens_used` (6180) and M1
(7 calls, one extra `list_survivors`) reports 7210.

## Launcher and Python selection

`./testgen-agent` is a bash launcher. It resolves its own directory, prepends
`./src` to `PYTHONPATH`, picks a Python interpreter >= 3.11 and runs
`python -m testgen_agent "$@"`.

Selection order:

1. If `TESTGEN_PYTHON` is set, that interpreter is used (it must exist and be
   >= 3.11, otherwise the launcher exits 1 with a clear message).
2. Otherwise the first of `python3.13`, `python3.12`, `python3.11`, `python3`
   on `PATH` that reports version >= 3.11.

You can also invoke the package directly:

```bash
PYTHONPATH=/Users/suzuya/Desktop/sad/src /opt/homebrew/bin/python3.13 -m testgen_agent --help
```

## Commands

Run `./testgen-agent <command> --help` for the full flag list.

### `doctor`

```bash
./testgen-agent doctor
./testgen-agent doctor --json
```

Checks, in order: `python`, `java` (>= 17), `maven`, `toy_repo` (pom.xml contains
junit-jupiter, jacoco-maven-plugin, pitest-maven, pitest-junit5-plugin),
`maven_cache` (`~/.m2/repository` has the plugin groups), `config`
(`configs/default.toml` loads and validates), `llm_env` (which of
`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` are set; values are never printed).
Exit code 0 if no check failed, 1 otherwise. A missing LLM environment is a
`warn`, not a failure.

### `run`

```bash
./testgen-agent run --repo REPO --target TARGET --condition {B0,B1,M0,M1} --out OUT [options]
```

| Option | Meaning |
| --- | --- |
| `--max-iters N` | override `agent.max_iters` (default 2) |
| `--token-budget N` | override `agent.token_budget` (default 200000) |
| `--timeout-seconds S` | override `agent.timeout_seconds` (default 1800) |
| `--no-improve-limit N` | override `agent.no_improve_limit` (default 2) |
| `--config FILE.toml` | TOML config file overriding `configs/default.toml` |
| `--llm-mode {api,fake,none}` | override `llm.mode` (default `api`) |
| `--fake-llm-script PATH` | JSON script for `llm.mode=fake`; implies fake mode when `--llm-mode` is not given |
| `--model NAME` | override `LLM_MODEL` |
| `--hidden-test-glob GLOB [GLOB ...]` | hide matching test files from the agent (repeatable) |
| `--holdout-fraction F` | override `evaluation.holdout_fraction` (default 0.0) |
| `--split-seed N` | override `evaluation.split_seed` (default 0) |
| `--keep-sandbox` | keep the temporary sandbox directory |

Exit code 0 when `report.status == "ok"`, 1 when `status == "error"` or on a
`TestgenError` / `OSError` (printed as `testgen-agent: error: ...`); an unknown
condition or missing required argument exits 2 (argparse).

The four conditions on the toy project (same flags as the acceptance runs):

```bash
./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition B0 --out runs/b0 --max-iters 2
./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition B1 --out runs/b1 --max-iters 2 --llm-mode fake --fake-llm-script examples/fake_llm_script.json
./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition M0 --out runs/m0 --max-iters 2 --llm-mode fake --fake-llm-script examples/fake_llm_script.json
./testgen-agent run --repo examples/toy-java --target src/main/java/com/example/toy/PriceCalculator.java --condition M1 --out runs/m1 --max-iters 2 --llm-mode fake --fake-llm-script examples/fake_llm_script_m1.json
```

B0 runs the original tests once (test results, coverage, mutation) and makes
no LLM call. B1/M0/M1 run an initial evaluation, then iterate: feedback ->
model/tool loop -> re-evaluation. See `docs/experiments.md` for the condition
definitions and `docs/architecture.md` for the loop and stop reasons.

### Real API mode

`llm.mode = "api"` (the default in `configs/default.toml`) calls an
OpenAI-compatible `POST {LLM_BASE_URL}/chat/completions` endpoint with the
`Authorization: Bearer $LLM_API_KEY` header and tool calling.

```bash
export LLM_BASE_URL="https://your-openai-compatible-endpoint/v1"
export LLM_API_KEY="..."      # never commit this; .env is not auto-loaded
export LLM_MODEL="your-model"

./testgen-agent run --repo examples/toy-java \
  --target src/main/java/com/example/toy/PriceCalculator.java \
  --condition B1 --out runs/b1-api --max-iters 2 --llm-mode api
```

The three required variables are `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`
(the three-line example above is the content that a `.env.example` would hold).
No `.env.example` file is committed: the local permission system denies writes
to that filename (see `docs/decisions.md` D-40); the variables are documented
inline instead.

The real API path was **not** exercised against a live endpoint during F1
acceptance because no key was available in the environment. The HTTP client
is covered by the committed `tests/test_llm_client.py`, which starts a local
`http.server.ThreadingHTTPServer` on `127.0.0.1` (ephemeral port) and checks
the request path (including a `base_url` already ending with
`/chat/completions`), `Authorization: Bearer` header, body fields (`model`,
`messages`, `tools`, `tool_choice`, `temperature`, `max_tokens`), tool-call and
usage parsing, 401 immediate `LLMError` without key leakage, 429 retry then
success, and 5xx retries then `LLMError`. No external network is used. See
`docs/acceptance.md`.

### Fake LLM mode (offline)

```bash
./testgen-agent run ... --llm-mode fake --fake-llm-script examples/fake_llm_script.json
```

A fake script is a JSON list of response objects (`content`, `tool_calls`,
optional `usage`). `FakeLLM` replays them in order; running past the end raises
`LLMError("fake LLM script exhausted")`, which ends the run with
`stop_reason = "llm_error"` and `status = "error"`. If an item has no `usage`,
tokens are a fixed deterministic per-call value independent of the message
content: `prompt_tokens = 1000`,
`completion_tokens = 10 + 20 * len(tool_calls)`,
`total_tokens = prompt_tokens + completion_tokens`. An explicit `usage` entry
in the script item still overrides these values.
Runs made this way have `llm_kind = "fake"`, `is_real_api = false` and
`model.model = "fake"` in `report.json` / `config.json`.

### `batch`

```bash
./testgen-agent batch --manifest configs/pilot.yaml --out runs/pilot
```

Runs every manifest entry sequentially. Manifest keys: top level `name`,
`defaults`, `runs`; each run needs `id`, `repo`, `target`, `condition` and may
set `repeats` (default 1) and the override keys `max_iters`, `token_budget`,
`timeout_seconds`, `llm_mode`, `fake_llm_script`. A `fake_llm_script` without
an explicit `llm_mode` selects fake mode. Relative `repo` and
`fake_llm_script` paths are resolved against the current directory, then the
manifest directory, then its parent. Precedence (lowest to highest): base
config file < CLI overrides < manifest `defaults` < run entry.

Outputs: `batch_summary.json`, `batch_summary.csv` (27 columns) and one
directory per run under `<out>/runs/<run_id>/` (`<id>` when `repeats == 1`,
`<id>-r<n>` when `repeats > 1`). One failing run is recorded as
`status = "error"` and the batch continues; exit code 1 if any run errored.

### `report`

```bash
./testgen-agent report --run runs/m1 --html
```

Loads `report.json` from a run directory (or an explicit `report.json` path),
re-writes `report.md`, and with `--html` writes a self-contained `report.html`
next to it (inline CSS only, no scripts, links, fonts or external URLs; all
values HTML-escaped).

## Configuration

Defaults live in `configs/default.toml` and mirror `DEFAULT_CONFIG` in
`src/testgen_agent/config.py`. Precedence: `DEFAULT_CONFIG` <
`configs/default.toml` < explicit `--config` TOML < CLI/API overrides (`None`
values are ignored; mappings are deep-merged; lists are replaced).

| Section | Key | Default | Meaning |
| --- | --- | --- | --- |
| `llm` | `mode` | `"api"` | `api` \| `fake` \| `none` |
| `llm` | `temperature` | `0.0` | 0..2 |
| `llm` | `max_tokens` | `2048` | completion token cap per request |
| `llm` | `timeout_seconds` | `120` | per-request HTTP timeout |
| `llm` | `max_retries` | `3` | retries for 429 / 5xx / network errors |
| `agent` | `max_iters` | `2` | feedback iterations (B1/M0/M1) |
| `agent` | `max_model_calls_per_iter` | `8` | model calls per iteration |
| `agent` | `max_model_calls_total` | `40` | model calls per run |
| `agent` | `max_tool_calls_per_iter` | `30` | tool calls per iteration |
| `agent` | `token_budget` | `200000` | hard token budget for the run |
| `agent` | `timeout_seconds` | `1800` | wall-clock budget for the run |
| `agent` | `no_improve_limit` | `2` | stop after N iterations without improvement |
| `execution` | `test_timeout_s` | `300` | timeout for `mvn test` (run_tests) |
| `execution` | `coverage_timeout_s` | `300` | timeout for coverage collection |
| `execution` | `mutation_timeout_s` | `900` | timeout for PIT |
| `limits` | `max_file_bytes` | `200000` | max size of one `write_test` payload; `read_file` rejects files larger than this |
| `limits` | `max_read_lines` | `400` | max lines per `read_file` call |
| `limits` | `max_read_chars` | `8000` | max chars returned by `read_file` |
| `limits` | `max_search_results` | `50` | max `search_code` matches |
| `limits` | `max_tool_output_chars` | `8000` | cap for tool `data` text payloads |
| `limits` | `raw_tail_chars` | `2000` | cap for `raw_tail` in every tool result |
| `evaluation` | `hidden_test_globs` | `[]` | globs of test files to hide from the agent |
| `evaluation` | `holdout_fraction` | `0.0` | fraction of mutants held out from feedback |
| `evaluation` | `split_seed` | `0` | seed for the deterministic mutant split |

`validate_config` is strict: all sections and keys above must be present,
unknown sections/keys are rejected, booleans are not accepted as integers,
`holdout_fraction` must be in [0, 1], and every `limits.*` value must be an
integer >= 1 (0 and negative values are rejected). A partial config dict is an
error; use `load_config` to merge onto the defaults.

## Directory structure

```text
.
├── testgen-agent                 # bash launcher (python selection + PYTHONPATH)
├── pyproject.toml                # package metadata; dependencies = []
├── .gitignore                    # runs/, .env, target/, __pycache__/, *.pyc ...
├── README.md
├── configs/
│   ├── default.toml              # default configuration (mirrors DEFAULT_CONFIG)
│   └── pilot.yaml                # pilot batch manifest: B0/B1/M0/M1 on toy-java
├── examples/
│   ├── fake_llm_script.json      # fake LLM script for B1 / M0
│   ├── fake_llm_script_m1.json   # fake LLM script for M1 (calls list_survivors)
│   └── toy-java/                 # toy Java 17 / Maven / JUnit 5 project
│       ├── pom.xml               # compiler 17, surefire, jacoco, pitest
│       ├── README.md
│       └── src/main/java/com/example/toy/PriceCalculator.java
│           src/test/java/com/example/toy/PriceCalculatorTest.java            # G0, 3 tests
│           src/test/java/com/example/toy/reference/PriceCalculatorReferenceTest.java
├── src/testgen_agent/            # runtime package (stdlib only)
│   ├── __init__.py  __main__.py  cli.py  agent.py  tools.py
│   ├── prompts.py  conditions.py  config.py  yaml_lite.py
│   ├── sandbox.py  trace.py  llm.py  metrics.py  mutation_labels.py
│   ├── models.py  errors.py  report.py  html_report.py  batch.py  doctor.py
│   └── backends/
│       ├── __init__.py           # get_backend(language) registry
│       ├── base.py               # RepoProbe + LanguageBackend ABC
│       └── java.py               # Java 17 / Maven / JUnit 5 / JaCoCo / PIT backend
├── tests/                        # stdlib unittest suite (349 tests) + fixtures/
├── docs/
│   ├── architecture.md  experiments.md  decisions.md
│   ├── acceptance.md  acceptance-evidence.md  next-steps.md
│   └── (pre-existing proposal / plan documents)
└── runs/                         # gitignored run artifacts (runs/acceptance, runs/dev)
```

## Run artifacts

Every `run` writes to `--out`:

| File / dir | Content |
| --- | --- |
| `report.json` | machine-readable report; schema in `docs/architecture.md` §9 |
| `report.md` | human-readable summary (budget, repo hashes, rounds, final metrics, mutation counts, M1 legend) |
| `config.json` | effective config, `llm` block (`mode`, `model`, `llm_kind`, `is_real_api`, `temperature`, `max_tokens`) and `env` summary (`base_url_set`, `base_url_host`, `api_key_set`, `model_set`, `model`) — never the key |
| `trace.jsonl` | one JSON object per line: `ts` (UTC ISO), `run_id`, `event`, event fields; secrets redacted |
| `tests_patch.diff` | unified diff of generated test files against the original repository (new files use `--- /dev/null`); **empty for B0** because B0 generates no tests |
| `mutation_summary.json` | all mutants with `id`, `file`, `line`, `operator`, `description`, `diff_summary`, `status`, `raw_status`, `method`, `killing_test`, `split`; M1 adds `label`, `evidence` and `labels_summary` |
| `generated_tests/` | copies of the files written under the generated test root (empty for B0) |
| `hidden_tests/` | test files matched by `hidden_test_globs`, moved out of the sandbox (empty when no glob matches) |
| `prompts.json` | `prompt_version`, `prompt_hash`, `condition`, `used`, `system_prompt`, `feedback` list (B1/M0/M1; `used=false` and empty for B0) |
| `report.html` | optional, written by `report --run <dir> --html`; self-contained, no external references |

`batch` additionally writes `batch_summary.json` and `batch_summary.csv` at the
batch output root and per-run directories under `runs/<run_id>/`.

The original repository is never modified: it is copied to a temporary
sandbox, the agent can only write inside the sandbox's generated test root,
and the repository tree hash is compared before and after the run
(`report.repo.unchanged`, `report.repo.changed_paths`).

## Running the test suite

The tests use stdlib `unittest` only (no pytest fixtures, no real API), and
are runnable with `unittest discover` or pytest. The Maven/PIT integration
tests use the local Maven cache; on a cold cache Maven Central is contacted to
download plugins.

```bash
cd /Users/suzuya/Desktop/sad
PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest discover -s tests -v
```

Result during F1 acceptance: `Ran 349 tests in 124.291s — OK (skipped=1)`.

- The single skipped test is the opt-in real Maven/JaCoCo/PIT integration test
  in `tests/test_java_backend.py`. Run it explicitly with:

  ```bash
  PYTHONPATH=src TESTGEN_JAVA_INTEGRATION=1 /opt/homebrew/bin/python3.13 \
    -m unittest tests.test_java_backend.ToyJavaIntegrationTests -v
  ```

- `tests/test_fake_llm_integration.py` and `tests/test_batch.py`
  (`BatchToyJavaIntegrationTests`) also run the real Maven/JaCoCo/PIT loop on
  `examples/toy-java`; they are skipped automatically when Java 17+ / Maven is
  unavailable. This is why the full suite takes about two minutes.
- Unit tests that need no Java/Maven run in a few seconds, e.g.
  `PYTHONPATH=src /opt/homebrew/bin/python3.13 -m unittest tests.test_config tests.test_metrics tests.test_mutation_labels -v`.

## Limitations

- **F1 engineering base only.** No repetitions/statistics, no external
  baselines (one-shot LLM, Pynguin), no multi-repo evaluation, no paired G0
  generation round; see `docs/next-steps.md`.
- **Java backend only.** Maven projects only (Gradle is rejected with a clear
  error); JUnit 5 + JaCoCo + PIT. The core (`LanguageBackend`, `RepoProbe`,
  agent loop, tools, metrics, reports) is language-agnostic, but no second
  backend exists yet.
- **Real API path not smoke-tested live** in F1 acceptance (no key in the
  environment). The HTTP client is covered by committed tests against a local
  `ThreadingHTTPServer` (`tests/test_llm_client.py`); the missing-env error
  path and `FakeLLM` are covered as well.
- **PIT cannot apply a single mutant to source** (`supports_apply_mutant =
  False`); `apply_mutant` / `revert_mutant` raise `NotImplementedError`.
  `diff_summary` is the PIT description plus the original source line, not an
  exact source diff (PIT's XML report has no mutated source text).
- **M1 labels are line-level approximations** from JaCoCo (`line_details`,
  `covered_lines`, `uncovered_lines`); when the line cannot be mapped reliably
  the label is `UNKNOWN` (never guessed). `EXECUTED_NOT_DETECTED` is an
  observation only: the mutated line was executed but the mutant was not
  detected. It does not by itself show that assertions are weak — the defect
  may not propagate to an observable output, or the mutant may be equivalent.
- **Hidden tests are hidden, not executed.** Files matching
  `hidden_test_globs` are moved out of the sandbox to `out_dir/hidden_tests/`
  and are never visible to the agent; F1 does not run them against the
  generated tests.
- **Holdout split exists but is off by default** (`holdout_fraction = 0.0`).
  When enabled, holdout mutants are excluded from feedback and tools and the
  final `mutation_score` is computed on the holdout set; mutation testing is
  re-run at every evaluation rather than scoring a frozen mutant set offline.
- **Fake LLM token counts are deterministic fixed per-call values**
  (`prompt_tokens = 1000`, `completion_tokens = 10 + 20 * len(tool_calls)`),
  not tokenizer counts. Real API runs use the server's `usage` block.
- **`yaml_lite` is a YAML subset** (comments, nested mappings, block lists,
  inline lists, quoted strings, scalars; tabs rejected); it raises
  `ValueError` with the offending line number.
- **Batch runs are sequential.**
- **PIT reliability.** A single transient PIT failure (`mvn` exit 1, no
  `mutations.xml`) was observed once during development and was not
  reproducible; when no report is produced, `run_mutation` returns
  `available = false` with a note and the round records `mutation.available =
  false` rather than pretending to succeed.
- **B0 `tests_patch.diff` is empty by design** (B0 generates no tests).

## Common errors

| Symptom | Message (stderr / report) | Fix |
| --- | --- | --- |
| No JDK / JDK too old | `No Java runtime found (Java 17+ is required)...` or `Java 17+ is required by the Java backend, but only older Java was found: ...` | Install OpenJDK 17 (`brew install openjdk@17`) or set `JAVA_HOME` to a JDK 17+ home; check with `./testgen-agent doctor`. |
| No Maven | ``Maven executable not found (looked for `mvn` on PATH, /opt/homebrew/bin/mvn, ./mvnw)...`` | Install Maven (`brew install maven`) or add an executable `mvnw` at the repo root. |
| Missing LLM env in `api` mode | `LLM API mode is missing required environment variable(s): LLM_BASE_URL, LLM_API_KEY, LLM_MODEL. Export them in your shell (.env files are not auto-loaded)...`; exit 1, `status="error"`, `stop_reason="llm_error"`, `rounds=0`, `repo.unchanged=true` | `export` the three variables, or use `--llm-mode fake --fake-llm-script PATH` for offline runs. |
| Maven build / test compile failure | `run_tests` returns `ok=false`; `note` contains `no Surefire test reports were produced (build or compilation failure?); mvn exit code N`; `stdout_tail` has the compiler output; `get_coverage` returns `available=false` with a note | Read the `run_tests` result (`stdout_tail` / `failures`), fix the generated test, and run tests again. Note: PIT's `mutationCoverage` goal does not compile tests itself, so if main classes were compiled earlier PIT can emit a report where every mutant is `no_coverage`. |
| PIT timeout | `PIT mutation run timed out after 900s; PIT report not found at target/pit-reports/mutations.xml`, or `PIT run timed out after 900s; the report may be partial`; `mutation.available` is `false` or the summary is partial | Increase `execution.mutation_timeout_s` in a TOML config, or narrow the target. A run where PIT produced no report is recorded with `available=false`, never as success. |
| Fake LLM script exhausted | `LLMError: fake LLM script exhausted`; `stop_reason="llm_error"`, `status="error"` | Add more response items to the JSON script (each iteration consumes one item per model call; the M1 script includes a `list_survivors` call). |
| Gradle-only repository | `Gradle build is not supported by the F1 Java backend; Maven pom.xml is required` | Use a Maven project (`pom.xml`); Gradle is not implemented in F1. |
| `--out` inside the repository | `testgen-agent: error: out_dir must not be inside the repository: ...` (exit 1) | Choose an output directory outside the repo (e.g. `runs/` at the project root). |
| Target not found / outside repo | `testgen-agent: error: target source file not found: ...` (exit 1) | Pass a path relative to `--repo` that exists inside the repository and ends with `.java`. |
| Invalid condition | `argument --condition: invalid condition: 'Z9' (choose from B0, B1, M0, M1)` (exit 2) | Use `B0`, `B1`, `M0` or `M1`. |
| Bad config | `testgen-agent: error: ...` (e.g. `unknown config section(s): ...`, `agent.token_budget must be >= 0`, `limits.max_read_lines must be >= 1`) | Fix the TOML / override; see the validation rules above. |
| Fake mode without a script | `ConfigError: llm.mode='fake' requires fake_script_path` | Pass `--fake-llm-script PATH`. |

## Documentation

| Document | Content |
| --- | --- |
| `docs/architecture.md` | component boundaries and module map, phases, loop and hard limits, tools, sandbox/security model, `LanguageBackend` interface and how to add a backend, data flow and trace events, `report.json` schema, condition-to-tool/feedback mapping |
| `docs/experiments.md` | condition definitions and feedback matrix, metric formulas, G0, hidden tests, feedback/holdout split, M1 label rules and caveat, budget, stop reasons, what is not implemented yet |
| `docs/decisions.md` | numbered design decisions (D-01 ...) with rationale and consequences |
| `docs/acceptance.md` | the exact commands run during F1 acceptance and their actual results |
| `docs/acceptance-evidence.md` | raw acceptance evidence (pre-existing, produced during acceptance) |
| `docs/next-steps.md` | concrete steps from F1 to pilot and formal experiment (not yet done) |
