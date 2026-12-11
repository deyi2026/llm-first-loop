---
title: 派生脚本改名要覆盖全部书写形式，输出路径要单独 grep
scenario: 从上一班的脚本派生新一期脚本（改名/改路径），再执行它；上一班留下的同名回执被新一期覆盖
root_cause: 派生脚本改名时只替换了「看起来像」目标标识的那几种写法，漏掉无连字符缩写；且输出路径是脚本里写死的常量，不在正文常量之列，容易被遗漏。
solution: 派生脚本改名时，把文件里出现的全部标识符变体逐个列出并 grep 核对（连字符形式 daily-133、无连字符缩写 daily133、短前缀 d133、大写 D133、路径片段与文件名分别核对），输出路径这类写死常量要单独 grep 一遍再跑；派生脚本先落盘、再单独一条命令执行，避免与其它 heredoc 混在同一条命令里触发安全硬阻断。若已覆盖了历史回执：立即修正路径并重跑正确产物，同时在当期 STATUS 里如实登记「哪个文件被覆盖、原始内容是否可复原、哪些登记仍可追溯」，不伪造、不静默。
evidence: "本班 _d134_public_verify.py 派生时的 sed 只覆盖 daily-133 / d133 / D133 三种写法，漏 daily133；第一次运行输出 WROTE docs/receipts/20261203-daily133-public-verified.json（早班文件，mtime 14:07）；git cat-file -e HEAD:docs/receipts/20261203-daily133-public-verified.json 回执为 exists on disk but not in HEAD，原始内容不可复原；事故与影响已如实登记在 docs/promotion/STATUS-20261203-daily134.md 的「本班造成的记录损坏」段"
tags: [推广发稿, 派生脚本, 记录损坏, 诚实登记]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-03T14:09:10.101027+08:00"
updated_at: "2026-12-03T14:09:10.101027+08:00"
---