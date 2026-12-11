---
method_id: search-nomatch-on-attested-files-is-pattern-channel-evidence-direct-loca-b34f91d64a9c
name: search-nomatch-on-attested-files-is-pattern-channel-evidence-direct-locate
description: 当检索工具对任务文本已逐字具名、且早前回执可证存在于主 checkout 的目标文件，返回确定性否定（无匹配回执逐字回显所用 pattern）或同通道重试直接超时时，把否定归因于检索通道——pattern 含工具不支持的语法（如花括号交替 **/{a,b}.py）或索引在大树上过贵——而不是目标不存在。解析方式：从更早回执已可见的布局锚（scope 回执里的 src/<pkg>/<subsystem>/ 层级）出发，用一条有界直取命令（git ls-files / ls 该子目录）一次拿到全部具名文件；对原通道零重试、不为定位做宽 dump。与『无匹配=未提交位置（identity tokens 定位 worktree）』『新产文档用 FS listing』两分支互补：本卡针对已入库核心文件的语法/通道性失败。
aliases: 文件明明在库里却搜不到, 花括号通配符搜不出结果, search_files 超时, 回执说没找到是不是写法问题, 找指定文件别全库扫索引
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:339:a0c0cbe009e23e7d78b4
evidence_refs: learning:learn:16ce7a239d63
created_at: 2026-12-04T22:50:43.977931+08:00
updated_at: 2026-12-04T22:50:43.977931+08:00
---
## Trigger
任务文本已逐字具名目标文件（manifest.py/identity.py 等，记录与回执佐证其在主 checkout 存在），而结构化检索工具对其 glob/索引查询返回『无匹配』（回执回显所用 pattern），随后同通道重试挂起超时

## Discriminator
无匹配回执回显的 pattern 为 **/{manifest,identity,resolver,service_control}.py，而早前 scope 回执已显示 src/llm_loop/<subsystem>/<file>.py 布局、检索命中的经验卡亦引用 src/llm_loop 结构——单名文件必被 **/ 覆盖，否定只能是花括号语法/索引通道产物；该布局锚在首次检索前就已可见

## Short path
- 开局预检与参考检索照常做（上下文与先例未知量）
- 要定位任务具名文件时，先从更早回执提取布局锚（scope 回执已显示 src/<pkg>/<subsystem>/ 层级），不先对全树发 glob
- 用一条有界直取（git ls-files 或 ls 该子系统目录）解析全部具名文件位置；此时唯一未知量只是『落在哪个子目录』
- 命中即转入读文件/影响分析；对原检索通道零重试，不为定位目的做宽 dump
- 若直取证实目标不存在，否定转真实存在性问题，才扩面换关键词/语法

## Stop conditions
- 一次有界直取已列出全部具名目标文件路径，定位未知量闭合
- 直取确认主 checkout 无此文件 → 存在性存疑，转检索扩面或未提交工作树分支

## Verification
- 用支持标准 glob 的通道（git ls-files/ls）确认具名文件存在，证明先前无匹配是 pattern 语法产物
- 直取路径与早前回执的布局锚一致（如 src/llm_loop/runtime/ 子目录）
- 切换通道后 0 次同索引重试、0 次定位超时

## Counterexamples
- 目标存在性本身未定（任务未具名、记录无引用）：无匹配是真实存在性证据，应换关键词扩面，不得直取
- 目标是对端未提交/未入库产物：无匹配是位置证据，按 goal identity tokens 定位 worktree，不在主 checkout 里 ls
- pattern 为工具确定支持的标准语法且目标可能不在该根：无匹配可能真实，先核存在性再归因通道
