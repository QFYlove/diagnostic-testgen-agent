# testgen-agent architecture

This document describes the F1 engineering base as implemented in
`src/testgen_agent`. Every name, default and field below was cross-checked
against the code. See `docs/experiments.md` for the experimental semantics and
`docs/decisions.md` for the rationale behind the design choices.

## 1. Component boundaries

The package is layered so that the language-specific parts are isolated behind
one interface (`LanguageBackend`) and everything else is language-agnostic.

```text
                     +--------------------------------------+
  CLI / batch /      | cli.py   batch.py   doctor.py        |
  doctor             +------------------+-------------------+
                                        |
                     +------------------v-------------------+
  Orchestration      | agent.py  (AgentRunner: PREPARE ->   |
                     | INTERACT -> EVALUATE -> FINALIZE)    |
                     +-----+----------------------+---------+
                           |                      |
        +------------------v---------+   +--------v------------------+
        | tools.py  prompts.py       |   | backends/__init__.py      |
        | llm.py  metrics.py         |   |   get_backend(language)   |
        | mutation_labels.py         |   | backends/base.py          |
        +------------------+---------+   | backends/java.py          |
                           |             +--------+------------------+
        +------------------v---------+            |
        | sandbox.py  trace.py       |   +--------v------------------+
        | config.py  yaml_lite.py    |   | Java 17 / Maven / JUnit 5 |
        | models.py  errors.py       |   | JaCoCo / PIT (subprocess) |
        | conditions.py              |   +---------------------------+
        +----------------------------+
                           |
        +------------------v---------+
        | report.py  html_report.py  |  -> report.json / report.md /
        +----------------------------+     report.html
```

Design rules:

- Runtime code uses the Python 3.11+ standard library only
  (`pyproject.toml` has `dependencies = []`; an AST audit of
  `src/testgen_agent` reports no non-stdlib imports).
- The core never imports a concrete backend module; the CLI (`cli.py`) and
  batch runner (`batch.py`) construct `get_backend("java")` and pass it to
  `AgentRunner`, which requires an explicit backend and has no language
  default. `backends.get_backend()` imports the Java backend lazily.
- The source repository is read-only input. All agent writes happen in a
  temporary sandbox copy, inside the backend-declared generated test root.
- Secrets come only from environment variables and are redacted/omitted from
  every artifact.

## 2. Module map

| Module | Responsibility | Key public API |
| --- | --- | --- |
| `__init__.py` | package version | `__version__ = "0.1.0"` |
| `__main__.py` | `python -m testgen_agent` entry | calls `cli.main()` |
| `errors.py` | exception hierarchy rooted at `TestgenError` | `TestgenError`, `ConfigError`, `PathSecurityError`, `SandboxError`, `BackendError`, `UnsupportedTargetError(BackendError)`, `LLMError`, `LLMConfigError(LLMError)`, `BudgetError` |
| `models.py` | plain dataclasses with `to_dict()` | `LLMUsage`, `ToolCall`, `LLMResponse`, `TestFailure`, `TestRunResult`, `CoverageResult`, `Mutant` (`is_survivor()`), `MutationSummary` (`effective_total()`, `score(include_timeout=True)`), `MUTANT_STATUSES` |
| `conditions.py` | fixed condition semantics | `Condition` (`B0`/`B1`/`M0`/`M1`), `parse_condition`, `ConditionSpec`, `CONDITION_SPECS` |
| `yaml_lite.py` | dependency-free YAML-subset loader for manifests | `loads(text)`, `load_file(path)`; malformed input raises `ValueError` with the line number |
| `config.py` | defaults, merge, validation, env summary | `DEFAULT_CONFIG`, `deep_merge`, `load_config`, `validate_config`, `llm_env`, `llm_env_summary` |
| `sandbox.py` | safe copy, hashing, path policy, subprocesses | `copy_repo`, `hash_tree`, `tree_digest`, `changed_paths`, `PathGuard`, `clean_env`, `truncate_tail`, `run_command`, `CommandResult`, `EXCLUDED_DIRS`, `DEFAULT_REMOVE_ENV` |
| `trace.py` | JSONL trace writer with recursive redaction | `TraceWriter`, `redact`, `REDACTED` |
| `mutation_labels.py` | M1 per-survivor coverage labels | `UNCOVERED`, `EXECUTED_NOT_DETECTED`, `UNKNOWN`, `compute_coverage_label`, `label_mutants`, `summarize_labels` |
| `metrics.py` | metric helpers | `mutation_counts`, `mutation_score`, `mutation_score_killed_only`, `survivors`, `split_mutants`, `target_kill_stats`, `summarize_test_result`, `summarize_coverage`, `KILLED_STATUSES` |
| `prompts.py` | prompt templates, builders, hash | `PROMPT_VERSION = "f1.0"`, `SYSTEM_PROMPT_TEMPLATE`, `FEEDBACK_TEMPLATE`, `M1_LABEL_LEGEND`, `build_system_prompt`, `build_feedback_message`, `prompt_hash` |
| `llm.py` | LLM client abstraction | `LLMClient` (ABC), `ChatCompletionsClient` (urllib), `FakeLLM`, `load_fake_script`, `make_llm` |
| `tools.py` | OpenAI-style tool schemas + executor | `tool_schemas(condition)`, `tool_names(condition)`, `ToolState`, `ToolExecutor`, `resolve_test_file_suffix(probe, backend)` |
| `agent.py` | the bounded run loop and artifact writer | `AgentRunner`, `Evaluation`, `SCHEMA_VERSION = "f1.0"` |
| `report.py` | report writers/loaders | `render_markdown`, `write_report`, `load_report`, `write_html`, `regenerate_report` |
| `html_report.py` | self-contained HTML report | `render_html(report)` |
| `batch.py` | manifest-driven sequential runs | `load_manifest`, `run_batch`, `format_table`, `CSV_FIELDS` |
| `doctor.py` | environment checks | `run_doctor(env=None, json_output=False)` |
| `cli.py` | argparse CLI | `build_parser`, `main`; subcommands `doctor`, `run`, `batch`, `report` |
| `backends/base.py` | backend contract | `RepoProbe`, `LanguageBackend` (ABC) |
| `backends/__init__.py` | backend registry | `SUPPORTED_LANGUAGES = ("java",)`, `get_backend(language="java")` |
| `backends/java.py` | Java 17 backend | `JavaBackend`, `discover_toolchain`, `find_java`, `find_mvn`, `build_java_env`, `parse_surefire_reports`, `parse_jacoco_report`, `parse_pit_report`, `build_mutant_id`, `build_diff_summary`, `map_pit_status` |

## 3. Execution phases

`AgentRunner.run()` has three code phases — **PREPARE**, **INTERACT**,
**FINALIZE** — with an **EVALUATE** step inside INTERACT (and the single
evaluation of B0). The flow is:

```text
PREPARE -> INTERACT (B0: one EVALUATE) -> FINALIZE
                \-> (B1/M0/M1: initial EVALUATE at iteration -1
                     then for each iteration:
                       build feedback -> model/tool loop -> EVALUATE -> round record)
```

### 3.1 PREPARE (`AgentRunner._prepare`)

1. Validate `repo` is a directory. Reject `out_dir` inside the repository
   (`ConfigError: out_dir must not be inside the repository: ...`).
2. `hash_tree(repo)` -> `repo_hash_before`; record `repo.commit` (via
   `git rev-parse HEAD` only if `.git` exists) and `repo.license`
   (`LICENSE`, `LICENSE.txt` or `LICENSE.md`, else `null`).
3. Create `out_dir` and `out_dir/hidden_tests/`.
4. Create a temporary sandbox `tempfile.mkdtemp(prefix="testgen-sandbox-")/repo`
   and `copy_repo(repo, sandbox)` (excluded build/VCS dirs, escaping or broken
   symlinks skipped, internal symlinks recreated; the source is never modified).
5. `backend.probe(sandbox, target)` -> `RepoProbe`. Sandbox paths in probe
   errors are rewritten to the user's repository path.
6. Verify the target source file exists (`UnsupportedTargetError` otherwise).
7. `_split_hidden_tests()`: match `probe.existing_test_files` against
   `evaluation.hidden_test_globs` (fnmatch on the repo-relative path or the
   basename), move matches to `out_dir/hidden_tests/<rel>`, recompute
   `tests.visible` from `backend.list_test_files(sandbox)` (fallback: probe list
   minus hidden).
8. Create the generated test root in the sandbox; record any pre-existing files
   there as `protected_paths` (the agent may not overwrite them).
9. `hash_tree(sandbox)` -> `sandbox_hashes_before`.
10. Resolve the test file suffix with `resolve_test_file_suffix(probe, backend)`
    (`probe.test_file_suffix` first, then `backend.test_file_suffix`); raise
    `BackendError` when neither advertises one. Build
    `PathGuard(sandbox, allowed_write_dirs=[generated_test_root],
    allowed_write_suffixes=[suffix])`.
11. Open `TraceWriter(out_dir/trace.jsonl, run_id)` (an old trace is removed)
    and create `ToolState` + `ToolExecutor`.

### 3.2 INTERACT

**B0 (`_run_b0`)**: emit `run_start`; call `_evaluate(0)` once; build one round
record with `stop_reason = "b0_completed"` and `iteration_stop_reason = "b0"`;
emit `round_end`; return `"b0_completed"`. No LLM object is created and no
`model_call` event is emitted.

**B1 / M0 / M1 (`_run_agent`)**:

1. `make_llm(config, env, fake_script_path, model_override)` (or an injected
   client); set `llm_kind` (`api` | `fake` | `none`) and `model_name`;
   `is_real_api = (llm_kind == "api")`. `llm.mode = "none"` for an agent
   condition raises `LLMConfigError`.
2. Emit `run_start`; compute `tools = tool_schemas(condition)` and the shared
   `system_prompt = build_system_prompt(target, generated_test_root, test_root)`.
3. Initial evaluation `_evaluate(-1)` (the pre-agent baseline; for the toy this
   is G0) and `_apply_eval` to publish feedback mutants/labels to the tools.
4. For `iteration in range(max_iters)`:
   - before the iteration: check timeout, token budget, total model calls;
   - emit `iteration_start`; build the condition-specific feedback message
     (`build_feedback_message`); messages = `[system, user feedback]`;
   - reset per-iteration tool counters;
   - inner model/tool loop:
     - check timeout, budget, `max_model_calls_per_iter`, `max_model_calls_total`,
       `max_tool_calls_per_iter`;
     - `llm.chat(messages, tools)`; on `LLMError` emit `model_call` with
       `error` and end the loop with `llm_error`;
     - add usage; emit `model_call`; append the assistant message (with
       OpenAI-style `tool_calls`);
     - if the response has no tool calls -> `no_tool_calls`;
     - execute each tool call via `ToolExecutor.execute`; emit `tool_call`
       (arguments redacted, summary truncated to 500 chars); append a `tool`
       message with the JSON result; on `finish` -> `finish` or `agent_stop`
       (if `stop=true`) and stop the loop;
     - after tools: re-check timeout and budget;
   - if `timeout` -> stop the run without an extra evaluation; if `llm_error`
     and no tool call was executed in the iteration -> stop with `llm_error`
     without re-evaluating;
   - otherwise `_evaluate(iteration)` (tests -> coverage -> mutation -> split
     -> labels -> scores), build the round record, emit `round_end`, apply the
     evaluation to the tool state, and set `prev = ev`;
   - compute the round stop reason (see §4) and break if it is not `null`.
5. If the loop completes all iterations, the stop reason is `max_iters`.

### 3.3 EVALUATE (`_evaluate` / `_build_evaluation`)

One evaluation always runs the three backend calls in order:

1. `backend.run_tests(sandbox, execution.test_timeout_s)`;
2. `backend.coverage(sandbox, target, execution.coverage_timeout_s)`;
3. `backend.run_mutation(sandbox, target, execution.mutation_timeout_s)`.

Then `_build_evaluation`:

- `metrics.split_mutants(mutants, holdout_fraction, split_seed)` ->
  `(feedback_ids, holdout_ids)`;
- `feedback_mutants` = mutants with id in `feedback_ids`;
  `feedback_survivors` = those with `is_survivor()` (`survived` or
  `no_coverage`);
- for M1 (`spec.shows_labels`): `label_mutants(feedback_survivors, coverage)`
  and `summarize_labels(...)`;
- `feedback_score` = mutation score of the feedback subset;
- if `holdout_ids` is non-empty: `evaluation_summary` = holdout subset,
  `holdout_score` = its score; otherwise `evaluation_summary` = all mutants and
  `holdout_score = null`;
- `evaluation_score` (and killed-only variant) = score of
  `evaluation_summary`;
- `mutation_record` = counts + scores + `survivors` (feedback survivor count) +
  `note` + `report_path`;
- the round record (`_round_record`) adds `surviving_mutants` = one detail
  object per `feedback_survivors` item with `id`, `file`, `line`, `operator`,
  `status`, `description`, `diff_summary`, plus `label` (from `ev.labels`,
  fallback `UNKNOWN`) only for M1 (`spec.shows_labels`). It is recorded for all
  conditions and mirrored to the trace `round_end` event as
  `survivors_detail` / `survivors_detail_count`.

### 3.4 FINALIZE (`_finalize`)

1. `status = "error"` when `stop_reason` is `"error"` or `"llm_error"`, else
   `"ok"`.
2. Re-hash the repository: `repo_hash_after`, `unchanged`, `changed_paths`.
   Re-hash the sandbox: `changed_outside` = changed paths not under the
   generated test root (`repo.sandbox_changed_outside_generated`).
3. Copy generated test files to `out_dir/generated_tests/` (relative to the
   generated test root).
4. Write `tests_patch.diff` (unified diff against the original repo; new files
   use `--- /dev/null`; unchanged files are skipped).
5. Write `mutation_summary.json` (from the last evaluation: all mutants with
   split; M1 adds `label`, `evidence`, `labels_summary`).
6. Write `prompts.json` (B1/M0/M1: prompt version/hash, system prompt, feedback
   texts; B0: `used=false`, empty strings/lists).
7. Write `config.json` (effective config, `llm` block, `env` summary without
   the key).
8. Emit trace `stop` and `run_end`, close the trace writer.
9. Build the report, `write_report(out_dir, report)` (`report.json`,
   `report.md`).
10. Cleanup: close the trace; remove the sandbox unless `--keep-sandbox`.

## 4. Agent loop and hard limits

All limits come from `config` (`configs/default.toml`):

| Limit | Default | Enforced |
| --- | --- | --- |
| `agent.max_iters` | 2 | outer loop bound (B1/M0/M1) |
| `agent.max_model_calls_per_iter` | 8 | inner loop, before each `llm.chat` |
| `agent.max_model_calls_total` | 40 | inner loop and before each iteration |
| `agent.max_tool_calls_per_iter` | 30 | inner loop, before each tool execution |
| `agent.token_budget` | 200000 | hard: before iteration, before each `llm.chat`, after tools; `budget <= 0` is immediately exhausted |
| `agent.timeout_seconds` | 1800 | wall clock (`time.monotonic` by default); before iteration, before `llm.chat`, after tools |
| `agent.no_improve_limit` | 2 | consecutive non-improving iterations while iterations remain |
| `execution.test_timeout_s` | 300 | passed to `backend.run_tests` |
| `execution.coverage_timeout_s` | 300 | passed to `backend.coverage` |
| `execution.mutation_timeout_s` | 900 | passed to `backend.run_mutation` |
| `limits.max_file_bytes` | 200000 | `write_test` payload size; `read_file` rejects files larger than this |
| `limits.max_read_lines` / `max_read_chars` | 400 / 8000 | `read_file` |
| `limits.max_search_results` | 50 | `search_code` |
| `limits.max_tool_output_chars` | 8000 | `list_files` / `search_code` char budget |
| `limits.raw_tail_chars` | 2000 | `raw_tail` in every tool result |
| `llm.max_tokens` | 2048 | per-request completion cap |
| `llm.timeout_seconds` / `max_retries` | 120 / 3 | HTTP request timeout / retry budget |

Every `limits.*` value must be an integer >= 1 (`validate_config` raises
`ConfigError` for 0 or negative values). `ToolExecutor._limit` uses the same
invariant defensively: a non-positive value in an unvalidated state falls back
to the tool default instead of disabling the limit.

Semantics:

- **Token budget is hard**: the check is `total_usage.total_tokens >=
  token_budget` (and `token_budget <= 0` means exhausted). It is evaluated
  before each model call and after tool execution, so a run can overshoot the
  budget by at most the tokens of the last model call.
- **Mutation execution time is not model budget.** `execution.*_timeout_s` only
  bound subprocesses; they do not consume `token_budget`, `model_calls` or the
  iteration count.
- **Progress** (`_is_progress(prev, cur)`) is true when branch coverage
  strictly increases, or the feedback-set mutation score strictly increases
  (`current > previous + 1e-9`; a `None` previous with a numeric current counts
  as improvement). `no_progress` is set only if
  `iteration + 1 < max_iters`, `no_improve_limit > 0` and
  `no_improve >= no_improve_limit`. The signal is computed identically for B1,
  M0 and M1 (never shown to the agent).

### Stop reasons

| `stop_reason` | `status` | Meaning |
| --- | --- | --- |
| `b0_completed` | ok | B0 finished its single evaluation |
| `max_iters` | ok | the loop completed `agent.max_iters` iterations |
| `budget_exhausted` | ok | `token_budget` reached (or `<= 0`) |
| `timeout` | ok | `agent.timeout_seconds` elapsed |
| `model_call_limit` | ok | `agent.max_model_calls_total` reached |
| `no_progress` | ok | `no_improve_limit` consecutive iterations without improvement, with iterations remaining |
| `agent_stop` | ok | the agent called `finish(stop=true)` |
| `llm_error` | error | `LLMError` (missing env, HTTP error after retries, fake script exhausted, invalid response) |
| `error` | error | any other unexpected exception during the run |

Round records carry two stop fields: `iteration_stop_reason` (why the model/tool
loop of that iteration ended: `finish`, `agent_stop`, `no_tool_calls`,
`max_model_calls_per_iter`, `max_tool_calls_per_iter`, `budget_exhausted`,
`timeout`, `llm_error`, or `b0`) and `stop_reason` (the reason that ended the
whole run, `null` when the loop continues). `report.json.stop_reason` is the
overall reason.

After an iteration is evaluated, the round stop precedence is:
`llm_error` > `agent_stop` > `timeout` > `budget_exhausted` >
`model_call_limit` > `no_progress`. Inside the model/tool loop the checks run
in the order: timeout, budget, per-iteration model calls, total model calls,
per-iteration tool calls.

## 5. Tools

Every tool result has the envelope
`{"ok": bool, "summary": str, "data": Any, "raw_tail": str}`. `raw_tail` is
always truncated to `limits.raw_tail_chars`. Unknown tools and exceptions
become `{"ok": false, ...}` results; they never crash the loop.

| Tool | Conditions | Arguments | Behaviour |
| --- | --- | --- | --- |
| `list_files` | all | `path="."`, `max_entries=200` | recursive sorted listing under the sandbox path; bounded by `max_entries`, `max_tool_output_chars`, `MAX_LIST_ENTRIES=2000` |
| `search_code` | all | `query` (required), `path="."`, `max_results=50` | literal substring search over text files; skips files > 2 MiB and binary files (NUL byte in the first 4096 bytes); snippets capped at 240 chars; bounded by `max_search_results` and `max_tool_output_chars` |
| `read_file` | all | `path` (required), `start_line=1`, `end_line=200` | 1-based inclusive line range. The file's `st_size` is checked against `max_file_bytes` first (`ok=false`, summary `file too large: ...` when exceeded); the file is then streamed line by line (never loaded whole) keeping at most `max_read_lines` lines and `max_read_chars` chars |
| `write_test` | all | `path`, `content` | writes through `PathGuard.resolve_write` (must be inside the generated test root and end with the test file suffix advertised by the backend/probe — `.java` for the Java backend); refuses to overwrite a pre-existing file; payload limited by `max_file_bytes` |
| `run_tests` | all | none | `backend.run_tests(sandbox, execution.test_timeout_s)`; `data` is `summarize_test_result`; `ok=false` when tests fail/time out |
| `get_coverage` | all | none | `backend.coverage(sandbox, target, execution.coverage_timeout_s)`; `data` is `summarize_coverage`; `ok=false` when coverage is unavailable |
| `finish` | all | `summary`, `stop=false` | marks the iteration finished; `stop=true` ends the whole run (`agent_stop`) |
| `list_survivors` | M0, M1 | none | feedback-set survivors sorted by `(file, line, id)`: `id`, `file`, `line`, `operator`, `description`, `diff_summary`; M1 adds `label` + `evidence` and `labels_summary`; never includes holdout mutants |
| `show_mutant` | M0, M1 | `mutant_id` | details for one feedback-set mutant (adds `status`, `raw_status`, `method`, `killing_test`; M1 adds `label` + `evidence`); unknown or holdout ids return `ok=false` with `mutant <id> not found in feedback set` |

`finish` is always the last schema in the list. `tool_names("B1")` is the 7
base tools; `tool_names("M0")` and `tool_names("M1")` insert `list_survivors`
and `show_mutant` before `finish` (9 tools). B0 never builds tool schemas or
calls a tool (no `model_call` / `tool_call` events are emitted). The
`write_test` schema description is language-neutral ("end with the test file
suffix required by the language backend"); the concrete suffix is enforced by
`PathGuard` from the backend/probe.

Mutation tools only ever expose the **feedback split**: `_feedback_pool()`
excludes holdout ids and ids not in `feedback_ids`. For M0 the label keys are
never added; for M1 a survivor without a computed label falls back to
`UNKNOWN` with `evidence.reason = "label_not_computed"`.

## 6. Sandbox and security model

- **Temporary copy.** Each run copies the repository into
  `tempfile.mkdtemp(prefix="testgen-sandbox-")/repo` and runs all commands
  there. `copy_repo` excludes `EXCLUDED_DIRS = {.git, target, build, .gradle,
  __pycache__, .idea, .pytest_cache, node_modules, .mvn}` at any depth, skips
  symlinks that are broken or escape the source (reported in
  `skipped_symlinks`), and recreates internal symlinks as symlinks. It never
  writes to the source.
- **`out_dir` outside the repository.** `AgentRunner` rejects an output
  directory inside the repository (`ConfigError`).
- **PathGuard.** Every tool path is resolved relative to the sandbox root:
  - must be a string, non-empty, no NUL byte, not starting with `~`, not
    absolute, no `..` component;
  - the resolved path must stay inside the sandbox root (symlink escapes are
    rejected because resolution is checked);
  - writes additionally: not the root, not an existing symlink, not an existing
    directory, suffix in `allowed_write_suffixes`, and inside an
    `allowed_write_dirs` entry (the generated test root).
- **Protected files.** Files that existed under the generated test root before
  the run are recorded and `write_test` refuses to overwrite them.
- **Hash verification.** `hash_tree` records a SHA-256 per regular file
  (skipping excluded dirs and symlinks); `tree_digest` hashes the sorted
  `relpath\0sha256\n` lines. The repository is hashed before and after the run;
  `report.repo.unchanged` is `hash_after == hash_before` and
  `changed_paths` lists added/removed/modified paths. The sandbox is also
  hashed before and after; `sandbox_changed_outside_generated` lists changes
  outside the generated test root (expected to be `[]`). In the acceptance runs
  both hashes were `45077f34...` and `unchanged = true`.
- **No shell.** `run_command` takes an argv list only (a string raises
  `SandboxError`), runs with `shell=False`, `stdin=DEVNULL`,
  `start_new_session=True`, and on timeout kills the whole process group with
  `SIGKILL`. stdout/stderr are truncated to their tails (`max_output_chars`,
  20000 by default, 8000 in the Java backend).
- **Environment sanitization.** `clean_env()` removes `LLM_API_KEY`,
  `LLM_BASE_URL`, `LLM_MODEL` and `OPENAI_API_KEY` from the environment passed
  to subprocesses. The Java backend builds its command environment from
  `clean_env()` plus `JAVA_HOME` and the JDK `bin` directory prepended to
  `PATH`.
- **API key handling.**
  - The key is read only from `LLM_API_KEY` (via `llm_env` / `make_llm`); it is
    never stored in config files.
  - `config.json` records only `base_url_set`, `base_url_host` (hostname, no
    path or query), `api_key_set`, `model_set`, `model`.
  - `ChatCompletionsClient` sanitizes error excerpts: the secret value and
    `sk-[A-Za-z0-9_-]{8,}` patterns are replaced with `[REDACTED]` before an
    `LLMError` message is built.
  - `trace.redact` replaces values under keys such as `api_key`,
    `authorization`, `secret`, `password`, `llm_api_key` (and keys ending in
    `api_key`, `_secret`, `_password`, or containing `authorization`) with
    `"[REDACTED]"`, and redacts `sk-...` strings recursively. Token counters
    (`prompt_tokens`, `completion_tokens`, `total_tokens`) are intentionally not
    redacted.
  - The acceptance leak scan over `runs/acceptance` found 0 `sk-` strings and 0
    `LLM_API_KEY`/`bearer `/`authorization` occurrences; the only key-related
    field is `"api_key_set": false`.

## 7. `LanguageBackend` interface

Defined in `backends/base.py`. A backend is instantiated by
`backends.get_backend(language)` and passed explicitly to
`AgentRunner(backend=...)`. `AgentRunner` has no language-specific default: it
raises `ConfigError` when `backend is None`. The CLI (`run`) and the batch
runner construct `get_backend("java")` and pass it in.

### `RepoProbe` (dataclass returned by `probe`)

| Field | Meaning |
| --- | --- |
| `language` | backend language name (`"java"`) |
| `build_tool` | e.g. `"maven"` |
| `build_command` | list, e.g. `["mvn", "-B", "test"]` |
| `test_command` | list, e.g. `["mvn", "-B", "-Dstyle.color=never", "test"]` |
| `target_path` | repo-relative target path (normalized) |
| `target_class` | fully qualified class name (`com.example.toy.PriceCalculator`) |
| `package` | package name (may be `""`) |
| `test_root` | existing test root (read-only reference), e.g. `src/test/java` |
| `generated_test_root` | the only directory the agent may write to, e.g. `src/test/java/com/example/toy/generated` |
| `test_file_suffix` | suffix of test files, e.g. `".java"` (may be `""` when the backend class attribute supplies it) |
| `existing_test_files` | repo-relative test files found by the probe |
| `main_source_files` | repo-relative main source files |
| `notes` | free-form note (toolchain versions, warnings) |

`RepoProbe.to_dict()` returns all fields (recorded as `report.probe`).
The test file suffix is resolved by
`tools.resolve_test_file_suffix(probe, backend)`: it checks
`probe.test_file_suffix` first and then `backend.test_file_suffix` (attribute
or zero-argument callable), normalizes it to start with a dot, and returns
`""` when neither advertises one. `AgentRunner` raises `BackendError` if no
suffix is advertised — the core has no `.java` default. The Java backend sets
`JavaBackend.test_file_suffix = ".java"` and `probe.test_file_suffix = ".java"`.

### `LanguageBackend` (ABC) methods

| Method | What it must do |
| --- | --- |
| `name: str`, `language: str` | class attributes identifying the backend (`JavaBackend.name = "java"`, `language = "java"`). |
| `test_file_suffix: str` | class attribute with the suffix of test source files (e.g. `".java"`); used by `resolve_test_file_suffix` when the probe does not set one. |
| `probe(repo_dir, target_path) -> RepoProbe` | Inspect the repository and target; raise `BackendError` / `UnsupportedTargetError` with actionable messages when the build system, toolchain or target is unsupported. Must not run long builds. Must return a usable `generated_test_root`. |
| `list_test_files(repo_dir) -> list[str]` | Return existing test files as repo-relative POSIX paths (used after hidden tests are moved out). |
| `run_tests(repo_dir, timeout_s) -> TestRunResult` | Run the test suite in `repo_dir` within `timeout_s`; fill `ok`, `exit_code`, counts (`total`, `passed`, `failed`, `errors`, `skipped`), `failures` (`TestFailure` with `test_name`, `test_file`, `kind`, `message`), `tests`, `duration_s`, `stdout_tail`, `stderr_tail`, `command`, `timed_out`, `note`. Remove stale reports first so a failed build is not reported with old results. |
| `coverage(repo_dir, target_path, timeout_s) -> CoverageResult` | Collect line/branch coverage for the target file; fill `available`, `source_file` (repo-relative), `line_coverage`, `branch_coverage`, `lines_covered/total`, `branches_covered/total`, `uncovered_lines`, `covered_lines`, `partial_branches`, `line_details` (line -> `{mi, ci, mb, cb}`), `raw_report_path`, `note`. If the report cannot be produced, return `available=False` with a note. |
| `run_mutation(repo_dir, target_path, timeout_s) -> MutationSummary` | Run mutation testing for the target and parse the report into `Mutant` objects (`id`, `file`, `line`, `operator`, `description`, `diff_summary`, `status` in `killed/survived/no_coverage/timeout/other`, `raw_status`, `killing_test`, `method`); fill counts, `available`, `note`, `report_path`. Missing report -> `available=False` + note. |
| `read_mutation_report(repo_dir, target_path) -> MutationSummary \| None` | Read the existing mutation report without re-running mutation testing; `None` when there is no report. |
| `mutant_detail(repo_dir, mutant_id) -> Mutant \| None` | Return the full `Mutant` for one id from the existing report, or `None` if unknown. |
| `read_mutant_status(repo_dir, mutant_id) -> str \| None` | Return the current normalized status of one mutant id, or `None`. |
| `supports_apply_mutant` (property, default `False`) | Whether the backend can apply/revert a single mutant to source in place. |
| `apply_mutant(repo_dir, mutant)` / `revert_mutant(repo_dir, mutant=None)` | Default raises `NotImplementedError`; only implement if `supports_apply_mutant` is true. |
| `cleanup(repo_dir)` | Optional hook, no-op by default. |

### Java backend specifics (`backends/java.py`)

- **Toolchain discovery** (`find_java`, `find_mvn`, `discover_toolchain`):
  Java candidates: `$JAVA_HOME/bin/java`, `shutil.which("java")`,
  `/opt/homebrew/opt/openjdk@17/bin/java`, `/opt/homebrew/opt/openjdk/bin/java`,
  `/Library/Java/JavaVirtualMachines/*/Contents/Home/bin/java`,
  `/usr/libexec/java_home`, `~/.local/bin/java`. Version is parsed from
  `java -version`; `< 17` or missing raises `BackendError`. Maven candidates:
  `shutil.which("mvn")`, `/opt/homebrew/bin/mvn`, `<repo>/mvnw`,
  `~/.local/bin/mvn`. `build_java_env` = `clean_env()` + `JAVA_HOME` + JDK
  `bin` on `PATH`.
- **Probe**: requires `pom.xml` (a Gradle-only repo raises
  `Gradle build is not supported by the F1 Java backend; Maven pom.xml is
  required`); resolves the target `.java` file inside the repo, parses its
  `package`, and sets `target_class = package.Class`, `test_root =
  "src/test/java"`, `generated_test_root =
  "src/test/java/<package path>/generated"` (or `src/test/java/generated` when
  the package is empty) and `test_file_suffix = ".java"`.
- **run_tests**: deletes `target/surefire-reports`, runs
  `mvn -B -Dstyle.color=never test`, parses `TEST-*.xml` (counts from the
  `testsuite` attributes, per-testcase entries and `TestFailure`s);
  `ok = suites_parsed > 0 and not timed_out and failed == 0 and errors == 0`.
  A build/compile failure yields `suites_parsed == 0` and a note.
- **coverage**: deletes `target/site/jacoco`, runs `mvn -B -Dstyle.color=never
  test`; if `target/site/jacoco/jacoco.xml` is missing, falls back to
  `mvn -B org.jacoco:jacoco-maven-plugin:0.8.12:report`; parses the `<sourcefile>`
  for the target's basename in its package.
- **run_mutation**: deletes `target/pit-reports`, runs
  `mvn -B org.pitest:pitest-maven:mutationCoverage
  -DtargetClasses=<target_class> -DtargetTests=<package>.** -DoutputFormats=XML
  -DtimestampedReports=false -DfailWhenNoMutations=false
  -DreportsDirectory=target/pit-reports`, parses `target/pit-reports/mutations.xml`.
- **Status mapping**: `KILLED -> killed`, `SURVIVED -> survived`,
  `NO_COVERAGE -> no_coverage`, `TIMED_OUT -> timeout`, anything else ->
  `other` (raw status kept in `raw_status`).
- **Mutant id**: `"m-" + sha1("sourceFile|mutatedClass|mutatedMethod|
  lineNumber|operator|description|indexes_joined")[:12]`; `operator` is the
  short mutator name (e.g. `ConditionalsBoundaryMutator`).
- **Mutant file**: repo-relative path when reliably locatable (target path,
  class path under `src/main/java`, or unique basename match), otherwise the
  PIT `sourceFile` value.
- **diff_summary**: `line N [Mutator] description | source: <original source
  line>` — built from the PIT description and the original line; PIT XML has no
  mutated source text, so it is **not** a real source diff (recorded in
  `mutation_summary.json.note`).
- **supports_apply_mutant = False**; `apply_mutant`/`revert_mutant` raise
  `NotImplementedError`.

### Adding a second language backend (example: Python with pytest + coverage.py + mutmut)

1. Create `src/testgen_agent/backends/python.py` with
   `class PythonBackend(LanguageBackend)` (`name = "python"`, `language =
   "python"`, `test_file_suffix = ".py"`).
2. Implement `probe`: require `pyproject.toml`/`setup.cfg`/`setup.py`, resolve
   the target `.py` file inside the repo, derive the module/package, set
   `test_root` (e.g. `tests`), `generated_test_root` (e.g.
   `tests/generated`), and return `RepoProbe(..., test_file_suffix=".py")`.
   (The suffix is resolved from `probe.test_file_suffix` first, then
   `backend.test_file_suffix`; `AgentRunner` raises `BackendError` if neither
   advertises one.)
3. Implement `run_tests` by invoking pytest in the sandbox (e.g. with
   `--junitxml` and parsing the XML, or parsing pytest's output) and mapping
   results to `TestRunResult`; implement `coverage` by running pytest under
   `coverage.py` (e.g. `coverage run -m pytest`, then `coverage json`/`xml`)
   and mapping to `CoverageResult` (`line_details` can be built from
   `coverage.py`'s executed/missing lines if per-line instruction counts are
   not available); implement `run_mutation` with mutmut and parse its results
   into `Mutant`s with a deterministic id; implement `read_mutation_report`,
   `mutant_detail`, `read_mutant_status` from the same report.
4. Register it in `backends/__init__.py`: add `"python"` to
   `SUPPORTED_LANGUAGES` and a lazy-import branch in `get_backend`.
5. Make it selectable: `AgentRunner(..., backend=PythonBackend())` works
   programmatically; the F1 CLI has no `--language` flag yet, so add one (or
   manifest support / auto-detection in `get_backend`) when adding the backend.
6. Language-specific wording is already neutral: `tools.py`'s `write_test`
   schema description says "end with the test file suffix required by the
   language backend" (the concrete suffix is enforced by `PathGuard` from the
   probe/backend), and prompts only use `generated_test_root` and are otherwise
   neutral. Keep new backend code free of hardcoded suffixes.
7. Add unit tests with a fake toolchain plus an opt-in integration test, and
   document the supported tool versions.

## 8. Data flow and trace events

```text
CLI args / batch manifest / TOML config
        -> load_config + validate_config
        -> AgentRunner(repo, target, condition, out_dir, config, backend, llm, env)
        -> PREPARE: hash repo -> copy to sandbox -> backend.probe -> hidden split
                    -> PathGuard + ToolState + TraceWriter
        -> INTERACT:
             LLM client (api / fake)  <-->  messages (system prompt + feedback)
                       |                         ^
                       v                         |
                 tool calls -> ToolExecutor -> PathGuard / backend (mvn, JaCoCo, PIT)
                       |                         |
                       v                         |
                 tool results (envelope) --------+
             EVALUATE: run_tests -> coverage -> run_mutation -> split -> labels -> scores
        -> FINALIZE: repo/sandbox hash check -> generated_tests / tests_patch.diff /
                     mutation_summary.json / prompts.json / config.json / trace /
                     report.json / report.md
```

`trace.jsonl` lines are
`{"ts": <UTC ISO 8601>, "run_id": ..., "event": ..., ...fields}` written and
flushed one per line. Secrets are redacted before writing.

| Event | Emitted when | Main fields |
| --- | --- | --- |
| `run_start` | after PREPARE, before the first evaluation | `condition`, `target`, `repo`, `llm_kind`, `model`, `max_iters`, `token_budget`, `timeout_seconds`, `holdout_fraction`, `split_seed` |
| `iteration_start` | start of each B1/M0/M1 iteration | `iteration`, `max_iters`, `tokens_used`, `elapsed_s` |
| `model_call` | after each `llm.chat` (or on `LLMError`) | `iteration`, `call_index`, `model`, `usage` (`prompt_tokens`, `completion_tokens`, `total_tokens`), `finish_reason`, `tool_calls` (names), `content_chars`, `duration_s`; on error: `error`, `duration_s` |
| `tool_call` | after each tool execution | `iteration`, `name`, `arguments` (redacted), `ok`, `summary` (first 500 chars), `duration_s` |
| `round_end` | after each round record (B0: once) | `iteration`, `tests` (`ok`, `total`, `passed`, `failed`, `errors`, `skipped`), `coverage` (`line_coverage`, `branch_coverage`), `mutation` (the full `mutation_record`: counts, scores, `survivors`, `note`, `report_path`), `survivors_detail_count` (number of feedback-set survivors), `survivors_detail` (the same per-survivor list as `rounds[i].surviving_mutants`), `tokens_cumulative`, `duration_s`, `stop_reason`, `iteration_stop_reason` |
| `stop` | at finalize | `stop_reason`, `status`, `error` |
| `run_end` | last event | `stop_reason`, `status`, `elapsed_s`, `tokens`, `model_calls`, `tool_calls`, `rounds` |

B0 emits 4 lines (`run_start`, `round_end`, `stop`, `run_end`); B1/M0 emitted
19 lines and M1 21 lines in the acceptance runs. Agent-facing events
(`model_call`, `tool_call`) contain no mutation wording in B1; `round_end` is
the evaluation record and always contains the mutation metrics (required by
"every round records mutation score and surviving mutants").

## 9. `report.json` schema

`report.json` is written with `schema_version = "f1.0"`. Top-level keys:

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | str | `"f1.0"` |
| `run_id` | str | generated as `<YYYYMMDD-HHMMSS>-<condition>-<repo>-<target stem>`; batch uses `<id>` or `<id>-r<n>` |
| `created_at` | str | UTC ISO 8601 timestamp |
| `condition` | str | `B0` \| `B1` \| `M0` \| `M1` |
| `target` | str | repo-relative target source path |
| `status` | str | `ok` \| `error` |
| `stop_reason` | str | see stop reasons in §4 |
| `error` | str \| null | error message when `status == "error"` |
| `repo` | object | `path`, `commit` (or null), `license` (file name or null), `hash_before`, `hash_after`, `unchanged`, `changed_paths`, `sandbox_changed_outside_generated` |
| `model` | object | `provider` (`"openai-compatible"`), `model`, `llm_kind` (`none`/`fake`/`api`), `is_real_api`, `temperature`, `max_tokens` |
| `prompt` | object | `version` (`"f1.0"`), `hash` (sha256 of `SYSTEM_PROMPT_TEMPLATE + FEEDBACK_TEMPLATE`), `used` (`false` for B0) |
| `config` | object | full effective configuration (`llm`, `agent`, `execution`, `limits`, `evaluation`) |
| `budget` | object | `max_iters`, `token_budget`, `timeout_seconds`, `tokens_used`, `prompt_tokens`, `completion_tokens`, `model_calls`, `tool_calls`, `elapsed_s` |
| `mutation_split` | object | `feedback_count`, `holdout_count`, `holdout_fraction`, `split_seed`, `uses_holdout` |
| `tests` | object | `visible` (list), `hidden` (list), `generated` (list of repo-relative paths) |
| `rounds` | list | one round record per evaluated iteration (see below) |
| `initial` | object \| null | `{iteration, tests, coverage, mutation}` of the first evaluation (`iteration = -1` for B1/M0/M1, `0` for B0) |
| `final` | object \| null | same shape for the last evaluation |
| `metrics` | object | final metrics (see below) |
| `artifacts` | object | map of artifact name -> relative path: `report_json`, `report_md`, `config`, `trace`, `tests_patch`, `mutation_summary`, `prompts`, `generated_tests`, `hidden_tests` |
| `is_real_api` | bool | mirror of `model.is_real_api`; true only when `llm_kind == "api"` |
| `uses_holdout` | bool | `mutation_split.uses_holdout` |
| `probe` | object \| null | `RepoProbe.to_dict()` |
| `sandbox` | object | `kept` (bool), `path` (sandbox path when kept, else null) |

### Round record (`rounds[i]`)

| Field | Meaning |
| --- | --- |
| `iteration` | 0-based iteration index (B0: 0) |
| `tests` | `summarize_test_result`: `ok`, `exit_code`, `total`, `passed`, `failed`, `errors`, `skipped`, `timed_out`, `duration_s`, `note`, `failures`, `command` |
| `coverage` | `summarize_coverage`: `available`, `source_file`, `line_coverage`, `branch_coverage`, `lines_covered`, `lines_total`, `branches_covered`, `branches_total`, `uncovered_lines`, `partial_branches`, `note` |
| `mutation` | mutation record: `available`, `total`, `killed`, `survived`, `no_coverage`, `timeout`, `other`, `effective_total`, `score`, `score_killed_only`, `feedback_score`, `holdout_score`, `evaluation_score`, `survivors` (feedback-set survivor count), `note`, `report_path` |
| `surviving_mutants` | list of the feedback-set survivors for this round: one object per survivor with `id`, `file`, `line`, `operator`, `status`, `description`, `diff_summary`; M1 (only) adds `label` from the M1 label pass (fallback `UNKNOWN`). Recorded for every condition (B0/B1/M0/M1); `len(surviving_mutants) == mutation.survivors == mutation.survived + mutation.no_coverage` |
| `tokens_delta` | `{prompt_tokens, completion_tokens, total_tokens}` used in this iteration |
| `tokens_cumulative` | cumulative usage after this iteration |
| `model_calls` | model calls in this iteration |
| `tool_calls` | tool calls in this iteration |
| `duration_s` | wall-clock duration of the iteration (B0: the evaluation) |
| `generated_test_files` | repo-relative files currently under the generated test root |
| `stop_reason` | reason this round ended the whole run, or `null` if the loop continued |
| `iteration_stop_reason` | why the model/tool loop ended (`finish`, `agent_stop`, `no_tool_calls`, ..., `b0`) |
| `survivors_by_label` | M1 only: `{UNCOVERED, EXECUTED_NOT_DETECTED, UNKNOWN}` counts for the feedback survivors |

### Final metrics (`metrics`)

| Field | Meaning |
| --- | --- |
| `line_coverage` | line coverage fraction in [0, 1] (or null) |
| `branch_coverage` | branch coverage fraction in [0, 1] (or null) |
| `mutation_score` | `(killed + timeout) / effective_total` on the evaluated set (holdout if configured, else all); null when no effective mutants |
| `mutation_score_killed_only` | `killed / effective_total` on the evaluated set |
| `mutation_counts` | counts of the evaluated set: `available`, `total`, `killed`, `survived`, `no_coverage`, `timeout`, `other`, `effective_total` |
| `mutation_counts_all` | counts over all mutants (identical to `mutation_counts` when there is no holdout) |
| `mutation_score_feedback` | score on the feedback split |
| `mutation_score_holdout` | score on the holdout split (null when there is no holdout) |
| `mutation_score_all` | score over all mutants |
| `test_total` / `test_passed` / `test_failed` / `test_errors` / `test_skipped` | final test totals |
| `survivors_by_label` | M1: `{UNCOVERED, EXECUTED_NOT_DETECTED, UNKNOWN}`; `{}` otherwise |
| `target_kill` | `{total, killed, by_label: {label: {total, killed}}}` over the previous evaluation's feedback survivors (killed = current status `killed` or `timeout`); `{total: 0, killed: 0, by_label: {}}` when there is no previous evaluation; label is `UNKNOWN` when labels are not computed (B0/B1/M0) |
| `evaluation_set` | `"holdout"` if holdout mutants exist, `"all"` otherwise when an evaluation exists, `"none"` when no evaluation exists (e.g. the run errored before the first evaluation) |

### Other artifacts

- `mutation_summary.json`: top-level `available`, `total`, `killed`,
  `survived`, `no_coverage`, `timeout`, `other`, `effective_total`, `score`,
  `score_killed_only`, `evaluation_score`, `feedback_score`, `holdout_score`,
  `note`, `report_path`, `split` (`feedback_count`, `holdout_count`,
  `holdout_fraction`, `split_seed`, `uses_holdout`), `mutants` (each with `id`,
  `file`, `line`, `operator`, `description`, `diff_summary`, `status`,
  `raw_status`, `method`, `killing_test`, `split` = `feedback`/`holdout`/
  `unassigned`; M1 adds `label` and `evidence` for feedback survivors) and, for
  M1, `labels_summary`.
- `prompts.json`: `prompt_version`, `prompt_hash`, `condition`, `used`,
  `system_prompt`, `feedback` (`[{iteration, text}]`).
- `config.json`: `run_id`, `condition`, `target`, `config`, `llm` (`mode`,
  `model`, `llm_kind`, `is_real_api`, `temperature`, `max_tokens`), `env`
  (`base_url_set`, `base_url_host`, `api_key_set`, `model_set`, `model`).
- `batch_summary.json`: `name`, `manifest`, `started_at`, `finished_at`,
  `runs` (one row per run: `run_id`, `id`, `repeat`, `condition`, `target`,
  `repo`, `status`, `stop_reason`, `error`, `tokens_used`, `elapsed_s`,
  `line_coverage`, `branch_coverage`, `mutation_score`,
  `mutation_score_killed_only`, `mutation_counts`, `test_total`, `test_passed`,
  `test_failed`, `test_errors`, `test_skipped`, `survivors_by_label`,
  `target_kill`, `metrics`, `report_path` (absolute path)), `totals` (`runs`,
  `ok`, `error`, `tokens_used`, `elapsed_s`, `by_condition`).
- `batch_summary.csv`: the flat columns listed in `batch.CSV_FIELDS` (27
  columns, header + one row per run).

## 10. How conditions map to tools and feedback

| Aspect | B0 | B1 | M0 | M1 |
| --- | --- | --- | --- | --- |
| `uses_llm` | no | yes | yes | yes |
| Evaluations | one (original tests) | initial (-1) + one per iteration | same | same |
| Feedback: test results | — | yes | yes | yes |
| Feedback: coverage | — | yes | yes | yes |
| Feedback: surviving mutants (id, file, line, operator, description, diff) | — | **no** | yes (feedback split only) | yes (feedback split only) |
| Feedback: per-survivor label + label summary + legend | — | no | no | yes |
| Mutation tools (`list_survivors`, `show_mutant`) | none | **no** | yes | yes |
| Base tools (`list_files`, `search_code`, `read_file`, `write_test`, `run_tests`, `get_coverage`, `finish`) | none | yes | yes | yes |
| `prompts.json.used` | false | true | true | true |
| Rounds carry `surviving_mutants` | yes | yes | yes | yes |
| Rounds carry `survivors_by_label` | no | no | no | yes |
| `mutation_summary.json` labels | no | no | no | yes |
| Mutation metrics recorded per round (report/trace `round_end`) | yes | yes | yes | yes |

B1/M0/M1 share the same system prompt (`SYSTEM_PROMPT_TEMPLATE`), the same
feedback skeleton (`FEEDBACK_TEMPLATE`), the same model settings, budgets,
iteration limit and termination rules; only the condition-specific
`feedback_section` and the tool list differ. `prompt_hash` is computed over
`SYSTEM_PROMPT_TEMPLATE + FEEDBACK_TEMPLATE` and is therefore identical across
B1/M0/M1 (`acde12e39158e5cafdb22ed8f92cab3c39bdc5fab3bec0636eead385bbe4b174`
in the acceptance runs). B1's system prompt, feedback and tool results contain
no occurrence of `mutant`, `mutation`, `survivor` (verified by regex in tests
and on the acceptance artifacts).
