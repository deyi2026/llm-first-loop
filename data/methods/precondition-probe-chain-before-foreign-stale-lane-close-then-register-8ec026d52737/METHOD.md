---
method_id: precondition-probe-chain-before-foreign-stale-lane-close-then-register-8ec026d52737
name: precondition-probe-chain-before-foreign-stale-lane-close-then-register
description: 派工已批准收口陈旧外部 lane 并随后登记唯一新 lane 时：先用旧 lane 精确 id 做一次内容搜索定位账本，命中原生 lane 工具回执就顺 producer 源码的存储声明拿路径，不先做文件名 glob/治理目录猜测；读出旧 lane 与目标 goal 既有 lane 的当前态行后，把派工每条前置映射为恰好一条机械探针（tip==head_sha、是当前 main 祖先且 unmerged=0、worktree 已注册且 porcelain 空、owner 空且长期闲置）；写前拉 lane_close/lane_open schema 核必填与默认（lane_role 默认 main、goal 1:1），并核验待登记 worktree 物理存在于声明 base；全部通过才 expected_version CAS 收口，已终态者零写不越权，任一探针失败只回真实阻塞。
aliases: 旧lane怎么合法关掉, 收别人的旧lane前查什么, 关旧lane开新lane的顺序, 账本终态写前的检查单, 祖先分支零未合才放行, 登记lane前先读schema
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1598e0e4-1823-42dd-a1de-d019bb3e79ce:532:f86425ad46ae0df7cc70
evidence_refs: learning:learn:46c4d9f39492
created_at: 2026-12-02T22:44:44.341618+08:00
updated_at: 2026-12-02T22:44:44.341618+08:00
---
## Trigger
任务文本点名 lane_close/lane_open 等共享账本终态工具，要求先合法收口一条陈旧外部 lane（用户已批准、附逐项前置条件：真实分支/无未合增量/无活动工作），路径释放后再登记唯一新 lane；共享账本行+git 是唯一真值，派工转述不当作收口证据。

## Discriminator
账本当前态行本身携带全部探针锚点与写前判据：owner 是否为空、status 是否仍非终态、head_sha 是否等于分支 tip、worktree 路径、expected version；配合已实测的当前 main sha 即可派生祖先/未合计数判定。每条派工前置恰好映射一条可脚本断言的只读探针，任何一条不满足即从『收口』分叉到『只报阻塞』。

## Short path
- 以旧 lane 精确 id 在 docs+data 做一次内容搜索；命中原生 lane 工具回执后直读 producer 模块的存储声明确定账本路径（跳过文件名 glob 与目录猜测）
- 一条 grep 取账本当前态：两条旧 lane 行 + 目标 goal 既有 lane 行，确认终态/非终态与 1:1 余位
- 对收口对象逐条发对应探针：rev-parse 验 tip==head_sha；merge-base --is-ancestor 加 rev-list --count main..head==0；git worktree list 成员加 status --porcelain 空；owner 空与闲置时长
- 写前拉取 lane_close/lane_open 完整 schema，核对必填、lane_role 默认与 goal 1:1；并核验新 worktree 物理存在且 HEAD 等于声明 base
- 全部探针通过才 lane_close(expected_version) CAS 收口并留可归因 reason；已终态的旧 lane 零写
- lane_open 逐字登记派工参数，回执回读 lane_id/status/paths 后记 checkpoint 回执

## Stop conditions
- 任一探针失败：tip 不等于账本 head_sha、非 main 祖先或 unmerged>0、worktree 未注册或 porcelain 非空、owner 非空且活跃、CAS version 不符——零写，只返回真实阻塞
- 目标 goal 已有在途 lane（1:1 冲突）→ 不登记
- 待登记 worktree 物理不存在或 HEAD 不等于声明 base → 不登记，先报告
- 旧 lane 已是终态且 close_reason 载有交接/替代回执 → 跳过写操作，仅记录『已合法释放』

## Verification
- close 回执 status=success 且 version 加一（CAS 生效），reason 内逐项引用核验证据
- open 回执回读 lane_id 与 status=open；paths 作集合比较与派工一致，branch/worktree/base_main_sha/goal 逐字相等
- 所有账本断言（已释放/无未合增量/路径可用）锚定本轮真实回执字面语义，不做超出回执的推定

## Counterexamples
- owner 非空且 last_activity 新近、worktree porcelain 非空：这是活跃占用而非陈旧可收口，判别量从『空 owner+长期闲置』变为『活跃他者』——零写、报阻塞并给让位/移交选项，不套本方法
- 分支 tip 不是当前 main 祖先或 main..head 有未合提交：收口会丢弃真实增量，应先停泊 delta 为带哈希的补丁工件再收敛，『干净即收口』不适用
- 对象是本会话名下正卡他人合并闸的 lane：用字节同一性比对加停泊收口，而非本方法的祖先/清洁探针链
- 派工只说『清理一下旧 lane』而无逐项判据：不存在可映射的探针集合，先索要明确判据，不得自由裁量终态写
