---
method_id: prove-original-review-pass-before-rerunning-gate-after-restart-119d93d6c269
name: prove-original-review-pass-before-rerunning-gate-after-restart
description: 重启后受管审查门禁报『审查义务未知（宿主记录丢失）』时，义务与签发凭证是两层：失效的只是凭证链，不是审查义务本身。先按恢复回执点名的原 child_id 做一次定点终态查询；查得 PASS 且 lane/base/head 精确匹配、未过 expires_at，义务即已结清，走契约复用分支，只对断裂的最后一跳（签发申请）重新发起并取得新 request_id。仅当终态无法证明、身份已变或已过期才重开审查。与『PASS 在手即走复用签发』互补：那张卡处理已持有 PASS 的局面，本卡处理『是否还存在可复用 PASS』尚未确认的阶段。
aliases: 重启后审查要不要重跑, 审查记录丢了必须重新评审吗, 原来的PASS还能复用吗, 义务未知先查子代理终态, 审批过期重审还是重发
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:d1cb12f8-dad5-4d8a-af5e-5a4bba2a84f8:778:999c31026e677bf46e19
evidence_refs: learning:learn:89a3dc8eb400
created_at: 2026-12-20T22:13:28.000046+08:00
updated_at: 2026-12-20T22:13:28.000046+08:00
---
## Trigger
会话/进程重启后恢复受管审查流水线：merge_review_start(plan) 返回审查义务 unknown_after_restart（宿主侧审查记录/凭证丢失），下一步面临『是否必须重开独立审查』的抉择。

## Discriminator
恢复回执已点名原 child_id 与冻结身份（lane/base_sha/head_sha/expires_at），且契约明示『TTL 只失效凭证、不消除义务』、已完成 PASS 证据在精确身份不变时持久有效——原 child 真实终态可用 subagent_result 一次廉价定点查询证明；查得 PASS＋身份精确匹配＋未过 expires_at 即义务已结清，重开审查的条件（『无法证明』）不成立。

## Short path
- 从 plan/恢复回执抄下身份锚点：原 child_id、lane、base_sha、head_sha、expires_at。
- subagent_result(原 child_id) 定点查真实终态；未知量＝重启后审查义务是否已结清。
- 终态＝PASS 且身份精确匹配、未过 expires_at ⇒ 义务已结清：走契约复用分支（action=start 复用与签发），不为重审付费。
- 只重做断掉的最后一跳：用原 child_id 重新调用签发申请入口，取得新 request_id，转人工审批。
- 仅当终态查不到/为 REVISE/FAIL/仍在审、身份已变或已过期时，才按契约重开独立审查。

## Stop conditions
- 已用被证明有效的 PASS 走完复用分支并发出新签发申请（等待人工批准）。
- 终态查询证明无法复用（无终态/非 PASS/身份不匹配/已过期）→ 停止复用尝试，转重审分支。
- 发现目标操作其实已完成（已有 verify_ref/已合并）→ 只落账汇报，不重做任何上游步骤。

## Verification
- 新签发申请所绑 child_id 的 PASS 回执中 lane/base/head 与当前冻结身份逐字一致，且未过 expires_at。
- 未复活旧 request_id，未重做任何已完成操作，未在无令牌状态下执行被阻断命令。

## Counterexamples
- 原 child 终态查不到或返回 REVISE/FAIL/仍 in-progress：『无法证明』就是字面意义，须按契约重开或等待审查；不得把『打算查一下』当成义务已结清。
- base/head 已被他人推进或 lane 换代：旧 PASS 身份不再匹配当前候选，需先对齐基线再评审，本卡不适用。
- 失效的是普通命令/宿主路径类提权（不存在持久 PASS 证据概念）：直接按各自原申请入口重发即可，没有『先证明上游义务』这一步。
- 直接签发与复用动作均被 Host 以资格缺失拒绝且错误不可恢复：此时重审才是唯一路径，本卡到此为止。
