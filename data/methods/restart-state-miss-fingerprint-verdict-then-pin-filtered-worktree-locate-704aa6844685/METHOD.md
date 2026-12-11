---
method_id: restart-state-miss-fingerprint-verdict-then-pin-filtered-worktree-locate-704aa6844685
name: restart-state-miss-fingerprint-verdict-then-pin-filtered-worktree-locate
description: 多worktree仓库中会话重启导致状态引用miss后，第一未知量不是『重跑什么』而是『当前cwd是不是我的lane工作树』。用一条只读指纹束（pwd、HEAD、tree、脏文件数、关键脚本sha）与既有已核pins逐项比对：全不匹配即判定当前目录是主仓/他人工作面，禁止在其上执行lane专属操作（gate、推送等）；随后把已知pin前缀或lane名token直接下推为worktree清单的过滤条件，一次查询取回精确路径（勿全量枚举后翻页扫描）；在显式workdir下复验pins无漂移并核对lane未被并入main，随即把路径+pins落盘防再丢，再产出绑定该显式路径的执行配方。
aliases: 换会话续跑先确认没跑错目录, 跑CI前确认没在别人的工作面动手, 并行开发目录太多找不到自己那条分支, HEAD和sha对不上是不是进错目录了, 任务状态丢了重开怎么接着干
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:1aea9a62-4f51-4206-bd31-71698aadd93b:163:b328578a7adc9a544dc8
evidence_refs: learning:learn:15b4211816d3
created_at: 2026-11-28T20:27:58.471738+08:00
updated_at: 2026-11-28T20:27:58.471738+08:00
---
## Trigger
会话重启/极简续跑时任务状态引用miss（跨会话不可恢复），仓库含多个worktree，且此前已核验过lane基准值（HEAD/tree/脚本sha等pins）尚在手中。

## Discriminator
当前cwd一次只读指纹束与既有pins的逐项比对结果：多项全不匹配⇒此处是外来工作面（如主仓根本地main、脏文件众多）；匹配⇒已在正确树。定位环节中，清单条目的HEAD前缀或lane名token是唯一定位键，可直接作过滤谓词而非靠翻页逐行找。

## Short path
- 状态miss后先跑一条只读指纹束命令（pwd; git rev-parse HEAD; rev-parse HEAD^{tree}; 脏计数; 关键脚本sha），不先执行任何lane专属动作
- 与既有pins逐项比对；全不匹配⇒判定当前cwd为外来工作面并记下其身份，禁止在此处跑gate/推送/写入
- 用pin前缀或lane名token对worktree清单做过滤查询（grep）一步取回精确路径，不做全量枚举加多轮翻页扫描
- 在定位到的显式workdir下复验HEAD/tree/脏计数/脚本sha与pins一致，并核对lane-merged状态以排除『lane自身已漂移』这一替代解释
- 复验通过后立即把精确路径+pins落盘为任务状态，随后所有交接与执行配方绑定该显式路径而非会话默认cwd

## Stop conditions
- 指纹束与pins一致且树干净：已在目标树，直接继续原任务，不做worktree定位
- 在显式路径下复验pins完全一致：身份确认完成，停止一切发现类动作
- lane已并入main或pins因合法rebase/合并失效：转入lane状态重建流程，不按『外来cwd』处理

## Verification
- 显式workdir下rev-parse得到的HEAD与tree和pins逐字符一致、脏文件数一致
- 关键脚本sha在该树下重算后与pin一致
- 最终发出的命令/配方中cd的目标是定位到的lane路径，而非会话默认cwd

## Counterexamples
- 没有任何先前已核pins（全新任务/首次进入仓库）：无比对基准，指纹不符不能推出『跑错目录』，须先建立事实
- 指纹束与pins一致：已在正确树上，此时去定位worktree反而是绕远
- 单worktree或无worktree的普通仓库：不存在cwd归属歧义，直接干活
- 目标条目既无pin前缀也无可过滤的名字token：全量列表是唯一途径，分页读取属正常取证而非摩擦
