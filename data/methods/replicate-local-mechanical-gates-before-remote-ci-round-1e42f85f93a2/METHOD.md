---
method_id: replicate-local-mechanical-gates-before-remote-ci-round-1e42f85f93a2
name: replicate-local-mechanical-gates-before-remote-ci-round
description: 把候选交给远端 CI/独审前，凡 CI 将机械执行且可用在手工件本地复演的门禁（仓库自带 checker 脚本，或 diff 路径清单×覆盖 manifest 的集合差），先本地跑到 exit0 再提交；上游转述的『已包含/已通过』不是门禁凭据。复演 FAIL 的修复并入推送前同一轮，使昂贵独审只覆盖最终 SHA 一次，远端 CI 退化为确认而非首次执行。一次秒级本地复演可消除『CI FAIL→修复→重推→整轮重审』的返工链。
aliases: push 前先本地跑一遍 CI 检查, 别拿 CI 当第一遍门禁, 提交清单漏了自己这条路径, manifest 覆盖差集本地先比, CI 挂了才本地复现太贵
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:7178:995001dd5a1e6710d90a
evidence_refs: learning:learn:f77286695d94
created_at: 2026-11-28T16:39:02.258537+08:00
updated_at: 2026-11-28T16:39:02.258537+08:00
---
## Trigger
候选已完成本地核验（base/head/diff 路径清单在手），即将进入 push→CI→独审链；CI 将机械执行某门禁，其逻辑可由在手工件本地复演，而当前唯一的通过证据是上游/写方的二手转述（如『A.5 已含』）而非可执行回执。

## Discriminator
门禁是机械判定（presence/coverage/格式类）且本地可复演：changed-path 清单已核验在手，覆盖 manifest 距一次 read_file，或仓库 scripts/ 内存在接受 --base/--head 的同款 checker。当『二手已含断言』与『可执行的门禁复演』并存时，后者优先。

## Short path
- 列出远端轮将跑的门禁，标记其中机械且本地可复演者
- 对每个可复演门禁用当前 head 本地执行 checker（或最小等价：读 manifest，对其 paths 与 changed-path 清单求差集）
- FAIL→按点名的缺失项修复（如 manifest 补自身路径），同轮内重跑复演至 exit0
- 冻结修复后的最终 SHA，才进入独审/push，保证昂贵审查只覆盖最终产物一次
- 远端 CI 仅作确认；若远端意外 FAIL，先本地复演定位归因再动候选

## Stop conditions
- 复演在最终 head SHA 上 exit0 → 进入独审/push，不再继续本地探索
- 门禁依赖本地不可得的环境（密钥/OS 矩阵/托管侧状态）→ 跳过复演，交由远端门裁决
- 本地复演成本反超远端轮（小时级全量套件 vs 分钟级 CI）→ 跳过，让 CI 首跑
- 复演通过但远端仍 FAIL → 停止表面修补，先归因 checker 与 CI 的版本/参数漂移

## Verification
- 复演必须在进入独审的最终 head SHA 上 exit0，并记录 exit0+SHA 绑定
- manifest 类修复后『写后复读 + 复演重跑』双确认
- 核对本地 checker 的调用语义与 CI 同源（同 base/head 参数、同版本）

## Counterexamples
- 门禁无本地等价物且依赖托管环境/密钥/OS 矩阵（如 GitHub 侧 secret 扫描、多平台构建）→ 不可复演，也不得伪造本地通过
- 本地复演等价于数小时全量测试而远端 CI 便宜快速 → 成本反转，让 CI 首跑反而经济
- 候选表面仍在活动编辑中 → 先冻结再复演，否则验证的是过期快照
- 门禁为语义/人工审查（非机械判定）→ 复演不适用，独立审查仍不可省
