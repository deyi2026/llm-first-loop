---
method_id: formal-channel-optimistic-cas-write-from-instruction-supplied-spec-2a2f0691c149
name: formal-channel-optimistic-cas-write-from-instruction-supplied-spec
description: 任务文本已给出完整正式写入规格（点名正式通道工具、精确记录 id、当前版本/CAS 基准、精确变更内容与排除规则），且工具合同声明冲突可恢复时：先拉一次 schema 核字段语义（替换集还是增量集），用上下文已核实的清单构造载荷后直接走正式通道写入；CAS 冲突按回执 current_version 重读重试属协议内路径，不算失败。底层账本/store 的定位与预解析不是必经未知量，只在写后审计回读或冲突恢复时才做，且用 producer 源码里的单次符号定位完成，不做全仓 search_files/目录猜测/超时循环。
aliases: 指令给了版本号就别再翻账本文件, lane 补路径先看 schema 替换集语义, 账本收口直接走正式通道写入, CAS 冲突回执带版本重读重试, 写 ledger 前要不要先找到账本文件
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:977:a7b775db0c4aca488a00
evidence_refs: learning:learn:1c905446260f
created_at: 2026-12-05T01:00:36.116691+08:00
updated_at: 2026-12-05T01:00:36.116691+08:00
---
## Trigger
指令本身构成完整写入规格：点名正式通道（如 lane_update）+ 精确记录 id + 当前版本号 + 变更增量与排除规则（如“v5登记14路径，实际16，补这两条，排除.tmp”）；执行者真正缺的只是字段语义与底层存储位置。

## Discriminator
两条当时已知事实：①指令文本已含 expected_version 与完整 delta，写入载荷可由已核实的清单（如 git status 排除 .tmp 后的 16 条）直接构造；②工具 schema 明示 paths 为替换声明路径集、冲突回执带 current_version 可重读重试。这两条把“先找到并解析账本文件”从必经未知量降级为可延后动作——本集先做宽搜索（两次 60s 超时）、目录猜测、源码检索、被守卫拦截的管道解析后才写入，而乐观写路径一步即可达成且回执 version=6 与指令给的 v5+1 完全一致。

## Short path
- 拉一次具名工具 schema，确认载荷语义（paths=替换集 → 必须发全量集合，不能只发新增两条，否则会清掉其余已登记路径）
- 用上下文已核实的实际集合构造替换载荷，expected_version 直接取指令文本给出的版本
- 直接调用正式通道写入；若 CAS 冲突，按回执 current_version 重读该记录后原样重试（协议内恢复）
- 写后只读回读 store/快照，核 version+1、paths 逐项一致、无关字段未动
- 停止；全仓搜索、目录猜测、写前原始账本解析等发现类动作全部跳过

## Stop conditions
- 正式通道回执成功且回读验证一致
- 回执为语义/权限拒绝或守卫 blocked：按回执自带指引处理或上报，不转入宽搜索

## Verification
- 回执 version == 指令给定的 expected_version + 1
- 回读 paths 集与指令断言的实际集合逐项一致（含排除规则如 .tmp）
- 其他 lane、contract_changes 等无关字段未被触碰

## Counterexamples
- 指令未给版本或 id，或需证明旧注册集不含已删除路径而上下文无快照可证 → 先做一次定向记录读取（走工具自带快照或 producer 源码单点定位），但仍是单点而非全仓枚举
- 写入通道无 CAS/冲突恢复合同、一次写坏不可回退 → 必须先读后写，乐观写不适用
- 治理要求留存变更前原始行作为审计证据 → 原始账本读取成为必经未知量，但定位用一次符号检索（源码中的存储声明），不做 search_files 超时循环
- 正式工具不存在或 schema 不可拉取 → 才退回 store 层发现
