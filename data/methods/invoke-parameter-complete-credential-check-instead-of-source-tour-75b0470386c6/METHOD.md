---
method_id: invoke-parameter-complete-credential-check-instead-of-source-tour-75b0470386c6
name: invoke-parameter-complete-credential-check-instead-of-source-tour
description: 受管/门控系统中核验本会话正式授权（lease/lane/claim 与工作树、CAS 的绑定）时，若权威判定函数的签名与全部入参值均已逐字出现在在先回执里，剩余未知量就只是一次确定性调用的输出：直接以回执参数对该函数做一次只读调用（以权威生产制品为准），把输出字段与 claim/lane 回执逐字交叉核对后立即停止核验。禁止在参数已齐后继续重搜定义、关键词扫源码、读邻接函数或无关配置——这些只扩散搜索面，不缩小二元未知量。仅当某入参缺回执来源、调用报错点名缺项、或目标模块与生产制品不一致时，才补一次定点读取或先裁定权威制品。
aliases: 参数都齐了直接跑一次核验函数, 核授权别绕着源码打转, 回执里已有入参就别再搜代码, 租约绑定一步调用确认, 凭据校验别做关键词漫游
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:69f14b03-0970-4278-b42b-5fe214902c75:181:60b7c74dd64aabfeae20
evidence_refs: learning:learn:56517a66b233
created_at: 2026-12-07T14:51:22.078776+08:00
updated_at: 2026-12-07T14:51:22.078776+08:00
---
## Trigger
需要在受管/门控系统中确认本会话是否持有有效正式授权（lease/lane/claim 与工作树/CAS 绑定），且该判定的权威函数签名与全部入参值已逐字出现在此前回执中。

## Discriminator
参数完备点：判定函数的每一条入参都能指到某条在先回执的逐字值（goal/claim 收据给 session id、工作树探针给 workspace 路径与 HEAD、结构摘要给准确签名），未知量已收缩为'这次确定性调用返回什么凭据'。此刻再做定义重搜、关键词扫源码、邻接模块或无关配置阅读都无法进一步缩小它——本集在签名到手后又花了 4 次发现类调用（重搜定义行、authority_root 内容扫描、读 .gitignore、读邻接函数）才执行那一锤调用。

## Short path
- 按指令走只读正式入口：goal→task→写侧审计→合并队列→claim，取回会话归属、task 状态、卡住槽位与恢复后的 claim 回执
- 一次工作树探针：git status/HEAD/可写目录，固定未提交候选清单与临时目录约束
- 从一次结构摘要（或单次精确标识符搜索）拿到判定函数的准确签名后立即停止发现
- 用回执中的参数对权威生产制品执行一次只读调用，回答唯一剩余未知量：是否解析出可信凭据及其绑定字段
- 输出字段与 claim/lane 账本回执逐字交叉核对一致即结束授权核验，转入缺口定位

## Stop conditions
- 调用输出的 lane/goal/task/lease/revision/git_cas/session 与 claim 及 lane 账本回执逐字一致 → 授权核验完成，不再读授权相关源码
- 调用拒绝/报错且回执点名某个具体缺失或非法入参 → 只定点补该一项，不恢复宽浏览
- 发现目标模块在本工作树有未提交修改（可能与生产制品不一致）→ 先裁定以哪个制品为准再继续

## Verification
- 逐字段比对调用输出与在先回执：session/owner id 相等、git_cas 等于 git 探针的 HEAD、lane paths 等于 claim 的 expected_paths
- 从参数完备点到调用之间零次额外读取（无定义重搜、无关键词扫源码、无邻接/无关文件阅读）

## Counterexamples
- 判定函数有副作用（签发、写状态、强锁）或只能在其生产宿主内运行时，不能本地随意调用——改走正式只读入口或边界化阅读（本集沙箱只读、锁失败为 fail-open，调用才安全）
- 调用被模式级拒绝码（如 run 只读门禁）挡下，说明凭据层问题本地无法自解——转单一正式求助/交接，而非换法重试
- 某入参确实未知（如 authority_root 语义、data 目录位置）——先做一次定点读取拿到它；本方法只覆盖参数已齐的场景
- 未知量不是二元凭据绑定而是行为语义/设计约束（如某参数为何必须由可信装配方传入、workspace 如何绑定），此时邻接源码阅读才是正确下一步，不应套用本方法
