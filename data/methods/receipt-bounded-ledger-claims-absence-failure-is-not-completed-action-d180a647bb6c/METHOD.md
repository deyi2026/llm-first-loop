---
method_id: receipt-bounded-ledger-claims-absence-failure-is-not-completed-action-d180a647bb6c
name: receipt-bounded-ledger-claims-absence-failure-is-not-completed-action
description: 向持久化账本/checkpoint/state 落盘『某动作已完成/已撤销/路径已释放』类事实时，每条事实的措辞强度必须锚定到本轮真实回执的字面语义：status=success 且载荷确认生效，才可记『动作完成』并引用回执 id；status=failure 或语义为否定性结果（如『提醒不存在（可能已触发或已取消）』），只能记查证结论（『已不在活跃列表，无残留授权』），不得升格为『由我撤销成功』。落盘前逐条做事实↔回执映射与状态一致性核对，措辞不超过回执语义，避免落盘后再发纠错版本重写。
aliases: 撤销失败别记成撤销成功, 工具结果说不存在怎么落账, checkpoint 写过头再改一遍, failure 回执能不能写已完成, 交接记录别夸大实际结果
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2ba8615b-77fb-4650-b17d-704bf66e24a2:917:e0906772ddb9a080d838
evidence_refs: learning:learn:57cd06c7975d
created_at: 2026-12-02T22:35:10.996405+08:00
updated_at: 2026-12-02T22:35:10.996405+08:00
---
## Trigger
要向持久化账本/checkpoint/state 写入动作完成类事实，而对应回执是 failure 或否定性结果（如 cancel 回执=『提醒不存在（可能已触发或已取消）』）。

## Discriminator
该事实所引回执的 status 与字面语义：success+生效载荷→可写动作完成；failure/『不存在』→只能写查证结论，禁止升格为成功叙事。

## Short path
- 列出拟落盘的每条事实及对应回执（action id、status、关键语义）
- 按回执 status 定措辞：success→『已完成/已撤销』并引回执 id；failure/否定→『查证无残留/已不在活跃列表』
- 落盘前逐条核对措辞强度≤回执语义强度，不一致先改写该条
- 全部一致后一次落盘；不写『过强版本+事后纠错』

## Stop conditions
- 每条动作完成类事实都有同 action 的 success 回执支撑
- 回执缺失或语义含糊→先重取回执/证据再落盘，不凭记忆措辞

## Verification
- 落盘后回读：每条『已完成』事实能指向对应 success 回执；failure 回执只支撑查证/无残留类措辞
- 对否定性回执，确认记录保留其原文语义（不存在/可能已触发或已取消），而非成功转述

## Counterexamples
- 回执本身是 success 且载荷确认生效（如 cancel ok、remaining=0）→直接记『已撤销』；此时强行降格措辞反而失真
- 事实根本没有对应回执（凭记忆补写历史动作）→问题是证据缺失而非措辞，应先重取回执，而不是把强措辞改弱了事
