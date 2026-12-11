---
method_id: locate-named-system-file-via-source-path-literal-not-dir-probing-b0c8d396bd8b
name: locate-named-system-file-via-source-path-literal-not-dir-probing
description: 文件名已知、目录未知，且目标是由运行中系统自己管理的数据文件（账本/审计/协调状态）时，把它当"源码里已声明的路径常量"而不是"文件系统里的未知物"：对实现源码做一次字面文件名 grep，从拥有该概念的模块（lane/coordination/audit 工具）拿到 Path(dir)/"文件名" 声明；指向目录变量时只沿这一个指针确认解析处。范围受限的文件搜索返回无匹配只是索引范围边界（data/审计区通常不在工作区索引内），不是不存在证明，不要换 pattern 重试或逐目录猜名试探。
aliases: 账本文件到底放哪儿了, 数据目录里翻不到这个状态文件, 状态文件的实际存储位置怎么定, 搜索工具说没匹配还能去哪找, 代码里有没有写死这个路径, 协调账本怎么打开
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:3809:9adfb02e9b9c10d0824a
evidence_refs: learning:learn:6b9a647f8bc7
created_at: 2026-12-06T09:39:43.146566+08:00
updated_at: 2026-12-06T09:39:43.146566+08:00
---
## Trigger
需要读取/核对一个系统托管的账本/状态/审计文件；文件名已具名（来自记忆、指令或工具回执），所在目录未知；特别是已经吃过一次范围受限搜索的"无匹配"之后。

## Discriminator
目标文件是程序托管状态而非用户工作区制品：记忆与协调回执曾按名引用它并给出条目计数（如"lanes.jsonl 共 282 条"），协调工具的输出本身就派生自它 ⇒ 它的路径必然是实现源码中声明过的常量，一次 grep 文件名即可定位（本集 lane.py/goal_coordination.py 等多处声明 audit_dir/lanes.jsonl）；search_files 无匹配仅说明索引不含数据/审计区。该判别事实在进入目录枚举前已可得。

## Short path
- 先明确当前唯一未知量是路径（文件名已在手），不是"有没有这个文件"
- 对实现源码做一次字面文件名 grep，优先读拥有该概念的模块（introspection/tools/coordination/audit 相关）
- 声明行给出目录变量（如 audit_dir）时，只沿这一个指针到配置/入口确认解析处，不做目录枚举
- 打开文件，核对指令中具名条目在场、行数量级与记忆中的计数一致
- 发现阶段关闭，转入任务本身的分析（重叠计算/blob 对比/交接），不再产生定位类动作

## Stop conditions
- 源码声明了路径且文件成功打开、具名条目在场 => 不再做任何定位动作
- >=2 处独立模块引用同一目录变量 => 视为路径已钉死
- 发现路径为运行时拼装而非字面量 => 只读该拼装点/配置一次，仍不枚举目录

## Verification
- 路径来自带模块/行号的声明行，而非目录猜测（本集反例：data/coordination? data/governance? 两个猜名探测落空）
- 文件实际可读且与已知事实交叉验证：指令中具名的实体（lane-f9e304cf 等）在行中、条目数与记忆记录量级一致

## Counterexamples
- 目标是文档/设计文档/抓取页等用户工作区制品：源码不会声明其路径，应走文档索引或文件名/provenance 搜索，不适用本卡
- 文件名本身未知、只有一个概念：第一未知量是 store 的寻址/命名方案，走既有 exact-path-only-discovery-resolve-store-naming-scheme 卡，不先 grep 假想文件名
- 路径由配置或环境变量在运行时拼装、源码无字面量：全库 grep 文件名会落空，应直接读拼装点/配置一次
- 文件是首次运行才创建的产物：先做存在性检查，而不是假设已存在去找声明
