---
method_id: merge-landing-from-refs-terminal-recheck-only-on-pointer-move-7a141910bd0f
name: merge-landing-from-refs-terminal-recheck-only-on-pointer-move
description: 受管交付交接常以『某具名提交是否已并入 main』决定走哪个分支。该落定判定不靠检索叙事/证据流，而是在权威面上本地计算：读 main/origin 指针对比已知 base，对提交做 contains/祖先判断，并与队列实况 main_head 等第二权威面互证以排除本地 refs 陈旧。两个独立权威面一致判『未落定』即终局——证据库搜不到合并进度不构成新信息，也不翻转判定；此后唯一重查触发是指针本身前进且祖先命中。落定后才转入落定后分支，且先重算落定文件 sha 与计划钉住值一致再动手；未落定期间只做只读准备，不提前建候选、不合并、不抢跑门禁。
aliases: 怎么判断提交合没合进main, main指针没动就是没合并, 合并进度别靠搜记录确认, 等真正合并后再建候选, 没合并就只准备不抢跑
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:1689:efae36e312cff58695d6
evidence_refs: learning:learn:315bc4654c7a
created_at: 2026-12-05T17:55:21.503020+08:00
updated_at: 2026-12-05T17:55:21.503020+08:00
---
## Trigger
计划/交接含『若 X 已合并则…否则只准备』类条件分支，X 是本地克隆中可具名的提交，需当场裁决走哪个分支且不得抢跑落定后动作（建候选/合并/跑门禁）。

## Discriminator
在手 refs 事实当时已终局回答落定未知量：main 与 origin/main 仍等于已知 base、branch --contains 仅命中 feature 分支（该提交 parent 即 base）、共享队列实况 main_head 与本地指针一致——两个独立权威面互证『未落定』；叙事性 evidence 检索对该判定无权威性，搜不到不改变结论。

## Short path
- 读 main/origin 指针与已知 base 对比；必要时一次 fetch 或用队列实况 main_head 互证，排除本地 refs 陈旧
- 对具名提交做 branch --contains / 祖先判断
- 未落定 ⇒ 只执行准备分支：只读核对、落盘对齐计划；把『main 指针前进且 contains 命中』设为唯一重查触发
- 已落定 ⇒ 先重算落定文件 sha 与计划钉住的值一致，再进入落定后分支
- 回执只记指针事实，如实写『不断言合并进度』，不为进度补发检索

## Stop conditions
- 两个独立权威面一致判『未落定』⇒ 判定终局，进入准备分支，期间不再发任何叙事/证据检索
- 指针前进且祖先判断命中 main ⇒ 判定翻转，转落定后分支（先核对落定内容 sha）
- 本地 refs 无法与第二权威面互证（可能陈旧）⇒ 先 fetch/ls-remote 再判，不基于可能陈旧的图下结论

## Verification
- 判定可复算：由 refs/祖先命令的输出直接导出，不引用任何叙事性检索结果
- 至少两个独立权威面（本地 refs 与队列/远端 main_head）一致
- 落定后分支启动前，重算落定文件 sha == 计划钉住的值，否则停手报告

## Counterexamples
- 未知量是『何时/由谁/经何凭证落定』等审计叙事问题 ⇒ 证据/收据检索才是正确权威面，本方法不适用
- 提交不在本地克隆或属外部系统记录 ⇒ git 对象图无法回答，应改用该系统的专用查询工具
- 要判断的是 lane 排队/审批进度而非落定状态 ⇒ 用队列专用查询；即便查不到条目也不翻转『未落定』的指针判定
- 本地长时间未 fetch 且无第二权威面可互证 ⇒ 指针事实不可信，先同步远端再裁决，不能直接判『未落定』
