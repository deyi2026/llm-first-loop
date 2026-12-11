---
method_id: convergence-directive-asserted-done-receipts-first-lane-registration-2d855a3d0d29
name: convergence-directive-asserted-done-receipts-first-lane-registration
description: 收敛/恢复类指令在开局就断言『某些工件已完整读取且哈希核验』、点名正式 Goal/Task/Lane 原生登记入口并禁用已知真实出错的通道时：把这些断言当已结算事实，输入不再重读重盘点；力气全部投入按点名顺序产出原生回执（goal→task→worktree→lane→claim），注册共享账本前只用声明的新增路径集做一次有界 overlap 预检，命中即停不抢占；逐字节落盘的产物仍必须与声明哈希逐字比对——这是输出校验，不属于被禁的输入重验；撞上真实外部授权硬约束（如需 TTY 签发）时停手，冻结全部回执与候选身份，产出 blocked 交接：一个最小用户动作加新鲜窗口，过期重生成不复用。
aliases: 用户说已经查过了还用再看吗, 收敛指令之后从哪步开始干, 拿到正式单据再动手开发, 开新分支前先查撞车, 别全量盘点直接走正门, 要人工签发时如何交接
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:0a77ee6a-5b4d-4951-b14e-42c0d556a1ae:33:d117ecb2f02a62f7d24e
evidence_refs: learning:learn:d6de2d4d3758
created_at: 2026-12-06T21:00:40.119973+08:00
updated_at: 2026-12-06T21:00:40.119973+08:00
---
## Trigger
开局收到收敛/恢复指令，同时满足：(a) 逐字断言某验证已完成（如『已完整读取、哈希核验』）；(b) 点名正式原生登记入口及『先回执后开发』的顺序；(c) 点名一个已真实出错过的通道要禁用。

## Discriminator
首动作前指令文本已含三条判别事实：已核验断言（把『重读/重盘点全部输入』的搜索空间清零）、出错通道先例（该通道直接剔除）、点名入口顺序（动作序列已给定）。三者合起来把开放问题压缩成『按序产出原生回执 + 一次 overlap 探针』。

## Short path
- 从指令解析断言/禁令/点名入口；唯一未知量是入口怎么调：先拉一次目标工具 schema，不做试错调用
- goal_create 登记独立目标；从回执顺带读并行 goal 协调视图，不另做盘点
- 未知量=新增路径是否撞他人 lane：只用声明的新增路径集对 live lanes 做一次有界 overlap 探针；命中>0 即停手转协调
- task_create（验收锚定声明哈希）→ 从权威 main ref 建 worktree 并核对 base sha → lane_open（role=main、paths=新增集、goal 1:1）→ claim 取 lease token；每步以原生回执为准
- 落盘产物并 SHA256 与声明清单逐字比对；随后只做有界基线取证与文档落盘，不再发起新的发现动作，全程只用现行授权
- 遇真实外部授权硬约束：停，不重试不绕行；冻结回执与候选身份，产出 blocked 交接（一个最小用户动作+新鲜窗口，过期重生成）

## Stop conditions
- goal/task/lane/claim 四类原生回执齐备且 overlap=0 → 停止一切发现/盘点，进入逐项开发
- overlap 探针命中任何他人 lane → 不注册不抢占，先协调
- 撞到真实外部授权硬约束 → 冻结状态产出 blocked 交接，只留一个最小用户动作
- 点名的原生入口调用失败或 schema 缺失 → 本方法止步，转为一般探索

## Verification
- 每个身份对象（goal/task/lane/claim）以原生工具回执为准，不用自建文本或转述替代
- 落盘产物 SHA256 与声明清单逐字比对（输出校验必做，与被禁的输入重验区分开）
- worktree base sha 与权威 ref 输出一致后才登记 lane

## Counterexamples
- 指令未断言已完成验证、无回执或哈希先例（如裸『继续』）→ 必须自行核验，跳过重验不适用
- 本任务要修改（而非逐字节落盘）被断言已核验的工件 → 旧哈希不代表当前态，须先重读当前版本
- 目标落点被他人在途 lane 真实占用 → 不适用『登记即开工』，须等原 lane 正式交接
- 断言针对的是将来要改动的工作区状态而非纯新增文件 → 需先核当前态再动手
