---
title: 尾注让读者「按路径自行核对」的回执如果落在被 .git/info/exclude 遮住的目录，读者根本核不到——落盘前先跑 git check-ignore
scenario: LFL 推广班次的尾注会写「论文副本：…，抓取时刻见回执 X 的 _ts 字段」「盘点回执 Y，观测时间见回执 _ts 字段」，让读者按路径自行核对；而调研回执按往期习惯落在 docs/promotion/receipts/dNNNresearch/。
root_cause: 调研回执按往期习惯落在 docs/promotion/receipts/，而该目录连同整个 docs/promotion/ 被 .git/info/exclude 遮住；尾注写「读者可以按尾注给的路径与行号自行核对」时，没有区分「工作区里存在」与「读者能核到」。RULE-AI-28 第 461 行已规定回执落点自 2026-11-10 起为 docs/receipts/，但往期调研回执仍留在旧落点，新班次照抄就继承了不可核。
solution: |
  尾注引用的回执必须落在读者可核的路径：
  ① 落盘前先跑 `git check-ignore -v <路径>` 确认目标目录没被忽略。docs/promotion/ 整目录在 .git/info/exclude 里（实测第 32 行），落在其下的回执 git 不跟踪，读者 clone 后看不到。
  ② 尾注引用的关键回执复制到 docs/receipts/（该目录未被忽略），命名带日期与期号（如 20261218-daily179-paper-fetch-info.json），复制后逐个比对 sha256 确认与工作区原件一致。
  ③ 大体积文件（PDF）不必复制，尾注要写明「留在工作区 <路径>」并给出字节数，避免读者以为路径可核。
  ④ 这是审稿可发现的 P1/P2a 级问题：R2 用 `git status --porcelain` 对回执路径无输出 + 文件 mtime 晚于 HEAD 提交，两条合起来就判出「未被跟踪」。
evidence: "第 179 期（2026-12-18 晚班）实测：R2（subagent_7ec3c2f22c87）判 FAIL——`git status --porcelain docs/promotion/receipts/d179research/` 无任何输出而文件 mtime 晚于 HEAD 提交，说明新建回执未被 git 跟踪；`git check-ignore -v` 回执 `.git/info/exclude:32:docs/promotion/`。父代理复核确认，并把 5 个尾注引用的回执复制到 docs/receipts/（sha256 逐一相同：paper-fetch-info b367b2ba…、lfl-inventory 0b839873…、lfl-inventory-b acf1c44c…、recheck-neg a1e1f419…、paper-lines 4c1b653d…），尾注路径同步改写；PDF 522,124 字节因体积留在工作区并在正文标注「留在工作区」。回执：docs/promotion/receipts/d179research/_revise_r2_d179.py、parent_selfcheck_r3_d179.json。"
tags: [回执落点, gitignore, 尾注, 可核性, 审稿, 推广班]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-18T20:48:17.037880+08:00"
updated_at: "2026-12-18T20:48:17.037880+08:00"
supersedes: [EXPERIENCE-20261115-同批次抓取脚本收尾会重抓并覆盖同源回执-定稿前必须回读最终回执的实读值再改正文]
---