---
title: 否定陈述按主题词检索 0 命中会漏掉用另一套词实现的机制（第二次命中：injection_labels.py 来源分层）
scenario: LFL 推广班正文第十四章要对「LFL 在同一件事上做了什么」下结论。本班（181 期）主题是「不可信内容对工具调用的影响度量」，正文写「LFL 放的不是这种度量，而是按目标类别设的结构性闸门」，并按 logprob、log-prob、来源归属、影响度量四个词检索 src/llm_loop，命中 0 个文件。R1-C 独立复审时用实现侧功能词反向检索，发现 src/llm_loop/core/injection_labels.py 第 16 到第 56 行有按内容来源分层的闸门：InjectionLayer 四层枚举、资料层标签、程序附录仲裁声明、剥离资料层命令式语句的正则。
root_cause: 正文按「论文主题词」选检索词（来源归属、影响度量、logprob），而实现侧用另一套词（injection、layer、label、appendix、reference、neutralize）；按主题词 0 命中被写成「LFL 没有这类机制」。
solution: |
  ① 下全称否定前，用实现侧功能词反向检索一遍（本班命中词：injection、layer、label、appendix、reference、neutralize、prompt_build、engine）；② 命中后如实写进正文并把否定收窄到真正成立的范围（本班收窄为「桌面与浏览器操作通道按目标与动作类别设闸门；提示词拼装处另有一层按内容来源分层的标注与剥离，它不在工具调用放行处，也没有概率度量」）；③ 收窄后同步改导语与章节开头（180 期「只改被指出的那一行会漏」的教训，本班第二次命中）。
  当前性验证：`grep -n "class InjectionLayer\|_REFERENCE_IMPERATIVE_RE\|def neutralize_reference_frame" src/llm_loop/core/injection_labels.py` 应命中第 16、45、209 行附近；`grep -rl "来源归属\|影响度量" src/llm_loop --include=*.py | wc -l` 应为 0（说明按主题词检索确实会漏）。
evidence: 本班 R1-C 反向检索直接判 FAIL（PASS 12 / FAIL 3），指出 injection_labels.py 的 InjectionLayer 四层枚举与 _REFERENCE_IMPERATIVE_RE；父代理实读 src/llm_loop/core/injection_labels.py 第 16-56 行确认后修订正文第五条与导语。180 期同类教训（接收方/receive_id 白名单）已入库在案，本班为第二次命中。
tags: [否定陈述, 反向检索, 实现侧功能词, 推广班, LFL对照]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-19T14:04:30.252188+08:00"
updated_at: "2026-12-19T14:04:30.252188+08:00"
supersedes: [EXPERIENCE-20261217-写-lfl-没有-x-这类全称否定前-先查库里有没有同名但不同层级的实现, EXPERIENCE-20261219-否定陈述按业务词检索-0-命中会掩盖用另一套词实现的同类机制-按收件人核对-被-接收方-receiv]
---