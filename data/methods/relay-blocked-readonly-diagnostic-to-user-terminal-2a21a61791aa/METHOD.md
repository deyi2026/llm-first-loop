---
method_id: relay-blocked-readonly-diagnostic-to-user-terminal-2a21a61791aa
name: relay-blocked-readonly-diagnostic-to-user-terminal
description: 当必须取得一组只读诊断事实，而代理自身执行通道被多个独立故障同时堵死（写面探测 EPERM、命令闸把只读 git 诊断误判为 main 直写拒绝），且用户终端刚被证明能在同一仓库运行 git 时：不要对误拦的闸换措辞反复重试（无信息且属自我规避），也不要在已确认 EPERM 的写面上尝试修复性写；把全部待取未知量压成一条原样可粘贴的只读诊断串交给用户终端执行（git status 带 --no-optional-locks，保证诊断自身不写 index/锁），同时对坏写通道做诚实挂起并给出修复路径（TCC 授权对运行中进程通常不回溯生效，需重启宿主后重跑探针）。误拦识别签名：闸回执 reason 点名的操作类在命令文本里机械不存在。
aliases: 让用户在自己的终端帮忙跑诊断命令, 沙箱写不进文件时怎么继续排查, git 报 could not write index 怎么取证, 命令被闸拦下来了但其实是只读, TCC 权限加了没生效要重启应用, 把要跑的命令原样发给用户执行
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:812:a161ca3ff0eb30ac9536
evidence_refs: learning:learn:fa095f3ad726
created_at: 2026-11-29T08:04:00.127019+08:00
updated_at: 2026-11-29T08:04:00.127019+08:00
---
## Trigger
需要取只读诊断事实（如 .git/index 的 provenance 属性、index.lock 残留、磁盘余量），但同一回合内代理自己的写面探针报 Operation not permitted、纯只读 git 诊断又被闸以 main 直写为由拒收；同时用户粘贴的终端记录证明其终端在此仓真实跑过 git（原始报错是 git 层的 could not write index，不是启动失败）。

## Discriminator
决策时点已同时可见三条可组合事实：① 普通 touch 探针在仓内路径 Operation not permitted——是写面级故障而非单文件问题；② 闸回执 reason 引用『命令含 git commit 目标 main』，而命令实际只有 ls/xattr/df/git status 这类只读成分——误分类签名；③ 用户终端刚在同一仓执行过 git 并返回 git 层错误——证明它是可用的执行面。三者齐备时，动作空间从『换措辞再试闸/在坏写面上修』收敛为唯一短动作：把一条零写入的诊断串原样交给用户终端，并把写通道挂起待宿主重启。

## Short path
- 先各做一次最小探测确认两类通道故障：写面 touch 探针、一条只读 git 诊断（确认误拦，而非换措辞重试）
- 把闸回执 reason 点名的操作类与命令文本做机械比对：commit/push 字样不存在 → 判定误拦，停止对该闸的重试分支
- 列出全部待取未知量（index 的 provenance 属性、index.lock 残留、磁盘、tracked dirty 数、现有 stash），压成一条逐项标注的原样可粘贴只读诊断串；git status 一律加 --no-optional-locks，确保诊断本身不产生任何写入
- 同一回合对用户提两件事：A 跑诊断串取事实；B 写通道诚实挂起——说明 TCC 授权需重启宿主进程才生效，重启后重跑探针验证再补欠账
- 停止行动等用户回贴输出；后续只由回贴事实分诊（清属性/清锁/扩容 vs. 换路径执行原操作）

## Stop conditions
- 用户回贴的输出已逐项覆盖全部未知量（属性有无、锁有无、磁盘、dirty 数、stash 列表）→ 停止取数，进入分诊
- 宿主重启后 touch 探针 exit=0 → 写通道恢复，先补欠的落账再继续原任务
- 过程中出现任一仍可用的代理侧只读通道能取到同一事实 → 改走该通道，不再打扰用户
- 禁止在已确认 EPERM 的写面上做修复性写（删属性、删 index.lock、chmod）——必然同样失败且徒增噪音

## Verification
- 诊断串逐项静态审查：每个组成部分均为只读，--no-optional-locks 在场，整串零写入
- 误拦判定留痕：闸回执 reason 点名的操作类与命令原文比对不匹配，附在给用户的说明里
- 关键结论只引用用户回贴中的原始行，逐项对应诊断串，不允许凭推测补缺项

## Counterexamples
- 闸拒收 reason 与命令真实语义一致（命令确实写 main 或破坏性操作）→ 这是正确拦截，按命名 reason 走正规通道（如先 lane 登记再分支提交），绝不能把命令转交用户终端绕过安全闸
- 只有一类通道故障（仅写面 EPERM），而代理侧文件读取工具可直读 .git/index 相关事实 → 用自己的只读通道即可，无需转交用户
- 所需事实必须靠一次真实变更才能测出（只读无法回答）→ 只读诊断转交不适用，应与用户协商一次显式授权动作
- 用户不在线或异步交接场景 → 无法转交，转为诚实挂起并显式记录待取未知量清单
