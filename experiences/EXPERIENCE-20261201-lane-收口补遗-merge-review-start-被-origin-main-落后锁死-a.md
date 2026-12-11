---
title: lane 收口补遗：merge_review_start 被 origin/main 落后锁死、A.5 需独立清单、pre-push 用 HEAD 形式走增量
scenario: llm-first-loop-mirror 仓库把 lane 内容合入 GitHub 保护分支 main 并本地部署：本地 main 领先 origin 导致 merge_review_start 死锁；PR 的 A.5 因跨 PR 清单反向覆盖失败；新分支首推被 pre-push 全历史扫描拖住；restart 跨 run 生效。
root_cause: 四个独立机制：①host_verify 的四值祖先一致性检查与「本地已合并未推送」中间态不兼容；②A.5 coverage 是集合相等而非单向包含；③pre-push 的增量信任依赖 local_ref 语义；④service restart 有 requester-run 生命周期门与 barrier 独占。
solution: "①先推/PR 合入 main 让 origin/main 追上，再走 lane 流程；②A.5 用只覆盖本次 changed_paths 的独立清单（含自身），旧清单恢复 base 版本；③push 用 HEAD:refs/heads/* 并让审查 command 同形；④restart 后跨 run 用 status 复核 convergence.lagging 与 live.git_head，wecom 视 barrier 释放情况单独 restart。"
evidence: "merge_review_start 拒绝 lane_base_or_head_stale（源码 host_verify_issuer.py:_lane 四值相等）；CI A.5 FAIL 输出 29 条 manifest path not changed，本地以 base=31b98c3b0 复现并修正后 PASS（changed_paths=5 components=1 controls=1）；pre-push 裸 SHA 形式 16 分钟未完成，HEAD 形式 2.6s exit=0；service_control restart 回执 deferred_effect={\"condition\":\"requester_run_end\",\"pending\":true} 且 wecom restart 被 svc-55d396b566664a3291fca28ca03337d5 barrier 拒绝。"
tags: [git, lane-merge, protected-branch, a5-manifest, pre-push, service-restart, llm-first-loop-mirror]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-01T03:16:51.253298+08:00"
updated_at: "2026-12-01T03:16:51.253298+08:00"
---

## 1. lane 合并闸被「本地 main 领先远端」锁死
现象：merge_review_start 返回 lane_base_or_head_stale，但 lane head/worktree 都对。
根因：src/llm_loop/introspection/host_verify_issuer.py 的 _lane 要求四值全等于 base/head：refs/heads/main、refs/remotes/origin/main、refs/heads/<branch>、worktree HEAD。本地 main 已合并但未推送时，origin/main 落后一个 commit → 任何新 lane 都过不去。
解法（实测有效）：先把 main 推到远端（走 PR 或快进 push）。若远端是 GitHub 保护分支（GH006），走 PR 是唯一路径；PR 合并后 git fetch 更新 origin/main，本地 main 用 git update-ref refs/heads/main <merge SHA> <旧SHA>（CAS）对齐。
注意：不要为了让检查通过去动 refs/remotes/origin/main——那是伪造远端事实。

## 2. A.5 要求双向精确覆盖，跨 PR 的 manifest 必须拆分
现象：本地 check_architecture_submission.py --base <gitee旧main> 报 PASS，CI 却 FAIL 且只输出一堆 "coverage: manifest path not changed"。
根因：validate_coverage 同时检查 changed_paths - declared 与 declared - changed_paths。CI 的 base 是 PR base（origin/main），若清单里含已随其他 PR 合入的路径，这些路径在本次 diff 中不存在 → 反向不覆盖 → FAIL。
解法（实测有效）：新建一份只覆盖本次 changed_paths 的清单（含清单自身路径！约定如此），并把旧清单恢复到 base 版本使其退出 diff。auto-discovery 要求 diff 中恰好一个 submissions/*.json。
排错口径：复现 CI 必须用 PR base（git diff base...head），不要用本地其它 main 引用。

## 3. pre-push 新分支首推：必须用 HEAD:refs/heads/* 形式
现象：git push origin <sha>:refs/heads/<new> 触发 "[pre-push] 新分支首推：无可信远端 main 祖先，保留完整历史扫描"，>16 分钟不结束。
根因：.githooks/pre-push 只在 local_ref 是 refs/heads/* 或 HEAD（且 HEAD 为命名分支并等于 local_sha）时信任「远端 main 是祖先」，走 --range 增量；裸 SHA 形式被判不可信 → 全历史扫描。
解法：git push origin HEAD:refs/heads/<name>（2.6 秒完成）。同时 review_admission 的 command 要写成同一条，它能把 HEAD 解析成 push_src_commit。

## 4. service_control restart 的 requester_run_end 两阶段门
restart 受理后 deferred_effect.condition=requester_run_end：物理重启要等当前 run 结束，本轮 status 仍读旧 generation。且 target=all 的 physical_batch 只含 web/feishu/learning，wecom 需单独 restart——但 all 操作会持有 wecom 的 admission barrier，run 内无法再单独发起。故「重启生效」与「行为实测」必须跨 run 复核。