# 存活变异体差分诊断（离线最小原型）

- fixture: `diag-fee`
- run_id: `diag-diag-fee-r1`
- round: 1
- created_at: 2026-12-28T11:37:14+00:00

## 规则结果

| sample | test | rule | status | diagnosis | evidence_sufficient | survivor_feedback |
| --- | --- | --- | --- | --- | --- | --- |
| fee | A | A | DIAGNOSED | INPUT_DOES_NOT_TRIGGER_DIFFERENCE | True | True |
| fee | B | B | DIAGNOSED | COMPARISON_AND_OBSERVABLE_DIFFER | True | True |
| fee | C | C | DIAGNOSED | TARGET_EXPRESSION_NOT_REACHED | True | True |
| fee | E | E | UNKNOWN | NO_TARGET_CALL | False | False |
| fee | F | F | DETECTED | DETECTED | True | False |
| fee_masked | D | D | UNKNOWN | OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE | True | False |

## 逐测试反馈

### fee / A — rule A (DIAGNOSED)

- test: `samples/fee/tests/test_a.py` :: `test_a`
- diagnosis: `INPUT_DOES_NOT_TRIGGER_DIFFERENCE`

两版比较结果相同（true），可观察返回也相同（原版 0，变异版 0）；当前输入未触发差异，建议补充能区分比较的边界输入（等于比较操作数及相邻值），而不是只加强断言。

### fee / B — rule B (DIAGNOSED)

- test: `samples/fee/tests/test_b.py` :: `test_b`
- diagnosis: `COMPARISON_AND_OBSERVABLE_DIFFER`

两版比较结果不同（原版 true，变异版 false），可观察输出也不同（原版 0，变异版 10），但原测试断言仍通过；建议先核实规格，再加强断言以覆盖该差异。

### fee / C — rule C (DIAGNOSED)

- test: `samples/fee/tests/test_c.py` :: `test_c`
- diagnosis: `TARGET_EXPRESSION_NOT_REACHED`

目标函数已被调用，但目标比较表达式未执行（前置条件提前返回）；建议补充能到达该表达式的路径/前置条件输入。

### fee / E — rule E (UNKNOWN)

- test: `samples/fee/tests/test_e.py` :: `test_e`
- diagnosis: `NO_TARGET_CALL`

证据不足或执行错误（NO_TARGET_CALL）：target function was never called；标记为 UNKNOWN，不视为未覆盖或已杀死。

### fee / F — rule F (DETECTED)

- test: `samples/fee/tests/test_f.py` :: `test_f`
- diagnosis: `DETECTED`

已检出：原版测试通过、变异版测试失败（AssertionError）；不再给出存活变异体诊断。

### fee_masked / D — rule D (UNKNOWN)

- test: `samples/fee_masked/tests/test_d.py` :: `test_d`
- diagnosis: `OBSERVATION_POINT_CANNOT_REFLECT_DIFFERENCE`

两版比较结果不同（原版 true，变异版 false），但可观察返回值相同（0）；当前观察点无法体现差异，首版标记为 UNKNOWN，不判定等价。

## 人工验证补丁

说明：以下补丁均为人工构造的验证补丁，不是模型生成（manually constructed verification patches, not model-generated）。

| patch_id | sample | target_test | original_passed | mutant_passed | failure | detected | rule |
| --- | --- | --- | --- | --- | --- | --- | --- |
| patch-a-add-boundary-test | fee | A | True | False | AssertionError | True | F |
| patch-b-strengthen-assertion | fee | B | True | False | AssertionError | True | F |

- `patch-a-add-boundary-test`: 人工构造的验证补丁，不是模型生成（manually constructed verification patch, not model-generated）
- `patch-b-strengthen-assertion`: 人工构造的验证补丁，不是模型生成（manually constructed verification patch, not model-generated）

## 说明

- 规则 D/E 的证据结果是 UNKNOWN，`equivalent` 始终为 `NOT_DETERMINED`，不能当作等价变异体，也不能当作未覆盖或已杀死。
- 证据字段与完整记录见 `evidence.jsonl`；补丁验证后的证据同样写入该文件并带 `patch_id`。
