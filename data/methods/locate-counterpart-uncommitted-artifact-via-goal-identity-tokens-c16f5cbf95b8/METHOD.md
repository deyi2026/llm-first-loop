---
method_id: locate-counterpart-uncommitted-artifact-via-goal-identity-tokens-c16f5cbf95b8
name: locate-counterpart-uncommitted-artifact-via-goal-identity-tokens
description: 任务断言存在的对端产物在精确名索引搜索中无匹配时，无匹配是位置证据而非存在性证据：文件位于索引未覆盖的未提交工作树。不要换通配符重搜同一索引，也不要用己方 lane 惯例（批次字母/编号）猜目录名；用开局协调状态里已可见的对端 goal 身份面——标题中的功能代号与 checkpoint 点名的新产物——去匹配 worktree 目录名，一次列目录加 git status 未跟踪清单即可定点后直读。
aliases: 搜索无匹配但文件应该存在, 别的会话的新文件在哪棵工作树, 按goal标题反查目录名, 通配符重搜还是找不到, 对端未提交代码定位
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:865:672ef2f774aab2c98234
evidence_refs: learning:learn:87339a56963a
created_at: 2026-12-04T21:57:14.973163+08:00
updated_at: 2026-12-04T21:57:14.973163+08:00
---
## Trigger
任务文本点名另一 lane/session 拥有的产物并断言其已存在（如『对方已实现某持久事件/文件』），而对精确文件名的内容索引搜索返回无匹配。

## Discriminator
当时已知两条事实：①任务断言该文件存在，所以无匹配只能解释为『文件在索引未覆盖的位置』（生产者的未提交工作树），不是不存在；②开局协调状态回执已列出对端 goal，其标题与 checkpoint 携带身份词（功能代号、其对端新增产物名），这些词才是 worktree 目录命名的来源；己方 lane 惯例词（批次字母/编号）与对端目录名无关。

## Short path
- 对精确文件名做一次索引搜索（合理首探针）
- 无匹配+存在断言→把未知量改判为『该文件在哪棵未提交工作树』，停止任何索引重搜
- 从已有协调状态回执提取对端 goal 身份词：标题功能代号加 checkpoint 点名的新产物名
- 一次列出 worktrees 根目录，用身份词做目录名匹配，取唯一命中者为候选
- 进入该工作树跑 git status 未跟踪清单，确认任务点名文件在列
- 直读该文件与任务点名的配套契约测试；位置发现结束

## Stop conditions
- 对端工作树未跟踪清单中出现任务点名的精确文件→停止发现，转入阅读
- 身份词对目录列表零命中→升级为 worktree 全量清单/注册表绑定，不再做更多命名变体猜测
- 精确搜索本就命中已索引树→正常读取，无需位置推断

## Verification
- 命中文件位于对端工作树且为未跟踪新产物，路径与任务点名逐字一致
- 若借协调工件佐证归属：其 to/owner session 与对端 goal owner 会话一致
- 读取后内容主题与任务断言对得上（事件类型/模块职责），排除同名巧合

## Counterexamples
- 任务并未断言文件存在，只说『找实现某机制的东西』：无匹配意味着名字猜错，应迭代命名/词根级文件名检索，而非推断为跨树位置问题
- 精确搜索本已命中主树但内容陈旧或版本不符：这是时效问题（核对 mtime/哈希/回执），不是位置问题
- 仓库中多棵 worktree 目录共享同一身份词（如同前缀多个功能树）：token 匹配欠定，需回退到 id→worktree 注册表绑定或逐树 status
- 产物属于自己本批新产出且尚未搜索过：应直接预判未提交、跳过索引搜索走文件系统清单（已有方法覆盖），而不是搜完再推断
