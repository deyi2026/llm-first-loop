---
method_id: deployed-artifact-gate-probe-with-pin-confirmation-2bc3cb48c2d2
name: deployed-artifact-gate-probe-with-pin-confirmation
description: 验收『重启/部署已生效』时按三层判据层层收窄：权威 status 回执裁运行面收敛；对回执点名的 release code_root 定点 grep 新旧阈值裁产物内容；最后把既有门禁探针重指到该 code_root 实测行为。内容 grep 只证明常量在场，不能证明守卫真按新值拦/放（旁路路径可能仍持旧上限），边界行为必须在部署根上以『应拦+应放』两侧用例确认。被 sed 重指过的探针，执行前必须先机械确认其目标根锚点行已指向 release 目录——否则会静默测到共享工作树得出假 PASS。结论按实测层级表述：进程内函数路径实测≠经运行服务入口的端到端。
aliases: 重启后改动到底跑没跑上新代码, 阈值放宽了实际拦不拦得住, 测试脚本指错目录会不会测错对象, 上线验收除了看内容还要看行为, 边界值一拦一放各测一遍, 别拿开发分支的测试当部署验证
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:699:0c0fca93522cd1f8d50a
evidence_refs: learning:learn:27d16ee21cd7
created_at: 2026-12-18T12:45:29.156348+08:00
updated_at: 2026-12-18T12:45:29.156348+08:00
---
## Trigger
上游声称『已完成重启/已生效』需要验收，且此前的阈值验证只在开发树或 lane 树上跑过；部署产物位于独立 release 目录（权威回执给出 code_root，与共享工作树不同路径）。

## Discriminator
探针脚本内显式的目标根锚点行（如 'ROOT = …'）可被机械 grep，与回执中的 code_root 逐字比对即可在执行前确认重指是否生效；『应拦』侧边界用例（超限 1 字符、未放宽的旧上限、短超时仍硬失败）是判定新值真正接管行为的证据面，仅凭常量在场或『放宽侧放行』不构成生效证明。

## Short path
- 读一次权威 status/部署回执：各服务 generation、terminal action、in_flight/barriers——裁『跑的是哪个 head』，不用 git 历史/队列扫荡重建同一结论。
- 只在回执点名的 code_root（.releases/<sha>）内定点 grep：新阈值在场、旧值消失。
- 复制既有探针并把目标根 sed 到 code_root；执行前先 grep 探针锚点行，确认重指已生效。
- 对部署根跑应拦+应放两侧边界用例，并包含未放宽侧仍拦的对照；全部 PASS 才宣称生效。
- 与验收无关的收口项（lane 状态、CAS 冲突）单列为偏差交由用户裁决，不混入生效结论。

## Stop conditions
- 锚点行与 code_root 不一致或确认失败：不执行探针，先修复重指。
- 任一应拦用例被放行或应放用例被拦：判『未生效』，停止验收转修复，不继续跑剩余用例找补。
- 三层判据各自满足后即停该层，不再用更宽的搜索重复验证同一结论。

## Verification
- grep 锚点行的输出与回执 code_root 逐字一致（含 sha 目录段）。
- 应拦与应放两侧均有 PASS 回执，且至少含一条『未放宽侧仍拦』对照用例。
- 最终宣称的验证层级与实测一致：进程内函数路径 ≠ 服务入口端到端，未覆盖面如实声明。

## Counterexamples
- 目标属性是纯静态常量、无守卫分支可比：内容 grep 已充分，行为探针是冗余开销。
- 守卫行为依赖运行中服务的环境（端口/进程/外部工具版本）：仅 code_root 无法复现行为，应走服务真实入口做端到端实测，而不是进程内探针。
- 探针与部署本就同树同路径（无重指）：锚点确认检查无意义，直接执行。
- 上游要求的只是『文件里有没有这个值』而非行为：定点 grep 即停，不必跑探针。
