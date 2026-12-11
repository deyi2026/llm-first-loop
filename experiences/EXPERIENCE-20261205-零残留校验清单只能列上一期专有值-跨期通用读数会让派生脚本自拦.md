---
title: 零残留校验清单只能列上一期专有值：跨期通用读数会让派生脚本自拦
scenario: 推广班从上一期派生脚本时做「替换后零残留校验」（防止带进上一期内容）。第 141 期（2026-12-05 晚班）派生 _d141_public_verify.py 时，残留清单里列了 29.5%，而它同时是本篇论文第 223 行的合法读数（倒序工具顺序下 Llama-3.1-8B 的 ASR），脚本被自己的断言拦下，需改清单后重跑。
root_cause: 残留清单按「上一期出现过的值」挑选，没有区分「上一期专有」与「跨期通用」。
solution: "零残留清单只列上一期专有的值（期号、旧 PGC ID、旧论文编号、旧 fig 号、上一期独有读数如 71280/148.5/264）；跨期通用值（400、29.5%、98 这类）不得列入。判据：每个残留模式都要能证明「不可能出现在本篇内容里」。当前性验证：把某个候选残留值先在本篇主稿里 grep -n 一次，命中数必须为 0 才允许列入清单；复现：把 29.5% 留在清单里跑 _derive_public_verify_d141.py 会得 AssertionError: RESIDUE。"
evidence: "docs/promotion/receipts/d141research/_derive_public_verify_d141.py（首次运行 AssertionError: RESIDUE 29.5%）、docs/promotion/receipts/d141research/_fix_derive_pv_d141.py（改残留清单后 RESIDUE_CHECK_PASS）。"
tags: [派生脚本, 零残留校验, 推广, 防呆]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T20:44:05.833667+08:00"
updated_at: "2026-12-05T20:44:05.833667+08:00"
---