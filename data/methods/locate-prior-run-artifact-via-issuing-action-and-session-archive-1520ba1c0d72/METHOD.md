---
method_id: locate-prior-run-artifact-via-issuing-action-and-session-archive-1520ba1c0d72
name: locate-prior-run-artifact-via-issuing-action-and-session-archive
description: 本会话更早 run 保存的计划/状态在当前 run 直读失败，且回执明确声明按 session/workspace 定界（'not found in current session/workspace'）时，不要拿同一标识符在通用检索面（全库记录搜索、按 id 查事件流、证据库搜索）反复换措辞。失败回执的定界声明 + 事件流中该工件的签发动作记录（哪个会话、何时、经哪个具名工具发出）合起来就是现成 provenance 边：直接查签发工具自身的 history/status，或定位签发会话的已完成 run 归档（本环境观察为 data/interop/session/done/），读原始记录取得终态与义务；采信前先核对记录与账本的绑定身份（lane/候选 sha/tree），绑定旧候选即判义务过期、不得冒充当前树。
aliases: 上一轮存的计划这轮读不到怎么办, task_state not found 后去哪找记录, 找历史会话归档里的旧计划, 按签发动作反查工件出处, 标识符全局搜不到别再换词搜, done 会话归档定位计划文件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:2053:a187b5c833f10cbbc5e4
evidence_refs: learning:learn:e8541e596e5b
created_at: 2026-12-09T23:18:07.710602+08:00
updated_at: 2026-12-09T23:18:07.710602+08:00
---
## Trigger
定点读取本会话更早 run 保存的具名工件（计划 id / state_ref）失败，回执含明确 scope 定界信息；且事件流或任务书可指认该工件的签发会话、时间与签发动作。

## Discriminator
两条当时已可见事实：① 失败回执自身声明 store 按 session/workspace 定界→旧 run 数据必然不在当前活面，继续对同一活面换措辞搜索注定 miss；② event_stream 已展示签发动作（如 18:48 由本会话经 plan 类工具 start）。两者合并把『全工作区哪个 store 有它』缩成『签发工具自身 history 或签发会话 done 归档』一个可验证下一跳。

## Short path
- 定点读取失败→记下回执的定界声明，立即停止对同一 store/同一标识符的重试与换措辞搜索
- 用 lane/goal/工具名等宽锚点查事件流，找到该工件的签发动作（issuing session+时间+工具）
- 查签发工具自身的 history/status（如 plan 类工具的记录），或列出签发会话的已完成 run 归档，定位原始记录文件
- 读记录取得终态与义务；与账本当前事实（lane 版本、head/tree sha）核对绑定身份
- 绑定不匹配（如绑定旧候选而 lane 已返工）→ 判定义务过期；所需事实齐备即停止发现，转入执行

## Stop conditions
- 已从签发工具 history 或 done 归档取得工件原始记录，且其绑定（lane/sha/tree）与账本核对后已定性一致或不一致
- 归档与工具 history 均确认无此记录→如实报告缺失，不虚构终态
- 签发会话仍活跃且其 live 状态/工具回执可直接给答案→停止归档考古，改用 live 面

## Verification
- 记录所在路径/文件名与会话归档命名方案对应（能对上签发 run）
- 记录内绑定的候选 sha/tree/lane 与账本回执逐项一致；不一致即判旧凭证不可冒充当前树
- 从记录得出的『义务过期』结论须有门禁回执佐证（如返工后 validate 的命名拒绝）

## Counterexamples
- 工件由另一个仍活跃会话持有（如原 owner 正在 doing）→ 用 coordination_status/其工具回执直接取，不要翻归档
- 读失败是参数错误（state_ref 拼错/格式错）且状态确在当前 run 写入→修正参数重读即可，不适用
- 目标工件在外部系统（公网终态、远端 CI job）→ 用该系统权威 API 核验，会话归档无关
- 事件流找不到任何签发动作记录（工件非经受管动作产生）→ 无 provenance 边，此时宽检索才合理
