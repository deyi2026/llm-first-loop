---
title: 整树 pytest 裸调 tail 收尾=零进度+退出码失权威：取消而非等待，验证只认官方 ci_gate 通道
scenario: 整树质量验证被发起为 `python -m pytest tests/ -q 2>&1 | tail -12` 后台 job（1418 测试文件，cwd=main 检出）：运行 63 分钟 output=0 行、pytest CPU 303%/RAM 25.7% 挤压生产，无人能判断进度；该形态即使跑完也因 tail 掩盖退出码而不构成质量资格
root_cause: 测试调用形态错误：管道末级 tail 掩盖真实退出码（无 pipefail）+ 收尾输出使长跑期间零进度可见 + 串行整目录 1418 文件而非官方并行门禁 + 未先核现有 lane 证据是否可复用 + 未评估 25.7% RAM 对生产服务挤压
solution: 1) 整树验证一律走官方 `bash scripts/ci_gate.sh`（并行+串行补集、set -euo pipefail、真实退出码），不裸跑 `pytest tests/`；2) 临时长跑命令必须 `cmd > /tmp/x.log 2>&1` 或 `| tee` 落盘全量日志 + 显式真实 exit（无管道或 PIPESTATUS），后台 job 周期 job_output 报告进度与最后活动；3) 发起长跑前先检索现有 lane verify_ref/S0/receipt 证据，可复用则不重跑；4) 发起前评估内存对生产服务影响；5) 取消用正规 job_kill 只停目标 job，杀后 lsof 复核进程死透；6) 完成判定只认官方通道真实退出码+摘要行一致（pipefail 缺失的管道 rc 不权威）
evidence: "job-a3d003d02c73427b8767 job_output 回执（killed, cancel_requested=true, 0 行输出）；job-533803197cc742a7bc62 前次 masking 实证（owner 消息与任务状态记录）；lsof 46299/46302/46303 rc=1；service_control update 回执 svc-8b8b2704518b4dcf8c3d0b1140380b9e（gen 507 head ed12b2529）；npm build job-8a2a07a9264c4884a19b exit=0 + WebUI source binding 0b02ed841f767ccf"
tags: [测试纪律, pipefail, tail-masking, ci_gate, 进度可观测, 内存挤压, job_kill]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-11T19:30:22.385696+08:00"
updated_at: "2026-12-11T19:30:22.385696+08:00"
---

判定与处置（2026-12-11 19:11-19:30）：owner 关注全量测试长时无进度。实核：job 回执 output=0 行（tail 设计性零可见）、进程 46299/46302/46303 活跃、1418 个测试文件串行、cwd=.worktrees/merge-lane-1873e282-merge（main 检出）、swap 已用 475.88M。质量资格判定：该调用非官方（非 ci_gate.sh）且 tail 无 pipefail——即使跑完，exit 恒为 tail 的 0，PASS 不可采信（前次 job-533803197cc742a7bc62 已实证 `pytest --timeout=600 unrecognized arguments` 被 tail exit0 伪装 completed）。处置：job_kill 正规取消（终态 killed，cancel_requested=true），lsof 复核三进程全消失；不重启动同类全量；整树验证需要时复用官方 bash scripts/ci_gate.sh（并行 --dist loadfile -n auto + serial_signal 串行补集，set -euo pipefail 真实退出码），且先核现有 lane 证据复用。后续交付未被拖住：webui dist 用官方 build-with-source-binding.mjs 重建（tee 全量日志+显式 BUILD_EXIT+binding 0b02ed841f767ccf），service_control update 单语义发布 main ed12b252（desired gen 507，webui artifact 7185dbd5…，restart 等 requester run 结束自动接手+auto_verify）。教训固化：长跑命令必须报告实际进度/最后活动/真实 exit；tail 不能作为唯一输出；测试内存（25.7% RAM）必须先评估对生产服务挤压；取消入口只停目标 job、不动其他 lane 证据。