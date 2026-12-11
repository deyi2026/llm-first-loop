---
method_id: root-miss-on-asserted-file-resolve-owning-worktree-first-6f43602a9f63
name: root-miss-on-asserted-file-resolve-owning-worktree-first
description: 多 worktree 仓库中，任务点名并断言存在的具名文件在当前搜索根做精确名查询返回“无匹配”时，该 miss 的含义是“作用域不含它”而非“文件不存在”：不要在同一作用域换措辞重搜或升级为内容全扫，而是把文件名里的批次/日期 token 与在手 git worktree/分支清单做机械字面匹配，解析出属主工作树，再在属主树内做一次文件名级定位并直读快照。一次作用域解析＋一次直读，替代反复换参搜索与长耗时全树扫描，并防止把“无匹配”误读成“需新建/登记”。
aliases: 文件明明存在却搜不到, 根目录搜不到别反复重扫, 无匹配是搜错地方不是没这文件, 按分支名反查文件在哪个工作树, 多份仓库副本该读哪份, 增量文件定位
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:df5fc59a-8e70-4a5d-b161-72c252c3bc7f:3078:7ebb54836dc8628d893b
evidence_refs: learning:learn:08c888f3bb10
created_at: 2026-12-05T18:16:55.159552+08:00
updated_at: 2026-12-05T18:16:55.159552+08:00
---
## Trigger
精确文件名/标识符查询在当前搜索根返回“无匹配”，而任务文本或上游 provenance 断言该制品已存在且属于某个具名增量/批次（典型：待最小修正的未提交工作树文件），且回执已显示仓库含多个 worktree。

## Discriminator
三个事实同时成立：① 存在性已被任务断言（点名某文件“已声明陈旧/待修正”）；② git worktree list 回执显示多 worktree 且命名含批次/日期 token；③ 文件名 token 与某 worktree/分支命名字面同构。三者同存 ⇒ miss 只能解释为搜索根选错，且属主树被唯一确定，无需任何宽枚举。

## Short path
- miss 回执到手即改判未知量：从“文件在不在”收窄为“哪个根/worktree 拥有该批次”；不在原作用域重发或换措辞重搜。
- 从文件名提取批次/日期 token，与在手 worktree/分支清单（不完整时只补一条定向枚举命令）做机械匹配。
- 在匹配出的属主 worktree 内做一次文件名级定位，取得全路径。
- 直读该路径拿内容快照（含 sha256/行数），发现阶段即停止，转入任务本体（编辑/校验/冻结 SHA）。

## Stop conditions
- 已取得属主树内目标文件的内容快照回执（含哈希与行数），定位类动作不再继续
- 文件名 token 与任何 worktree/分支都无法机械匹配——本方法不适用，转常规宽发现

## Verification
- 快照回执的路径前缀确为解析出的属主 worktree，且快照元数据（sha256/size）完整
- 后续最小修改与冻结哈希基于该快照而非主仓/HEAD 版本；作用域解析后不再出现定位类重试或超时宽扫

## Counterexamples
- 任务并未断言文件存在（可能从未创建）→ miss 就是真缺席，应走创建/登记路径而非换作用域
- 单根仓库或无 worktree 命名约定 → miss 指向改名/路径错误，不是作用域问题
- 需要的是已提交 HEAD/main 状态而非未提交增量 → 属主工作树副本不是权威，须先定权威状态再选作用域
- 文件名 token 与 worktree/分支命名无字面对应 → 无法机械定位属主树，直接升级宽发现
