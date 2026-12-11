---
title: ci_gate 日志里 pytest 汇总行的归属：输出在进程退出时整体刷出，汇总行排在它自己的标题之后（易错位一格）
scenario: 读取 scripts/ci_gate.sh 的全量门禁输出（job_output 或日志），要把 tier0 / serial_signal / serial_perf / 并行集 / 守卫汇总的计数写进回执。
root_cause: pytest 的 stdout 在非 TTY 下块缓冲，退出时才整体刷出；脚本用 echo 打印的标题是即时写入的，二者在输出流里的先后不等于时间先后。
solution: "按脚本步骤顺序定位每个汇总行（tier0 汇总紧挨 [5/5] 标题之前，serial_signal 汇总在 serial_perf 标题之前，serial_perf 汇总在并行集之前，守卫汇总在结论行之前），再用「passed+skipped+xfailed+deselected=收集总数」交叉核对。"
evidence: "2026-11-27 job-4008691304f84d179503（EVO-20261127-dd37be50）：按 scripts/ci_gate.sh 步骤顺序核对后为 tier0 341 passed/2 skipped/17128 deselected（28.43s）、serial_signal 8 passed/2 skipped/17461 deselected（5.09s）、serial_perf 6 passed/2 skipped/17463 deselected（60.74s）、并行集 17241 passed/196 skipped/3 xfailed（744.51s）、守卫汇总 1 passed/51 deselected（13.73s）。首次失败的那轮 tier0 是「1 failed, 340 passed」共 341 个，与 tier0=341 互证。"
tags: [ci_gate, 门禁回执, pytest, 输出归属, 缓冲]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T06:09:58.255884+08:00"
updated_at: "2026-11-27T06:09:58.255884+08:00"
---

ci_gate.sh 里每个 pytest 进程的 stdout 是进程退出时整体刷出的，因此「某个集合的汇总行」排在该集合的标题之后、下一个标题之前：

- tier0 预检汇总：紧挨在 `═══ [5/5] pytest 全量门禁` 标题之前
- serial_signal 汇总：在 `── serial_perf 串行性能门` 标题之前
- serial_perf 汇总：在并行集之前
- 并行集汇总：`/tmp/ci_gate_out.*` 文件末尾，或输出里并行段结束处
- 守卫汇总（tests/unit/test_arch_guards.py -m guard_report）：在结论行之前，形如 `1 passed, N deselected`

交叉核对：同一收集集下 passed + skipped + xfailed + deselected = 收集总数（本例 17471），对不上说明归属错了。并行集的计数另可读 `/tmp/ci_gate.*/report.xml` 的 testsuite 行（errors/failures/skipped/tests/time/timestamp）。

反例：把「1 passed, 51 deselected」当成 serial_perf、把 tier0 与 serial_signal 的行互换——只凭「它出现在某标题后面」会系统性错位一格。