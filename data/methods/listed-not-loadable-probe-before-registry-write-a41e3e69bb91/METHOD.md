---
method_id: listed-not-loadable-probe-before-registry-write-a41e3e69bb91
name: listed-not-loadable-probe-before-registry-write
description: 当要把一个仅在 catalog/模型列表里出现的条目（模型/provider）注册或 enabled 进本地注册表，且兄弟条目的能力字段都是本机实测结论时：catalog 声明只是发现元数据，不等于可加载。写入前先对目标 id 发一次最小真实契约请求；快速返回、跨尝试一致的自描述终态错误（如已缓存的上次加载失败+具体参数清单）是权威否定证据——不写、不编造能力字段、不做客户端重试，原文上报并给出服务侧修复路径；请求成功才按实测输出填写字段写入。瞬时超时/冷启动失败不算终态。
aliases: 模型列表里有但一用就报错, 注册前先探测能不能加载, 列表里有不代表能用, 模型请求409加载失败, 登记前先实际调用一次
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:3fde83c7-5a78-40b3-8968-43263ae45725:708:ee938d8f7a14d04c4c05
evidence_refs: learning:learn:9c7a10b01ed8
created_at: 2026-12-19T14:49:03.347845+08:00
updated_at: 2026-12-19T14:49:03.347845+08:00
---
## Trigger
要把仅在权威 catalog（如 /v1/models）中列出的条目（模型/provider id）写入本地注册表或置为 enabled，且注册表同批兄弟条目的能力字段（thinking/tool_calls/流式）是本机实测结论；尚无该条目端到端服务成功的证据。

## Discriminator
catalog 列出（含 model_type/max_model_len 等声明）≠ 可服务；裁决未知量『该 id 是否端到端服务成功』只需一次最小契约请求：毫秒级返回且跨尝试一致的自描述终态错误（unavailable after a previous load failure + 81 个不匹配参数清单）为权威否定；超时/冷启动为瞬态，不构成否定。

## Short path
- 读注册表现状：确认 schema 与兄弟条目能力字段是否实测（未知量：要写什么、字段凭据从哪来）
- 打权威 catalog 拿目标 id 的声明元数据（未知量：服务端是否声明该条目）
- 写入前对目标 id 发一次最小真实契约请求（未知量：catalog 声明是否等于可服务）
- 终态自描述失败→不写、不编字段、不重试，原文上报错误并给修复选项；成功→再按需补测各能力维度后写入
- 收尾校验：未写时核对注册文件 sha/size/mtime 未变，清理临时探测物

## Stop conditions
- 注册决策已闭合：要么写入实测字段，要么被终态否定证据阻断并已上报用户
- 错误表明失败已被服务端缓存、需修复文件后 reload——停止任何客户端重试
- 用户明确要求先登记占位/跳过探测等指令覆盖本方法

## Verification
- 正向：成功响应含合法结构（choices/usage/finish_reason），写入字段逐项来自探测输出而非推断
- 负向：HTTP 状态码与错误文本跨尝试一致（终态），且错误自述原因（参数不匹配清单）已原文转述给用户
- 未写时：注册文件 sha256/size/mtime 与读取时一致；临时探测目录已删除

## Counterexamples
- 惰性加载服务端：首次请求才触发加载、可能耗时数分钟——超时/冷启动失败是瞬态，不当终态；先查服务端日志或加长超时重试一次
- 注册表条目为纯 id 列表、不声明能力字段：catalog 列出即满足契约，探测可选
- 共享 live 服务已由既有回执回答了同一问题：不为确认再发探测（尤其大 payload 合成请求），避免因果混淆
- 无本地探测条件（第三方收费/不可达端点）：以权威声明+用户确认为准，不做合成探测
