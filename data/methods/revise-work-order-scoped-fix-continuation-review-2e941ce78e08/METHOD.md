---
method_id: revise-work-order-scoped-fix-continuation-review-2e941ce78e08
name: revise-work-order-scoped-fix-continuation-review
description: 独立审查对冻结候选返回REVISE且理由为工件侧点名缺陷时，回执findings就是工作单：只修点名真实缺陷、不扩功能不夹带；每次修复先在修复后代码上实跑既有确定性回归，红即收敛修复再送审；重冻结后以continuation绑定previous_child_id/incremental_delta增量重交，不全量重审；终态PASS的结论口径由回执实际证据决定——回执只有verdict+candidate SHA而无逐条复验证据时，只可称'复审PASS、SHA一致'，不得宣称逐条findings已复验。
aliases: 审查打回后怎么修怎么重交, REVISE修复后增量复审, 增量续审保留已有findings, 复审通过后能宣称什么, 只修审查点名缺陷不扩scope
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:3689:ffad60540993a1458564
evidence_refs: learning:learn:3223e27f7833
created_at: 2026-12-05T15:31:32.103749+08:00
updated_at: 2026-12-05T15:31:32.103749+08:00
---
## Trigger
材料冻结式独立审查对已冻结候选返回REVISE，理由为工件侧真实缺陷（P0/P1/P2逐条点名且落在冻结paths内）；修复必然改变候选SHA，需要决定修复方式与重交路径。

## Discriminator
送审前已在手的事实足以定路径：①回执逐条点名缺陷⇒按工单修，无需重新发现；②若理由只是输出格式合同自相矛盾而child内容已PASS⇒属闸缺陷，走零改动重跑而非修复；③本地确定性套件既存，可在换SHA前判定修复是否引入回归；④闸支持continuation（previous_child_id/incremental_delta/previous_findings_retained）⇒增量重交优于全量重审；⑤终态回执是否携带逐条复验证据（findings计数/报告产物）决定PASS可声称的口径。

## Short path
- 解析REVISE回执：先裁决理由侧别（工件缺陷 vs 闸格式合同矛盾），并核对findings是否全部落在冻结paths内
- 只修点名真实缺陷；不扩功能、不在窄scope内夹带scope外修改；推迟项如实记录
- 修复后代码上实跑既有回归/ruff：红则收敛修复（如改独立索引替代末行覆盖、收窄重派判据）后再冻结
- 重冻结并机械导出paths清单，以continuation绑定previous_child_id/incremental_delta重交
- status核验终态：qualification、artifact_reviewed、candidate_sha256回显与提交一致、scope requested==effective
- 按回执实际证据写结论口径；缺逐条复验证据时如实披露该边界而非扩大宣称

## Stop conditions
- qualification=PASS且artifact_reviewed=true且candidate_sha256与提交一致——复审闭环
- 回执仅有verdict+SHA、无逐条复验证据：结论降级为'复审PASS、SHA一致'并披露，不宣称逐条findings已复验
- 理由实为格式合同矛盾（child内容已PASS）：停止修复路径，改走零改动重跑
- findings指向冻结scope外或修复需功能扩张：停止，转用户裁决

## Verification
- history复核historical_verdict与candidate SHA回显一致
- 回归/ruff在修复后（新候选）代码上实测通过，而非旧冻结上
- 自查回归必须由测试实测复现并修复，不靠推理宣称已修
- scope对账requested==effective且paths_ignored=false

## Counterexamples
- REVISE理由只是闸输出格式合同自相矛盾且child内容结论已PASS：此时修复反而作废已PASS工件，应零改动原样重跑
- 本地确定性套件在修复后代码上红：先止损收敛，不带回归送审（该轮注定返工）
- findings指向冻结scope外文件：需先裁决scope扩张，不得顺手在窄scope审查内夹带修改
- 闸拒绝原因是无delta/材料为空：属门设计拒绝而非REVISE，不进本循环
