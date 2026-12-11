---
method_id: reverify-delegation-artifact-citations-against-current-authority-before--468277268a5c
name: reverify-delegation-artifact-citations-against-current-authority-before-managed-action
description: 按他人/他会话落盘的请求或委托 artifact 执行受管动作前，把其中所有载重引用当作写作时刻的断言而非现行事实：同一授权对象在多个在途 artifact 中出现不同 lease/token id 时，一律到权威注册表取当前有效条目并逐项核对绑定与载荷锚定；被引用的环境类拒绝回执（如他会话沙盒 EPERM）用一次非破坏性探测在当前会话重测。按当前权威事实路由动作，把别名偏差如实落盘，避免在过期凭证上执行、或为已恢复的能力额外申请提权轮次。
aliases: 租约别名和账本对不上, 请求里的凭证号过期了, 委托代办前先验当前租约, 旧的拒绝回执还能信吗, 他会话留的请求能不能直接执行
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:438:f86499480af58ba73b67
evidence_refs: learning:learn:4cfc0fb804f5
created_at: 2026-12-09T09:14:20.398434+08:00
updated_at: 2026-12-09T09:14:20.398434+08:00
---
## Trigger
即将依据他人落盘的请求/委托 artifact 执行受管动作（合并、CAS 推进、处置等），artifact 以 lease/token id、带时间戳的拒绝回执或环境假设作为行动依据；或多个在途 artifact 对同一授权对象给出不一致的引用。

## Discriminator
引用是时点性断言，可与现行事实分离：任务记录 blocked_reason 与请求文件各自引用了不同的 lease id（且均非权威），权威条目只在注册表里；环境类 denial 回执带会话/时间戳，本会话自己的合并预演已成功写入树对象即构成证伪。现行生效的策略/门禁拒绝不属于此类，不可用探测推翻。

## Short path
- 从在途 artifact 收集同一对象的全部载重引用：lease/token id、过期回执、锚定的 head/version
- 凭证类：读权威 claims/lease 注册表，取当前有效条目的绑定字段（goal/task/lane/worktree）、expiry、verbs、payload 是否锚定 head/version
- 环境能力类：用一次非破坏性探测（如合并预演本身）在当前会话重测被引拒绝是否仍成立
- 按当前权威事实路由：有效租约匹配目标→执行；payload 有锚定→先调整 CAS 计划防新失配；能力已恢复→本会话执行不外化；仍被拒→按类别分流（环境类→最小外化申请；策略类→修正调用姿势走正门）
- 把引用与权威的偏差（别名不一致）作为事实写入回执/移交

## Stop conditions
- 权威租约已取得，绑定与动作目标逐项一致，expiry 有效，载荷锚定已核对
- 被引环境拒绝已被本会话探测证伪或证实，执行路由已定
- 注册表本会话不可读且无替代来源→不猜测，发起真实最小授权申请后停

## Verification
- 权威条目绑定字段与动作目标（goal/task/lane/worktree）逐项相等，动作类别与 verbs/现行门禁裁决一致
- 请求文件引用 id 与权威 id 的偏差被显式落盘记录
- CAS 推进后重读确认未因 payload 锚定制造新租约失配

## Counterexamples
- 被引 id 就是注册表当前有效条目且载荷无锚定：一次确认即行动，不制造额外怀疑或拖延
- 拒绝来自现行生效的策略/命令闸而非环境能力：探测不能替代守规，只能修正调用姿势走正门
- 动作不可逆或破坏性（如篡改账本上的单向撤销）：不得以便宜探测为名试跑
