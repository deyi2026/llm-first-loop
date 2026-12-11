---
method_id: audit-named-branch-refs-not-checkout-head-then-fetch-ref-ff-merge-0235a96ffc36
name: audit-named-branch-refs-not-checkout-head-then-fetch-ref-ff-merge
description: 受管本地合并前，若目标仓 checkout 处于 detached/脏状态且 git rev-parse HEAD 与账本 base_main_sha 不一致，不要据此断定 main 已前进、候选必 stale：HEAD 只是 checkout 位置，合并基底的权威是命名分支 ref。用一条批量点名查询（rev-parse HEAD/main/分支 + merge-base --is-ancestor base 分支）直接判定 FF 关系，替代多轮 reflog/祖先/symbolic-ref 考古。当 main 未被任何 worktree checkout 时，用 git fetch . <branch>:main 仅推进分支引用，零接触脏工作树完成纯 fast-forward——非 FF 会被 fetch 机制拒绝，自带安全。需要路径类参数时逐字用账本显式字段，不拿 id+sha 自行拼路径。
aliases: HEAD 位置和分支尖端分不清导致的 stale 误判, 树很脏不检出直接推分支引用, main 被谁占用着能不能 fetch 改指针, 拿 id 拼 workdir 猜路径失败, 分支尖端到底在哪查一次就够
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:479:5131302281c95cc26513
evidence_refs: learning:learn:9b72475b5061
created_at: 2026-12-02T21:58:49.228128+08:00
updated_at: 2026-12-02T21:58:49.228128+08:00
---
## Trigger
受管 lane 合并任务中，仓库 checkout HEAD（连同脏文件计数）与 lane 账本的 base_main_sha 不一致，正要推断『main 已前进/候选 stale』并开始祖先检测、reflog、symbolic-ref 等多轮考古；或即将调用需要 workdir 的工具而手上只有 lane id 与 head sha。

## Discriminator
当时已可见：lane 账本 JSON 显式含 branch/base_main_sha/head_sha/worktree 字段；git rev-parse HEAD 返回的是 checkout 位置而非分支 ref——判 FF 关系必须点名查询分支 ref（rev-parse main、reflog 首行），一次查询即可把『是否 stale/能否 FF』从猜测缩成定值。

## Short path
- 读 lane 账本，逐字取 branch/base_main_sha/head_sha/worktree 显式字段；工具参数用这些字段，不自行派生路径
- 一条批量只读命令点名查询三个 ref：git rev-parse HEAD main <branch> + git merge-base --is-ancestor <base> <branch>（未知量：main ref 与 base 的真实关系）
- 按结果分流：候选 head 父==main ref → 纯 FF；main 未被任何 worktree checkout → ref-only 快进可行；否则走常规合并或 stale 流程
- 正式队列：merge_request(CAS)→queue_submit 机检→confirm（version_conflict 时定点重读取新鲜 version 重试，不原地重发）→持槽后 git fetch . <branch>:main 快进→confirm done
- 终证：git rev-parse main == head_sha，reflog 显示 fast-forward 且父链含 base

## Stop conditions
- 点名查询已证明 main ref==base 且候选可 FF → 停止关系考古，直接进入队列流程
- 点名查询显示 main ref 真实领先 base → 放弃 fetch-ref 快进，按队列 stale/rebase 流程处理
- main 分支正被某 worktree checkout → fetch-ref 会被 git 拒绝，改在该 worktree 内 merge --ff-only
- 机检判 stale 或任一确定性前提失配 → 停止并如实上报，不改写账本冒充对齐

## Verification
- merge 后 rev-parse main == 候选 head_sha，reflog 首行为 fetch . <branch>:main: fast-forward 且父链含 base
- 队列回执 status=merged、机检全 pass、串行槽释放、lane 落终态
- 执行 fetch-ref 前确认 main 未被任何 worktree checkout（git worktree list / symbolic-ref）

## Counterexamples
- 点名查询显示 main ref 已真实前进多个提交：这是真实非 FF 而非 checkout 假象，fetch-ref 强改引用会绕过合并语义，须走队列 rebase/--no-ff 流程
- main 正被当前 worktree checkout 且树干净：直接 git merge --ff-only 即可，fetch-ref 无收益且会被拒
- 账本记录没有显式 worktree/path 字段：第 1 步不适用，先解析该 store 的命名方案或询问，不要猜路径
- 任务目标是变更工作树内容而非仅分支引用：fetch-ref 只动引用不检出，无法满足此类目标
