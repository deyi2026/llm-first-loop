---
method_id: resolve-lane-worktree-by-declared-hash-identity-not-name-or-title-anchor-3f09d0ac6591
name: resolve-lane-worktree-by-declared-hash-identity-not-name-or-title-anchor
description: 接续受管候选而仓库有多个相似命名 worktree 时，交接正文通常已声明目标 lane 的密码学身份（base SHA、staged tree、diff 摘要、逐路径 digest）。身份才是定位键：一次按 HEAD/base 哈希过滤的定向枚举即可唯一解析目录，再实测 tree/diff 与声明逐项比对确认零漂移，之后才开始实质操作。目录名相似度不是身份；交接标题/会话 ID 内嵌的哈希可能属于旧候选，以正文声明的 lane 身份为准。按名字进入失败后不应立即换一个名字再猜，也不做无过滤全量枚举，否则会把旧树的 MISSING/异 digest 误读为目标态。
aliases: 接续任务先进错了工作树, 交接ID里嵌的哈希是旧的, 好几个worktree不知道进哪个, 用base提交哈希找分支树, staged内容和交接单不一致
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:1475:0547ef3e1a56b360f4cf
evidence_refs: learning:learn:d75994af3358
created_at: 2026-12-03T15:19:43.692895+08:00
updated_at: 2026-12-03T15:19:43.692895+08:00
---
## Trigger
接续/接力受管任务，交接正文已声明目标 lane 的哈希身份（base SHA / staged tree / diff 摘要 / 路径 digest）但未给出目录路径，或交接标题内嵌哈希对应旧候选；仓库中存在多个相似命名的 worktree。

## Discriminator
动作前已可见：交接正文声明的身份键与目录名无关——实测 HEAD/tree/diff 与声明值不符的 worktree 一律不是目标，哪怕它名字最像、或标题哈希指向它；用声明哈希做一次键控枚举即可唯一解析出目标目录。

## Short path
- 先从交接正文提取声明身份：base SHA、staged tree、diff 摘要、逐路径 digest
- 以身份键做一次定向解析（如按 HEAD/base 哈希过滤 worktree 列表）得到唯一目录；不按目录名或标题内嵌哈希进入
- 在该目录实测 staged tree/diff/路径 digest，与声明逐项比对确认零漂移
- 标题哈希与正文 lane 身份冲突时以正文为准；比对一致后才执行实质步骤（复跑失败用例、启动门禁等）
- 比对不一致时停止操作，将漂移/缺失作为阻塞上报，而非回退到名字最近的目录

## Stop conditions
- 实测身份与交接声明逐项一致：定位完成，停止一切定位类动作，进入实质核验
- 无任何 worktree 匹配声明身份：不猜名字、不回退最近似目录，作为候选漂移/缺失阻塞上报

## Verification
- 实测 staged tree 与 diff 摘要等于交接声明值，且声明路径全部在位、digest 一致（零漂移）
- 定位只消耗一次哈希键控枚举；未出现按名字猜测失败后再猜、或无过滤全量枚举

## Counterexamples
- 交接只给分支/目录名、无任何哈希身份：名字是唯一可用键，但仍需 world 侧（HEAD/branch）实测佐证，不能假设
- 单 worktree 或全新 checkout、只存在一个树：直接读取即可，哈希定位无增益
- 查看已部署服务的运行代码应走部署回执的 code_root 锚点（另一方法覆盖），不适用本卡的 lane 身份匹配
- 声明的身份本身已过期（候选在交接后被合法更新）：身份不匹配是需要与 owner/账本对账的信息，不是静默换树的许可
