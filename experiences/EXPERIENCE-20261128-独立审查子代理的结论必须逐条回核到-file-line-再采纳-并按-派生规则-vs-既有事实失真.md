---
title: "独立审查子代理的结论必须逐条回核到 file:line 再采纳，并按\"派生规则 vs 既有事实失真\"分流立项"
scenario: "对已提交的架构演进建议做独立只读审查（子代理裁决 BLOCK）后，如何决定采纳哪些发现；以及审查发现如何分流为\"派生规则修正\"与\"既有缺陷单独立项\"两类，避免两份建议对同一处改动重复立项。"
root_cause: ""
solution: "把子代理报告当线索而非事实：逐条回核到 file:line，判定成立/部分成立/需修正表述；按\"派生规则 vs 事实来源失真\"分流立项；同一处代码跨建议交叉引用、按一处处理；继承子代理自陈的未核缺口为显式声明；把\"真机证伪优先\"写进验收条件（放行判据读环境信号时，仓内无 ground truth）。"
evidence: "一手回核证据：desktop_operate.py:1796/1816 硬编码 \"dispatched\"（绕过后端 dispatch_state）；macos_actuate.py:511-513 返回 (-1,\"xcode_save_press_uncertain\")、:608-612 丢弃 reason、:767 detail 模板\"未投递成功\"、:759-771 绕过 models.py:97-100 的 ax_error_to_code；core/scheduler.py:301-336 与 tools/builtin/schedule.py:461-626 已占用 retry_safe、core/tool_execution_journal.py:706-732 与 workspace/file_effects.py:75 已占用 effect_state；macos_windows.py:29-35/129-149/168/180-200 与 models.py:162-182 确认 alpha 与 z 序缺失且 WindowInfo 多处构造需默认值。产出：EVO-20261128-e9aa6f51（主提案）、EVO-20261128-d3ffc7fa（修正提案）、既有缺陷提案各一条 pending_review。"
tags: [独立审查, 子代理, 演进提案, "file:line 回核", fail-closed, 真机证伪]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-28T16:51:43.685243+08:00"
updated_at: "2026-11-28T16:51:43.685243+08:00"
---

场景：提交演进建议后，另起只读子代理做独立审查并裁决 BLOCK（subagent_873605b752bc，17 轮）。父级未整体照收，而是逐条 read_file 回核 file:line。

回核结果（6 条发现）：5 条成立（工具层硬编码 dispatch_state="dispatched"、AXPress 异常 reason 被丢弃且文案口径反向、ax_error_to_code 被绕过、CGEvent 通道 dispatched 语义过强、retry_safe/effect_state 命名跨域占用、alpha 与 z 序缺失）；1 条需修正表述（"最不确定的态被压成最看不出不确定性的形状"——回核发现比原判断更严重：detail 文案直接写成"未投递成功"，与"可能已投递"相反）；另有一条归属需重新分类（CGEvent 不可观测属于"派生映射规则"问题，不属既有缺陷）。

方法：① 子代理报告当线索，逐条回核到 file:line，判定"成立/部分成立/需修正表述"；② 把发现分流为「派生规则修正」与「既有事实失真」两类，分别立项，避免同一处改动在两份建议里重复出现（本次 D0/M3 同一处，交叉引用按一处处理）；③ 子代理自陈的残余缺口（未读函数体、grep 截断）要原样继承为提案里的"未核"声明，不当作已核事实。

验收：产出 EVO-20261128-d3ffc7fa（修正提案，含 M1 映射缺口 (dispatched,unknown)、M2 按通道区分、M3 观测值优先、M4 命名避让、M5 默认值、M6 遮挡门实现约束、M7 真机优先验收、M8 四写入点同步）与 EVO-20261128-e9aa6f51 同批缺陷提案；主提案 EVO-20261128-e9aa6f51 的映射表被修正后方可实施。