---
method_id: identical-guard-rejection-across-rephrases-strip-named-trigger-a150fea1399e
name: identical-guard-rejection-across-rephrases-strip-named-trigger
description: 策略/写守卫拒绝命令后，若换措辞、缩写字面量或拆改命令形态重试，得到的仍是逐字相同的拒绝文本，这次重复本身就是判别证据：匹配是确定性的，一切规避性重写注定无效，不要把确定性拦截当成匹配器偶然失手。正确动作是把首次回执当合同读——它已点名触发条件（如命令含对受保护主干的直写＋他人 live lane 在途）、给出 sanctioned remediation（先登记 lane 在分支提交/等合并）与豁免路径；随后按当前未知量分流：不需要被禁子操作就拆分复合命令整段删除之，只重发许可部分；确属必需就直接走点名 remediation。
aliases: 同一个拦截报错换写法重试也没用, 被闸挡住先看错误信息给的处理办法, 把写 main 的子操作从命令里删掉再跑, 守卫是真拦还是误报怎么判断
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9456:6d0993cbc4f8ebc994e5
evidence_refs: learning:learn:7a57992f7e20
created_at: 2026-11-29T21:10:40.071538+08:00
updated_at: 2026-11-29T21:10:40.071538+08:00
---
## Trigger
写/策略守卫拒绝某命令后，模型换措辞、缩写标识符或改命令形态重试，回执再次返回与之前逐字相同的拒绝文本。

## Discriminator
首次拒绝回执已自描述完整合同：触发条件（命令含对 main 的直写且他人 live lane 在途）、sanctioned remediation（先 lane_open 在分支提交/等合并）、豁免路径（receipts 类回执路径）。同一文本在不同命令形态下重复出现，即证明匹配是确定性的——这是策略拦截而非瞬态故障；且对照任务自身未知量可确认：验证候选对象＋建 linked worktree 全程不需要被禁的 main 直写，剥离该子操作零损失。

## Short path
- 首次拒绝即把回执当合同读：提取三个字段——被点名的触发条件、sanctioned remediation、豁免路径。
- 对照当前未知量：目标是否真的需要被禁子操作（本例只需建 linked worktree 并验证对象可达，无需向 main 提交）。
- 不需要 → 拆分复合命令，整段删除被点名子操作，只重发许可部分（裸 git worktree add <path> <sha>）。
- 需要 → 直接执行点名 remediation（登记 lane 在分支提交或等待），不做任何规避性改写。
- 用回执核实目标事实（HEAD=候选 sha、树干净、ref 就位）后停止。

## Stop conditions
- 剥离违规子操作后的命令成功，回执确认目标事实，停止发现。
- 确认违规子操作确属必需 → 改走回执点名的 remediation，不再做任何形态变体重试。
- ≥2 次逐字相同的拒绝后，禁止再发出仅字面/措辞不同的变体命令。

## Verification
- 剥离重发后的回执 status=success，且内容核实目标状态（rev-parse HEAD==预期 sha、status clean、分支 ref 正确）。
- 后续轨迹不再出现同文拒绝；确认全程未对受保护主干发生任何直写。

## Counterexamples
- 回执文本随重试变化、或含 timeout/race 等瞬态措辞 → 匹配非确定性，属瞬态失败，应退避重试而非剥离操作。
- 被点名的子操作确属达成目标所必需（如确需立即向主干落提交）→ 剥离会让任务无法完成；应改走回执点名的 remediation，而非删除或规避。
- reason 是 accepted:false 加命名缺失字段的自描述错误码 → 属『按缺失字段补值重发』的合同差分场景，机械补字段即可，不适用本方法的剥离语义。
- 拒绝命中豁免路径内的合法操作、且命令语义上并未执行被点名动作 → 可做一次语义保持的字面调整；但调整后仍收到同文拒绝，立即停止改写并转入剥离或 remediation。
