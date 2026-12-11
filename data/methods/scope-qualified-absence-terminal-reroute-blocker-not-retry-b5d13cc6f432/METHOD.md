---
method_id: scope-qualified-absence-terminal-reroute-blocker-not-retry-b5d13cc6f432
name: scope-qualified-absence-terminal-reroute-blocker-not-retry
description: 对落在其他会话/外部 workspace 的工件（如 task_state）读取时，若回执显式把缺席归因于当前 session/workspace 边界，该结论在本 run 内即告终：scope 不随动作自行扩大，参数相同的重读必然复现同一失败。正确做法是立刻把该未知量转记为『本面不可核验＋归属面指名』，供最终报告列为需归属方明确回执的阻塞项；后续工具预算全部投向本 run 可读的权威面（git 拓扑、账本、队列、任务图）去裁决真正的决策未知量（如写权是否已释放）。
aliases: 跨会话状态读不到就别读第二遍, 报错说了当前 workspace 找不到还重复查, task state 查无先转阻塞项, 读不到的落账该找哪个会话要回执, 查两次结果一样的读就该省掉
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:6277:04260f24fd0c2437967d
evidence_refs: learning:learn:798689e6a8e4
created_at: 2026-12-02T08:13:55.122285+08:00
updated_at: 2026-12-02T08:13:55.122285+08:00
---
## Trigger
同一 run 内核验跨会话/外部 workspace 工件，首次读取回执已给出 scope 限定的缺席错误（not found in current session/workspace 类），之后仍在同一会话里准备再次读取同一工件。

## Discriminator
错误原文把缺席归因于会话/workspace 边界本身，而非 transient 失败、参数错误或部分覆盖；且两次尝试之间没有任何扩大 scope 的动作发生——满足即证明重读无信息。

## Short path
- 按首次回执原文三分类：scope 边界缺席 / transient 失败 / 查询参数错；只依据回执文本判定，不靠猜测
- 判为 scope 边界缺席 ⇒ 立即固化结论『本 run 不可核验』并记录归属面（哪个会话/store 持有该状态）
- 把后续工具预算转投本 run 可读的权威面（git 拓扑/账本/队列/任务图），服务真正的决策未知量
- 最终报告把该未知量写成『需归属方明确回执』的阻塞项，不写成可重试项

## Stop conditions
- 归属面给出该事实（外部会话返回明确停写/交接回执）
- run 内 scope 真实变化（状态挂载到本会话或获得跨会话读取通道）
- 出现不同类别的错误（transient/参数可修），说明首次分类失效需重判

## Verification
- 对比重读与首次失败的参数和 scope：完全相同且中间无 scope 扩大动作 ⇒ 判定为无信息重复
- 检查最终报告：该未知量以『归属面＋需回执』表述出现，且未被再次发起调用

## Counterexamples
- 首次失败是 transient（超时、锁竞争、偶发非零退出）或参数有误 ⇒ 修正后重试合法，不适用本方法
- 两次尝试之间 scope 确实变化（交接把状态挂到本会话、新 workspace 可读）⇒ 重读有信息
- 首次错误是含糊通用失败、无 scope 限定 ⇒ 缺席可能是查询面问题，应先换措辞/诊断（属另一方法范围）
