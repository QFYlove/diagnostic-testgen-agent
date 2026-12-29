# testgen-agent report: B0 on `src/main/java/com/example/toy/PriceCalculator.java`

- **Run ID**: `20261227-040410-b0-toy-java-pricecalculator`
- **Created**: 2026-12-26T20:04:17.765275+00:00
- **Condition**: B0
- **Target**: `src/main/java/com/example/toy/PriceCalculator.java`
- **Status**: ok
- **Stop reason**: `b0_completed`
- **Model**: n/a (llm_kind=none, is_real_api=False, temperature=0.0, max_tokens=2048)
- **Uses holdout**: False

## Budget and tokens

| Item | Value |
| --- | --- |
| Max iterations | 2 |
| Token budget | 200000 |
| Tokens used | 0 |
| Prompt tokens | 0 |
| Completion tokens | 0 |
| Model calls | 0 |
| Tool calls | 0 |
| Elapsed (s) | 6.98 |
| Timeout (s) | 1800.00 |

## Repository

| Item | Value |
| --- | --- |
| Path | `/Users/suzuya/Desktop/sad/examples/toy-java` |
| Commit | null |
| License file | null |
| Hash before | `45077f34e15b705be9a029f66be2e39fbeabfb918864589175a165b5e1da88fb` |
| Hash after | `45077f34e15b705be9a029f66be2e39fbeabfb918864589175a165b5e1da88fb` |
| Unchanged | True |
| Changed repository paths | none |
| Sandbox files changed outside the generated test dir | none |

## Tests

- Visible original tests (2): `src/test/java/com/example/toy/PriceCalculatorTest.java`, `src/test/java/com/example/toy/reference/PriceCalculatorReferenceTest.java`
- Hidden tests moved out of the sandbox (0): none
- Generated test files (0): none
- Final totals: total=3, passed=3, failed=0, errors=0, skipped=0

## Mutation split

- feedback=40, holdout=0, holdout_fraction=0.0, split_seed=0, uses_holdout=False

## Rounds

| Iter | Tests | Line cov | Branch cov | Mutation score | Killed | Survived | Tokens (delta) | Duration (s) | Model calls | Tool calls |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 3/3 passed | 47.1% | 38.5% | 0.450 | 18 | 6 | 0 | 6.83 | 0 | 0 |

## Final metrics

| Metric | Value |
| --- | --- |
| Line coverage | 47.1% |
| Branch coverage | 38.5% |
| Mutation score | 0.450 |
| Mutation score (killed only) | 0.450 |
| Mutation score (feedback set) | 0.450 |
| Mutation score (all mutants) | 0.450 |
| Evaluated set | all |
| Test total | 3 |
| Test passed | 3 |
| Test failed | 0 |
| Test errors | 0 |
| Test skipped | 0 |
| Survivors by label | n/a |
| Target kill (previous round survivors) | 0/0 |

## Mutation counts

| Set | Total | Killed | Survived | No coverage | Timeout | Other | Effective total |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Evaluated (all) | 40 | 18 | 6 | 16 | 0 | 0 | 40 |
| All mutants | 40 | 18 | 6 | 16 | 0 | 0 | 40 |

The evaluated set is the holdout split when holdout mutants are configured, otherwise all mutants; `mutation_score` always refers to that set.

## Survivors by label

Per-survivor coverage labels are recorded only for condition M1 (this run: B0).

## Artifacts

- `config.json` (config)
- `generated_tests` (generated_tests)
- `hidden_tests` (hidden_tests)
- `mutation_summary.json` (mutation_summary)
- `prompts.json` (prompts)
- `report.json` (report_json)
- `report.md` (report_md)
- `tests_patch.diff` (tests_patch)
- `trace.jsonl` (trace)
