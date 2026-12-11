---
method_id: pointerless-named-receipts-resolve-via-remote-gate-rollup-not-archaeolog-c4cf14e86af8
name: pointerless-named-receipts-resolve-via-remote-gate-rollup-not-archaeology
description: 授权收口/验收核对任务的合同会点名一批证据项：多数带精确指针（路径+SHA256、PR号+merge SHA、部署SHA+generation），少数只有名称无指针（如 R9、独审回执）。先一次性做完所有有指针项的具名读取并比对指纹；无指针回执项先判断其证明的门禁是否已有合并后远端权威等价物（同一 PR 的 required checks rollup 覆盖门禁类回执），有则一次读取即回答、不再找本地回执副本；确无等价物的，用合并提交树内声明文件取一次自述证据并如实降级，或保留 active 列缺项。禁止为同一未知量在 docs检索/全树文件搜索/目录枚举/账本间做措辞变换式考古。
aliases: 回执找不到怎么收口, 证据只给了名字没给地址, 拿远端检查结果顶本地记录, 换关键词反复搜证据是白费, 审查回执没有文件路径
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3392:7bc2e9093f73a959e456
evidence_refs: learning:learn:23c906b4aaa5
created_at: 2026-12-01T10:47:51.945607+08:00
updated_at: 2026-12-01T10:47:51.945607+08:00
---
## Trigger
授权收口或验收核对类任务：合同点名多项证据（报告/PR/部署/审查回执），其中部分项带精确指针（路径+SHA、PR号），部分项仅具名无指针（如流程性验收回执），并给出 complete/active 的判据。

## Discriminator
逐项二分：①有指针项=合同已给可一次具名读取的地址+指纹；②无指针回执项=开工时即可从合同文本判断其证明的门禁是否有合并后远端等价物（merged PR 的 statusCheckRollup 含同名门禁检查）。这一区分不需要任何搜索即可得出，并把未知量从『回执文件在哪』改写为『远端 rollup 是否已覆盖』——回执只是该门禁的本地快照，合并后远端结果才是同一事实的终态权威。

## Short path
- 先读 get_goal 取版本/归属/checkpoint（checkpoint 文本常自带已确立 provenance 链）
- 对所有有指针项各做一次具名读取+指纹比对（ls+sha256、read_file 报告、gh pr view、service_control），优先清空这批保证一击命中的项
- 无指针项查同一次 PR rollup 是否已覆盖其门禁语义；覆盖即视为已回答，不再搜索本地回执副本
- 仍无等价物的项：读合并提交树内声明/清单文件一次作自述证据并如实降级标注；若合同要求原始回执本身，保留 active 列缺项
- checkpoint_goal + update_goal（expected_version=刚读到值）+ evidence_refs 只引本轮回执，结论带边界段

## Stop conditions
- 所有有指针项与合同字面值一致（SHA/mergeCommit/generation 逐字相等），无指针项已由等价物回答或已如实降级 → 停止发现，写收口
- 任一指针项指纹不符或 PR checks 非成功 → 不写收口，报告差异或保留 active
- 对无指针项的定位尝试超过一次 keyed 动作仍无果 → 停止，按缺项处理，不再换措辞重扫

## Verification
- 每个合同指针项恰好一次具名读取，结果与合同给定值逐字相等
- evidence_refs 全部为本 run 工具回执；prior-session 的 freshness=unverified 账本散文不作为验证依据
- 结论显式分栏：已验证项/降级项/未触碰项（不越权其他 goal、无写操作）

## Counterexamples
- 回执证明的门禁在远端不存在等价物（外部独立审查、人工渗透测试）：PR checks 不能替代，只能树内声明+降级或 active+缺项
- 合同把『重新水合原回执』本身列为验收项：定位该回执就是正 unknown，允许一次 keyed 查找（用引用中最独特路径组件），但仍限单次
- 被审内容的 frozen_head 与 merge head 不一致时，merge PR 的 checks 不能代表对原 head 的审查结论
- 指针校验失败（报告 SHA 不符、checks pending）：先报异常，禁止进入收口写
