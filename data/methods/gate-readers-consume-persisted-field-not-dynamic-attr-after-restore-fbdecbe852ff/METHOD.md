---
method_id: gate-readers-consume-persisted-field-not-dynamic-attr-after-restore-fbdecbe852ff
name: gate-readers-consume-persisted-field-not-dynamic-attr-after-restore
description: 带序列化持久形态的条目对象上，门禁若通过动态属性读取一个序列化 schema 不含的字段（to_dict 不输出、from_dict 不回填），进程内看似生效、恢复或重启后字段归零，校验行为分叉。新增持久绑定字段时以序列化 schema 为权威对照面：列出 gate 消费的属性全集，对照键集求差，缺失字段升级为对称持久化（legacy 条目逐字不变），grep 所有读取点（含测试）统一改读持久字段；验证必须覆盖恢复路径而非只测内存对象。禁忌：只修 gate 一处而留其他读取点和测试继续喂动态属性。
aliases: 恢复后校验行为和进程内不一样, 字段没落盘，重启就丢, 门禁读的是内存属性不是落盘字段, 序列化漏了校验用的字段, 重启后绑定字段归零
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:1117:d2d6942b4b2be8494c0c
evidence_refs: learning:learn:6623571905dc
created_at: 2026-12-07T06:55:42.032642+08:00
updated_at: 2026-12-07T06:55:42.032642+08:00
---
## Trigger
为带序列化持久形态的调度/授权条目新增或改造门禁字段，或同一 gate 在进程内与恢复/重启后行为不一致时。

## Discriminator
gate 读取的属性名不在持久化 schema 内——它只活在内存对象上，恢复即归零；或既有 gate 测试靠 setattr 动态属性喂值，暴露 reader 依赖的是未持久化字段。本集事实：delivery gate 原读动态属性 task_id，本批改为持久字段 wake_task_id 才消除恢复分叉。

## Short path
- 未知量：gate 依赖哪些字段？列出 gate 及相邻读取点消费的属性名全集
- 未知量：哪些过不了序列化边界？对照 to_dict/from_dict 键集求差，缺失者即恢复分歧点
- 缺失字段升级为持久字段：对称 to_dict/from_dict，legacy 条目持久形态逐字不变
- grep 全部读取点（含测试）统一改读持久字段名，禁止 setattr 动态属性喂值
- 以恢复路径验证（from_dict 重建后过同一 gate），分叉即停修

## Stop conditions
- gate 消费的每个字段均出现在序列化 schema，且 from_dict 重建后的恢复路径测试通过
- 确认被读属性是有意派生/计算值且具备定义的恢复语义（本方法不适用）

## Verification
- 恢复路径测试：from_dict 重建条目后过同一 gate，而非只 monkeypatch 内存对象
- 序列化对称性与兼容审计：键集一一对应，legacy 条目序列化字节不变
- 默认 OFF/旧行为回归逐字不变；既有 gate 测试对齐持久字段名而非删除断言

## Counterexamples
- 条目从不跨序列化边界（纯内存队列/临时对象）：动态属性就是设计机制，无恢复分叉可言，不要强行持久化
- 被读属性是明确派生的计算值（如实时状态投影），设计上就不持久：缺它不是缺陷
- 字段已在 schema 中但取值错误或未迁移：那是数据/迁移问题，不是 reader 分歧，别套本方法
