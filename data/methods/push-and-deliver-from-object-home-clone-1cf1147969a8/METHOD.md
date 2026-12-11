---
method_id: push-and-deliver-from-object-home-clone-1cf1147969a8
name: push-and-deliver-from-object-home-clone
description: 交接指名的隔离 clean clone 是目标 commit 的唯一对象宿主时，push 等 git 网络/引用操作必须在对象可解析的那个仓库内执行，不要把别仓的 SHA 硬写进主仓 refs。当时可用的判别证据：clone 内 rev-parse 解析成功、主仓 show-ref 无该分支、update-ref 报对象不存在。正确顺序：clone 内解析 SHA → 核对 origin 指向交付远端 → 补齐审查闸 → 从 clone push → PR/CI/保护合并全以远端回执为准；主仓需要可见性就 push 后 fetch。
aliases: commit 只在隔离副本里怎么推, 从交接的 clone 直接推远端, refs 硬写报找不到对象, 对象宿主在哪个仓库, 别往主仓硬塞别处的提交
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8787:264502590405963c5e3b
evidence_refs: learning:learn:50a88c3bc9ce
created_at: 2026-11-29T11:55:48.202610+08:00
updated_at: 2026-11-29T11:55:48.202610+08:00
---
## Trigger
交接材料指名某个隔离 clean clone / 独立 worktree 为目标 commit 的权威宿主（并要求『从该 clone 取精确 SHA』），而默认主仓 show-ref 查不到对应分支；接下来要完成该 commit 的受管 push 及后续交付链（PR/CI/保护合并）。

## Discriminator
在指名 clone 内 rev-parse HEAD 能解析目标完整 SHA、而主仓 show-ref --heads 无该分支；或 update-ref 已报 nonexistent object <sha>。任一事实在当时即证明对象数据库的宿主是 clone 而非主仓，把『在哪个仓库执行 git 写/网络操作』的候选空间缩成一个答案。

## Short path
- 在指名 clone 内解析目标完整 SHA（rev-parse HEAD / cat-file -e），确立对象宿主
- 核对 clone 的 origin 指向交付远端，必要时 git remote set-url
- 先补齐 push 前置闸链（如 review_admission 独立审查资格），再从 clone 内直接 push 目标分支
- push 回执确认远端分支==目标 SHA 后，PR 创建、CI 状态（mergeStateStatus / check-runs）、保护合并全部以远端回执为准
- 若主仓事后需要本地可见性，用 fetch 补对象，而不是 push 前把别仓 SHA 硬写进 refs

## Stop conditions
- push 回执显示远端新建分支且指向目标完整 SHA——推送腿完成，转入 PR/CI 阶段
- clone 内 rev-parse 无法解析目标 SHA——『宿主在 clone』假设被证伪，转为定位对象真实来源
- SHA 仅来自手抄或截断文本——先用 cat-file -e 验证完整 40 位 SHA，再下宿主结论

## Verification
- push 输出含 '* [new branch]' 与目标分支名，且远端 PR head commit 等于目标完整 SHA
- mergeStateStatus 转 CLEAN 后用 --match-head-commit <目标SHA> 合并；合并提交双 parent 分别含 base 与候选 SHA

## Counterexamples
- 对象已先经 fetch 进入主仓对象库（如 rebuild-in-clone 流程的回传腿）：此时在主仓 update-ref 建分支是合法操作，不适用本方法
- 对象不存在报错实为 SHA 抄错或截断：先验证完整 SHA，而不是直接断定宿主在别的仓库
- 治理策略明确要求从主仓 lane worktree 推送：应先 fetch 把对象带入主仓再走规定通道，不得以本方法绕开策略
