---
method_id: consume-declared-write-surface-before-probing-external-move-destinations-c20aada9566c
name: consume-declared-write-surface-before-probing-external-move-destinations
description: 沙盒化受管环境在每条回执横幅（task roots；write isolation only）与租约 resources 动词表里已声明本会话的写权威面。需要对工作树外目的地做移出/清理类写动作且遭权限拒绝时，先消费这些已在手声明回答『哪里可写』：目的地在声明面外即属权限边界事实，应把动作改派给拥有该边界的执行方（宿主层/重绑定后的新 Run），如实记为阻塞并保全现场，而不是按不同目的地连续枚举重试。目的地在声明面内仍被拒时才另查具体原因。
aliases: Operation not permitted 换个目录重试有用吗, 怎么知道沙盒允许我写哪里, 残留目录移不出工作树怎么交接, 写隔离环境清理临时产物, resources 白名单能不能当权限依据, 碰壁就换路径试是浪费调用吗
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:3950:f0d73f6cd45dd2817c62
evidence_refs: learning:learn:10142216d926
created_at: 2026-12-09T09:26:58.146088+08:00
updated_at: 2026-12-09T09:26:58.146088+08:00
---
## Trigger
要在写隔离沙盒内把产物/残留目录移出工作树（或任何指向声明写面外路径的写类动作），首个外部目的地即遭权限拒绝，且回执横幅与租约资源表已在手。

## Discriminator
首次移出尝试之前即可见：每条回执横幅写明 task roots; write isolation only; reads/network unrestricted，租约 resources 仅列本工作树一个项目资源并附动词白名单——所有设想的外部目的地都不在声明写面内，换目的地重试不可能改变结果。

## Short path
- 从已有回执读声明写面（横幅+租约动词表），一次性回答『本会话可写哪里』这一未知量
- 判定目的地越界→不改写、不换目的地；改派宿主层执行并附保全/溯源要求的精确命令，记为真实阻塞
- 核残留不影响候选：git status 仍为未跟踪项、候选 tree 哈希与已测基线一致（未跟踪内容不进 tree）
- 继续声明面内的流水线：冻结 checkpoint、按 reason code 修复审查准入、落盘交接状态
- 越界动作到『分类+改派完成』即停，不再消耗探测调用

## Stop conditions
- 声明面已判定目的地越界：停止一切移出重试，转为阻塞记录+宿主改派
- 目的地在声明面内仍被拒：转为排查文件级/路径级原因，禁止退回换目的地枚举
- 残留已确认不污染候选 tree 与门禁（untracked+tree 哈希不变），不再为搬移花费会话内动作

## Verification
- 复核被拒路径不在租约 resources 任一根内、横幅确含写隔离声明，二者齐全才可定性为权限边界
- 回执外层标 success/退出码 0 但 stderr 含拒绝信息且事后 git status 未变时，一律按失败对待（以 stderr+事后状态为准）
- 交接回执中给出宿主可执行的确切保全命令与全部残留路径，保证可溯源

## Counterexamples
- 沙盒 profile 明确放行部分外部路径（如 /tmp 可写、仅用户库目录受系统限制）时：一次 EPERM 不能外推为全部越界，须按声明面分流，被放行的目的地可直接使用
- 目的地在声明面内（工作树子目录或另一租约资源）仍被拒：属文件权限/大小写等局部问题，应就地排查而非改派宿主
- 横幅未声明写隔离（读写均 unrestricted）时出现 EPERM：更可能是目标路径系统级权限问题，按具体原因排查，不套用本方法的边界定性
