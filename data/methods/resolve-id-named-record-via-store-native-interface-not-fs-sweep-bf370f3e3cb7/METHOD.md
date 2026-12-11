---
method_id: resolve-id-named-record-via-store-native-interface-not-fs-sweep-bf370f3e3cb7
name: resolve-id-named-record-via-store-native-interface-not-fs-sweep
description: 记录已被 id 精确命名、且持有它的协调 store（help 收件箱/lane/action 账本）在自己回执中以 id 为键列出条目、指令又点名了 id 寻址的正式操作（如 resolve help）时，直接用该 store 的原生 id 接口完成读取与办结。此时对该 id 做 filename-glob search_files、全仓库 find、整箱重读是层错误：store 根常在仓库之外（.cache、/var/tmp 等系统管理路径），文件名也未必含短 id，文件系统扫描结构性命中不了，只会把候选空间从'一个 id 调用'扩散成'全盘枚举'。同理，owning 回执已逐字枚举的文件路径直接用于下一步校验/操作，不按另一棵树的布局重构。只有当接口被证明无法按 id 寻址时，才降级为从工具声明/拥有该概念的模块给出的存储根定点读取。
aliases: 交接消息按单号直接办理, 信箱有按号查询就别满盘翻文件, 已知编号走系统自带查询, 别拿文件名通配去搜消息号, 协调记录定点读取不扫仓库
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:3976:8ef7ef04100aec4a2e15
evidence_refs: learning:learn:86d29d1f976c
created_at: 2026-12-06T12:16:14.348959+08:00
updated_at: 2026-12-06T12:16:14.348959+08:00
---
## Trigger
下一步要读取或办结一条已被 id 精确命名的协调记录（交接/help/lane/action 回执），且已可见：指令点名了对该 id 的正式操作、store 回执以 id 为键列条目——却准备对该 id 做 filename-glob search_files / 全仓库 find / 整箱重读等文件系统级发现

## Discriminator
进入任何发现动作前已有两条当时事实：①任务指令本身点名 id 寻址的正式操作（如 resolve help），说明办结不需要文件路径；②持有该记录的 store 在自己回执中按 id 索引条目，说明 id 是该 store 的索引键而非文件名——文件系统扫描对这个层结构性无效

## Short path
- 核对指令与首次 store 回执：确认 id 是该 store 的索引键、正式读取/办结动作按 id 寻址
- 直接调用 store 原生接口对该 id 读取并办结；未知量只是'该记录是否可办结'，一个调用即可裁决
- 记录涉及的文件校验直接使用 owning 回执逐字给出的仓库相对路径（如在源工作树对枚举出的四个文件实测 sha256），不按其他树的目录布局重构路径
- 摘要与指令声明逐字一致后，立即进入后续授权动作（增量纳入、lane 登记、审查派发），发现阶段终止

## Stop conditions
- store 回执确认该 id 已读取/办结（状态离开 pending）
- 全部声明的 sha256 与 owning 回执路径上的实测摘要逐字相等

## Verification
- read/resolve 回执回显的 id 与指令给出的 id 逐字一致
- 随后的收件箱回执中该 id 不再以 pending 状态出现
- 每个文件的实测 sha256 与交接声明的摘要逐字相等

## Counterexamples
- id 本身是某文件的内容指纹（sha256），目标是找出候选树中哪个文件匹配——它不是 store 索引键；正确做法是对已知路径的候选文件实测摘要（同样不做全盘扫描）
- store 接口被证明无法按 id 寻址（列表截断且无过滤/按 id 读取），而任务必需记录全文——此时从工具声明或拥有该概念的模块给出的存储根定点读取，而不是全仓库 search_files
- 目标是仓库内普通源码文件，没有任何 store 接口持有它——常规代码发现适用，本方法不构成约束
