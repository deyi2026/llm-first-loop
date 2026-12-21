---
method_id: inline-receipt-literals-in-guarded-commands-reshape-per-shape-rejection--b87f212e9f40
name: inline-receipt-literals-in-guarded-commands-reshape-per-shape-rejection-receipt
description: 在受 lane/静态哨兵守卫的仓库里组合命令时，凡本会话回执已逐字给出的标识符（base/head SHA、分支名、路径）直接内联字面量，不要在参数位用 $(git rev-parse …) 等命令替换重推导：静态形态分类器无法执行替换，会把整条命令判为不可分类并保守拒绝（误伤只读检查）。一旦收到『命令形态无法静态判定』型拒绝回执，回执本身就是重试规格——它已具名触发片段、澄清『保守哨兵只表示形态无法判定，不代表命令含提交』并给出变换建议；按建议机械变换（替换单独求值、内联已知字面量、拆分载荷）后同语义重发即可，不要升级到更重路径（lane 登记、等对方 lane），也不要重读本会话已读过的工具接口（再跑 -h 或源码）。
aliases: 命令替换在参数位被保守哨兵拒绝, 命令替换先单独跑一遍再拼回命令, 只读门禁命令被 main 直写哨兵误拒, 静态哨兵无法判定命令形态怎么重试, worktree 里跑仓库校验脚本被 lane 拦下
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5afccd41-1e22-4c1c-94f1-f8d9a82f4927:504:9cc465936f3644430901
evidence_refs: learning:learn:4004f56fc2e1
created_at: 2026-12-21T22:04:56.271916+08:00
updated_at: 2026-12-21T22:04:56.271916+08:00
---
## Trigger
要在受哨兵守卫的仓库执行带参检查/审计类命令，且参数位含命令替换；或刚收到 lane_main_write_conflict 型『命令形态无法静态判定』的保守拒绝回执；同时所需端点值（base/head SHA 等）已逐字存在于本会话更早的回执中。

## Discriminator
两条当时已知事实：① 所需端点值在更早回执中逐字可见（commit 回执给出新 head 的短 SHA；worktree/state 回执给出 base SHA）——无需任何替换重推导；② 拒绝回执自述哨兵是静态分类器、只看命令形态，已具名触发片段并声明『不代表命令含提交』——说明只需改写命令形态，动作语义本身合法。

## Short path
- 写 guarded 命令前，先在最近回执中找所需标识符的逐字值，直接内联（缩写或全值以工具实际接受为准）
- 若某值确不在任何回执中：先单独执行一条裸推导命令（如 git rev-parse HEAD），再把打印值作为字面量代入
- 收到形态类保守拒绝时，按回执具名的触发片段做机械变换：去掉参数位替换、折叠引号、拆分复合载荷，同语义重发
- 读取重发后的真实工具输出（PASS/FAIL 行与计数），核对语义未偏移后即停止，不再追加变换或接口复读

## Stop conditions
- 重发命令返回真实执行结果且计数与本次变更意图一致（如 manifest 计数、changed_paths 与新增文件数吻合），停止
- 拒绝回执不含具名触发片段或可行动建议（opaque 拒绝）时，停止 reshape，改走回执建议的升级路径
- 确认命令确实会直写 main 时，停止规避尝试，按 lane 登记流程提交

## Verification
- 重发的输出必须是工具真实结果而非仅『未被哨兵拦截』：核对 PASS 行及其 changed_paths/manifest 计数与本次提交内容一致
- 内联字面量取自最新回执；若并发会话可能移动 ref，先跑一次裸推导核对当前值再内联，避免旧值进入写邻接命令

## Counterexamples
- 所需值不在任何回执中且强依赖当前态（如他人可能已 push 的远端 head）：不得内联旧回执值，必须先显式求值
- 拒绝是真实语义拒绝（命令确会写 main、命名的是权限或 lane 冲突而非命令形态）：不适用本方法，走 lane 登记或等待
- 非受守卫的本地脚本或一次性命令：命令替换无害，不必为此改写每条命令的习惯
- 触发形态是无法安全拆分的引号嵌套等、且回执未给可行动建议：不要盲试多种变形烧预算，改用升级路径
