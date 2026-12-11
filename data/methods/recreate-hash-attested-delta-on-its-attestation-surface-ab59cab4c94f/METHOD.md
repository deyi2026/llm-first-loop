---
method_id: recreate-hash-attested-delta-on-its-attestation-surface-ab59cab4c94f
name: recreate-hash-attested-delta-on-its-attestation-surface
description: 把由特定视图哈希背书的候选增量（如 staged SHA256）迁移到新基线后重验哈希时，落位命令与验证命令必须同处一个内容视图。git apply（无 --index）只写工作树：patch 中的新增文件变为 untracked，git diff 看不见，按 diff 口径重算哈希必然假失配，进而触发不必要的诊断甚至错误的『独审失效』裁决。先让产物落进被背书的视图（git apply --index，或 apply 后对枚举路径显式 git add）再重算；补视图后仍失配才是真内容差异，应转入复审，不得宣告效力保留或强行凑同。
aliases: git apply 之后 staged 哈希对不上, patch 迁移后 SHA256 不一致, untracked 新文件不在 git diff 里, 补 stage 再重算哈希, 增量指纹复现不出来
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1235:c3ac5f871faca890a4ac
evidence_refs: learning:learn:0568fae461af
created_at: 2026-11-27T11:27:09.761860+08:00
updated_at: 2026-11-27T11:27:09.761860+08:00
---
## Trigger
冻结/迁移由哈希背书的增量（staged SHA、patch 指纹）到新基线，需要重验『逐字节一致』以继承既有审查效力时。

## Discriminator
当时可见：①被背书哈希定义在 staged index 视图（备份 patch 由 git diff --cached 生成且复现了该 SHA）；②增量含新增文件（status 中的 A 条目）。git apply 不写 index、git diff 不含 untracked——失配由口径错位构造而成，不是内容漂移。

## Short path
- 先确认原哈希的计算视图与增量文件清单（区分 M 与 A/D 条目）
- 新基线前置核对：相关路径基线 blob 逐字节相同、无同名冲突、祖先关系成立
- 落位时直接写入被背书视图：git apply --index（或 apply 后对枚举路径显式 git add）
- 用与原口径一致的命令重算哈希（git diff --cached | sha256sum）与冻结值比对
- 一致即身份确认、审查效力保留并停止；不一致即按真差异处理

## Stop conditions
- 补视图后哈希与冻结值逐字节一致，且 A/M 条目数与原清单一致 → 身份确认，无需补审，停止
- 补视图后仍不一致 → 停止迁移验证，转入差异诊断/复审，不得宣告效力保留

## Verification
- git diff --cached 的 SHA256 等于冻结 SHA
- git status 中 A/M 条目数与原增量清单一致
- 失配只有在排除『untracked 新文件对 diff 不可见』这一机械原因后，才允许下结论

## Counterexamples
- 被背书哈希是原始文件字节（tar/单文件 SHA256）：与 index 无关，直接哈希字节即可
- 增量只含已跟踪文件的修改且基线 blob 逐字节相同：worktree diff 即可复现哈希，无需补 stage
- 基线 blob 本身不同（内容真漂移）：补 stage 不会也不应消除失配，这是复审信号不是口径错位
- index 不干净或有冲突条目致 apply --index 拒绝：改用 apply+显式 add 枚举路径，判据不变
