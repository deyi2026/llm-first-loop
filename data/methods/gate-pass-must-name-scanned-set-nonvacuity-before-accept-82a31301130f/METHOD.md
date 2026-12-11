---
method_id: gate-pass-must-name-scanned-set-nonvacuity-before-accept-82a31301130f
name: gate-pass-must-name-scanned-set-nonvacuity-before-accept
description: 增量型闸扫描器（pre-commit/pre-push/CI 的 --staged/diff 类）的 exit 0 不等于『扫了你的文件』：待扫文件未跟踪或仅 git add -N（intent-to-add）时不进 git diff --cached，闸走『空集→直接退出 0』的平凡通过路径，回执无成功标记、零文件点名。消费 pass 前先核非空性：回执须带闸的显式成功行，且点名/计数的扫描集与预期文件集对得上；对不上即空集假通过，不算证据，改用完整 git add 让文件真正进入被扫增量后重跑，只有点名了预期集的那次回执算数。
aliases: 扫描器说通过但没说扫了哪几个文件, git add -N 后提交闸假通过, 过闸零命中但回执里一个文件名都没有, 怎么证明闸真的扫到了我的文件, 缺成功标记行的扫描通过别信
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:1939:77b595c2110e413b7cb4
evidence_refs: learning:learn:cb2c10f36a70
created_at: 2026-12-05T15:53:48.358837+08:00
updated_at: 2026-12-05T15:53:48.358837+08:00
---
## Trigger
准备接受安全/内容闸对一批文件的『通过/干净』结论，且闸按增量集扫描（staged diff、base..tip、范围派生），而待扫文件可能未跟踪、仅 intent-to-add（git add -N）或以其他方式不落入被扫集合时

## Discriminator
回执本身即可即时判平凡通过：闸的真实通过回执带显式成功标记并点名/计数被扫集（如『✅ 通过（7 个文件无敏感内容）』），而空集路径的 exit 0 没有成功行、零文件点名；且任务书从一开始就点名了待扫文件集，任何通过都应能与该集合对账——这一对账在看到回执那一刻就可用，不需事后知识

## Short path
- 读闸的权威规则面并完成改写（规则面与占位形态由既有方法覆盖，此处不展开）
- 入集用完整 git add 而非 add -N；顺带修正互相引用的失真指纹，最终待扫集合可能因此变大，对账以最终集合为准
- 跑闸后先对账再接受：回执含显式成功标记，且点名/计数的文件集与预期一致
- 回执无成功行或零点名 → 判空集假通过，更换入集形态重跑，期间不作任何『已通过』断言
- 对账通过后复位索引、冻结指纹、交付回执

## Stop conditions
- 通过回执点名/计数了与预期一致的完整扫描集并带显式成功标记 → 接受并停止
- 闸报真实命中清单 → 转入按规则面处置的修复路径，本方法不再适用

## Verification
- 回执含闸的显式成功标记行，且被扫文件计数/清单与独立集合探针（如 git diff --cached --name-only）一致，覆盖任务点名的每个文件
- 对回执缺省点名的实现，可用一次已知脏样本（故意含一条必命中串）做阴性对照，证明闸确实在扫当前集合后再跑真实集

## Counterexamples
- 闸以显式路径参数或全树/全范围模式扫描：被扫集合由参数本身保证，不存在空集平凡通过，无需换入集形态
- 文件本就是已跟踪的正常 git add 增量且回执已点名它们 → 通过即非平凡，直接接受
- 回执已给出真实命中清单 → 正处于处置模式，不存在待消费的假通过
