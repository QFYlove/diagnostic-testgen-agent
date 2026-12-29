# 存活变异体差分诊断（离线最小原型）

- fixture: `diag-regression`
- run_id: `diag-diag-regression-r1`
- round: 1
- created_at: 2026-12-28T11:37:15+00:00

## 规则结果

| sample | test | rule | status | diagnosis | evidence_sufficient | survivor_feedback |
| --- | --- | --- | --- | --- | --- | --- |
| delivery | A | A | DIAGNOSED | INPUT_DOES_NOT_TRIGGER_DIFFERENCE | True | True |
| delivery | B | B | DIAGNOSED | COMPARISON_AND_OBSERVABLE_DIFFER | True | True |
| delivery | F | F | DETECTED | DETECTED | True | False |
| delivery | C | C | DIAGNOSED | TARGET_EXPRESSION_NOT_REACHED | True | True |

## 逐测试反馈

### delivery / A — rule A (DIAGNOSED)

- test: `samples/delivery/tests/test_a.py` :: `test_a`
- diagnosis: `INPUT_DOES_NOT_TRIGGER_DIFFERENCE`

两版比较结果相同（true），可观察返回也相同（原版 1，变异版 1）；当前输入未触发差异，建议补充能区分比较的边界输入（等于比较操作数及相邻值），而不是只加强断言。

### delivery / B — rule B (DIAGNOSED)

- test: `samples/delivery/tests/test_b.py` :: `test_b`
- diagnosis: `COMPARISON_AND_OBSERVABLE_DIFFER`

两版比较结果不同（原版 true，变异版 false），可观察输出也不同（原版 1，变异版 3），但原测试断言仍通过；建议先核实规格，再加强断言以覆盖该差异。

### delivery / F — rule F (DETECTED)

- test: `samples/delivery/tests/test_f.py` :: `test_f`
- diagnosis: `DETECTED`

已检出：原版测试通过、变异版测试失败（AssertionError）；不再给出存活变异体诊断。

### delivery / C — rule C (DIAGNOSED)

- test: `samples/delivery/tests/test_c.py` :: `test_c`
- diagnosis: `TARGET_EXPRESSION_NOT_REACHED`

目标函数已被调用，但目标比较表达式未执行（前置条件提前返回）；建议补充能到达该表达式的路径/前置条件输入。

## 人工验证补丁

说明：以下补丁均为人工构造的验证补丁，不是模型生成（manually constructed verification patches, not model-generated）。

（无补丁）

## 说明

- 规则 D/E 的证据结果是 UNKNOWN，`equivalent` 始终为 `NOT_DETERMINED`，不能当作等价变异体，也不能当作未覆盖或已杀死。
- 证据字段与完整记录见 `evidence.jsonl`；补丁验证后的证据同样写入该文件并带 `patch_id`。
