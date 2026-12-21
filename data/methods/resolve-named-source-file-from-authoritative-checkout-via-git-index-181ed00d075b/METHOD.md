---
method_id: resolve-named-source-file-from-authoritative-checkout-via-git-index-181ed00d075b
name: resolve-named-source-file-from-authoritative-checkout-via-git-index
description: 在遍布任务克隆与工作树（.tmp-*、work/*-clone、.worktrees/*）的工作区读取具名源码文件的现行合同时，用权威检出的 git 索引一次解析规范路径并就地定点读取，而不是猜相对路径或全盘文件名扫描：扫描命中会被陈旧克隆副本淹没（本集前 10 条全是克隆，权威检出副本未进榜），拿 .tmp 类临时克隆当现行实现，会给版本敏感的门禁参数推导埋入错版本风险。对近期提交改过的文件，须先证明所读副本属于权威树（blob/log 对齐）才可作推导依据。
aliases: 一堆clone里哪份才是当前代码, 猜错路径404之后别全盘扫, tmp目录里的同名文件能信吗, 文件名搜索返回十个同名副本怎么选, 拿旧副本推参数会不会翻车, worktree一大堆时读哪个根下的源码
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:372b9ccf-bce6-4d53-bbb2-473317632a4d:262:6cb6b4e48d7ee9c21e72
evidence_refs: learning:learn:9b155e2a24e2
created_at: 2026-12-21T15:07:48.358174+08:00
updated_at: 2026-12-21T15:07:48.358174+08:00
---
## Trigger
需要在充满克隆/工作树副本的工作区中读取某具名源码文件的现行实现或合同（如启动门禁前推导参数语义），且此前回执已证明该工作区是 git 仓库、权威根已知。

## Discriminator
猜路径之前回执就已确立的事实：本工作区是 git 仓库且会话权威根明确（cwd=主检出、受管 lane 固定在 .worktrees/<lane>），因此 `git ls-files '*<文件名>'` 一次即可从权威检出索引解析规范路径；凡不在权威树内的同名副本（.tmp-commit-clone、work/*-clone）货币性未知——本集扫描前 10 条命中全是克隆且第一项是临时克隆，权威检出的副本根本未进前 10。

## Short path
- 未知量＝该文件在现行树中的规范路径：对权威检出执行一次 `git ls-files '*<文件名>'`（git 可用性已由先前回执证明，glob 不要求预知目录布局）
- 在解析出的路径上定点读取所需段落（grep/sed），不切换根目录、不枚举其它副本
- 合同版本敏感（近期提交改过该文件）时，用 `git -C <权威根> log -1 -- <path>` 或 `git ls-files -s` 的 blob 摘要证明所读副本即权威树版本
- 取得合同事实后立即停止定位，进入参数/行为推导

## Stop conditions
- 路径来自权威检出索引解析且目标合同事实已读得 → 停止定位
- `git ls-files` 在权威检出为空（文件未跟踪或不存在）→ 才升级为文件名扫描，且命中须逐份做货币核对后再读
- 任务明确指定读某个克隆/历史快照 → 该副本即对象本身，不做权威化替换

## Verification
- 读取所用路径可溯源到权威检出的 `git ls-files` 输出，或其 blob 摘要与权威树对应条目一致；而不是扫描命中的第一项
- 版本敏感场景：所读副本包含已知近期相关提交（如锚点校验修复），由 git log 或 blob 相等证明

## Counterexamples
- 具名文件在权威检出中不存在或未跟踪（如新文件只存在于某任务克隆）：ls-files 为空，此时扫描才是正确第一步，但仍须逐份核对货币后再读
- 任务目标本身就是特定快照（在 .tmp-clone 里复现旧 bug、审计历史版本）：那份副本就是对象，不该换成主检出
- 工作区不是 git 仓库、无索引可查：回退到扫描，但优先回执 banner 声明的权威根（cwd/登记 worktree），而非第一命中
