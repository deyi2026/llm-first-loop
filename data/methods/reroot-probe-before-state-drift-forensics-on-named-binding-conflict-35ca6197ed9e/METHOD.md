---
method_id: reroot-probe-before-state-drift-forensics-on-named-binding-conflict-35ca6197ed9e
name: reroot-probe-before-state-drift-forensics-on-named-binding-conflict
description: 受管门禁对命令/提交返回命名绑定冲突（*cas_conflict 类拒绝）时，先把它读作『本次调用的绑定参数与已钉死的受管身份不一致』，而不是『受管状态被外界改变』。判别依据：冲突码命中的比较维度（工作目录 vs 受管工作树绑定）恰是调用方自填字段；租约几秒前刚验证并钉死身份/版本，漂移先验极低；姊妹工具类的越权拒绝已披露授权根=绑定工作树。三者合取后只需把 workdir 纠正为授权根、原样重发一次即可定性；只有纠正后仍复现才升级为状态漂移取证（定点版本比对）。本方法纠正的浪费模式：为一个自致参数冲突发起敏感目录搜索、事件流/证据清单/协调状态轮询、错误码全文检索加整文件源码阅读的取证链。
aliases: CAS冲突是参数填错还是lane被人动了, 命令当前目录必须落在受绑定的隔离树里, 越权回执里已经写明授权根目录, 门禁冲突先纠正参数重试一次别急着取证, 租约刚核对过先怪自己的调用参数
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b1b4c701-deed-4ab9-a568-4081ef5bd884:1561:acf0c8dc25efa5373f04
evidence_refs: learning:learn:3b8fc4c6abaf
created_at: 2026-12-07T11:44:31.828300+08:00
updated_at: 2026-12-07T11:44:31.828300+08:00
---
## Trigger
已进入受管任务上下文后，命令/提交类门禁对本次调用返回命名绑定冲突拒绝（CAS 类 reason code），而该冲突的比较维度是调用方自填参数（如工作目录相对受绑定的 lane 工作树），且同会话另有姊妹拒绝回执披露了授权边界值

## Discriminator
拒绝码命中的是本次调用自带的绑定维度而非远端状态字段；同一会话几秒前刚验证 lease 有效并钉死 lane 身份/版本；姊妹工具类的越权拒绝已暴露授权文件根即 lane 工作树。三者合取把『环境哪里变了』缩成『我这条调用的 workdir 填错了』

## Short path
- 先核对冲突码指向的比较维度是否属于本次调用可自控字段（工作目录/路径/版本头），而不是队列槽、base SHA 等他方状态
- 从已见回执收集权威绑定值：租约钉死的身份/版本 + 姊妹越权拒绝披露的授权根（=绑定工作树）
- 把同一条只读命令的 workdir 改为该授权根，原样重发一次
- 成功 → 定性为调用方参数错误，直接接续受管提交（同一绑定已被证明有效，无需重签租约）
- 仍复现同一冲突 → 才升级为状态漂移假设，做一次 lane 版本/head 定点比对，决定对账或重签
- 以提交回执的 old_head/new_head/lane_version 逐字段核对收口

## Stop conditions
- 纠正参数后的重试成功：冲突已解释为参数错误，无需读门禁源码、无需重签租约、无需环境取证
- 纠正后同一冲突复现且 lane 版本确有漂移：转版本对账/重签流程，停止盲目重试
- 禁止为解释一个已命名的参数维度冲突而发起敏感目录、全库或全源码的取证扫描

## Verification
- 重试回执的 cwd 与绑定工作树的 realpath 一致
- 提交回执逐字段核对 paths、old_head、new_head、lane_version
- 冲突定性必须有回执级证据（成功回执或版本不匹配记录），不得靠推测

## Counterexamples
- 授权绑定值未被任何回执或租约披露（无姊妹越权提示）：无法确定正确 workdir，此时才应读门禁源码确定比较字段（如 preflight 的 realpath 等式）
- 所有工具类返回同一拒绝码与同一理由：这是 run 级 fail-closed 会话门控，应停并报告，不是单条调用的参数问题
- 冲突码指向他方状态字段（队列槽被占、base SHA 不符）且任务书已预告该排除项：按既定 blocked 交接处理，不重试
- 纠正后仍冲突且 lane 版本确被并发推进：真漂移，需版本对账/重签，重试无效
