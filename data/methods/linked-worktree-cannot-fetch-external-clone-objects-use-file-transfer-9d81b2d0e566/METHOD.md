---
method_id: linked-worktree-cannot-fetch-external-clone-objects-use-file-transfer-9d81b2d0e566
name: linked-worktree-cannot-fetch-external-clone-objects-use-file-transfer
description: 受管沙箱把 Git 存储切成两个面：写保护的宿主面（.git/objects、.git/worktrees）与可写的工作区/缓存面。身份寻址的提交对象（SHA）双向都穿不过这条边界：外部克隆里的候选既无法 fetch 进 linked worktree，worktree 内也产不出新提交。判别签名有欺骗性：fetch 会回显分支/引用更新行（貌似成功），随后 checkout 才报 unable to read tree (<sha>)——这是对象通道被拦，不是 SHA 错或分支缺失。正解：冻结内容走文件级通道（从克隆导出 patch 后 git apply，或直接复制文件），porcelain+哈希核对落位；提交与推送留给具备对象写通道的终端从克隆直接消费，并如实标注提交树实际位置。与『共享克隆作可写提交面』方法互补：那边解决产提交，本卡解决把已有候选内容搬进 worktree。
aliases: worktree checkout 克隆里的提交报读不到树, fetch 显示成功但 unable to read tree, 候选提交搬不进受管 worktree, git 对象跨不过宿主写保护只能走 patch, 主仓库对象库只读时怎么放冻结内容
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:9400:d91e370546f7d05a13b1
evidence_refs: learning:learn:d33d95f825f0
created_at: 2026-11-29T20:46:43.370713+08:00
updated_at: 2026-11-29T20:46:43.370713+08:00
---
## Trigger
需要把仅存在于外部可写克隆（如工作区共享 clone）中的候选提交按精确 SHA 物化进受管沙箱下的 linked worktree，且已知宿主 .git 受写保护

## Discriminator
动手前已可见：候选对象只在外部克隆、宿主 .git 写保护（每次回执的沙箱横幅+当初建共享克隆的原因即已预言）；失败后签名：fetch 回显分支更新行但 checkout 报 unable to read tree (<sha>)——这对配对即对象通道被拦，而非 SHA/分支身份错误

## Short path
- 先从已有回执定位候选对象的真实存放面（哪个库持有该 SHA 的对象），不发探测调用
- 若宿主 .git 写保护且对象仅在外部克隆：直接跳过 fetch/checkout 类对象级搬运；同通道失败后不换参数重试
- 改走文件级通道：git -C <克隆> 导出 patch 后在 worktree 内 git apply，或直接使用既有 batch patch，或直接复制文件内容
- git status --porcelain 与 sha256 核对落位数量和内容与交付 manifest/合同精确一致
- commit/push 留给有对象写通道的终端从克隆直接消费；lane 登记与汇报如实写明提交树所在检出

## Stop conditions
- 冻结内容已文件级落位 worktree，且 porcelain 数量+哈希与 manifest 精确一致
- 目标 SHA 在目标库 checkout 直接成功——对象通道本就通，无需本方法
- 确认环境无宿主写保护（普通克隆/Terminal 通道）：fetch+checkout 即最短路径，勿绕 patch

## Verification
- 签名裁决：分支更新行+unable to read tree = 通道被拦；pathspec 不匹配或 SHA 手误 = 身份问题，先解析真实 SHA，不套本方法
- 落位后 porcelain 条目数与交付 manifest 条目数一致，抽核关键文件 sha256 与 manifest 一致
- 同一对象通道第二次尝试必然同败：第一次失败后必须切换文件级通道或切换执行环境

## Counterexamples
- 宿主对象库可写（Terminal 通道、普通本地克隆）：fetch+checkout 就是正确最短路径，改导 patch 反而绕远
- 目标 SHA 的对象已在宿主库（如检出旧分支尖）：checkout 直接成功，不存在本方法针对的失败签名
- 报错是 pathspec did not match 或 SHA 拼写错：候选身份问题，应先从权威 repo 解析真实身份，而非换传输通道
- 只需要文件内容且 patch 已在手：直接 apply，无需任何对象层探测
