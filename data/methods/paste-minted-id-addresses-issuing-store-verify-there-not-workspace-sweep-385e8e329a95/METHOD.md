---
method_id: paste-minted-id-addresses-issuing-store-verify-there-not-workspace-sweep-385e8e329a95
name: paste-minted-id-addresses-issuing-store-verify-there-not-workspace-sweep
description: Owner 特权步骤贴回的 decision 行里新铸造的凭证 id，就是铸造方权威 store 中的直接地址：核验＝按权威根＋kind 子目录＋id 定点读 lease/state/binding＋只读验签＋payload 逐字段对照验收。不要对工作区跑 search_files/find 去找这件按构造就存放在工作区之外的凭证：搜索面根本覆盖不到它，只会烧掉管道超时（本集 search_files 60s 超时＋两次 data/ 枚举全空转）与无信息目录列举。『定位』与『验签』是两个分离的未知量：前者由 mint id＋已知 store 布局直接关闭，剩下的只有内容是否符合验收。
aliases: owner 贴回签发输出后怎么核验凭证, 拿到租约 id 去哪个目录读文件, SIGNED 回执里的 id 直接定位租约, 别在工作区里搜签发凭证, sudo 签发完成后的结案核对路径
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:8401:6e7ca2b89748cbde745e
evidence_refs: learning:learn:41ba7510668d
created_at: 2026-12-20T23:56:26.585310+08:00
updated_at: 2026-12-20T23:56:26.585310+08:00
---
## Trigger
用户贴回特权动作（sudo/见证签发）的终端输出，末行为签发器 decision＋新铸造 id（如 SIGNED＋lease_id），同段可见签发权威根路径；会话随后需要核验该凭证是否满足验收并结案。

## Discriminator
进入摩擦点前已具备三条事实：① mint 行给出全局唯一凭证 id；② 同段输出已暴露权威根（/Library/LFL-TaskHostIssuer/task-authority/…）；③ 更早的 goal checkpoint（22:46）已按 leases/、states/ 各 41 个文件引用该 store 布局。三者合起来把『凭证文件在哪』变成已解未知量——它按 id 寻址存放在权威 store，不在工作区。

## Short path
- 读本 Task 验收原文，列出凭证必须满足的字段清单（task/goal/owner_session 绑定、verbs⊆装版 issuer 允许集、TTL、无未启用授权形态）
- 从贴回输出提取 mint id 与权威根；若本会话尚无文件名前缀证据，用一次目录级 ls 确认 id→文件名映射，然后直接 cat leases/<id>.json 与 states/<id>.json
- 按 store 验签规则做只读验签：Ed25519 lease+state 双签名、state.lease_sha256==canonical(lease)
- payload 逐字段对照验收：绑定值、动词集、TTL，并与 Owner 裁决（专用会话绑定）的语义解释一致
- 写回执（含所读文件 sha256）→ 置 done，停止

## Stop conditions
- 定点读已取得完整 lease+state，验签通过且验收字段逐项满足 → 结案
- 定点路径不存在且布局证据失效 → 转入 store 布局/命名方案解析（读设计文档或源码），仍不回工作区全量搜索

## Verification
- state.lease_sha256 == canonical(lease)，双签名 valid（与运行时 verify_signed_task_lease 同规则）
- payload 绑定逐字段等于验收要求；verbs ⊆ 装版 issuer 允许集；TTL 与裁决一致
- 回执记录所读文件的 sha256，供后续复查对账

## Counterexamples
- paste 只有人类可读描述、无 mint id（如只说『已装好了』）→ 不存在可寻址 id，不能拼路径；应请 owner 贴带 decision 行的输出或另找证据
- 目标 artifact 按构造就产在工作区（提交、回执 md、audit 文件）→ 工作区检索/定点读才是对的，本方法不适用
- id 对应 store 的命名/布局在本会话零证据（无 checkpoint 引用、无权威根路径可见）→ 先解析 store 寻址方案，不盲拼路径
- 要审计的是 owner 执行过程而非凭证结果（逐步命令核对）→ 定点读凭证不足，需另取 shell history/审计日志
