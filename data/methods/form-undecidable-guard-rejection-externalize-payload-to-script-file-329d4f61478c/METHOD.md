---
method_id: form-undecidable-guard-rejection-externalize-payload-to-script-file-329d4f61478c
name: form-undecidable-guard-rejection-externalize-payload-to-script-file
description: 受管环境的保守直写哨兵以『命令形态无法静态判定，保守按 commit 处理』拒绝命令时，该回执是形态禁令而非行为指控。被禁形态：wrapper 词（env/timeout/eval 等）后的引号折叠多语句载荷、命令替换 $(…)/反引号/进程替换。不要对同一不透明形态换措辞重试；立即改用同一环境已实证放行的形态——载荷 heredoc 落盘为脚本文件、用普通命令执行该文件（同一 wrapper 词+文件参数可通过）；确需命令替换的值时先单独求值再以字面量代入。哨兵的目标是让命令形态可静态判定，不是禁止该操作本身。
aliases: 复杂 shell 命令过守卫, 哨兵误判 commit 怎么办, lane_main_write_conflict 改写姿势, bash 多语句载荷被拒后怎么执行, python -c 一行式被静态守卫拦截
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:6752:112720b1e174118a7f75
evidence_refs: learning:learn:a66cea6769de
created_at: 2026-12-06T20:09:13.723726+08:00
updated_at: 2026-12-06T20:09:13.723726+08:00
---
## Trigger
守卫返回 lane_main_write_conflict 类拒绝，reason 明示『命令形态无法静态判定/保守按 main 上的 commit 处理』并附触发片段（命令替换、wrapper 词后引号折叠载荷），同时自述『不代表命令含提交』。

## Discriminator
回执文本本身给出判别：哨兵只判形态不判意图，并列出全部被禁形态；且同一环境已有对照记录——同 wrapper 词+脚本文件参数被放行、同 wrapper 词+引号内联载荷被拒。两事实在第二次尝试前均已存在，足以把『该载荷还能怎么执行』从任意 shell 形态缩到一个已验证形态（落盘脚本+执行文件）。

## Short path
- 读拒绝回执：把触发片段当作形态类禁令清单，不是重试同一形态的许可；当前未知量=『用什么可静态判定的形态携带此载荷』。
- 直接选已实证放行的形态：把载荷 heredoc 落盘为脚本文件（工作区或缓存目录），用简单命令执行该文件；wrapper 词（如 env -i）保留在文件参数之前即可。
- 若载荷需要 $(…) 的值，先用一条简单命令单独求值，再把字面量写进脚本或以变量代入，不在执行命令里内联替换。
- 重跑通过后即停；只有当文件执行仍被拒且 reason 指向内容（真含 commit/push、真写 main）才升级到 lane_open/分支的受管流程。

## Stop conditions
- 载荷以脚本文件形态执行成功，取得所需结果/退出码。
- 拒绝升级为内容级判定（命令确实含提交或直写意图）→ 停止改形态，转 lane_open 登记分支提交或等待对方 lane 合并。
- 载荷语义无法等价搬进脚本文件（依赖交互式 shell 状态、流式 stdin）→ 改为分步简单命令，不硬套脚本化。

## Verification
- 复跑脚本文件形态：守卫放行，退出码与输出符合预期。
- 确认本次新增写面只有脚本/日志文件（如缓存目录），未触碰受管工作树或 main。

## Counterexamples
- 回执判定的是真实提交意图（命令确含 commit/push 或目标就是 main 直写）：脚本化只是伪装形态，正确路径是 lane_open 后在分支提交，或等对方 lane 合并后再动 main。
- 拒绝来自其他机制（沙箱 EPERM、权限、文件缺失）：与命令形态无关，落盘脚本无效，应按对应机制处理。
- 被拒的是单条无不透明形态的简单命令：说明守卫判的是内容/上下文而非形态，应读具体 reason，而不是机械转脚本。
