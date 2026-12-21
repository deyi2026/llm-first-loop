---
method_id: locate-record-ledger-via-writer-tool-receipt-before-cas-d5199b4471b1
name: locate-record-ledger-via-writer-tool-receipt-before-cas
description: 对 lane 等工具管理的记录做 CAS 类写前需要权威当前版本/状态时：内容搜索命中的原生写方回执（source=<工具名>:tool:<工具名>）就是唯一写方的署名边，且自带 version/status/head。账本位置应从写方导出——读该工具源码的存储声明，或读写方机制产出的账本转储；不要猜约定路径（data/<类型>/<id>.json）或对源码做 'registry' 类泛化关键词扫。带日期的手工快照只能旁证 paths/diff 上下文，其版本对 CAS 仅为暂定；CAS 版本冲突回执本身就是『版本来源已过期』的判别信号，此时回写方账本重取当前行，不原样重试旧版本。
aliases: 账本到底存在哪里, 权威版本号去哪拿, 别瞎猜注册表路径, 快照只能旁证不能当版本, CAS 写之前先对当前版本
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a484c204-7e0d-4e10-941c-f35f39065118:1060:d03f0199a2ba14ad5e42
evidence_refs: learning:learn:20d60b81ddf5
created_at: 2026-12-18T07:55:14.462959+08:00
updated_at: 2026-12-18T07:55:14.462959+08:00
---
## Trigger
需要对 lane 等受管记录做 CAS 写（如移除声明 path、状态迁移），但手头只有搜索命中的旧写方回执与带日期快照，还缺权威当前行的精确 version。

## Discriminator
回执 source 字段署名了记录的唯一写方工具并携带 version/status/head——这是当时已可见、足以把『账本在哪/版本是多少』从全目录猜测缩成一条因果边的判别事实；无 provenance 的路径猜测与 'registry' 关键词扫不会有任何命中支撑。

## Short path
- 用记录精确 id 做一次内容搜索，读取原生写方回执，记下写方工具名与上次 version/status/head
- 由写方导出账本位置：读写方工具源码里的存储声明，或直接读写方机制产出的账本转储（如 lanes_last.json 类 dump）
- 快照包仅用于核对 paths、worktree/diff 等上下文；expected_version 以写方账本当前行为准
- 用当前 version 发 CAS 写，只改授权范围内的字段
- CAS 报版本冲突 → 判定版本来源过期，回写方账本重取当前行再写，不原样重试

## Stop conditions
- 写方账本当前行与回执身份一致（同 id 同 head）并取得精确 expected_version
- CAS 回执确认版本匹配、变更生效
- 属主/占用/在飞任一前置不满足 → 停止变更，只报告原因

## Verification
- CAS 成功回执本身即版本匹配证明；必要时回读账本行确认新 version 且其余字段未动
- 写前核对 owner/status/paths 与卡片授权一致，保留项逐字未变
- 若被移交 path 在该 lane 未合并 diff 中出现过，回执中如实披露将来 rebase/合并的潜在冲突

## Counterexamples
- 记录类型的注册表路径/寻址方案有官方文档写明 → 按文档直读，无需回溯写方源码，此时给路径不算猜
- 回执很旧且该记录类被多写方高频变更 → 旧 version 不可当 expected_version，方法只省定位、省不掉取实时账本
- 目标不是工具管理的记录（普通文件）→ 无写方署名可循，正常检索定位即可
- store 无 CAS 语义（append-only 日志）→ 无需版本对账，直接追加
