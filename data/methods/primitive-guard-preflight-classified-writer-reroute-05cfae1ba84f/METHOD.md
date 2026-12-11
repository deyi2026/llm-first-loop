---
method_id: primitive-guard-preflight-classified-writer-reroute-05cfae1ba84f
name: primitive-guard-preflight-classified-writer-reroute
description: 候选补丁在某文件首次引入受管原语类别实例（如该文件此前零写原语，补丁新增 append open）时，把『仓库守卫/登记册是否枚举该原语类别』当作花昂贵全量门禁长跑前的必解未知量：先定向检索守卫实现与登记册（秒级 grep）。若登记册路径在候选 paths 之外、由另一活跃 lane 持有、按重叠规则不可改，则不登记、不跨 lane 硬改，改走既有已分类的等强或更强写入入口（O_NOFOLLOW/属主校验/flock/fsync 类），使 diff 回到零未登记原语且 lane 路径数不变；用点名守卫测试+被改文件单测定向验证后再进正式长跑，避免一红多吃掉一轮全量周期与一次复审。
aliases: 测试报未登记写入怎么修, 全量跑之前排查补丁新增的底层文件操作, 复用现成append入口代替裸写文件, 不能动别人名下基线文件时怎么过检, durability红但registry改不了
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:3991:06aef4c1551d1a06d953
evidence_refs: learning:learn:84e08b0e2dbc
created_at: 2026-12-05T17:32:54.303680+08:00
updated_at: 2026-12-05T17:32:54.303680+08:00
---
## Trigger
即将以一次昂贵全量门禁/长跑验证候选补丁，且 diff 在某文件首次引入受守卫原语类别的实例（此前该文件为零）。

## Discriminator
进长跑前已可见的事实是 diff 内容本身：此前零写原语的文件被补丁新增了 append 模式 open——『改动引入了新的受管原语类别实例』，这把『全量测试会判我什么』从一切可能缩到『原语类守卫/登记册』这一个定向检查点；失败后守卫消息又自描述点名未登记文件，配合『登记册由他人活跃 lane 持有』即可把修复空间收窄到改道而非登记。

## Short path
- 组补丁时标注 diff 新引入的原语类别实例（该文件此前为零）
- 定向 grep tests/guards 与守卫实现，确认是否有登记册枚举该原语类别（秒级，先于长跑）
- 登记册在 paths 外/他人 lane 持有 → 不登记：改选既有已分类写入入口承接该持久写，删除多余原语与无用 import
- 定向验证：重跑点名守卫测试与被改文件单测，确认零未登记原语
- 全绿后才进正式全量门禁一次通过；产物有变更只走窄复审

## Stop conditions
- 点名守卫测试与被改文件单测全绿、diff 无未登记原语 → 进入正式门禁
- 检索显示仓库无守卫枚举该原语类别 → 直接进正式门禁，无需改道
- 不存在保证强度足够的已分类入口可复用 → 停止，交登记册持有 lane 或用户协调，不硬改登记不绕守卫

## Verification
- 重跑点名守卫测试（如 durability write-candidates）与被改文件全量单测确认绿
- 确认改道后 lane paths 数不变、无夹带改动
- 如实披露复用入口 rationale 与新用途的差异（如 ledger rationale 未提 review 义务账本），不静默继承分类

## Counterexamples
- 登记册路径就在本候选 paths 内 → 直接补登记条目，绕道复用反而加间接层
- 复用入口语义不匹配或保证更弱（行格式/追加语义/并发安全不足）→ 不得硬套，须正规登记或与持有方协调
- 守卫红点名的是自身逻辑缺陷而非登记缺口 → 修逻辑，不改道绕守卫
- 仓库没有原语登记册机制 → 无需 preflight，按常规测试流程即可
