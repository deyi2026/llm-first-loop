---
method_id: clean-revert-leftover-by-patch-reverse-identity-not-authorship-1d43fc258e51
name: clean-revert-leftover-by-patch-reverse-identity-not-authorship
description: 治理共享受管仓库中他人留下的未提交 tracked 改动时，作者身份往往不可确证（index stat-cache 会被只读命令刷新、外部通道不留痕），因此把裁决从'谁写的'换成'内容是什么'：保全后机械生成候选 provenance 提交的反向补丁，与 staged 补丁逐字节 diff；exit=0 且该提交仍是 main/HEAD 祖先、main 同文件仍在正向演进，即纯回滚且无有效回退目的。再核在途安全（目标路径无进程句柄、无 lane/goal/event 登记、清理前 index sha 与保全时逐字节一致），即可按精确路径清理并后置验证；身份不明项如实上报，不作指控。
aliases: 别人没提交的改动敢不敢删, 工作区挂着的回滚改动怎么处置, staged 和某次提交互为镜像吗, 不知道谁改的文件能不能恢复原状, git restore 清理他人残留的前提
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:1024:32f64e8d2484ee502518
evidence_refs: learning:learn:01e6f337e91e
created_at: 2026-12-09T13:41:12.193332+08:00
updated_at: 2026-12-09T13:41:12.193332+08:00
---
## Trigger
共享/受管仓库需治理或清理他人未提交的 staged/unstaged tracked 改动，写入者与意图未知，授权条件形如'确属无效遗留且已有可靠保全、无在途写时可清理'。

## Discriminator
动手清理前即可机械取得：diff(staged_patch, reverse(候选提交^→候选提交)) 退出码；候选提交是否 main/HEAD 祖先；main 侧同文件是否仍携带/扩展该功能（正向新增）；lsof 与登记面对目标路径是否零在途写。这一组事实把'未知意图的任意脏状态'缩成'可清理/须保全'两值，无需作者归属。

## Short path
- 先保全：staged/unstaged 精确 patch、三方 blob、sha256 manifest 落入 ignored 证据目录，不夹带未跟踪资料——这是任何裁决的前提
- 内容身份测试：机械生成候选提交的反向补丁与 staged 补丁做 diff；exit=0 即'纯回滚零附加'，不过则整组按在途工作处理
- 目的测试：候选提交是否 main/HEAD 祖先、main 同文件是否仍在正向演进——是则提交此回退必破坏现网功能，即无有效回退目的
- 在途安全：lsof 目标路径句柄、event_stream/goal/lane 登记扫描、coordination 视图确认无人声明这些文件
- 窗口稳定：清理前重算 index sha 与保全时一致，证明保全到清理之间无并行改动
- 仅按精确路径执行恢复，后置验证 porcelain 余量恰等于未触碰组、HEAD/main/worktree 不变，然后停止

## Stop conditions
- 内容身份测试失败（diff exit≠0，补丁含回滚之外内容）⇒ 不清理，整组按有效在途增量保全并上报裁决
- 候选提交不是 main 祖先（该功能已不在现网）⇒ '回退到它'可能是合法目的，逐字节同一不构成清理依据，转人工裁决
- lsof 有句柄或任何 lane/goal/event 登记指向目标路径 ⇒ 停止清理，改走接续/归属流程
- 清理后剩余项属'有效但未交付、需适配移植'的增量 ⇒ 已超出治理授权进入开发工作，给精确清单请 Owner 二选一，不擅动

## Verification
- 后置 porcelain 恰剩预期未触碰组，且逐路径 blob 与保全证据一致
- HEAD 与 main SHA 与清理前相同，git worktree list 无变化，未误伤他人 lane
- 证据目录 manifest 可复算，任何已清理项可由保全 patch 精确还原

## Counterexamples
- staged 补丁是候选提交反向的真子集或超集（diff exit≠0）——可能混有新工作，身份测试不过即不得清理
- 候选功能已被后续 revert 或从未入 main——此时挂着的'反向补丁'可能是有效回滚手段，不适用本方法
- 目标文件属于某个活跃登记 lane/goal 的声明范围——先走 lane 接续，不用内容同一性替代归属流程
- Owner 任务本身是追责'谁干的'（如审计未授权合并/stash 他人改动）——逐字节同一回答不了作者问题，应改用作者身份+一阶链+回执 sha 三查口径
