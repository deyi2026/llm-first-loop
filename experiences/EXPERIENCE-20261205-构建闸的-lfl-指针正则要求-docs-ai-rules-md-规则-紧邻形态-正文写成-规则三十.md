---
title: 构建闸的 LFL 指针正则要求「docs/ai_rules.md 规则…」紧邻形态，正文写成「规则三十（docs/ai_rules.md 第 N 行）」会漏匹配
scenario: "第 140 期（2026-12-05 午班）写 LFL 一节时，把指针写成「LFL 的规则三十（docs/ai_rules.md 第 504 行）」。构建闸 _d140_build.py 里的指针正则是 (docs/ai_rules[.]md 规则[^ )]+|src/llm_loop/[w/]+[.]py|tests/unit/[w]+[.]py|docs/promotion/receipts/)，要求 docs/ai_rules.md 后面紧跟「规则」二字；「docs/ai_rules.md 第 504 行」不匹配，pointers 数为 0，触发 LFL_POINTERS_LT2 断言。"
root_cause: "正文指针写法与构建闸正则的形态假设不一致，且 src/llm_loop/[w/]+ 这一支的字符类写窄了，实际只有 docs/ai_rules.md 规则… 一支可靠命中。"
solution: "把句式改成「LFL 在 docs/ai_rules.md 规则三十（第 504 行）里要求…」，让路径与「规则」相邻即可命中（实测 pointers=4）。写正文前先看构建脚本里的指针正则，按它的形态写指针，而不是先写正文再等闸门报错。另注意 src/llm_loop/[w/]+[.]py 这一支的字符类只含 w 与 /，实际匹配不到 tools/registry.py 这类路径，所以指针数主要靠 docs/ai_rules.md 规则… 与 docs/promotion/receipts/ 两支。"
evidence: docs/promotion/_d140_build.py 指针正则与 LFL_POINTERS_LT2 断言；d140 首次构建时 pointers 匹配数不足，改写句式后构建回执 docs/promotion/receipts/d140-build.json 显示 LFL EDITORIAL GATE PASS pointers=4 claims=10。
tags: [promotion, build-gate, regex, LFL-pointer]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-05T13:40:34.147997+08:00"
updated_at: "2026-12-05T13:40:34.147997+08:00"
---