---
method_id: pin-running-release-code-root-before-reading-managed-gate-source-9a0f094d63f1
name: pin-running-release-code-root-before-reading-managed-gate-source
description: 核实由常驻受管进程（web/feishu 等服务）承载的门禁或工具契约『真实支持什么、限额几何』前，先用一条版本探针钉死权威代码根：取承载进程回执里的运行 git_head 与 code_current，与本地 checkout HEAD 比对；一致才直接读 checkout，分叉则只在 .releases/<运行sha> 读门禁实现并枚举判定常数。分叉 checkout 上的读数看似权威实则过期（本集 scope 枚举在 checkout 少读出一个真实存在的模式），据此得出的支持/不支持结论须整轮作废重读；凡引用源码事实必标注代码根 sha 并核对等于运行 head。
aliases: 门禁行为要看线上进程那份代码, 读门禁源码前先核对运行版本, 别拿开发工作区当活体门禁代码, 去发布目录核实门禁限额, 仓库和线上版本分叉时读哪份代码
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:1553:419bcf9a71ef6f13e768
evidence_refs: learning:learn:a96d8e9755e6
created_at: 2026-12-05T15:50:08.650637+08:00
updated_at: 2026-12-05T15:50:08.650637+08:00
---
## Trigger
需要核实由常驻受管进程承载的门禁/准入/工具契约的真实行为与限额，且仓库中并存多个可能分叉的代码根（开发 mirror/checkout、.worktrees、.releases 发布目录）时。

## Discriminator
承载进程的版本回执（process_versions/启动回执给出的运行 git_head 与 code_current 标志）与待读 checkout HEAD 的比对结果。本集：活体 web/feishu 进程 git_head=18e30d78f、code_current=true，而 mirror root HEAD 0d52015d8 与 main 分叉且不含该提交；同一门禁 scope 常量在 checkout 读出两值、在运行根读出三值，证明 checkout 读数直接缺失一个真实模式，非权威。

## Short path
- 先解决唯一先决未知量『该机制行为由哪份代码定义』：发一次进程版本探针，取承载进程的运行 git_head 与 code_current
- 与当前 checkout HEAD/main 比对：一致→checkout 可读；分叉或不含运行提交→权威根改为 .releases/<运行sha>
- 只在权威根读门禁实现（scope 枚举、批量计划限额、材料投影规则、入口契约），一次性枚举全部判定常数
- 用候选材料真实规模对限额做结构性可行性判定，筛掉必然不可行的模式，得出唯一可行路径
- 入口可用性由既有实测回执（如他任务被 task_context_not_active 拒）与权威根契约共同判定，不重复探测已证伪通道
- 产出结论与精确审批/阻塞清单后停止，不在非权威根补读

## Stop conditions
- 已从与运行版本一致的代码根取得门禁判定常数与入口契约，每个未知量各有一次权威读取覆盖
- 同一常量在两个根读出不同值时，已采信运行根并显式声明更正，不再回头核对 checkout

## Verification
- 结论中引用的每条源码事实标注其代码根 sha；该 sha 必须等于承载进程回执的 git_head（或其祖先且 code_current=true）
- 凡此前轮次引用过非权威根的行号/常量，逐条标注作废并给出运行根替代读数
- 对限额的可行性结论只由权威根常数+真实材料规模推出，不用任何估算当资格

## Counterexamples
- 进程回执 code_current=false 或运行提交在本地不存在：无法把运行代码对应到本地树，需另行获取运行根，此时才允许宽搜索
- 问题只涉及任务自身未提交的候选内容/工作树差异：工作树本身就是权威，无需跳发布目录
- 门禁属非本方可读系统：读码法不适用，只能用单次正式探针实测资格
- checkout HEAD 与运行 head 同源一致：直接读 checkout 即可，不要多余跳到 .releases
