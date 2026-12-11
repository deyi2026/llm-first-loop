---
title: 知识资产大批次入库撞他人 live lane：pathspec 拆分+豁免通道+暂存待窗口处置链
scenario: 共享主仓库（llm-first-loop-mirror）定期知识资产入库：大批次（200+ 文件）已按资产范围暂存并脱敏，但 main 直写被 lane_main_write_guard 拒绝（他人 live lane 活跃，主 checkout 共享有落错分支风险）；豁免前缀硬编码仅覆盖 docs/governance/receipts/ 等三个证据目录，知识资产主体（data/methods/、experiences/）不在内；工作树混有他人 staged 代码，git add -A 会夹带。
root_cause: ""
solution: "拆分处置链：1) 只 git add 知识资产路径（勿 -A）；2) bash scripts/git_security_scan.sh --staged 预检，命中文件按仓库惯例 /Users/<user>/ → ~/ 脱敏后重新 add（批量定位：git diff --cached --name-only -z | xargs -0 grep -l，勿用手工清单）；3) docs/governance/receipts/ 下的回执用显式 git commit -m \"…\" -- <该路径> 豁免通道先行入库；4) 主体批次保持暂存（安全状态），回执 JSON 记录 pending_flush + ready_command（pathspec 提交命令），供下一定时执行重试；5) 向 submit_evolution 申请\"纯新增知识资产路径\"窄豁免（人工审批，勿自行改护栏）；6) 写主仓库任意文件必须给 execute_command 显式 workdir=主仓库根。"
evidence: 拒绝回执（lane_main_write_conflict，3 lane）；豁免 commit 14a2778ad；回执 commit 823fc396a；扫描通过（262 文件）；演进 EVO-20261126-08f8d284 pending_review
tags: [knowledge-flush, live-lane, git, 入库, pathspec, 豁免通道, lane_main_write_guard, 脱敏, 沙盒workdir, 并发会话]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-26T21:02:57.852078+08:00"
updated_at: "2026-11-26T21:02:57.852078+08:00"
---

r6 实操链：1) git add data/methods experiences docs/receipts docs/governance/receipts（限定范围）；2) git diff --cached --name-only -z | xargs -0 grep -l 正则 批量定位命中（勿用手工文件清单，引号路径会静默漏检——本次手工清单 grep 漏 4 文件，靠扫描器逐个暴露）；3) sed 脱敏 + git add experiences 重暂存；4) 扫描通过后 pathspec commit 被拒（3 条 live lane）；5) RECEIPT 文件走 git commit -m … -- docs/governance/receipts/xxx.json 豁免成功（14a2778ad）；6) 主体留暂存区，回执 JSON 记 ready_command（823fc396a）；7) 演进建议申请纯新增窄豁免（EVO-20261126-08f8d284）。坑：a) 写主仓库文件必须 execute_command 显式 workdir=主仓库根（cd 不改沙盒绑定，否则 EPERM）；b) 回执内容引用扫描正则原文（/Users/...形态）会自触发拦截，用描述性文字；c) 批量 sed 遇 staged 删除的不存在文件会中断，只对存在命中文件逐个 sed。