---
method_id: restart-voids-memory-bound-archived-credentials-live-revalidate-before-r-e69e616eb0a5
name: restart-voids-memory-bound-archived-credentials-live-revalidate-before-reuse
description: 交接/收口审计中，若计划合法性取决于一份已存档凭证回执（审查 PASS、git_push 资格等）的『现值』，不得以存档副本为消费依据。存档命中自带的 currency 元数据（currentness=unverified、freshness=unknown、acquired_at 滞后）与『绑定到常驻服务进程内的易失对象』（review child/会话态）本身即触发强制 live 复核：用绑定 id 向权威 checker 发一次实时 status 查询，再取 owning 进程化身（pid/started_at）与 acquired_at 对比。签发后进程重启会机械性清空内存态，故判死与 DENIED 属预期而非异常 → 回执仅历史、最短解除=对新事实重签；live 仍确认有效 → 复用成立。裁决只引用 acquired_at/started_at/live reason 三元原始证据，零撤销、零改账本。
aliases: 交接回执还算不算数, 旧PASS凭证重启后失效, 凭证复用前先查进程重启, 存档证据只能当历史参考, git_push资格要重新审查吗
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:468:0380d3b4792e5ba623c6
evidence_refs: learning:learn:6d95802b1fc8
created_at: 2026-11-30T17:33:51.904639+08:00
updated_at: 2026-11-30T17:33:51.904639+08:00
---
## Trigger
Lane 交接或收口审计要求判定一份已存档的凭证类回执（审查 PASS / git_push 资格 / 会话内授权）当前是否仍可消费，且后续计划（复用还是重审）的合法性取决于该判定。

## Discriminator
两个当时已可见的事实：① 存档命中自带 currentness=unverified / freshness=unknown / acquired_at 明显早于当前；② 回执绑定的是常驻服务进程内的易失对象（review child id / 会话态）。再加任一 owning 进程已重启（pid/started_at 变化）的证据，即可把『凭证是否有效』缩成两分支：已失效需重签 vs 仍可复用。

## Short path
- 读存档回执全文与元数据：kind/scope、child/parent 绑定、acquired_at、currentness 标志，确定其授权声称绑定到哪类载体。
- 若绑定载体常驻某服务进程（内存态 review/lease/会话态），用绑定 id 向权威 checker 发一次实时 status 查询——这是唯一权威判据。
- 取 owning 进程化身（pid/started_at）与 acquired_at 对比，机械解释 status 结果（重启晚于签发 → DENIED 属预期，非瞬态错误）。
- 按 live 判定分支：仍有效→复用成立即停；已失效→回执标注仅历史不可消费，计划改为『先 commit、再对已提交事实新发一次审查』；查询不可得→降级为交接断言并挂起依赖动作。
- 只回执裁决与最短重签路径；不撤销资格、不改 lanes/账本、不宣称 merged/closed。

## Stop conditions
- 权威 checker 给出终局判定且进程化身对比一致解释了该判定 → 停止核查，按分支更新计划。
- live status 确认仍 owned/未消费 → 复用路径成立，停止，不为『保险』强制重审。
- live 查询不可得 → 凭证只能标注为 unverified assertion，禁止在其上构建任何复用计划，如实报告并挂起。

## Verification
- 判死必须同时引用三件原始证据：存档 acquired_at、owning 进程 started_at、live status 回执的原始 reason；缺一不得宣称失效。
- 复核全程零写副作用：未撤销资格、未改 lanes.jsonl/lane_events、未触发门禁或 push。
- 最终计划中的重签指向当前已验证的事实（如已提交 HEAD），而非旧回执的内容指纹。

## Counterexamples
- 凭证绑定持久化载体且自带有效字段（账本行 + version CAS、落盘签名 lease 且自带有效期）：进程重启不清空它，有效性按记录自身字段判定，不套用本方法。
- 存档回执 currentness=verified、freshness 与当前进程化身一致，或 live status 返回仍 owned 未消费 → 复用成立，不要强制重审。
- 问题是纯历史事实（『该 worktree 是否曾运行过 R9』）：append-only trace/账本本身就是权威，无需 live 复核。
- 回执是静态评审记录或落盘可重放的工具回执，而非进程内授权：不因服务重启判死。
