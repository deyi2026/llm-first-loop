---
method_id: live-channel-microprobe-over-web-doc-discovery-for-service-limits-350a31b499af
name: live-channel-microprobe-over-web-doc-discovery-for-service-limits
description: 当任务的未知量是外部服务的线上实际行为（如某模型 API 当前套餐实际接受的输出上限/某参数是否被接受），而非协议语义，且运行环境已被回执证明持有该服务的可用授权通道时，直接用 2-3 个极小探针请求（tiny prompt、低推理强度、候选值）问真实端点，以 HTTP 状态+finish_reason 作为权威证据，而不是先做网页搜索/文档考古。本集 Bing 搜索返回 10 条通用页面、官方文档抓取只回标题，双双零信息，而 3 次微探针（各约 207 tokens）直接给出 32K/64K/128K 被接受的实测证据。
aliases: 接口实际接受的最大输出 用小请求直接试, 网页搜不到的接口限额 直接向端点发极小探针, 当前会话同款模型 探测真实预算上限, 套餐可用性核验 优先实测而非查文档, 线上行为类未知量 先发探针再停搜索
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:3547:750c5fd54d63f734550e
evidence_refs: learning:learn:b07fc624fbd6
created_at: 2026-12-05T20:08:02.561234+08:00
updated_at: 2026-12-05T20:08:02.561234+08:00
---
## Trigger
任务要求核验某外部服务的『当前实际接受值/套餐可用性』（线上行为事实，如输出预算上限、参数接受度），且会话/运行环境中已有回执证明存在对该服务的可用授权通道（如会话模型=目标 provider/model）。

## Discriminator
进入网页发现前已可见的事实：model_catalog 回执明示『当前会话模型: minimax/MiniMax-M4』——即已有真实凭证+传输通道可向目标端点提问；且用户判据『当前套餐可用性、若无可信上限则不猜测』只能在真实端点上回答，网页文档既可能过时也不覆盖套餐差异。

## Short path
- 读权威配置现状，确认目标端点与当前预算形态（provider 级 16000、model 级缺省）——未知量：现在生效的预算是什么
- 用已有会话通道对目标端点发 2-3 个极小探针（tiny prompt、低 effort、候选 max_tokens=32768/65536，可选 131072）——未知量：各候选值是否被当前套餐接受
- 按探针回执定档：200+finish=stop 即接受；全失败则按『无可信上限』报告，不猜测——未知量：建议值
- 转入用户点名的代码行段（client.py 指名区间）与既有 continuation contract 做定点读取和最小 RED/GREEN 修复——未知量：异常形态是否已纳入权威接续契约
- 报告以探针回执为上限证据，附配置现状、回退路径与阻塞项

## Stop conditions
- 探针已直接回答『接受/不接受』，立即停止一切发现动作
- 无可用授权通道（如本集受管写入口无 WEB_API_KEY）时不得探测、不得绕过鉴权，转为阻塞交接
- 探针路径出现副作用或高成本风险（生产写入、触发任务、大额计费）时放弃该路径

## Verification
- 每个上限结论绑定一条探针回执（请求参数+HTTP 200+finish_reason=stop）
- 建议值落在用户指定区间（32K~64K）内，区间外观测值仅记录不采纳
- 结论与权威配置现状一致且可回退（删除新增 model 级值即回到原状）

## Counterexamples
- 问题是协议语义/调用方式（如何传 reasoning effort、流式与重放行为），探针无法回答，应读官方文档或协议定义
- 目标服务与当前会话通道不是同一 provider/model（通道≠目标），探针结论不可迁移
- 探测有副作用或高成本，或本集受管管理端点这类无凭据入口——禁止任何探测性请求，正确产出是带证据的阻塞交接
- 文档已给出带日期/版本、且任务判据明确以官方文档为准的上限，直接采用文档即可
