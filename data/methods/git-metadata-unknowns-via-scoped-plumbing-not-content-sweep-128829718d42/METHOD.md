---
method_id: git-metadata-unknowns-via-scoped-plumbing-not-content-sweep-128829718d42
name: git-metadata-unknowns-via-scoped-plumbing-not-content-sweep
description: 对点名路径（尤其未跟踪资产）回答 git 元数据类未知量时，用定义该事实的 git 底层命令定点作答：ls-files --error-unmatch=跟踪态、check-ignore -v=忽略态、rev-list --objects --all=是否进过任何 ref、diff --name-only base..main ∩ ls-files --others=路径碰撞集。内容索引/全文检索只覆盖已入库内容，对未跟踪文件结构性失效，泛化 token 的命中会被 uv.lock 等依赖清单噪声淹没。被忽略但落盘的文件必须用 --ignored 单独枚举：git 对非忽略未跟踪碰撞是拒切保护，对被忽略文件却是静默覆盖——最危险的一类恰在默认列表之外。
aliases: 未跟踪文件全文搜索必然查不到, check-ignore 判忽略态怎么查, 私钥是否进过提交历史怎么验证, 全文搜索命中一堆 uv.lock 无关行, 切分支前哪些文件会被悄悄冲掉
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:228d5cb8-0770-4768-8766-79999071327f:334:dcd50583d0982d39809b
evidence_refs: learning:learn:2ba39347c6ed
created_at: 2026-12-06T15:14:56.136840+08:00
updated_at: 2026-12-06T15:14:56.136840+08:00
---
## Trigger
需要对已点名（或已声明为未跟踪）的资产/路径集回答 git 元数据类未知量：是否被跟踪、是否被忽略、是否进过任何 ref/commit、是否与目标分支新增路径碰撞、哪些真正阻断 push。

## Discriminator
任务文本本身已把资产标注为『未跟踪』且未知量全是跟踪/忽略/ref 历史/碰撞等元数据事实；当时在手的检索回执已载明内容索引类工具只能看到已入库内容、对未跟踪文件必然 miss——全文检索在结构上不可能给出答案，命中只可能是依赖清单类假阳性。

## Short path
- 钉指针与基线：git rev-parse HEAD/main/origin/main + porcelain status，确定 base、脏 tracked 与未跟踪规模（未知量：repo 当前态）。
- 一次交集完成碰撞核对：diff --name-only <base>..main 得目标新增路径；ls-files --others --exclude-standard 得非忽略未跟踪；sort+comm 得碰撞清单；另用 --others --ignored 单独枚举被忽略落盘集并求交（未知量：按 git 保护语义分级的碰撞=拒切/静默覆盖）。
- 对任务点名的 worktree 路径做定点核对：worktree list --porcelain | grep -A3 <点名路径>，并验其分支/HEAD/干净度，不整表转储（未知量：main 是否已被正规受管工作树承载）。
- 逐资产元数据探针：ls/stat（权限属主大小）、ls-files --error-unmatch、check-ignore -v、rev-list --objects --all | grep -c、stash 逐个扫描；全程只取元数据不读内容（未知量：密钥类资产的 git 暴露面）。
- 阻断分离：push 阻断=治理闸+origin/main..main 实际路径清单；本地未跟踪/stash/探针资产判为不阻断，只记候选处置（未知量：什么真正阻断 push）。
- 全部未知量各得权威回执后即出只读报告与最小授权恢复步骤，零变更收口。

## Stop conditions
- 任务点名的每个未知量都有定义该事实的 plumbing 回执（退出码/计数/交集文件）后立即停止发现，不再扩大枚举。
- 已把『实际阻断 push 的闸』与『本地无关文件』分开后，无关项仅记后续候选，不开 Lane、不动手。
- 涉及密钥：只到元数据层（路径/权限/跟踪态/ref 出现计数），绝不读取或输出内容。

## Verification
- 每条元数据结论可指到唯一权威回执：ls-files 退出码=跟踪态、check-ignore -v=忽略态、rev-list 计数=ref 历史、comm 输出=碰撞集。
- 被忽略落盘集合必须来自显式 --ignored 枚举——默认未跟踪列表不含它们，漏掉则静默覆盖类碰撞不可见。
- 核对 main 载体时确认该 worktree 的分支/HEAD/工作树干净度三要素，而非仅路径存在。

## Counterexamples
- 未知量本身是内容问题（某符号在已跟踪代码中的全部调用点、某主题出现在哪些文档）→ git grep/标识符检索是正确工具，本方法不适用。
- 资产已被跟踪且需核对版本化内容 → git show/cat-file 直读即可，此处虽也不用内容扫描，但未知量类型不同、路径不同。
- 没有任何点名路径、任务即开放发现（在记忆/索引库中找讨论某主题的记录）→ 内容/语义检索适用；此时硬套 plumbing 反而是工具错配。
