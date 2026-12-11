---
title: macOS 沙箱下判定并收敛 LFL 陈旧持锁 CLI 进程（deployment_generation_changed）
scenario: 收到「CLI · 存在待升级进程 / pid … gen … deployment_generation_changed」告警，需要确认该进程是否仍有在途工作、是否可安全终止，以及终止后如何验证收敛。沙箱内 ps 为 setuid 被拒（EPERM），全局 lsof -w 返回空。
root_cause: ""
solution: 1) 定位权威面：注册表在 <data_dir>/runtime/cli-processes/cli-<pid>-*.json，每个文件由进程自己持 LOCK_EX；cli_process_view() 用 LOCK_SH|LOCK_NB 探测，无存活 owner 的残留文件直接跳过（崩溃残留不算活 CLI）。2) 取进程事实用 lsof -p <pid>（不用 ps）：看 0u/1u/2u 是否指向 TTY（=交互式 CLI 而非服务 worker）、是否持有 data/ 下除注册表外的文件、是否有 TCP/UDP fd。3) 空转判据（本次同时满足）：无网络 fd（无在途模型请求）+ data/runtime/cli-mutations/ 无租约 + 未打开任何 session 状态文件 → 无在途写入。4) 判定是否被闸自锁：cli_admission 比对启动代次与当前 desired，不一致即抛 deployment_generation_changed，该 CLI 已无法受理新 Run/写入。5) 收敛动作：kill -TERM <pid>；register_cli_process 的 finally 会 unlink 注册行；即使残留也会被探测判为非活。6) 验证：cli_process_view → state=not_running/uncertain=0；再复核 service_control status 四服务 pid 与 verify outcome 未变（终止 CLI 不应波及托管服务）。7) 诚实边界：coverage=registered_cli_processes_only，沙箱无法枚举未登记进程（ps EPERM、全局 lsof 空），只能声明注册面已清空，不能断言无未登记旧进程；交互式 CLI 需运维自行重开（venv 指向当前 release 时新 CLI 会登记为 identity_matches_target），不要用后台常驻进程冒充。
evidence: "本次实测（2026-11-28）：注册表 data/runtime/cli-processes/cli-36732-g5237ahd.json 内容 generation=457 / code_root=.releases/a462389… / git_head=a462389；lsof -p 36732 显示 fd 0u/1u/2u=/dev/ttys002、仅 fd 3u 为注册表文件、无 TCP/UDP；data/runtime/cli-mutations/ 为空；kill -TERM 后 lsof 无输出且注册目录清空；cli_process_view 返回 {'state':'not_running','processes':[],'uncertain':0}；service_control status 四服务 pid/verify outcome 前后一致。代码依据：src/llm_loop/runtime/cli_processes.py（unlink/lock 探测/summary 语义）、src/llm_loop/runtime/cli_admission.py（generation 绑定与 deployment_generation_changed）。"
tags: [runtime, cli-processes, deployment-generation, macos-sandbox, ops]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-28T16:22:08.088068+08:00"
updated_at: "2026-11-28T16:22:08.088068+08:00"
---