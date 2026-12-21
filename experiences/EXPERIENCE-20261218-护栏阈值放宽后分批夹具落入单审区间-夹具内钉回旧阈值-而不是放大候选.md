---
title: 护栏阈值放宽后分批夹具落入单审区间：夹具内钉回旧阈值，而不是放大候选
scenario: 把合并闸 host_verify_issuer._FROZEN_DIFF_LIMIT 从 400_000 提到 1_000_000（用户指定）后，4 个分批机制测试夹具（候选 450–482K：batched_host、dense_shard_host、counter_host、settle_host）在生产配置下落入单审区间，start_review 不再返回 spawned/plan_units，41+13 个用例失败。
root_cause: "分批审查计划的 pair 单元数随路径数平方增长（C(g,2)），且单路径需 ≤ ceiling//2 才能成对，因此\"把候选放大到新阈值以上\"会改变计划形状并冲掉多个循环上限，测试显著变慢；而分批机制本身与阈值策略正交。"
solution: "不要放大夹具：在分批机制夹具内 monkeypatch.setattr(hvi, \"_FROZEN_DIFF_LIMIT\", 400_000) 钉回旧阈值，保持原规模与原计划形状；真实新边界用专门的边界用例覆盖（(999,000 放)/(1,000,000 拦)），>1M 真实走分批由既有大候选夹具（scale51_host ≈1.5M）覆盖；依赖 `_lane` 默认值的用例改挂真实 >1M 夹具。另需 grep 全仓找出其它自带大候选夹具的测试文件（本次漏了 counter_review/owner_settle，靠跑全量相关文件才发现）。"
evidence: "本任务工具回执：改源码后 test_host_verify_issuer.py 41 failed/185 passed（.tmp_after_src_pytest.log，已清理）；放大夹具后 5 文件运行 10+ 分钟停在 77% 且持续失败（job-618a95a130f941298279 被终止）；钉阈值后 test_host_verify_issuer.py 全绿（5 文件运行 266 passed/13 failed，13 个失败全在未钉的 counter_review/owner_settle），补钉后该 4 文件 51 passed；探针 .tmp_threshold_probe.py 15/15。源码最终态 artifact://v1/66ad622c9780479bb5927bb6a647bb1f，测试最终态 artifact://v1/552f3affd6634f65afcf81fe7b709f99。"
tags: [threshold-change, test-fixture, host_verify_issuer, batched-review]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-18T09:04:17.418530+08:00"
updated_at: "2026-12-18T09:04:17.418530+08:00"
---

阈值放宽后，依赖旧阈值的测试夹具会整批翻转到另一条代码路径。排查顺序：先只改源码跑相关测试，得到"翻转集合"，再逐个夹具判断是放大候选还是在夹具内钉回阈值。

本次实测（llm-first-loop-mirror，detached HEAD 4a9c92394）：
- 只改源码：test_host_verify_issuer.py 41 failed / 185 passed。
- 放大夹具（batched_host 4→9 路径、dense_shard_host 1800→4500 行）：仍大面积失败且整份测试跑 10 分钟以上卡在分批段（后台任务被终止，未拿到完整失败清单）。
- 夹具内 monkeypatch 钉回 400K + 边界用例移到真实新边界：test_host_verify_issuer.py 228 passed；counter_review/owner_settle/review_lifecycle/escalation_witness_wiring 51 passed。

放大夹具之所以不成立：`_batch_plan` 的 pair 单元是 `plan_full_test_pairs` 对"半 ceiling 分组"的全组合 C(g,2)，分组数≈路径数（每路径 ≤ ceiling/2 时），单元数随路径数平方增长；同时单路径必须 ≤ ceiling//2 才能成对，4 路径的总大小因此有上界（≈720K < 1M），要越过 1M 至少 6 路径。