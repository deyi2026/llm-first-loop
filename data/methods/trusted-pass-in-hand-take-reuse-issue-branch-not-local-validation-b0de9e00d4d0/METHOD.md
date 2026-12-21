---
method_id: trusted-pass-in-hand-take-reuse-issue-branch-not-local-validation-b0de9e00d4d0
name: trusted-pass-in-hand-take-reuse-issue-branch-not-local-validation
description: 受管审查流水线里，独审子代理的终态 PASS 回执（绑定 gate/lane/base_sha/head_sha）一旦在手，该阶段的审查义务即已结清，剩余唯一未知量是签发链：按契约用复用动作接续既有凭证 → 向人工发起签发请求取得 verify_ref → 更新 lane 并入队。此时不得用本地验证分支顶替既有可信 PASS，也不应为『怎么继续』重读完整 schema、扫目录或查证据库——指出『已有 PASS，走复用』的拒绝码本身就是分支路由。凭证在精确身份不变时持久有效；审批请求过期只影响申请本身，重新申请即可，绝不触发重审。
aliases: 审查都通过了还要不要重审, reviewer给了PASS下一步干嘛, 审批没赶上时间要重跑审查吗, 已经审过了就别再验证一遍, 同一个门不要派第二次审查员, 门槛拒绝照它说的分支走
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:7293:da6b05135048ea60eddd
evidence_refs: learning:learn:f63ee287cb7c
created_at: 2026-12-20T21:47:36.722272+08:00
updated_at: 2026-12-20T21:47:36.722272+08:00
---
## Trigger
已收到独立审查/受管子代理的终态 PASS 回执（含 gate、verdict 与 lane_id、base/head 绑定），正为该阶段挑选下一个门槛动作时。

## Discriminator
发起动作前已可见两个事实：① 子代理终态 JSON 明确 verdict=PASS 且绑定 lane/sha，『审查是否通过』这一未知量已被回答；② 任务快照的管道计划已写明 PASS 后的下一跳是人工签发请求。因此本地验证/重试分支在契约上不可用，复用签发是唯一路径。

## Short path
- 核对终态回执的 verdict 与 lane/base/head 绑定是否匹配冻结候选；未知量：该阶段义务是否已结清。
- verdict=PASS ⇒ 义务结清，下一跳由契约链唯一定名：复用既有凭证或直接向人工发起签发请求（带 lane 与 child 标识）。
- 发起签发请求并把人工等待挂到审批机制；身份信息直接取自回执，不重派审查。
- 若门槛以『已有有效 PASS，须走复用』类拒绝码拒绝：立即按拒绝码切换分支，不补字段重发同一调用、不展开 schema/目录/证据库发现。
- 取得与回执同族的签发引用后回到快照计划继续收尾链（更新 lane → 入队 → 合并），发现终止。

## Stop conditions
- 已取得与 PASS 绑定一致的签发引用（或复用调用直接返回既有签发引用）——发现结束，进入收尾链。
- PASS 证据与当前候选身份（候选摘要/head）不一致：精确身份前提失效，本方法不适用，转重审流程。
- 审批请求过期：只需重新发起签发请求；绝不因过期重跑审查启动。

## Verification
- 签发引用的 lane 与 sha 必须与终态 PASS 回执同族一致。
- 合并产物包含冻结 head（可在合并链中定位该提交），队列/回执条目引用同一 lane。
- 全程未对同一 lane 第二次派发审查子代理——义务只结清一次。

## Counterexamples
- 子代理终态是 REVISE/FAIL 或无终态回执：义务未结清，须修复后补审，复用分支不适用。
- 候选/工作树身份已漂移（新提交、head 变化）：PASS 证据作废，必须重开独立审查而不是复用。
- 从未存在 PASS、且验证目标只有 Host 可确定性本地验证：本地验证分支此时是正确路径，不是顶替。
- 回执只标明某项输入不可得（如 CI 证据缺失）但 verdict 已终态：不构成重审理由，按回执声明的证据效力处理。
