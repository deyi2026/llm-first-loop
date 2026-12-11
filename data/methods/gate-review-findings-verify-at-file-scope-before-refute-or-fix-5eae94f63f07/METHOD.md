---
method_id: gate-review-findings-verify-at-file-scope-before-refute-or-fix-5eae94f63f07
name: gate-review-findings-verify-at-file-scope-before-refute-or-fix
description: 受管交付链的独审/push 闸返回 REVISE 并携带 P0/P1/P2 findings 时，把每条 finding 当作待证假设而非修复指令。关键事实：reviewer 通常只扫提交 delta，其 finding 文本会自曝证据范围（如 'never assigned anywhere in the committed delta'），而断言的却是全文件性质的事实（变量从未赋值、链路断）；delta 内未见 ≠ 全文件不存在。用一次具名符号的 scoped grep 在当前工作树核证：证伪→以赋值行+使用点行号记录反驳，不写任何防御性代码；证实→对照设计契约实修。severity 分级与真伪无关，逐条独立裁决。
aliases: 审查意见可能是误报, reviewer 只看了 diff 漏了旧实现, 驳回独审要拿证据说话, 评审 findings 逐条核实再动手, 机审说变量没赋值是真的吗, 严重级别高不代表意见对
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:5312:57f9624943abd45de332
evidence_refs: learning:learn:1b26c7d1cb61
created_at: 2026-11-28T14:36:32.458587+08:00
updated_at: 2026-11-28T14:36:32.458587+08:00
---
## Trigger
受管交付链中独审/push 闸返回 REVISE（带 P0/P1/P2 findings 清单），需要逐条决定每条审查意见是实修还是驳回时。

## Discriminator
finding 文本自曝其证据范围只覆盖 delta hunk（'never assigned anywhere in the committed delta'），却断言全文件性质事实（变量从未赋值→回写链路断）；而当前工作树源码可用一次具名符号 scoped grep 核证——当时该检索即可定位赋值与传参行。severity（P1 vs P2）不承载真伪信息：本集 P1 为误报而三项 P2 属实。

## Short path
- 读取 findings 清单；未知量=每条断言在当前全文件源码是否成立
- 对每条具名 finding 做一次 scoped 符号检索（如 grep -n "_claimed\b|_queue_run_callbacks" routes.py），不做全仓枚举、不先动代码
- 检索命中赋值行与使用/传参行 → 该 finding 证伪：记录行级反驳（行号+内容），跳过实修
- 检索证实缺陷 → 直读相关行段并对照设计契约后修复（如字段严格口径、公共谓词替代私有访问、分页上界）
- 已证伪项不做任何防御性改动；证实项修完跑定向测试与静态检查后进入下一轮提交

## Stop conditions
- 每条 finding 已获行级归属证据：证伪=赋值/使用行号，证实=缺陷落点
- 证伪项已以行级引用落账并明确不再触碰该代码区域
- 证实项修复通过定向测试与静态检查（ruff/pyright 等）

## Verification
- 反驳必须引用具体行号与命中内容（赋值行+传参行），不接受纯口头'应该是误报'
- 修复前有当前版本读取回执/snapshot，diff 与被核实的契约条款一一对应
- 收尾汇总分列'已证伪/已修复/未处理'，未核实项不混入已修清单

## Counterexamples
- finding 附带可复现失败证据（traceback/测试失败输出）且在当前树复现成立 → 证据已是全文件级运行时事实，直接修，无需先走核证流程
- 断言对象完全位于 delta 内的新文件，不存在 delta 外既有实现 → 误报的结构基础不成立，不得把'reviewer 可能误读'当默认翻案理由（一次快速 grep 确认即可）
- 上游/主筹已明确裁决该 finding 必须修 → 不再自行证伪翻案
- 纯讨论/修订场景中对历史事实断言的裁决（非 gate verdict 流程，无分级 findings 清单）→ 属另一类定义面裁决方法，不套用本卡的逐条分级流程
