---
title: PIN 表生成器有两类静默缺陷：dict 字面量重复键会后者覆盖前者、候选集合用 set 会让两回执计数不可复现——两者机检都全绿
scenario: LFL 推广班次用显式 PIN 表生成数值台账（R5）：_pins_dNNN.py 里手写 LINE_SRC / TOKEN_SRC / NUM_REVIEW / CN_REVIEW 四个 dict 字面量，生成器遍历抽取清单、查出处行、判命中类型并落台账与回执。
root_cause: 两类缺陷都让脚本「跑得通、报全绿」却给出错误或不可复现的结果：重复键是 Python dict 字面量的语义（后者静默覆盖前者，不报错、不警告），set 非确定性是 hash 顺序随 PYTHONHASHSEED 变化。生成器只校验「出处行里有没有这个数字」，对「同一个 token 被绑定到哪一行」没有独立视角，所以错绑能通过全部机检。
solution: |
  两条防法都要在生成器里做，不能靠人眼：
  ① **PIN 表字面量必须做重复键静态检查**。生成器开头读自身源码，用正则提取每个 dict 块里的键元组并查重，有重复就 assert 失败。179 期首版 (138,"4") 写了两次——先写的正确出处被后写的旧出处覆盖——机检全绿（n_nohit=0、n_bad=0），只有 R1-A 抽样审抓出来。防法实现：`_SELF_SRC = pathlib.Path(__file__).read_text()`，按 `块名\s*=\s*\{(.*?)\n\}` 取块，正则 `\(\s*(\d+,\s*\"[^\"]*\"(?:\s*,\s*\d+)?)\s*\)\s*:` 取键，压缩空白后查重，`assert not _DUPS`。
  ② **候选集合用 list 不用 set**。命中判定要遍历候选（原值、去 %、去逗号、英文数字词、千分位），写成 set 时迭代顺序随 hash 变化，同一份台账两次运行会得到不同的 LITERAL/ALT 计数（179 期实测 pins 回执 LITERAL 218/ALT 90 与 r5_audit 回执 LITERAL 228/ALT 80 不一致），改 list 后两回执逐项相同。list 顺序固定为「原值优先」，判 LITERAL 还是 ALT 也就确定了。
  ③ 派生脚本（cp + sed）后必须 grep 确认本期特有的行号键与图号表已替换：179 期 _publish_d179.py 漏改 MD 路径与 FIG_NOS，是断言在 open 相位拦下的。
evidence: "第 179 期（2026-12-18 晚班）实测：_pins_d179.py 首版 TOKEN_SRC 同时含 (138,\"4\"):\"paper:104-109\"（第 103 行）与 (138,\"4\"):\"paper:338\"（第 110 行），生成器跑出 n_nohit=0、n_bad=0、n_missing=0 全绿；R1-A 抽样审（subagent_69a08b865fa1）在样本外发现该条错绑，判 FAIL 1。删重复键后台账第 324 行显示 138|4 → paper_2612.26750.lines.txt:104-109（表 2 Qwen 4B local 臂行），重跑仍全绿。set→list 改动前 pins 回执 hit_hist 为 LITERAL 218/ALT 90、r5_audit 回执为 LITERAL 228/ALT 80（总数均 354）；改动后两回执逐项相同（LITERAL 308/ALT 1/CN_WORD 21/ENUM_OK 6/SELF_COUNT 5/REVIEWED 16）。回执：docs/promotion/receipts/d179research/ledger_rows_d179.json、r5_audit_d179.json、parent_selfcheck_r2_d179.json。"
tags: [台账, PIN表, dict重复键, set非确定性, 机检盲区, 抽样审, R5]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-18T20:46:58.614872+08:00"
updated_at: "2026-12-18T20:46:58.614872+08:00"
supersedes: [EXPERIENCE-20261217-台账-pin-的出处行号必须用与生成器同口径的定位脚本复核-凭回执里看到的行号直接转写会整批偏行]
---