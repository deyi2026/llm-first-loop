---
method_id: gate-miss-on-asserted-frozen-artifact-read-sync-receipt-for-recorded-pat-70a4dce2de4f
name: gate-miss-on-asserted-frozen-artifact-read-sync-receipt-for-recorded-path
description: 任务书断言某冻结标记产物已『落盘并独立核对』（附精确 SHA、点名同步回执 DONE），而门禁检查在假设路径返回 No such file 时：矛盾定位在路径/命名假设上，而非冻结状态——既不判 no-go 终止，也不全盘枚举。下一跳是该写操作自己的回执（同一输出通常已列出其路径），其落盘路径记录字段给出真实位置；冻结清单常以『根路径直接拼接 marker』的兄弟文件形式存在（<root>.<marker>.manifest.json），对根内做 glob 结构性不命中。在回执路径上核对 SHA 与任务书逐字一致后即门禁通过、放行构建；回执缺失或 SHA 不符才升级为真正的交接异常。
aliases: 说已落盘却查不到的清单, 门禁缺文件先读同步回执, 冻结清单落在根目录旁边, 回执里记录的真实落盘路径, 缺文件不等于没冻结
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:1736:731c628430998d9baa6c
evidence_refs: learning:learn:c44b84da3b44
created_at: 2026-12-05T12:11:07.542468+08:00
updated_at: 2026-12-05T12:11:07.542468+08:00
---
## Trigger
门禁/预检对任务书声称『已落盘并独立核对』的冻结标记产物（.manifest/marker/回执类文件）做存在性检查，返回 No such file，而同一任务书已给出精确 SHA 并点名同步回执 DONE——『权威断言存在』与『检查路径缺失』直接矛盾。

## Discriminator
任务书里的独立核对断言（精确 SHA＋『已真实落盘并独立核对』＋回执 DONE）当时已把缺失空间从『是否冻结』缩到『假设路径/命名约定是否正确』；且同一命令输出已列出该写操作回执的路径（scratch 中的 b18_sync_receipt.json），其落盘路径记录字段（source_manifest.path）直接给出真实位置：清单写为组合根的兄弟文件而非根内成员。

## Short path
- 执行门禁检查；清单在假设位置缺失时，先把未知量定为『真实落盘位置在哪』，而不是『是否冻结』
- 不判 no-go、不发起宽 find：定位任务书点名且同一输出已列出的同步回执
- 读回执的落盘路径记录字段，得到真实清单路径（兄弟文件）
- 在该路径核对 SHA 是否逐字等于任务书给出的值
- 全部一致 ⇒ 门禁通过、放行构建；不一致或回执不可读才升级为真 gate 异常

## Stop conditions
- 回执记录路径上的清单 SHA 与任务书一致 → 门禁通过，停止定位，直接进入构建
- 回执缺失/不可读，或其记录路径上仍缺失且 SHA 不符 → 判定真正的交接异常，按上游未落地处理

## Verification
- shasum 兄弟路径上的清单与 fulltree，逐字比对任务书给出的两个 SHA
- fulltree 关键字段（aggregate、dirty、是否含 dist）与任务书一致后才放行构建

## Counterexamples
- 任务书只写『接到 X 之后才…』且无独立核对断言：miss 应按『X 未落地』的 no-go 分支处理，不找路径借口硬放行
- producer 回执本身不存在、也没被任何输出点名：此时才允许一次限定在点名目录内的有界 find，不扫全盘缓存
- 被检对象是无写回执的运行时产物（如 dist bundle）：位置应从消费端绑定/配置记录推导，producer 回执路径未必存在
- 假设位置直接命中文件：门禁已过，本方法不触发
