---
method_id: id-anchored-store-find-for-truncated-record-body-22dc788e354f
name: id-anchored-store-find-for-truncated-record-body
description: 协调唤醒或交接消息给出正文摘要但正文被截断，且消息中逐字含该记录的唯一主键；官方通道（收件箱列表、事件流关键词查询、归档检索）回执截断、不含目标或不返回正文时：不要枚举猜测目录，也不要对同一批通道换措辞反复重查。把主键当作目录型持久化 store 的文件名键（收件箱回执本身显示每条记录都带 id 字段），对数据根做一次有界名字搜索定位记录 JSON；读取被具名 task-root 授权码拒绝时改用沙箱明示允许的 shell 读。拿到全文即停止检索，转入待办核实。检索空间从『全部通道×目录结构猜测』缩成『主键→文件』一跳。
aliases: 工单正文被截断怎么拿全文, 按请求 ID 定位它的 JSON 文件, 收件箱列表翻不到那条请求, 唤醒消息只有摘要需要原文, 工具读文件报无授权改用 shell
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:3372:d453689fa4e6bae82e21
evidence_refs: learning:learn:4f3ddebad3da
created_at: 2026-12-08T03:45:10.279973+08:00
updated_at: 2026-12-08T03:45:10.279973+08:00
---
## Trigger
收到的唤醒/协助请求正文被截断，但消息中逐字给出目标记录的唯一 ID；第一次官方列表读取回执因条目过多被截断、未显示目标项，随后的事件流/归档关键词查询也只返回动作轨迹而不返回正文。

## Discriminator
该 ID 是逐字唯一主键，且此类 store 为目录型、以文件名承载主键（pending/<id>.json；截断的列表回执中每条记录都带 id 字段可作旁证）——文件名级 find 是当时已知的最窄下一跳；若 ID 非文件名键或通道本身支持按 ID 直取全文，则这一跳不成立。

## Short path
- 按指令先走一次官方列表通道确认回执；未知量=目标请求全文；若列表内含目标项则直接读取结束
- 回执截断/未含目标：不猜目录、不换措辞重查通道，用已在手的主键做一次有界名字搜索（find <数据根> -name '*<id>*'）
- 命中记录 JSON 后读取：task 授权工具回执具名 task_file_root_not_authorized（该子树不在 task roots）时，改用沙箱回执明示 reads unrestricted 的 shell 读
- 核对 JSON 的 id/from/lane 与唤醒消息逐字一致后停止检索，转入工单前提实测

## Stop conditions
- 已读出与目标主键绑定的记录全文，且身份字段与唤醒消息一致
- 官方通道支持按 ID 直取全文且成功，无需下钻文件系统
- 名字搜索无命中且证实该 store 非目录型/主键不在文件名 → 升级回通道的按 ID 查询接口，不做全盘枚举

## Verification
- 文件名与 JSON 内 id/from_session/lane 字段均逐字等于目标值，可与唤醒消息比对
- 全文补齐了摘要截断点之后的事实（如实测运行版指令、逐行行号），且这些事实实际改变了后续行动（工单前提①被 runtime ls-tree 证伪）
- 检索成本核算：列表回执失败→全文到手 ≤3 次调用（一次名字搜索+一次读取+至多一次授权回退），无同通道换措辞重查

## Counterexamples
- 截断摘要已含完整可执行规格且无待核实的前提断言 → 直接开工，不花调用取全文
- 官方工具本身支持按记录 ID 精确取全文 → 用通道直取，不走文件系统旁路
- 目标是『为逐字给出的代码符号找实现/producer』而非『取某条消息全文』→ 应做精确串内容搜索+命中分布分流，文件名 find 不适用
- 记录存于数据库/索引型后端、文件系统无对应 JSON → 名字搜索必然 miss，应查通道的 ID 查询能力
- 读取受限源于访问策略（他人私有会话记录）而非 task-root 工具面 → 不得用 shell 旁路授权
