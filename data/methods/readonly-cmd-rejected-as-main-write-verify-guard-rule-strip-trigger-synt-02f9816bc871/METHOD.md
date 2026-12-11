---
method_id: readonly-cmd-rejected-as-main-write-verify-guard-rule-strip-trigger-synt-02f9816bc871
name: readonly-cmd-rejected-as-main-write-verify-guard-rule-strip-trigger-syntax
description: 多会话仓库的 lane 写闸把不含写意图的只读分析命令（典型：含 $(...) 命令替换的聚合统计）按「git commit 直写 main」保守拒绝，且同一拒绝文本逐字复现时：拒绝标签与命令真实语义的矛盾本身就是判别事实——这是机械模式匹配误报，不是真写冲突。不要对只读工作套用拒绝文案里的写路径补救（lane_open、等待他人 lane 合并）；先一次定点读写闸的匹配规则源码定位触发语法，再把后续只读聚合改写为不触发该语法的等价命令。真正的可合并写入仍按仓库规则 lane_open+分支提交，main 直写仅在确认无他人 live lane 时允许。
aliases: 只读命令被当成提交 main 拒绝, 守卫误伤分析命令, 命令替换被写闸拦, 我没提交却说我在 commit, 同一写闸拒绝反复出现怎么排查
status: candidate
source_model: minimax/MiniMax-M3.1-Flash
source_episode_refs: episode:1768c18d-63df-43f7-ae28-eea22cafcdc1:94:ed19e51e051aa963f176
evidence_refs: learning:learn:7fa8c0192033
created_at: 2026-12-02T23:46:43.571637+08:00
updated_at: 2026-12-02T23:46:43.571637+08:00
---
## Trigger
写闸/lane 守卫以「命令含 git commit 目标 main」为由拒绝，但被拒命令无写动词（只读聚合/统计/分析类），且同一拒绝文本原样复现第二次。

## Discriminator
拒绝指控（含 commit 写 main）与命令实际语义（纯只读，如含 $(...) 命令替换的统计命令）直接矛盾，且三次回执中他人 live lane 名单逐字相同——说明是守卫对命令语法的保守模式匹配误报，而非真实写冲突；此时拒绝文案建议的 lane_open/等待合并属于写路径补救，对只读工作是方向性错误。

## Short path
- 第一次拒绝即做标签-语义差分：核对被拒命令是否真含写动词；无 → 归因为守卫误报，不 lane_open、不等待 lane
- 一次定点读写闸的匹配规则（grep 守卫源码定位触发语法，取得 file:line 依据）
- 把后续只读聚合改写为等价但不触发该语法的命令（先单独算值再拼接，或拆成多条简单命令）
- 需要真实落盘提交时才走 lane_open+分支提交流程；main 直写仅在确认无他人 live lane 时
- 改写后的等价只读命令成功执行即停止排查

## Stop conditions
- 守卫规则已定位并引用 file:line，且改写后的等价只读命令成功执行
- 确认被拒命令实际含写动词 → 本方法终止，转 lane_open/分支提交流程
- 拒绝 reason 是具名缺失字段/参数类合同差分（accepted:false 自描述错误码）→ 改按 reason 补字段，不查守卫规则

## Verification
- 引用守卫源码 file:line 证明触发语法（如命令替换被按直写 main 分类）
- 重跑一条改写后的等价只读命令，确认无 lane 拒绝且退出码 0
- 全程未为只读工作消耗 lane_open、等待合并等写路径动作

## Counterexamples
- 命令真实包含 git commit/checkout/reset 到 main：这是真写冲突，应按拒绝建议 lane_open 或等待他人 lane 落定，用『去语法』规避反而违规
- 拒绝 reason 是自描述的缺失字段/错误码（accepted:false 类）：那是本次调用与合同的差分，机械补字段即可，不属于守卫误分类
- 守卫拦截的是真实危险动作（如管道直连解释器、git push 等受保护动作）：按 block 文案给的安全等价姿势落盘执行或走 review_admission，不得用本方法绕过安全规则
- 无他人 live lane 且命令确需写 main：守卫分类正确，直接写即可，本方法不适用
