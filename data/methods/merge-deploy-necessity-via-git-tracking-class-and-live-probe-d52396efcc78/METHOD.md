---
method_id: merge-deploy-necessity-via-git-tracking-class-and-live-probe-d52396efcc78
name: merge-deploy-necessity-via-git-tracking-class-and-live-probe
description: 当用户问一项刚做的改动（如 provider 注册、配置写入）『需不需要并 main / 部署』时，这是两个互相独立的未知量：(1) 改动是否落在 git 跟踪文件里——决定存在不存在可合并的提交；(2) 效果是否已在消费面上生效——决定还需不需要发布/重启。用 git 自身元数据回答 (1)：对改动 token 在 tracked 树内 grep、看 status --porcelain 有无 M 项、对具名配置查 check-ignore/.gitignore 规则；用探活回答 (2)：会话模型目录回执、服务端口 /v1/models、部署回执里的 git_head 与 main head 比对。不要全树内容搜索：token 会撞上 lockfile URL、评测事件日志、.env 备份等噪声，大树上还会超时。本卡与『先读声明配置』互补：那张卡定位权威配置，本卡裁决流程必要性。
aliases: 改了配置要不要合并发版, 本地生效了还需要部署吗, 未提交的改动要不要进主干, 怎么判断要不要走发布流程, 要不要重启服务才生效
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:3fde83c7-5a78-40b3-8968-43263ae45725:670:a27290ad71cab3424caf
evidence_refs: learning:learn:edbd0c177490
created_at: 2026-12-19T13:48:25.687905+08:00
updated_at: 2026-12-19T13:48:25.687905+08:00
---
## Trigger
用户就一项刚完成、很可能未提交的改动（本机服务/模型注册、配置或数据文件写入）提出『需要并 main 部署吗』『要不要发版重启』一类流程必要性判断，且该改动的效果已能在活体面上观察到（会话模型目录回执、端口探活回执）。

## Discriminator
进入宽搜索前已有两条当时可见的事实：(a) 目标 provider 已在两侧消费面生效——会话模型目录回执列出它，端口探活 /v1/models 返回其完整模型集；deploy 半边只剩『运行中进程会不会读到新文件』这个小未知量；(b) merge 半边是版本控制类问题：改动有没有落在 tracked 文件，git 元数据单命令可裁决（tracked 树内 grep、status --porcelain 的 M 项、具名配置的 check-ignore），无需枚举文件内容。

## Short path
- 探活消费面：读会话模型目录回执、curl 目标服务 /v1/models、取受管部署状态回执——未知量：改动是否已生效、部署代码是否已是 main。
- 直接问 git：对改动 token 在 tracked 树（HEAD 与 main）内 grep，并查 status --porcelain 是否有 M 项——未知量：存在不存在可合并的 tracked 变更。
- 若无 tracked 命中：读加载器源码的文件优先级定位具名本地配置，用 .gitignore/check-ignore 确认其未跟踪——未知量：运行时从哪读、该文件是否免提交。
- 比对部署回执 git_head 与 main head 及服务存活面——未知量：有无待发布代码。
- 核重启必要性：消费进程启动时间早于配置写入但接口已返回新条目 → 按请求读文件/热加载，无需重启；若接口仍旧值 → 重启未知量成立。
- 给出『不需并、不需部署』裁决加持久性提醒（仅本机生效、注册不完整的缺口），停止。

## Stop conditions
- 消费面探活均返回新配置、porcelain 无 M 项、具名配置命中 ignore 规则 → 裁决『不需并、不需部署』并停止。
- 部署回执显示 git_head 等于 main head 且服务存活 → 发布半边关闭。
- tracked grep 命中或 porcelain 出现 M 项 → 合并半边翻转为需走提交+评审+发布流程，停止排查、转陈流程。
- 探活返回旧值而文件已写入 → 不得推定生效，转入验证加载路径/热重载，重启未知量成立。

## Verification
- ignore 结论按 .gitignore 对应行核实，并用 git status --porcelain 确认该文件是未跟踪而非已修改。
- git_head 与 main 的一致性取自部署状态回执原文，不凭 git log 印象推断。
- 会话目录回执与端口探活的条目数相互印证后才能说『已生效』。
- 引用加载优先级时落到源码行号，不凭记忆。

## Counterexamples
- 改动落在 tracked 代码或 tracked 种子配置（porcelain 有 M 项 / tracked grep 命中）：确需提交、评审、发布，本方法裁决翻转。
- 消费服务启动时一次性加载且无热重载：探活仍旧值，不能以『文件已写好』推定生效，须实测或核代码后重启。
- token 过于通用、tracked 树 grep 也噪声大（命中大量测试夹具）：应限定路径（如 -- src/ data/）或改用 git log -S 定位引入提交。
- 改动尚未在任何活体面生效（目标服务未起或未接入）：探活 shortcut 不成立，须先走加载/启动验证。
