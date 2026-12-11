---
method_id: chained-cd-scope-binding-assert-pwd-before-attributing-worktree-facts-c87b97bad52a
name: chained-cd-scope-binding-assert-pwd-before-attributing-worktree-facts
description: 多 worktree 仓库里对具名 worktree 做定点状态检查时：①目录真名是独立未知量——分支名/交接文档名只是线索，不等于可 cd 的目录名，先从 git worktree list 权威清单一次解析确切路径，不从名字推导；②检查链用 && 连接或块首断言 pwd：`;` 链里 cd 失败不会中止，后续命令在继承 cwd（如根仓库）执行，输出却仍打着目标标签；③读结果以块内 pwd/show-toplevel、回执 header cwd、cd stderr 三处当场信号为准，pwd≠目标 ⇒ 整块对该 worktree 的归属作废，其中的状态数字不得进入属主对账。风险：误归属的 staged/unstaged/status 行数会污染交接表与『无未声明脏路径』类结论。
aliases: cd 失败后面命令跑到根仓库, worktree 目录名猜错, pwd 和目标目录对不上, 分号链接的命令块串了工作树, 命令块输出归错工作树
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:1724:a75c4e60633f629a1f60
evidence_refs: learning:learn:79a886ccce79
created_at: 2026-12-05T18:39:30.820395+08:00
updated_at: 2026-12-05T18:39:30.820395+08:00
---
## Trigger
需要检查某个具名 worktree 的状态（head/staged/unstaged/声明面），而其确切目录路径未在握，拟用 `cd <推断路径>; <检查链>` 形态执行。

## Discriminator
结果块内当场可核的作用域信号：块内 pwd（或 git rev-parse --show-toplevel）打印的路径≠目标路径；回执 header 的 cwd≠目标；stderr 含『cd: No such file or directory』。任一成立即整块输出描述的是继承 cwd 而非目标 worktree。同源事实：分支名/文档名只是线索不是路径，目录真名只能由 worktree 清单权威给出。

## Short path
- 把『目标 worktree 的目录真名』当第一个未知量：git worktree list --porcelain 按分支词根过滤一次解析确切路径，不从分支名推导
- 用 `cd <确切路径> && pwd && <检查链>` 执行；&& 保证 cd 失败即中止，不产出伪归属输出
- 读块时核对 pwd/show-toplevel==目标且无 cd stderr，绑定成立才采纳块内数字
- 绑定成立后读取 head/staged/unstaged/声明面并与属主 lane 账本对账，取得所需事实即停

## Stop conditions
- pwd/show-toplevel 与目标逐字一致且目标 worktree 所需事实（head、staged/unstaged、声明面）已取得
- 目录真名无法从权威清单解析时，先解决清单可得性，不回退到猜名重试

## Verification
- 块内 pwd 或 git rev-parse --show-toplevel 与目标路径逐字一致
- 块内 head 与 worktree 清单中该分支的 HEAD 一致
- stderr 无 cd 失败，回执 header cwd 与目标一致

## Counterexamples
- 检查目标本来就是继承 cwd（全仓/根仓库查询）：继承作用域正是期望，无需 pwd 断言
- 路径已来自权威清单且用 && 链、首行 pwd==目标：绑定已自证，方法不再增益
- 单条命令（无 cd 链）在已知正确 cwd 执行：无串域风险
- 块内 pwd==目标但需下『分支是否前进/包含什么』类结论：仍须按命名引用求解，cd 绑定正确不免除该验算，不适用本卡
