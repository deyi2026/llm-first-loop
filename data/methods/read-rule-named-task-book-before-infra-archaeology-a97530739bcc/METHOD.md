---
method_id: read-rule-named-task-book-before-infra-archaeology-a97530739bcc
name: read-rule-named-task-book-before-infra-archaeology
description: 治理规则全文已把流程义务绑定到具名工件时（任务书路径、专用工具名、回执落盘路径），这些具名引用就是『怎么执行』的因果边：先直读该任务书、用其配套受管工具查询状态并执行，而不是用猜测性目录探测（ls .lfl/.state 之类）加全库 rg 扫源码去反推底层账本存储。判别核心：规则全文+工具 schema+受管查询回执三者已覆盖执行所需信息面；存储细节（如 audit_dir 路径）由受管接口刻意封装，手刨路径对推进无增益。只有具名边断裂/不足，或未知量本身就是存储内部（损坏/CAS/迁移/并发写）时才下沉源码。
aliases: 规则点名了skill就先读skill, 先读任务书再动手, 别全库扫源码找账本, 别猜隐藏目录翻配置, 有现成工具就别刨存储实现
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:d1cb12f8-dad5-4d8a-af5e-5a4bba2a84f8:647:749021fecc07ca26f94d
evidence_refs: learning:learn:d856de7ce09f
created_at: 2026-12-20T21:55:16.270955+08:00
updated_at: 2026-12-20T21:55:16.270955+08:00
---
## Trigger
规则/治理文本检索已命中全文，且显式点名执行载体（skill 任务书路径、专用工具、回执路径），下一未知量是『这条流程怎么执行、状态从哪读』；所处仓库是大型多组件代码库。

## Discriminator
进入扫源码前已可见的事实：①规则全文写明『任务书 = skills/merge-review-gate/』并给出 spawn 义务与回执路径；②merge_review_start 完整 schema 已在手；③受管队列查询已返回 main head/slot/lane 行，说明状态本有受管读取面；④ls 已确认该 skill 目录下 SKILL.md 存在。任一条都把候选空间从『全仓库基础设施』缩成『读这份任务书+用具名工具』。

## Short path
- git status / worktree list 定位分支与脏面（此处为 171 个外来未跟踪资产）
- 检索规则取全文，提取具名载体：任务书路径、工具名、回执落盘路径
- 直读 SKILL.md 拿步骤清单；已取得的工具 schema 即执行接口，不再另找入口
- 受管查询拿 main head/slot，一条 rev-parse 钉住本地 main → rebase 并复跑受影响测试
- 按任务书在专用干净 worktree 登记 lane（避开外来未跟踪资产触发的 dirty 拒绝），启动独立审查子代理
- 拿到 PASS 后发起人工签发请求，停在等待点并汇报

## Stop conditions
- 任务书与工具 schema 已覆盖全部剩余步骤，且每步前提由受管回执/规则全文验证
- 本阶段所需证据齐备（测试绿、独审 PASS、审批请求已发起）——到达外部等待点即停，不继续翻内部实现

## Verification
- 每个执行动作可映射回任务书条目或规则条文，而非源码推断
- 状态类断言一律引用受管接口回执（队列/lane 工具输出），不引用自行猜测的文件路径

## Counterexamples
- 具名任务书不存在/路径失效，或其引用的工具查不到 schema——需要源码考古重建接口时不适用
- 未知量本身就是存储内部问题（账本文件损坏、CAS 语义、迁移、并发写覆盖）——直读存储层源码才是最短路径
- 规则文本 source_version 落后于运行时且工具行为已变——先核当前工具 schema/源码，不得盲照旧任务书执行
