---
title: 判断 main 前进/冲突面必须用 refs/heads/main，根检出区可能是 detached HEAD 的另一谱系
scenario: 在本仓库判断「main 是否前进 / 与本 lane 登记路径是否冲突」时，用根检出区的 HEAD 代替 main。根检出区可能是 detached HEAD，且停在另一条谱系（如 knowledge-flush-r7），既不是 main 也不在本 lane base 的后代链上；此时 base..HEAD 的 diff 会显示大量与本 lane 无关的改动（本次 640 文件，含本 lane 的 config.py/engine.py/factory.py），极易误报为「main 前进并触及本 lane 路径」。
root_cause: ""
solution: "判断 main 前进与冲突面时，一律先取真实引用再比较，不看 HEAD：1) git rev-parse --abbrev-ref HEAD（输出为 \"HEAD\" 即 detached）；2) git rev-parse refs/heads/main 与 refs/remotes/origin/main（两者可能不同：本地 main 超前 origin/main）；3) git diff --name-only <lane_base>..refs/heads/main（冲突面只看这条）；4) 需要判断谱系关系时用 git merge-base --is-ancestor <base> <ref> 并读 exit 码（不要用 diff 反推）。若已用 HEAD 得出结论，必须在回执前用上述命令复核并显式纠偏，不得把误判写成事实上报。"
evidence: "本会话工具回执：git rev-parse --abbrev-ref HEAD → \"HEAD\"（detached）；git status -sb → \"## HEAD (no branch)\"；git rev-parse refs/heads/main → deae99af6e91a6cec281426c3c9ebaa05f4558b5；git rev-parse refs/remotes/origin/main → d93d964e3c9d41033b93ead31301ffb569e6e622；git merge-base --is-ancestor d93d964e3 0d52015d8 → exit=1；merge-base=7054d738383bb9f85aabf16fa8608789a4571fca；git branch -a --contains 0d52015d8 → 仅 knowledge-flush-r7；git diff --name-only d93d964e3..refs/heads/main → 2 文件。"
tags: [git, main-ref, detached-head, lane-conflict, evidence-discipline]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-05T18:15:56.900528+08:00"
updated_at: "2026-12-05T18:15:56.900528+08:00"
---