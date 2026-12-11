---
method_id: verify-full-replace-cas-set-semantics-from-typed-ledger-latest-line-246986445b65
name: verify-full-replace-cas-set-semantics-from-typed-ledger-latest-line
description: 对带 CAS 合同的受管实体做全量替换型集合更新（如整表替换 paths）后，回执只证明转换发生（版本递增、状态变更、head 未动），不含任何集合成员信息；用户验收若含集合语义（旧条目全保留、新增精确在册、无重复），唯一权威面是该子系统类型账本中该实体的最新版本行——即构造入参时刚读过的那份文件，位置必然已知。做一次有界读（tail 末尾几行）加机械检查（计数=旧+新、新增在册、无重复、base/head 未变）即可裁决。不做全仓 search_files 定位账本（超时且被 .git 备份/fixture 淹没）；解析用 -c 内联或落盘脚本，管道直连解释器会被灾难守卫硬阻断。证据保留性由 base/head 未变推出，不逐一重读证据文件。
aliases: CAS 写完怎么确认没丢数据, 全量替换后对账, 回执说更新了但不放心, 扩 scope 后核对落地, 受管写入后验证旧条目还在, lane 改完 paths 怎么复查
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:4209:cc979e0aacd19217c851
evidence_refs: learning:learn:7258b1aa4178
created_at: 2026-12-02T19:56:12.849207+08:00
updated_at: 2026-12-02T19:56:12.849207+08:00
---
## Trigger
带 expected_version CAS 合同的受管实体刚完成一次全量替换型更新（如整表替换 paths），工具回执只有『已更新＋新版本/状态』，而用户验收条件是集合语义：原集合全保留、新增条目精确在册、无重复。

## Discriminator
回执本身不含集合成员信息，证明不了『旧的没丢』；集合现态的唯一权威面是同一子系统类型账本里该实体的最新版本行——这份文件在本回合构造全量替换入参时刚被读过，其位置在进入验证前必然已知，重新发现它属于纯浪费动作。

## Short path
- 先执行 CAS 更新拿回执（version/status/head），确立『转换已发生』的第一证据。
- 把剩余未知量收窄为一个：集合语义是否成立。直接对已知位置的类型账本做有界读（tail 末尾几行取每实体最新行），绝不发起全仓 search_files。
- 对目标实体最新版本行做机械检查：version 与回执一致、paths 计数=旧集合+新增数、新增条目在册、dups=False、base/head 未变；解析用 -c 内联或先落盘脚本再执行，不走管道直连解释器。
- 把回执与账本对账结果一并报告；『现场/证据未被覆盖』的断言由 base/head 未变这一账本事实支撑，不逐个重读证据文件。
- 全部检查通过即停止；发现任何与回执矛盾之处，原样上报矛盾值，不自行重写。

## Stop conditions
- 账本最新行 version/status 与回执一致，且计数=旧+新、新增在册、无重复三项全过 → 报告并停止。
- 回执本身已回显完整新状态（含完整集合内容）→ 回执即足够，不读账本。
- 账本最新行与回执矛盾（版本不符/路径数不符/字段丢失）→ 停一切写操作，上报精确矛盾值。

## Verification
- 机械解析三项与用户验收逐项对账：计数=旧集合+新增数、新增条目在册、无重复。
- 账本最新行的 version/status/head 与 CAS 回执完全一致。
- base/head 字段未变，以支撑『候选与证据现场未被动过』的结论。

## Counterexamples
- 回执已回显完整新状态（含完整路径列表）→ 『回执缺集合信息』这一判别前提不成立，回执即足够。
- 更新是增量/追加型而非全量替换 → 旧集合无被覆盖风险，集合对账属过度动作。
- store 不是按实体版本化的 jsonl 文件（纯内存态或专用查询工具）→ 权威面是该工具的状态查询接口，不要去找账本文件。
- 验收只要求『返回回执』、不含保留/新增语义 → 回执即终态，任何额外读都是 post-sufficiency 动作。
