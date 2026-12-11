---
method_id: cross-lane-declared-sha-drift-forward-reconcile-freeze-gate-c22eba976df6
name: cross-lane-declared-sha-drift-forward-reconcile-freeze-gate
description: 多活动 lane 组合/收口中，集成另一会话声明的精确终态文件集（带 SHA 清单）时，发现磁盘字节与声明 SHA 不符、声明字节已不在盘，或源树已出现清单之外的更新版本：声明的 SHA 是对移动源的历史快照断言，不是可恢复的字节句柄。正确动作是向前对账而非向后打捞——一次 mtime/stat 确认声明后被重写，只在自己已有保全集内做有界旧字节查找；取在盘字节为新候选终态并做内容一致性验证；清单外的新增/更新文件一律不吸收进本次同步，逐条列 blob 交 owner 裁决；以 need=info/block 路由终态确认与冻结声明，回执逐字记录偏差证据（声明 SHA/实测 SHA/mtime）；候选保持未冻结，直至 owner 确认终态或补发字节。
aliases: 对方给的SHA和文件对不上, 同步时源文件又被改了, 旧版本字节找不回来, 等对方点头才能定稿, 别人没交付的新改动别顺手带走
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:2042:3e7ffc9b5042f8156140
evidence_refs: learning:learn:634295ab5917
created_at: 2026-12-05T20:48:29.037041+08:00
updated_at: 2026-12-05T20:48:29.037041+08:00
---
## Trigger
作为组合/同步唯一写者，集成另一活动 lane 声明的精确终态文件集（任务或协调给出确切 SHA），取文件时发现 hash 与声明不符、声明版本已不在磁盘，或源树出现超出声明清单的新 blob/更新文件

## Discriminator
同步时点即可观察的两个事实：①hash-object(磁盘文件)≠声明确切 SHA，且 mtime 显示该文件在声明之后被重写；②源树存在声明清单之外的新路径/新 blob（源树已越过声明终态）。两者把『旧字节去哪找/该同步哪个版本/能否冻结』的扩散空间直接缩成『向前对账+owner 确认+冻结门』，无需任何宽搜索

## Short path
- 逐文件 hash-object 比对声明 SHA：全部一致→按正常精确同步收口，方法到此为止
- 出现不符→不发起全盘/缓存/收件箱的旧字节狩猎：用一次 stat/mtime 确认文件在声明之后被改写（即声明过期，而非自己找错路径）
- 只在自己已持有的保全集（早前 patch/manifest/快照副本）内做一次有界查找；查无即认定声明字节不可复原，停止回溯
- 取当前在盘字节为新候选终态，用内容一致性验证证明可用（如按指定 fixture 字节绑定的用例通过）
- 声明清单之外的源树新增/更新文件一律排除在本次同步外，逐条记录其 blob SHA 供 owner/核对方裁决，绝不顺手吸收在途增量
- need=info/block 向 owner 路由：请其确认最终 SHA 或重发声明版本字节并声明冻结；回执偏差节逐字记录声明 SHA、实测 SHA、mtime 证据；候选 manifest 记实际入树字节并显式保持未冻结

## Stop conditions
- owner 确认最终 SHA 或补发声明版本字节→偏差消除，进入冻结路径
- 所有声明文件 hash 与磁盘一致→正常精确同步收口，不触发偏差流
- 源 lane 已无活动 owner 且保全集亦无旧字节→转明确 blocked，不得擅自把在盘字节当终态

## Verification
- staged manifest 逐文件 sha256 等于实际入树字节而非声明值，且 index==worktree 全一致
- 回执偏差披露含四元组：声明 SHA/实测 SHA/mtime 证据/『旧版本不可复原』结论，并附协调消息编号
- 候选显式标注未冻结与 pending 门清单（owner 终态确认、扫描、回归），冻结动作被这些门控住

## Counterexamples
- 声明字节就在自己早前保全的 patch/manifest/快照里，且任务要求声明版本→从保全恢复声明版，而不是取在盘新字节
- 磁盘 hash 与声明 SHA 完全一致→正常精确同步，不进入偏差/确认流
- 漂移文件是本会话自己改写的→本地修正即可，无需 owner 协调
- 源 lane 已关闭或已声明冻结、且缺文件→声明 SHA+保全物即权威，报 blocked 而非把当前字节当终态
