---
method_id: bind-gate-execution-surface-to-certified-tree-before-launch-e14e56c97fbc
name: bind-gate-execution-surface-to-certified-tree-before-launch
description: 回执将按工件身份（冻结组合树 head/tree SHA）绑定的重型门禁动作（ci_gate/full_test/树scope审查），启动前先机械绑定执行面：用 rev-parse HEAD、^{tree} 与 porcelain 脏项数核对会话 cwd 是否等于被认证工件；不等于（detached、有脏项、tree 不符）就排除 cwd，不在原地 stash/reset 凑合，而是按分支名从 worktree 登记定位现成检出，核 HEAD=候选 head、tree=认证 tree、0 脏后才在该路径启动。门禁被闸以命名理由拒绝（如 target_mismatch/资格缺失）时，把理由翻译成具名前置（如先补独立审查 PASS），满足后以同一目标重试，不改参数绕闸。错误树上跑出的绿回执不是候选的覆盖，只会制造事后要对账的伪证据——这就是不先绑定执行面的代价。
aliases: 门禁别跑错树, ci_gate 在哪个 worktree 跑, detached HEAD 上跑全量测试, 跑 R9 前核 tree SHA, 先定位干净检出再启动门禁
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:1230:ec108ae865aa1037c22f
evidence_refs: learning:learn:300d59c4e23c
created_at: 2026-12-09T16:38:38.069673+08:00
updated_at: 2026-12-09T16:38:38.069673+08:00
---
## Trigger
即将启动回执按工件身份（冻结树 head/tree SHA）绑定的重型门禁/全量测试动作，而默认执行目录是会话 cwd、其身份尚未与被认证工件核对

## Discriminator
cwd 或候选 worktree 的 rev-parse HEAD 与 tree SHA 是否逐字节等于账本/Owner 给定的候选 head 与认证 tree，porcelain 脏项数是否为 0；worktree 登记中是否已有该分支的检出可直用（本集：cwd 是 detached 0d52015d8、与候选差 684 文件且带 3 项未暂存，而登记里存在 head/tree/脏项三项全符的检出）

## Short path
- 从账本/Owner 指令/回执读出被认证工件身份（head SHA、tree SHA）
- 一次探针核 cwd：rev-parse HEAD、^{tree}、status 脏项数；不匹配即排除 cwd，不在原地改造凑合
- 按候选分支名过滤 worktree 登记定位现成检出，核 HEAD=候选 head、tree=认证 tree、0 脏
- 在核过的路径上启动门禁；被闸拒绝时把拒绝理由翻译为具名前置（资格缺失→先补审查），以同一目标重试
- 回执落定后核对回执记录的 head/tree 与认证身份一致，才作为 R9/门禁证据引用

## Stop conditions
- 已找到 HEAD/tree/脏项三项全匹配的检出：停止选址，直接在该路径启动门禁
- 不存在任何 tree 匹配的干净检出：停止并如实上报执行面缺失，不在近似树上开跑
- 回执与认证身份不一致：停止引用该回执，按无效证据处理

## Verification
- 门禁回执中的 head/tree/执行路径与账本认证身份逐字节一致
- 每次拒绝理由都被翻译成具名前置并已满足，而非靠改参数重试绕过闸

## Counterexamples
- 门禁对象就是当前工作树本身（如对 3 个未暂存文件做 pre-commit 审查或格式检查）：脏项是被认证对象，'找干净检出'的逻辑反转
- 目标是运行中服务或远端部署（按版本 tag/action_id 键控），不存在本地 checkout 身份，HEAD/tree 绑定不适用
- cwd 探针已返回与认证身份完全匹配：方法退化为一次廉价探针，不要再重建或克隆新检出
