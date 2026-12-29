# Design decisions

Numbered decisions for the F1 engineering base, with the rationale and the
consequence of each. Decisions were taken while building F1; where a decision
is a scope limitation it is marked as such and carried into
`docs/next-steps.md`.

## Runtime and packaging

### D-01 — Runtime uses the Python 3.11+ standard library only

- **Decision.** All runtime code under `src/testgen_agent` imports only the
  Python 3.11+ standard library. `pyproject.toml` declares `dependencies = []`.
  An AST audit of the package reports no non-stdlib imports.
- **Rationale.** Zero installation friction, reproducible offline runs, no
  dependency supply-chain surface, and `tomllib` is in the standard library from
  3.11. The HTTP client uses `urllib`, XML parsing uses `xml.etree`, the YAML
  subset loader and the small YAML/TOML handling are in-package.
- **Consequence.** The YAML support is a subset (`yaml_lite`, see D-30), there
  is no `python-dotenv` (see D-20), no LangChain-style framework, and the test
  suite uses `unittest` (runnable under pytest as well).

### D-02 — Launcher selects a Python >= 3.11 interpreter

- **Decision.** `./testgen-agent` is a bash launcher that resolves its own
  directory, prepends `./src` to `PYTHONPATH`, and runs
  `python -m testgen_agent "$@"`. It uses `TESTGEN_PYTHON` if set (must exist
  and be >= 3.11, else exit 1 with a clear message), otherwise the first of
  `python3.13`, `python3.12`, `python3.11`, `python3` on `PATH` whose version
  is >= 3.11. If none qualifies it prints an actionable error and exits 1.
- **Rationale.** `/usr/bin/python3` on macOS is 3.9.6 and cannot run the code;
  users should not have to remember which interpreter to call.
- **Consequence.** `TESTGEN_PYTHON=/usr/bin/python3 ./testgen-agent ...` exits 1
  with `is older than Python 3.11`. The package can still be invoked directly
  with `PYTHONPATH=src python3.13 -m testgen_agent`.

### D-03 — Java-first is a preliminary (pre-experiment) backend choice, not a language commitment

- **Decision.** The first backend is Java 17 (Maven + JUnit 5 + JaCoCo + PIT)
  and the toy project is Java. This is an engineering choice for F1 only. The
  core (agent loop, tools, prompts, metrics, labels, reports, sandbox,
  `LanguageBackend`/`RepoProbe` abstraction) must stay language-agnostic; a
  second language backend is planned.
- **Rationale.** Java has a mature, well-documented, XML-reporting stack
  (Surefire, JaCoCo, PIT) that makes the first end-to-end loop verifiable with
  real tooling. The research plan's final project set may use another language
  (the plan document discusses Python tooling such as pytest, coverage.py and
  mutmut); no final language commitment is made here.
- **Consequence.** Backend-specific assumptions are confined to
  `backends/java.py` and `examples/toy-java`. The test file suffix is
  advertised by the backend/probe (`RepoProbe.test_file_suffix` and
  `LanguageBackend.test_file_suffix`, resolved by
  `tools.resolve_test_file_suffix`; the Java backend sets `".java"`);
  `AgentRunner` requires an explicit `backend` (`ConfigError` if `None`) and
  the CLI/batch runner construct `get_backend("java")`; and the `write_test`
  schema description is language-neutral ("end with the test file suffix
  required by the language backend"). The core no longer carries a `.java`
  default (see `docs/architecture.md` §7). Adding Python requires a backend,
  registry entry and a way to select the backend (see `docs/next-steps.md`
  step 1).

### D-04 — Maven only in F1; no Gradle wrapper

- **Decision.** `JavaBackend.probe` requires `pom.xml`. A repository with only
  `build.gradle` / `build.gradle.kts` raises
  `Gradle build is not supported by the F1 Java backend; Maven pom.xml is
  required`. Maven discovery includes `mvn` on `PATH`, `/opt/homebrew/bin/mvn`,
  `<repo>/mvnw` (executable) and `~/.local/bin/mvn`.
- **Rationale.** The toy and the F1 scope use Maven; supporting Gradle adds a
  second build model, plugin configuration and report layout that the toy does
  not exercise.
- **Consequence.** Gradle projects cannot be run in F1; this is a scope
  limitation, not a design claim about Gradle.

### D-05 — PIT XML report mapping

- **Decision.** `run_mutation` runs
  `mvn -B org.pitest:pitest-maven:mutationCoverage -DtargetClasses=<target_class>
  -DtargetTests=<package>.** -DoutputFormats=XML -DtimestampedReports=false
  -DfailWhenNoMutations=false -DreportsDirectory=target/pit-reports` and parses
  `target/pit-reports/mutations.xml`. Status map: `KILLED -> killed`,
  `SURVIVED -> survived`, `NO_COVERAGE -> no_coverage`, `TIMED_OUT -> timeout`,
  anything else -> `other` (raw value kept in `raw_status`). Mutant id is
  `"m-" + sha1("sourceFile|mutatedClass|mutatedMethod|lineNumber|operator|description|indexes_joined")[:12]`
  (the payload is the seven fields joined by `|`); `operator` is the short
  mutator class name; `file` is the repo-relative source path when reliably
  locatable (target path, class path under `src/main/java`, unique basename
  match), otherwise PIT's `sourceFile`. Only mutants of the target class
  (including nested classes) are kept. `report_path` is repo-relative
  (`target/pit-reports/mutations.xml`).
- **Rationale.** XML is machine-readable and stable across PIT versions;
  deterministic ids make the mutant set comparable across runs and are the
  basis of the holdout split.
- **Consequence.** Two mutants with identical `(sourceFile, class, method,
  line, operator, description, indexes)` would collide; PIT's indexes
  distinguish mutants on the same line. The id does not include the PIT
  version or status, so status changes (killed/survived) map to the same id.
  On this machine `-DtargetClasses` / `-DtargetTests` were verified to
  override the pom configuration.

### D-06 — PIT cannot apply a single mutant to source: `supports_apply_mutant = False`

- **Decision.** `LanguageBackend.supports_apply_mutant` defaults to `False` and
  `JavaBackend` keeps it `False`. `apply_mutant` / `revert_mutant` raise
  `NotImplementedError`.
- **Rationale.** PIT's XML report contains a description of the mutation but no
  mutated source text, and PIT does not expose a supported single-mutant apply
  API for this workflow. Implementing apply/revert would require re-implementing
  mutators.
- **Consequence.** Any future workflow that needs to apply a mutant (e.g.
  checking whether a specific test kills a specific mutant by running it against
  the mutated source) must either use the mutation tool's own selection
  (PIT `-Dmutators` / target filtering) or add a backend that can apply
  mutants. F1 never applies mutants to source.

### D-07 — `diff_summary` is a description plus the original source line, not a source diff

- **Decision.** For each mutant,
  `diff_summary = "line N [Mutator] description | source: <original line>"`
  (source line truncated to 120 chars; `(source line not available)` if the
  file/line cannot be read). This is documented in `mutation_summary.json.note`
  and in `MutationSummary.note`.
- **Rationale.** PIT XML has no mutated source text, so a real unified diff
  cannot be produced without re-implementing mutators. The description plus the
  original line is the most faithful information available and is honest about
  being a summary.
- **Consequence.** Feedback prompts label the field `diff=`; tool results use
  the key `diff_summary`. Documentation and reports must not present it as an
  exact source diff.

## Conditions, prompts and labels

### D-08 — Condition semantics are fixed and enforced by construction

- **Decision.** `CONDITION_SPECS` encodes, per condition, `uses_llm`,
  `shows_coverage`, `shows_mutants`, `shows_labels`, `has_mutation_tools`.
  B0 = original tests only, no LLM. B1 = test results + coverage only; no
  mutation wording anywhere in prompts/tool results and no mutation tools.
  M0 = B1 + feedback-split surviving mutants + `list_survivors`/`show_mutant`.
  M1 = M0 + per-survivor label, label summary and legend. B1/M0/M1 share the
  same model settings, system prompt, feedback skeleton, budgets, iteration
  limit and termination rules.
- **Rationale.** The comparison B1 vs M0 vs M1 must differ only in the
  condition-specific feedback content and tools; otherwise the experiment is
  confounded.
- **Consequence.** Tools and feedback are generated from the same
  `ConditionSpec`; tests assert that B1 prompts and tool results match no
  `mutant|mutation|survivor` regex (the acceptance check also included `kill`),
  that B1 has 7 tools, and that M0/M1 have 9 with `finish` last. Round records
  still record mutation metrics and the per-round `surviving_mutants` list for
  all conditions (not agent-facing; M1 adds `label`). The shared prompt hash
  is `acde12e3...` in the acceptance runs.

### D-09 — M1 labels use line-level coverage and never guess

- **Decision.** `compute_coverage_label` applies the ordered rules in
  `docs/experiments.md` §6: missing coverage -> `UNKNOWN`; PIT `no_coverage` ->
  `UNCOVERED`; `survived` + `line_details[line].ci > 0` ->
  `EXECUTED_NOT_DETECTED` (else `UNCOVERED`); fallback to `covered_lines` /
  `uncovered_lines`; line not in the report -> `UNKNOWN`; other status ->
  `UNKNOWN`. Every label carries an `evidence` dict with `reason`.
- **Rationale.** PIT reports a line number; JaCoCo reports line-level
  instruction/branch counters. Instruction-level or bytecode-level mapping of a
  mutant to coverage is not available without deeper tooling, so the label is a
  line-level approximation. When the line cannot be mapped reliably, guessing
  would corrupt the experiment.
- **Consequence.** Labels are per feedback survivor only (holdout mutants are
  not labelled). `EXECUTED_NOT_DETECTED` is an observation only: the line was
  executed but the mutant was not detected; it does not by itself show that
  assertions are weak — the defect may not propagate to an observable output,
  or the mutant may be equivalent. The legend with this caveat is included in
  the M1 feedback, `report.md` and `report.html`; the label is never described
  as proof of insufficient assertions. In the toy, the 3 remaining survivors
  are `EXECUTED_NOT_DETECTED` and are documented as equivalent on the tested
  domain.

### D-10 — Prompt version and hash

- **Decision.** `PROMPT_VERSION = "f1.0"`;
  `prompt_hash = sha256(SYSTEM_PROMPT_TEMPLATE + FEEDBACK_TEMPLATE)`. Both are
  written to `report.json.prompt` and `prompts.json`. The system prompt and
  feedback skeleton are shared by B1/M0/M1; the condition-specific section is
  appended by `build_feedback_message`. The system prompt lists exactly the
  seven base tools (`list_files`, `search_code`, `read_file`, `write_test`,
  `run_tests`, `get_coverage`, `finish`) and describes `finish` as ending the
  current round (`stop=true` ends the run early); it never mentions mutation
  tools.
- **Rationale.** Prompts are part of the experimental treatment; runs must be
  attributable to an exact prompt revision. Hashing the templates (not the
  rendered text) gives one stable identifier across conditions and runs.
- **Consequence.** Any edit to either template changes the hash; there is no
  prompt registry or review workflow yet (see `docs/next-steps.md`).

### D-11 — B1 wording guard is enforced and tested

- **Decision.** For B1, `prompts.json` (system prompt + feedback) and all
  agent-facing trace events (`model_call`, `tool_call`) must contain no
  `mutant|mutation|survivor` (case-insensitive) wording; the mutation tools are
  not in the B1 tool schema. The `round_end` trace event and `report.json`
  rounds still record mutation metrics.
- **Rationale.** B1 is the "conventional feedback" baseline; leaking mutation
  information through wording or tools would make the comparison meaningless.
- **Consequence.** The guard is verified by unit/integration tests over every
  FakeLLM request (regex `mutant|mutation|survivor`) and on the acceptance
  artifacts (0 matches for `mutant|mutation|survivor|kill` in B1 prompts and
  tool events).

### D-12 — Hidden tests default to empty; hidden files are moved out, not executed

- **Decision.** `evaluation.hidden_test_globs = []` by default. Matching test
  files are moved from the sandbox copy to `out_dir/hidden_tests/` during
  PREPARE; `tests.hidden` / `tests.visible` record the split. F1 does not run
  hidden tests against the generated tests.
- **Rationale.** Hidden tests must not leak to the agent (usage mode); running
  them for evaluation (evaluation mode) is a separate feature that needs its
  own harness and pass-rate metric. Keeping the default empty avoids surprising
  behavior for the toy (whose reference test is excluded from the default Maven
  run by the pom, not by the agent config).
- **Consequence.** To hide the toy reference test, pass
  `--hidden-test-glob "**/*ReferenceTest.java"`. Evaluation in F1 uses the
  visible original tests + generated tests.

### D-13 — Holdout split is deterministic and off by default

- **Decision.** `evaluation.holdout_fraction = 0.0`, `evaluation.split_seed = 0`
  by default (all mutants in feedback). `split_mutants` uses
  `bucket = int(sha256(f"{seed}:{id}").hexdigest()[:16], 16) / 2**64` and puts
  the mutant in holdout when `bucket < holdout_fraction`; `<= 0` puts all in
  feedback, `>= 1` puts all in holdout. Holdout mutants are excluded from
  feedback and mutation tools. `metrics.mutation_score` uses the holdout set
  when it exists, otherwise all mutants.
- **Rationale.** A deterministic hash split is reproducible across machines
  and independent of mutant order; the default 0.0 keeps the F1 toy loop simple
  and matches the "feedback sees all mutants" baseline.
- **Consequence.** With a holdout configured, the agent optimizes the feedback
  split and the reported `mutation_score` is the holdout score; `mutation_score_feedback`,
  `mutation_score_holdout`, `mutation_score_all` are all reported. Freezing the
  mutant set and scoring offline per round is a next step (see
  `docs/next-steps.md`).

### D-14 — Holdout-aware metric fields are explicit

- **Decision.** `metrics.mutation_counts` (and round `mutation` counts) refer to
  the evaluated set (holdout if configured, else all) so they stay consistent
  with `metrics.mutation_score`; `metrics.mutation_counts_all` holds the
  all-mutant counts; `mutation_score_feedback`, `mutation_score_holdout`,
  `mutation_score_all` are recorded separately.
- **Rationale.** Reporting counts from one set and a score from another is a
  classic source of inconsistency; making both explicit avoids ambiguity.
- **Consequence.** With `holdout_fraction = 0` (the default) the two count
  objects are identical. `evaluation_set` states `"holdout"`, `"all"` or
  `"none"`.

### D-15 — M0/M1 mutation tools expose only the feedback split

- **Decision.** `list_survivors` and `show_mutant` read `_feedback_pool()`,
  which excludes holdout ids and ids not in `feedback_ids`. A holdout or
  unknown id returns `ok=false` with `mutant <id> not found in feedback set`.
  M0 items never include label keys; M1 items include `label` + `evidence`
  (fallback `UNKNOWN` with `reason = "label_not_computed"` for a survivor
  without a computed label). `list_survivors` for M1 also returns
  `labels_summary`.
- **Rationale.** The holdout split is only meaningful if the agent cannot
  inspect or target holdout mutants; tool-level filtering is the enforcement
  point.
- **Consequence.** Tool results are always drawn from the same feedback set as
  the prompt section.

## Loop, budgets and stop reasons

### D-16 — `token_budget` is hard; mutation time is cost, not model budget

- **Decision.** `agent.token_budget` is checked against cumulative
  `usage.total_tokens` before each iteration, before each `llm.chat` and after
  tool execution; `budget <= 0` is immediately exhausted. The execution
  timeouts (`test_timeout_s`, `coverage_timeout_s`, `mutation_timeout_s`) only
  bound backend subprocesses and do not consume tokens, model calls or
  iterations.
- **Rationale.** Model cost is the resource the experiment controls; mutation
  and test execution time are measured cost but should not silently consume the
  model's budget. The check-before-call design keeps the budget hard.
- **Consequence.** A run may overshoot the token budget by at most the tokens
  of the last model call. `budget_exhausted` is the stop reason when the budget
  is reached. Execution time appears in `elapsed_s` / `duration_s`.

### D-17 — Token counting comes from the API `usage` block

- **Decision.** `ChatCompletionsClient` reads `usage.prompt_tokens`,
  `usage.completion_tokens`, `usage.total_tokens` from the response (total
  derived as prompt + completion when absent). No client-side tokenizer is
  used. `LLMUsage.add` accumulates prompt, completion and total.
- **Rationale.** The provider's usage is the authoritative billing and budget
  figure; a client tokenizer would differ per model.
- **Consequence.** Budget enforcement depends on the endpoint returning a
  `usage` block; a missing block counts as 0 tokens for that call. The fake LLM
  uses a fixed deterministic per-call value (D-18).

### D-18 — Deterministic fake LLM usage is a fixed per-call value

- **Decision.** When a fake script item has no `usage`, `FakeLLM` returns a
  fixed deterministic per-call usage that is independent of the message
  content: `prompt_tokens = 1000`,
  `completion_tokens = 10 + 20 * len(tool_calls)`, `total = prompt +
  completion`. Script items may provide an explicit `usage` dict to override.
- **Rationale.** Offline runs must exercise the budget, per-round token deltas
  and token-based stopping deterministically, without a tokenizer dependency.
  An earlier message-content-based estimate made `tokens_used` vary between
  otherwise identical runs because the feedback message contains elapsed time
  and Maven output; a fixed per-call value makes repeated fake runs identical.
- **Consequence.** Fake-mode token counts are a pure function of the number of
  model calls and their tool-call counts: on the toy acceptance runs B1 and M0
  (6 calls, one tool call each) report 6180 and M1 (7 calls) reports 7210.
  They are not comparable to real API billing. Runs are marked
  `llm_kind = "fake"` and `is_real_api = false`.

### D-19 — Fake vs real API marking (`is_real_api`, `llm_kind`)

- **Decision.** `report.model.llm_kind` and `config.json.llm.llm_kind` are
  `none`, `fake` or `api`. `report.is_real_api` and `report.model.is_real_api`
  are `true` only when `llm_kind == "api"`. `model.model` is `"fake"` for the
  fake LLM, `""` for B0/none. A `fake_llm_script` without an explicit
  `llm_mode` selects `llm.mode = "fake"` in the CLI (`--fake-llm-script`) and
  in the batch manifest. `AgentRunner._normalize_config` also accepts an
  `llm.fake_script_path` convenience key, but it only supplies the script
  path; `llm.mode` still decides whether the fake LLM is used.
- **Rationale.** Engineering runs with the fake LLM must never be mistaken for
  real model results; the flag makes the distinction machine-checkable.
- **Consequence.** All acceptance runs have `is_real_api = false`; any analysis
  must filter on it. Fake-script runs do not need credentials.

### D-20 — No automatic `.env` loading

- **Decision.** `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL` are read only
  from the process environment. `.env` is listed in `.gitignore`; no file is
  auto-loaded. No `.env.example` file is committed either: the local
  permission system denies writes to that filename (D-40), so the three
  variables are documented inline in the README instead. The
  missing-environment error message says `.env files are not
  auto-loaded`.
- **Rationale.** Avoid a dependency and avoid silently picking up a key file
  from the working directory; explicit `export` is auditable.
- **Consequence.** Users must `export` the variables in the shell (or use
  `env VAR=... ./testgen-agent ...`). `doctor` warns when they are missing.

### D-21 — No-progress signal is branch coverage or feedback mutation score

- **Decision.** `_is_progress(prev, cur)` is true when branch coverage strictly
  increases or the feedback-set mutation score strictly increases
  (`cur > prev + 1e-9`; a numeric current with `null` previous counts as
  improvement). `no_progress` is set when `no_improve_limit` consecutive
  iterations show no improvement, only if `iteration + 1 < max_iters` and
  `no_improve_limit > 0`. Default `no_improve_limit = 2`.
- **Rationale.** Coverage alone can saturate while mutation score still
  improves, and mutation score alone may be unavailable; using both gives a
  signal that is computed identically for B1/M0/M1 without exposing mutation
  information to B1.
- **Consequence.** On the final iteration the run reports `max_iters` rather
  than `no_progress`. Setting `no_improve_limit = 0` disables early stopping.
  The signal is internal and never shown to the agent.

### D-22 — Stop-reason precedence and error status

- **Decision.** `status = "error"` iff `stop_reason` is `error` or
  `llm_error`; the CLI exits 1 for those, 0 otherwise. After an evaluated
  iteration, the round stop precedence is `llm_error` > `agent_stop` >
  `timeout` > `budget_exhausted` > `model_call_limit` > `no_progress`. A
  `timeout` inside the loop stops without an extra evaluation; an `llm_error`
  with zero tool calls in the iteration also stops without re-evaluating.
  `finish(stop=false)` ends only the iteration.
- **Rationale.** A deterministic precedence makes runs reproducible and keeps
  the report honest about why a run ended; not re-evaluating after a timeout or
  an immediate LLM failure avoids spending more time/cost.
- **Consequence.** `rounds[i].stop_reason` is `null` when the loop continues;
  `rounds[i].iteration_stop_reason` always explains the inner loop end.

### D-23 — LLM HTTP client retry and error policy

- **Decision.** `ChatCompletionsClient` POSTs to
  `{LLM_BASE_URL}/chat/completions` (appending the suffix unless already
  present) with `Authorization: Bearer <key>`, `Content-Type: application/json`
  and `Accept: application/json`; body: `model`, `messages`, `temperature`,
  `max_tokens`, plus `tools` and `tool_choice: "auto"` when tools are given.
  Retries: HTTP 429 and 5xx, and network/timeout/connection errors, up to
  `llm.max_retries` extra attempts with backoff `min(8.0, 0.5 * 2**attempt)`.
  Other 4xx (400/401/403/404, ...) raise `LLMError` immediately without retry.
  Error excerpts are sanitized (secret value and `sk-...` patterns replaced by
  `[REDACTED]`).
- **Rationale.** Transient rate limits and server errors are common; a 401 or
  400 will not fix itself and retrying wastes time and may burn rate limits.
  Sanitizing excerpts prevents key leakage into errors/reports.
- **Consequence.** Verified by the committed `tests/test_llm_client.py`, which
  runs a local `http.server.ThreadingHTTPServer` on `127.0.0.1` (ephemeral
  port, retry backoff patched): request path (including a `base_url` already
  ending with `/chat/completions`), `Authorization: Bearer` header, body fields
  (`model`, `messages`, `tools`, `tool_choice`, `temperature`, `max_tokens`),
  tool-call and usage parsing, 401 immediate error with no key leak, 429 retry
  then success, 5xx retries then `LLMError`, and connection-error retries.
  `FakeLLM`, fake-script loading errors and the `api`-mode missing-env error
  are covered as well. No live provider is called by the tests.

## Sandbox and security

### D-24 — Every run works on a temporary copy; `out_dir` must be outside the repository

- **Decision.** The source repository is hashed and copied to
  `tempfile.mkdtemp(prefix="testgen-sandbox-")/repo`; all backend commands run
  there. `out_dir` inside the repository is rejected with `ConfigError`.
  `copy_repo` skips `EXCLUDED_DIRS` (`.git`, `target`, `build`, `.gradle`,
  `__pycache__`, `.idea`, `.pytest_cache`, `node_modules`, `.mvn`), skips
  broken or escaping symlinks (reported), and recreates internal symlinks.
- **Rationale.** The agent must never be able to modify the original
  repository, and build artifacts must not leak into the source tree or the
  hash.
- **Consequence.** The original repository is unchanged after a run
  (`report.repo.unchanged = true`); `runs/acceptance/*/report.json` show
  identical before/after hashes. Symlinks escaping the repo are not followed.

### D-25 — PathGuard enforces the write policy

- **Decision.** Every tool path must be a relative string with no NUL, no
  `~` prefix, no absolute path and no `..` component, and must resolve inside
  the sandbox root. Writes additionally must not be the root, an existing
  symlink or an existing directory, must have an allowed suffix (`.java` from
  the probe/default), and must be inside `allowed_write_dirs` (the generated
  test root). Pre-existing files under the generated test root are protected
  from overwrite.
- **Rationale.** The agent writes only tests in a dedicated directory; symlink
  and traversal escapes are the classic bypasses.
- **Consequence.** `write_test` to the target source, existing tests or any
  path outside the generated root fails with `ok=false` and the repository /
  sandbox stays unchanged. During F1 verification, `PathGuard.resolve_read` /
  `resolve_write` were fuzzed with 20,000 random paths (only
  `PathSecurityError` or accepted paths inside the root) and `yaml_lite.loads`
  with 20,000 malformed strings (only `ValueError` or success); these were
  one-off probes, not part of the committed test suite.

### D-26 — Hash verification before and after the run

- **Decision.** `hash_tree` records SHA-256 per regular file (excluding
  `EXCLUDED_DIRS`, skipping symlinks); `tree_digest` hashes sorted
  `relpath\0sha256\n` lines. The repository is hashed before and after;
  `report.repo` records `hash_before`, `hash_after`, `unchanged`,
  `changed_paths`. The sandbox is hashed before and after; changes outside the
  generated test root are reported as `sandbox_changed_outside_generated`.
- **Rationale.** A self-check that the sandbox model held is cheap and makes
  integrity claims auditable.
- **Consequence.** A run where the agent escaped the generated root would be
  visible in the report (`sandbox_changed_outside_generated` non-empty). In the
  acceptance runs all four reports have `unchanged = true`,
  `changed_paths = []`, `sandbox_changed_outside_generated = []`.

### D-27 — No shell; process-group kill; sanitized subprocess environment

- **Decision.** `run_command` accepts an argv list only (`shell=False`),
  `stdin=DEVNULL`, `start_new_session=True`, and on timeout kills the whole
  process group with `SIGKILL`. stdout/stderr are truncated to their tails
  (`max_output_chars`; 20000 default, 8000 in the Java backend).
  `clean_env()` removes `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`,
  `OPENAI_API_KEY`; the Java backend builds its env from `clean_env()` plus
  `JAVA_HOME` and JDK `bin` on `PATH`.
- **Rationale.** The agent never chooses a shell command (it only triggers
  fixed backend operations); killing the process group prevents orphan Maven
  children; removing LLM variables prevents secrets from reaching build tools.
- **Consequence.** Tests verify the process is gone after a timeout
  (`os.kill(pid, 0)` raises `ProcessLookupError`), that `clean_env` does not
  mutate `os.environ`, and that invalid commands raise `SandboxError`.

### D-28 — API key handling and trace redaction

- **Decision.** The key is read only from `LLM_API_KEY`; `config.json` records
  only `api_key_set`, `base_url_set`, `base_url_host`, `model_set`, `model`.
  `trace.redact` replaces values under keys `api_key`, `authorization`,
  `secret`, `password`, `llm_api_key` (and keys ending in `api_key`, `_secret`,
  `_password` or containing `authorization`) with `"[REDACTED]"` and redacts
  `sk-[A-Za-z0-9_-]{8,}` strings recursively. Token counters are not redacted.
  `TraceWriter` writes JSONL with UTC ISO timestamps, `run_id`, `event`, and
  flushes each line.
- **Rationale.** Secrets must never reach disk; token counters must survive
  redaction for cost accounting.
- **Consequence.** The acceptance leak scan over `runs/acceptance` found 0
  `sk-` strings and 0 `LLM_API_KEY` / `bearer ` / `authorization` occurrences;
  the only key-related field is `"api_key_set": false`.

## Backend, configuration, reports, batch

### D-29 — Config is strict; precedence is defaults < default.toml < file < overrides

- **Decision.** `validate_config` requires every section and key of
  `DEFAULT_CONFIG`, rejects unknown sections/keys, rejects booleans as
  integers, requires `holdout_fraction` in [0, 1], non-negative integer
  budgets, positive timeouts, and every `limits.*` value as an integer >= 1
  (0 and negative values raise `ConfigError`). Precedence: `DEFAULT_CONFIG` <
  `configs/default.toml` < explicit TOML < overrides (`None` ignored, mappings
  deep-merged, lists replaced; inputs not mutated).
- **Rationale.** A typo in a config key silently falling back to a default
  would invalidate an experiment; strictness catches it immediately. A limit
  of 0 used to be accepted by validation while `ToolExecutor._limit` treated
  `<= 0` as "use the default", so the two disagreed; `limits.* >= 1` makes the
  invariant explicit (`_limit` still falls back to its default defensively for
  an unvalidated state).
- **Consequence.** A partial config dict passed directly raises `ConfigError`
  for missing sections; use `load_config`. `configs/default.toml` equals
  `DEFAULT_CONFIG` (verified with `tomllib`).

### D-30 — `yaml_lite` is a YAML subset with line-numbered errors

- **Decision.** The manifest loader supports comments, blank lines, nested
  mappings by indentation (spaces only; tabs rejected), block lists including
  lists of mappings and same-indent lists, scalars (strings, ints, floats,
  booleans, null), quoted strings, inline lists, and bare scalar blocks (a
  top-level scalar or `key:` followed by an indented scalar). Malformed input
  raises `ValueError` with the offending line number.
- **Rationale.** The batch manifest is small; a dependency-free subset avoids
  PyYAML and keeps the runtime stdlib-only.
- **Consequence.** Full YAML features (anchors/aliases, multi-document
  streams, flow mappings `{a: 1}`, YAML block scalars `|` / `>`) are not
  supported; manifests must stay within the subset. Batch manifest keys are
  validated strictly (unknown keys rejected, duplicate ids rejected,
  `repeats >= 1`).

### D-31 — Batch is sequential, continues on errors, and records absolute report paths

- **Decision.** `run_batch` runs manifest entries sequentially; run id is
  `<id>` or `<id>-r<n>` when `repeats > 1`; run dirs are
  `<out>/runs/<run_id>/`; one failing run is recorded as `status = "error"`
  with an error report and the batch continues; exit code 1 if any run errored.
  Rows carry both flat metric fields and a nested `metrics` dict; `report_path`
  is an absolute path. CSV keeps the flat 27 columns. Precedence: base config <
  CLI overrides < manifest `defaults` < run entry.
- **Rationale.** A pilot batch should finish even if one entry fails, and the
  summary should be directly loadable from any working directory.
- **Consequence.** `batch_summary.json` rows can be consumed either flat or via
  `metrics`; `batch_summary.csv` is flat only. The batch prints a fixed-width
  table and the summary path.

### D-32 — Java toolchain discovery falls back beyond Homebrew

- **Decision.** Java candidates: `$JAVA_HOME/bin/java`, `shutil.which("java")`,
  `/opt/homebrew/opt/openjdk@17/bin/java`, `/opt/homebrew/opt/openjdk/bin/java`,
  `/Library/Java/JavaVirtualMachines/*/Contents/Home/bin/java`,
  `/usr/libexec/java_home`, `~/.local/bin/java`. Maven candidates:
  `shutil.which("mvn")`, `/opt/homebrew/bin/mvn`, `<repo>/mvnw`,
  `~/.local/bin/mvn`. Java major must be >= 17.
- **Rationale.** On the acceptance machine the Homebrew paths were absent and
  the toolchain was provisioned under `~/.local`; the doctor and backend still
  need to find a working Java 17 + Maven.
- **Consequence.** `doctor` and the Java backend resolved Java 17.0.21.1
  (Amazon Corretto) and Maven 3.9.16 from `~/.local` in acceptance. A missing
  or too-old Java raises `BackendError` with an actionable message; a missing
  Maven raises `BackendError` listing the searched locations.

### D-33 — JaCoCo report fallback and Surefire parsing

- **Decision.** `coverage` deletes `target/site/jacoco`, runs `mvn test`, and
  if `jacoco.xml` is missing runs `mvn -B org.jacoco:jacoco-maven-plugin:0.8.12:report`
  as a fallback. `run_tests` deletes `target/surefire-reports` first, parses
  `TEST-*.xml`, and treats `suites_parsed == 0` as a failure with a note
  (build/compile failure), even if Maven exited 0.
- **Rationale.** A failing test still leaves compiled classes, so the
  `jacoco:report` goal can produce coverage after a `mvn test` failure (verified
  with a real failing test); stale reports from a previous run must never be
  attributed to the current one.
- **Consequence.** A test compile error yields `run_tests ok=false, total=0`
  and `coverage available=false` with a note. Coverage `source_file` is the
  repo-relative target path.

### D-34 — Toy pom excludes the reference test by default; profile re-enables it

- **Decision.** `examples/toy-java/pom.xml` adds
  `<excludes>**/reference/**</excludes>` to Surefire and
  `<excludedTestClasses>com.example.toy.reference.*</excludedTestClasses>` to
  PIT, and a `reference-tests` profile that overrides both
  (`combine.self="override"`). Default `mvn -B test` runs 3 tests; PIT default
  is 40 mutants (18 killed / 6 survived / 16 no coverage).
  `mvn -B test -Preference-tests` runs 17 tests; PIT with the profile and
  `targetTests=com.example.toy.**` gives 37 killed / 3 survived.
- **Rationale.** With the reference test present in `src/test/java`, a literal
  pom would run 17 tests by default (not the weak 3-test G0 baseline) and PIT
  would run the reference tests (37/3, no `no_coverage` mutants) instead of the
  intended G0 baseline.
- **Consequence.** This is a documented deviation from the minimal pom
  configuration; reverting it is a two-block deletion if a plain `mvn test`
  should include the reference test. `configs/default.toml` keeps
  `hidden_test_globs = []`; the reference test is hidden only via
  `--hidden-test-glob "**/*ReferenceTest.java"`.

### D-35 — HTML report is self-contained

- **Decision.** `report --html` writes `report.html` next to `report.json`
  using inline CSS only, with no scripts, links, fonts, CDNs or external URLs;
  all values are `html.escape`d. `report` re-renders `report.md` from
  `report.json` as well.
- **Rationale.** The report must be readable offline and safe to open; no
  network dependency.
- **Consequence.** Tests parse the HTML with `html.parser` and assert no
  `http(s)://`, `<script>`, `<link>`, CDN or `@import`, and that values are
  escaped.

### D-36 — G0 in F1 is the repository's existing test suite

- **Decision.** In F1, G0 is the initial test set shipped with the target
  repository (for `examples/toy-java`: 3 happy-path tests). B0 evaluates it
  once; B1/M0/M1 evaluate it at iteration -1 before the first feedback
  iteration. The research plan's paired design (a shared model-generated G0
  round without mutation information, then branching B1/M1) is not implemented.
- **Rationale.** The F1 goal is to validate the engineering loop, metrics and
  condition semantics; the paired generation protocol requires an additional
  generation round, snapshot/restore and a formal protocol freeze.
- **Consequence.** B1 vs M0 vs M1 in F1 start from the same existing tests and
  the same initial evaluation, but there is no generated-G0 control yet; this
  is a next step.

### D-37 — CLI exit codes and error surface

- **Decision.** `run` exits 0 when `status == "ok"`, 1 when `status == "error"`
  or on `TestgenError`/`OSError` (`testgen-agent: error: ...` on stderr).
  Unknown condition or missing required arguments exit 2 (argparse). `doctor`
  exits 1 if any check fails; `batch` exits 1 if any run errored; `report`
  exits 1 if the report cannot be loaded. `report` accepts a run directory or a
  `report.json` path.
- **Rationale.** Scriptable behavior: 0 success, 1 runtime/config error, 2
  usage error.
- **Consequence.** Verified by subprocess CLI tests (unknown condition 2,
  missing repo 1, corrupt report 1 without traceback, etc.).

### D-38 — Reproducibility hygiene: `runs/` and `.env` are gitignored; no `git init`

- **Decision.** `.gitignore` lists `runs/`, `.env`, `__pycache__/`, `*.pyc`,
  `.pytest_cache/`, `.DS_Store`, `target/`, `sandbox/`. The project directory is
  not a git repository and `git init` was not run.
- **Rationale.** Run artifacts and secrets must not be committed; the
  pre-existing project state is preserved.
- **Consequence.** Acceptance artifacts live in `runs/acceptance/` (ignored if
  the project is later put under version control). `report.repo.commit` is
  `null` for the toy repo (no `.git`).

### D-39 — Scope limits recorded rather than hidden

- **Decision.** The following are explicit F1 scope limits: no second language
  backend, no Gradle, no single-mutant apply, no hidden-test evaluation mode,
  no frozen mutant set / offline per-round scoring, no repetitions/statistics,
  no external baselines, no multi-repo evaluation, no real API smoke in
  acceptance, no prompt registry, no contamination checks.
- **Rationale.** The F1 engineering base is meant to be honest about what is
  verified; each limit is carried in `docs/experiments.md` §9 and
  `docs/next-steps.md` with a concrete next step.
- **Consequence.** Nothing in the documentation presents these as done; the
  toy acceptance numbers are engineering validation only.

### D-40 — `.env.example` is not committed (local permission system denies it)

- **Decision.** The repository does not contain a `.env.example` file. The
  local permission system denies writes to that filename, so the file was not
  created and the denial was not bypassed. The three required variables
  (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`) and their example content are
  documented inline in the README (`export` block in "Real API mode") and in
  `docs/acceptance.md`.
- **Rationale.** A missing example file must not be hidden: users looking for
  `.env.example` should find out why it is absent and what to put in their
  shell environment instead. Bypassing the local permission system (e.g.
  writing under a different name and renaming) would violate the sandbox
  policy.
- **Consequence.** `.env` is still gitignored and never auto-loaded (D-20);
  the missing-env error message names the three variables. The README carries
  the three-line example block that `.env.example` would have contained.
  `docs/acceptance.md` lists this under known limitations.
