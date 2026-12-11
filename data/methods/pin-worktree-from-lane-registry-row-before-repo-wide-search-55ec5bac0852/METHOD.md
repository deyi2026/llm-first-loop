---
method_id: pin-worktree-from-lane-registry-row-before-repo-wide-search-55ec5bac0852
name: pin-worktree-from-lane-registry-row-before-repo-wide-search
description: 任务主语是 lane 等注册表身份对象、而初始探测证明默认 cwd 不是目标 artifact（HEAD 不符、porcelain 全是他人在途工作、目标目录缺失）时，第一动作用身份 id 做一次精确注册表行查询，取行内 worktree 绑定路径，把后续所有读取与执行钉到该绑定树。含过期克隆/快照目录的仓库里，文件名或内容全树搜索的命中会落在非权威副本（如 .tmp-commit-clone 的 ci_gate.sh），不能作为读取或运行面。绑定树内先核冻结态（HEAD/write-tree 与报价逐字节一致、porcelain 恰为待处置清单、占用为空），再按绑定树内门禁脚本自声明契约（git common dir 共享锁、主 venv 回退、PYTHONPATH 钉本树、tracked 副作用）在绑定仓库内以 detached worktree@冻结SHA 建隔离执行副本。
aliases: 先查lane账本拿工作树路径, 镜像主仓不是目标树, 搜到的脚本在旧克隆里不可信, 冻结树在哪先问账本, 别在全库里翻门禁脚本
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:491:fac3b6170c73344c3de3
evidence_refs: learning:learn:66144b73e9b3
created_at: 2026-12-09T09:44:52.652304+08:00
updated_at: 2026-12-09T09:44:52.652304+08:00
---
## Trigger
任务主语是受管身份对象（lane/worktree/发布目标等），初始探测显示默认 cwd 不是目标 artifact（HEAD 不符、porcelain 是他人在途工作、目标路径缺失），且该身份的注册表/账本在本环境可查询。

## Discriminator
第一次宽搜索之前已可观察的两条事实：①注册表行携带到目标 artifact 的显式绑定字段（worktree 路径+head sha+status），一次精确行查询即可把候选空间缩到唯一权威树；②仓库含过期克隆/快照目录，全树搜索的命中面（如 .tmp-commit-clone）不可作为权威读取面。

## Short path
- 最小 cwd 探测（pwd/rev-parse/status）：未知量=当前目录是否目标树；答否即不在本目录继续寻找
- 用任务给定的 lane id 做一条精确注册表行查询：未知量=目标冻结树在哪；取 worktree 绑定路径并核对 head/status 与任务报价
- 在绑定树内核验冻结态：未知量=树是否仍与报价逐字节一致、待移目录是否无在途占用（HEAD/write-tree/porcelain/lsof）
- 所有脚本/文档读取都在绑定树内做：未知量=门禁运行契约与副作用面；据此以 worktree add --detach @冻结SHA 在绑定仓库内建隔离副本并 write-tree 核对
- 去重核验（准入 history found=false）后正式准入并回传句柄；证据移出后 porcelain 为空即收口

## Stop conditions
- 注册表行返回绑定路径且冻结态核验与报价逐字节一致——操作面已钉死，不应再发起任何发现类动作
- 注册表查无该 id 或行缺 worktree 绑定字段——此时才允许有界搜索，且命中须按『权威树 vs 克隆/快照』分类后再读

## Verification
- 每个实际读取/执行的路径都在注册表绑定的 worktree 内，而非首次搜索命中的克隆或备份目录
- 绑定树 HEAD 与 write-tree 与任务报价逐字节一致；证据移出后 porcelain 为空、head 不变
- 隔离执行副本 write-tree 与冻结候选一致后才投递正式门禁；门禁脚本读取自绑定树而非旧克隆

## Counterexamples
- 任务主语是普通文件名/符号、无注册表身份可查——直接用精确标识符做内容搜索，本卡不适用
- cwd 探测显示当前目录就是目标树（HEAD 与报价一致、porcelain 恰为待处置内容）——无需注册表查询，直接核验后动作
- 注册表查询工具不可用或行缺绑定字段——降级为有界文件搜索，并把命中按来源可信度分类，不当作权威读取面
