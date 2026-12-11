---
method_id: probe-artifact-lineage-before-lineage-scoped-reuse-param-733d96436b40
name: probe-artifact-lineage-before-lineage-scoped-reuse-param
description: 门禁/受管调用带有引用既有工件的『复用/续链』参数（如 previous_child_id）时，该参数通常绑定『同 parent/session 归属』语义：全新 session 引用旧 session 产出的工件，注定被归属校验拒绝（如 previous_review_not_owned）。发起前先把『这个 ID 能否被本次调用复用』当作先决未知量：读完整工具 schema 确认参数的归属绑定语义，再用只读 topology 探针核对工件的 parent_session_id/lease 状态与当前谱系。不匹配则不发起、不换 ID 重试、不伪造归属，按任务书原样上报并给出选项菜单（如改发不带该参数的全新审查）交用户裁定；匹配才按原参数发起。
aliases: 续审报 previous_review_not_owned 怎么办, 复用上一次审查前先查它归哪个会话, 旧审查ID在新会话里续不上, 门禁复用参数被归属校验拒绝, 子代理审查跨session复用失败
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:a25db5e4-c10c-45aa-a9d0-736441c2742d:46:22910748301b463afd71
evidence_refs: learning:learn:8057db60abc8
created_at: 2026-11-29T15:19:38.300817+08:00
updated_at: 2026-11-29T15:19:38.300817+08:00
---
## Trigger
受管/门禁工具调用包含引用既有工件的复用/续链类参数（previous_child_id 等），其语义依赖调用方归属谱系（同 parent/session），且被引用工件产自更早的独立 Run。

## Discriminator
两个调用前即可廉价获取的事实：(1) 完整 schema 中该参数写明的归属/续链绑定语义；(2) 只读 topology 回执中工件的 parent_session_id、terminal/lease 状态。本 Run 是全新 session，而工件归属旧 session（parent_session_id 不同、settled）——归属绑定注定不成立，这在发起调用前即可判定。

## Short path
- 把『该 ID 能否被本次调用复用』识别为先决未知量；先 get_tool_schema 读完整参数语义，确认其是否带同-parent/归属绑定
- 只读查询工件谱系（subagent_topology：parent_session_id、terminal/settled 状态），解决『工件归属谁』
- 与当前 Run 谱系比对：不匹配 → 不发起门禁调用，原样上报拒绝预期并给出选项菜单，交用户裁定
- 匹配 → 按合同参数发起门禁调用
- 若拒绝仍发生：核对 reason 与 topology 归属事实是否互证（排除参数拼写错误），不换 ID/措辞重发

## Stop conditions
- 谱系不匹配已确认：不发起带该参数的调用，转为上报+用户裁定
- 谱系匹配且调用受理（拿到 child_id/candidate/资格状态）
- 工件无任何可查谱系元数据：此时被拒调用本身成为最廉价的谱系探测，允许直接试并原样上报

## Verification
- 发起前：schema 中该参数的归属语义已读到，且 topology 回执 parent_session_id 与当前 session 一致
- 被拒后：reason（如 previous_review_not_owned）与 topology 归属事实互证，确认是归属校验而非拼写/参数错误
- 上报中明确：旧审查冻结的是旧树，不冒充当前树的资格

## Counterexamples
- 参数是普通取值（路径/阈值/开关），无归属或续链语义 → 无需谱系预检
- 工件没有任何可查谱系接口 → 预检反而多花调用，被拒调用本身即最廉价探测
- 当前调用与被引工件同属一个 parent session（同 Run 内续审自家上一审查）→ 谱系天然匹配，直接调用
- 任务书明确把『直接试、被拒原样报告』定为协议且拒绝无副作用成本 → 按任务书协议走，不强加预检
