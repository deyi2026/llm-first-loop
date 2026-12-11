---
method_id: declared-path-blob-hash-verify-artifact-directly-not-via-index-19a7dc48e3ed
name: declared-path-blob-hash-verify-artifact-directly-not-via-index
description: 派工/指令点名权威文档或 artifact 的精确路径并附带内容身份（blob SHA/哈希/版本）时，第一未知量是『该路径文件是否存在且内容一致』，属文件系统核验，不是索引/目录发现问题。内容索引类工具只能看到已入库/已跟踪内容：对未跟踪文件必然 miss，回执『未命中（不伪造）』与磁盘上文件存在并不矛盾；git cat-file 报 could not get object info 是 blob 未入对象库的机械信号，应改用 git hash-object（no-write）对工作树文件计算 SHA 与声明值比对完成身份核验，随后直接按路径读目标章节正文。哈希不匹配即上报漂移，不采用本地副本。
aliases: 派工单给了路径为什么还搜不到, 设计文档索引 miss 但文件在, 未跟踪文件核对内容身份, 搜不到不等于不存在, 绕过对象库校验声明哈希, 权威文档按路径直读
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:0:76d06bd0a1b643630785
evidence_refs: learning:learn:6487b8864545
created_at: 2026-12-04T17:33:16.156852+08:00
updated_at: 2026-12-04T17:33:16.156852+08:00
---
## Trigger
派工/指令文本已点名权威 artifact 的精确文件路径并（常）附带内容身份（blob SHA/哈希/版本号），执行者却先按名称做内容索引检索（或计划用搜索/目录发现定位），且索引回执明示『未命中（不伪造）』。

## Discriminator
当时已知的两条事实：①指令本身含精确路径+blob SHA，未知量只是『该路径文件是否存在且内容一致』，是文件系统问题而非索引问题；②索引与 git 对象库只覆盖已入库/已跟踪内容——索引 miss 与『磁盘文件存在且哈希匹配』不矛盾，cat-file could not get object info 正是文件未跟踪的机械信号。

## Short path
- 把第一未知量定为：该精确路径文件是否存在、内容是否等于声明的 blob/hash（而不是『文档在哪』）
- 按路径直取：ls/find 确认存在；git hash-object（no-write）对工作树文件算 blob SHA 与声明值比对；cat-file 失败只说明 blob 未入对象库，改走 hash-object 旁路
- 身份匹配（且头部版本号一致）→ 立即按路径读目标章节正文，索引/目录层面发现停止
- 身份不匹配或文件缺失 → 原样上报派工方哈希漂移/缺件，不采用本地副本、不自行换替代文档

## Stop conditions
- hash-object 结果与声明 blob 一致且版本头相符：核验完成，转入正文阅读与实施
- 哈希不匹配、文件缺失或路径指向他物：停止本地采用，向派工方上报差异并等待裁决
- 文件已 tracked 且索引正常命中：直接消费命中结果，无需 hash-object 旁路

## Verification
- git hash-object <精确路径> 的输出等于派工声明的 blob SHA（no-write，不向对象库写任何东西）
- 文件头部声明的版本号（如 v1.2）与派工单一致
- cat-file 失败已被解释为未跟踪（ls-files --error-unmatch 报 pathspec 未匹配佐证），而非对象库损坏或浅克隆缺对象

## Counterexamples
- 指令只给主题/日期不给路径（『找最新的设计文档』）——此时内容索引/目录发现才是正确第一入口
- 文件已提交且被索引正常命中——搜索即得，hash-object 旁路多余
- 路径文件存在但哈希与声明不符——方法在验证步终止并上报，不得把本地副本当权威依据继续实施
- cat-file 失败但文件实为 tracked（对象库损坏/浅克隆缺对象）——需 fetch/修复对象库，不适用『未跟踪』解读
