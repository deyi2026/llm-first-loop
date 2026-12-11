---
method_id: verify-build-tree-identity-against-pinned-release-before-build-9d01509115c5
name: verify-build-tree-identity-against-pinned-release-before-build
description: 从复用的本地 checkout/目录构建发行工件前，先花一次廉价读取核对源树身份（目录名内嵌哈希 vs 钉定 SHA、版本行 vs 钉定版本号），再决定是否构建。身份不匹配时不修补旧树，改用保留构建所需上下文的方式取钉定树：依赖 git-tracked 输入的构建脚本必须用 git worktree（保留 .git），而非 archive 导出——导出树缺 git 上下文，会连锁触发前端构建失败、以及补建 git 状态时撞上 main 直写闸。把身份错配从『构建成功后才从产物文件名发现』前移到『构建前一次 grep』。
aliases: 构建产物版本不对, 打错源码树了, 打包前先确认版本号, 发版 wheel 是上一代, 拿旧 checkout 编出了旧包, 前端构建报缺 git 上下文
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8004:46db6780b0479eab0b6e
evidence_refs: learning:learn:0a3830dfbcc0
created_at: 2026-11-28T23:46:00.885213+08:00
updated_at: 2026-11-28T23:46:00.885213+08:00
---
## Trigger
即将对某个本地树执行昂贵构建/打包（wheel、发行资产），且任务上下文已把发行对象钉定到具体 commit SHA+版本号；尤其当构建源是复用的旧 checkout/.releases 目录，其来历未经本 run 证明时。

## Discriminator
构建源自身携带可一次廉价读取的身份证据，且构建前就已可见：本集钉定对象=main ccde315c（用户指令+fetch 回执打印 main version=0.6.59），而首次构建命令 cd 的目录 279c8ce6bd2f… 内嵌哈希与钉定 SHA 明显不同——在该树里 grep 一行版本即可证实它是 0.6.58 旧代，成本远低于一次完整构建。产物文件名 0.6.58 是事后才暴露的同一事实。

## Short path
- 确认钉定发行对象（SHA+版本）——用户指令与 fetch 回执已给出 ccde315c=0.6.59，无需再查
- 构建前一次身份探针：比对构建目录名内嵌哈希与钉定 SHA，并读该树版本文件的一行 version；未知量=这棵树是否就是钉定对象
- 探针显示 0.6.58≠0.6.59 → 不在此树构建，也不修补它；改用保留 git 上下文的方式取钉定树（git worktree add <path> ccde315c）
- 在钉定树内复核版本行=0.6.59 后再执行构建（构建工具按环境事实选 uv：uv 管理的 venv 无 pip/build 模块）
- 产物文件名版本与来源树 SHA 均与钉定一致即停，记录 sha256

## Stop conditions
- 源树身份探针与钉定 SHA/版本一致后，才允许进入构建
- 产物文件名/元数据版本与钉定版本一致、且来源 commit=钉定 SHA，身份闭环即停止，不再重复构建
- 构建源就是刚 fetch、回执已证明等于钉定 SHA 的同一 checkout 时，身份刚闭环，直接构建

## Verification
- 构建前：版本行输出==钉定版本号，构建目录哈希==钉定 SHA，两者都过才跑构建
- 构建后：wheel 文件名中的版本与钉定一致；构建来源可追溯为钉定 commit
- 取树方式核对：凡构建脚本要求 git-tracked 输入，必须运行在保留 .git 的 worktree，不得用无 git 上下文的导出树，也不得在导出树里补 git init/add 绕路

## Counterexamples
- 工具链冒烟测试：只想验证构建命令能否跑通，树版本无关紧要——探针无收益
- 任务目标本就是复现特定旧版本工件（如重打 0.6.58 供回滚）——版本不匹配恰是目标，不该按钉定 main 校正
- 钉定对象只有模糊描述（如『最新 main』）而无 SHA/版本号可比对——先解决钉定对象本身，本方法前置条件不满足
- 构建源是本 run 刚 fetch 并已由回执确认为钉定 SHA 的同一 checkout——身份刚被证明，再探针属冗余动作
