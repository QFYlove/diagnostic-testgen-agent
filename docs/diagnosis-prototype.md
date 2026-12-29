# 存活变异体差分执行诊断（离线最小原型）

## 范围

本原型用**原程序与变异程序的差分执行证据**诊断存活变异体（surviving mutant）：

- 离线最小原型，独立于 `AgentRunner` / `prompts` / `conditions`；**不接入 D1**，不改变 B0/B1/M0/M1 语义、旧 CLI 默认值和旧报告读取。
- 只覆盖可隔离、可重放的**简单纯函数**；仅用于当前 F1 已验证的 Java 后端之外的独立样例，不新增语言后端。
- 新增最小 Python 纯函数样例适配器 `testgen_agent.diagnosis.python_sample.PythonPureFunctionSampleAdapter`：
  它只服务于本诊断原型，**不是通用 Python LanguageBackend**，也没有注册到 `backends.get_backend`。
- 不联网、不调用真实模型、不增加依赖（仅 Python 标准库）。

## A–F 规则表

规则判断只读取证据字段，不检查函数名、测试名或常量值。

| 规则 | 情形 | status | diagnosis | 存活反馈 | 处理建议 |
| --- | --- | --- | --- | --- | --- |
| A | 两版比较结果相同、可观察返回值/异常相同 | `DIAGNOSED` | `INPUT_DOES_NOT_TRIGGER_DIFFERENCE` | 是 | 当前输入未触发差异，补边界输入（等于比较操作数及相邻值），而不是只加强断言 |
| B | 两版比较结果不同，可观察输出也不同；原测试仍通过 | `DIAGNOSED` | `COMPARISON_AND_OBSERVABLE_DIFFER` | 是 | 核实规格后加强断言 |
| C | 目标函数被调用，目标表达式未执行（前置条件提前返回） | `DIAGNOSED` | `TARGET_EXPRESSION_NOT_REACHED` | 是 | 补路径/前置条件 |
| D | 比较结果不同，但可观察返回值/异常相同 | `UNKNOWN` | `OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE` | 否 | 当前观察点无法体现差异，首版 UNKNOWN，**不判等价** |
| E | 探针缺失、调用无法对齐、重放不稳定、超时、不支持表达式/重载比较、原测试失败等 | `UNKNOWN` 或 `EXECUTION_ERROR` | `PROBE_MISSING` / `NO_TARGET_CALL` / `UNSTABLE_REPLAY` / `UNSUPPORTED_*` / `*_MISMATCH` / `EXECUTION_TIMEOUT` / `EXECUTION_ERROR` 等 | 否 | 记录原因，不当作未覆盖或杀死 |
| F | 原版测试通过、变异版测试失败（断言） | `DETECTED` | `DETECTED` | 否 | 已检出，不再给存活诊断 |

`equivalent` 字段首版恒为 `NOT_DETERMINED`；规则 D/E 不会把变异体判为等价。

判定顺序（`diagnosis/rules.py::classify`）：

1. 执行超时/错误 → E `EXECUTION_ERROR`；
2. 原测试无探针不通过 → E `ORIGINAL_TEST_FAILED`；
3. 原版通过、变异版失败 → F `DETECTED`；
4. 重放不稳定 → E `UNSTABLE_REPLAY`；
5. 插桩不支持/运行时问题/插桩改变了测试结果 → E；
6. 目标函数未被调用 → E `NO_TARGET_CALL`；
7. 调用对齐失败 → E（`CALL_COUNT_MISMATCH` / `ARGUMENT_MISMATCH` / `PROBE_COUNT_MISMATCH` / `MULTIPLE_PROBE_EVALUATIONS` / `REACHABILITY_MISMATCH` / `UNSUPPORTED_ALIGNMENT`）；
8. 函数被调用但两版均未到达目标表达式 → C；
9. 逐调用比较差异（比较结果 / 可观察结果）→ A / B / D，混合模式 → E `MIXED_CALL_PATTERNS`；
10. 其余 → E `UNCLASSIFIED_DIFFERENCE_PATTERN`。

## 证据记录字段

`evidence.jsonl` 每行一条 `diag-evidence/1` 记录（纯 JSON 字典）：

| 字段 | 说明 |
| --- | --- |
| `schema` | 固定 `"diag-evidence/1"` |
| `run_id` / `round` | 运行标识与轮次 |
| `mutant` | `id`、`file`、`line`、`col_start`、`col_end`、`expression`、`operator_original`、`operator_mutated` |
| `target` | `file`、`function` |
| `test` | `id`、`file`（fixture 相对 POSIX 路径）、`name`、`source`（测试函数源码，最多 600 字符） |
| `versions.original` / `versions.mutant` | `version`、`status`（ok/timeout/error/unsupported）、`instrument_status`、`site`、`called`、`reached`、`calls`、`probe_count`、`test_passed`、`test_outcome`、`test_passed_plain`、`test_outcome_plain`、`stable`、`duration_ms`、`reasons` |
| `comparison_results` | 每次调用探针比较结果：`original`、`mutant`、`differ` |
| `observable_results` | 每次调用可观察返回值/异常：`original`、`mutant`、`differ` |
| `original_test_passed` / `mutant_test_passed` | 无探针重跑的测试结果 |
| `mutant_test_failure` | `{type, message}` 或 `null` |
| `stable` / `alignment` / `evidence_status` | 重放稳定性；调用对齐状态；证据状态（ok/timeout/error/unsupported/insufficient） |
| `duration_ms` / `reasons` / `reason` | 耗时；原因代码列表；简短摘要 |

每次 `calls[i]` 记录：`version`、`call_index`、`args`、`kwargs`、`probes`、`outcome`。每个 probe 记录：
`left`、`right`、`op`（AST 运算符名）、`result`、`operand_types`、`primitive`。
`outcome` 为 `{"outcome": "return", "return_value": ...}` 或
`{"outcome": "exception", "exception_type": ..., "exception_message": ...}`。

所有路径均为 fixture 相对路径；临时目录和绝对路径在写入前被清洗。

## 插桩语义

- 仅替换**一个**目标行上的**单个** `ast.Compare` 节点：
  `left OP right` → `__tg_probe__(left, right, "<OpAstName>")`。
- 原操作数节点被**移动**（不是复制）到调用参数中；Python 从左到右求值参数，因此每个操作数**只求值一次**、顺序不变。
- `__tg_probe__` 使用 `operator` 对应函数求值一次并原样返回结果，不改变比较值语义。
- 仅替换 `Compare` 节点本身，外层 `and/or`、条件表达式、循环、异常处理保持不变，**短路语义不变**。
- `probe_runtime` 检测非原始类型操作数（重载比较）并记录 `overloaded_comparison` 运行时问题；比较抛异常时记录 `comparison_raised` 并原样抛出。
- 链式比较（`a < b < c`）、同一行多个同运算符比较、未知运算符、语法错误分别标记为
  `unsupported_chained` / `unsupported_ambiguous` / `unsupported_unknown_operator` / `unsupported_syntax`；
  行上找不到匹配比较标记为 `probe_missing`。
- 目标函数每次调用先 `begin_call`，正常返回 `end_return`，抛异常 `end_exception` 后原样抛出。

## 最小 Python 纯函数样例适配器

`PythonPureFunctionSampleAdapter` 仅支持：一个模块里的一个纯函数 + 一个 pytest-free 测试文件里的单个无参测试函数；
每次运行在独立临时工作目录与独立子进程中执行 `python -m testgen_agent.diagnosis.runner`，超时由
`sandbox.run_command` 按进程组杀死。它**不是**通用 Python 后端，不注册到 `backends.get_backend`。

子进程驱动输出 `{"ok": true, "instrumented": ..., "module": ..., "function": ..., "test": {...}, "calls": [...], "runtime_issues": [...], "probe_count": ...}`，
只包含 fixture 相对信息，不输出绝对路径。

## CLI 用法与 fixture 格式

```bash
PYTHONPATH=src /opt/homebrew/bin/python3.13 -m testgen_agent diagnose \
  --fixture examples/diag-fee --out runs/diagnosis/diag-fee

./testgen-agent diagnose --fixture examples/diag-fee --out /tmp/diag-impl-smoke
./testgen-agent diagnose --fixture examples/diag-regression --out /tmp/diag-regression-smoke
```

选项：`--fixture`（默认 `examples/diag-fee`）、`--out`（必填）、`--run-id`、`--round`（默认 1）、
`--timeout-seconds`（默认 5.0）。

输出：

- `diagnosis.json`：`diag-diagnosis/1`，含 `samples`、`results`（每条含 rule/status/diagnosis/feedback）、`patches`（人工补丁验证摘要）。
- `evidence.jsonl`：每条测试的证据记录；补丁验证后的证据也写入同一文件并带 `patch_id`。
- `patches.json`：补丁验证摘要（不含嵌套 evidence）。
- `diagnosis.md`：规则结果表、逐测试反馈、人工补丁验证摘要。
- `patched_tests/<patch_id>/<相对路径>`：补丁应用后的测试文件副本，供检查。

fixture 目录结构（`fixture.json` 为 `diag-fixture/1`）：

```json
{
  "schema": "diag-fixture/1",
  "id": "diag-fee",
  "samples": [
    {
      "id": "fee",
      "module": "fee",
      "function": "fee",
      "original": "samples/fee/original/fee.py",
      "mutant": "samples/fee/mutant/fee.py",
      "mutation": {"id": "fee-ge-to-gt", "file": "fee.py", "line": 4,
                   "operator_original": ">=", "operator_mutated": ">"},
      "tests": [{"id": "A", "file": "samples/fee/tests/test_a.py", "name": "test_a"}],
      "patches": []
    }
  ]
}
```

补丁操作支持 `{"op": "add_file", "path", "content"}` 与 `{"op": "replace", "path", "search", "replace"}`，
路径必须位于 fixture 内，`search` 不存在会报错。`examples/diag-fee/fixture.json` 中的两个补丁
`patch-a-add-boundary-test`、`patch-b-strengthen-assertion` 均为**人工构造的验证补丁，不是模型生成**
（`"source": "manual_human_preset"`）。

## 已知限制

- 仅支持单个源文件函数内的单个简单比较表达式（单行、单运算符）；链式比较、重载比较、同一行多个比较、
  多次调用无法对齐均标为不支持（E，UNKNOWN）。
- 不支持生成器/协程函数、目标表达式位于模块顶层（导入即求值）、递归调用（记录 `nested_call`）。
- 仅支持 Python 纯函数样例适配器，不是通用 Python 后端；不接入 AgentRunner / D1。
- 规则 D/E 只输出 UNKNOWN，`equivalent` 恒为 `NOT_DETERMINED`，不判等价。
- 稳定性通过两次插桩重放以及插桩/无探针结果一致性检查；不做跨机器/并发乱序的证明。
- 人工预设补丁仅用于验证 A/B 诊断方向，不代表模型生成质量。
