---
method_id: compose-receipt-declared-root-and-relpath-direct-read-not-default-search-dda243935918
name: compose-receipt-declared-root-and-relpath-direct-read-not-default-search
description: 权威回执（task-state/goal 快照、help/interop JSON、协调状态）常常已逐字给出工件的根目录与相对路径，甚至 sha256 与行数。此时对默认搜索范围跑 pattern 是宽枚举：默认搜索根通常排除 .worktrees/.cache 类目录，具名文件必然确定性无匹配——浪费一跳，还可能把范围性未命中误读成'不存在'。正确顺序：先拼接回执声明路径做定点读取，用回执身份校验；只有回执未具名或定点读取被证伪时才升级为显式包含该根的搜索。无匹配回执逐字回显 pattern 本身就是通道/范围证据。
aliases: 回执里已经写了路径还要再搜一遍吗, 搜索没命中但文件确实存在怎么办, 工作树目录默认搜索覆盖不到, 拼路径定点读取别宽搜, 交付文档的路径状态回执里就有
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:616:40b5d5ddc6d58d9672d9
evidence_refs: learning:learn:a98ab5ca33ae
created_at: 2026-12-05T00:29:27.071238+08:00
updated_at: 2026-12-05T00:29:27.071238+08:00
---
## Trigger
需要读取一个工件，而刚获得的权威回执（task-state/goal 快照、help/interop JSON、协调状态）已逐字给出其根目录与相对路径（常带 sha256/行数）；或者对这种回执已证存在的文件在默认搜索范围跑 pattern 得到确定性无匹配回执。

## Discriminator
同一份回执同时含工件根（如 worktree 路径）与交付物相对路径，可直接拼出绝对路径；且该根在默认搜索范围之外（.worktrees/.cache 类目录被排除）——无匹配只可能是范围/通道问题，不构成文件不存在的证据。这些路径在搜索动作之前就已可见（knowledge-at-time）。

## Short path
- 从最近权威回执提取根与相对路径，拼出绝对路径（解决未知量：目标工件在哪、身份是什么）
- 按拼接路径定点读取（解决未知量：内容与当前状态），跳过默认范围 pattern 搜索
- 用回执声明的 sha256/行数校验读取结果；不一致视为源已前进，改从最新回执或 git 重锚，不采信旧身份
- 仅当回执未具名路径、或定点读取 404 且确认无更新回执时，才升级为搜索，并把回执具名的根显式纳入搜索范围
- 带唯一 ID 的记录（如 pending/help JSON）同样按 ID 直读存储文件，不翻截断列表

## Stop conditions
- 定点读取成功且身份（sha/行数/关键段落）与回执一致，所需事实取得即停
- 定点读取证伪且确认路径过期：重新锚定到最新权威路径后即停，不展开宽搜

## Verification
- 读取结果与回执声明逐项一致（sha256、行数、所需段落确实在其中）
- 任何'不存在'结论必须先核对：无匹配回执逐字回显了 pattern，且目标根确不在默认搜索范围内

## Counterexamples
- 目标工件从未被任何回执或文档具名、位置真正未知——pattern/目录搜索才是正确首步
- 任务是发现未知集合（枚举所有符合某概念的文件），而非读取一件已具名工件
- 定点读出的内容与回执 sha 不符且没有更新回执：先重锚身份，不能默认旧路径内容仍是目标版本
