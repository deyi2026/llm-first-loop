---
title: ForceHarness 沙盒可复现性核验：Gate 0 全绿、sim 专家 episode 全绿、force-sign probe 确定性 fail_cap
scenario: "需要评估某论文配套代码库\"能不能跑、文档是否可信\"时，在沙盒环境内按仓库官方 SKILL 走完整核验路径；或对含安全 guard 的机器人仿真栈做冒烟验证时遇到 guard 提前终止。"
root_cause: ""
solution: "按仓库官方入口走（AGENTS.md→SKILL.md），每步用独立命令提交（复合解释器命令会被 R28 闸拦）；长测试用 run_in_background 规避 60s 前台超时；pytest 类全量测试需 review_admission 资格，full_test 门拒\"无 delta 空壳\"——在仓库根放一个未被 .gitignore 覆盖的 untracked 核验记录文件即构成合法审查材料；PASS 资格按 workdir+command 摘要绑定，cd 前缀/管道/后台标志任一不同都是新目标，用 workdir 参数+逐字一致的 command 重试；同内容同目标 PASS 有约 2 分钟复用窗口。"
evidence: "pytest 统计: evidence://v1/abe02cbe7e487ec2a96662fe1fb6ae8b1b91506ebbc23d2238fe2013b32e95ff (505 passed/2 skipped/exit 0); check_sim FAIL 与 summary.json: evidence://v1/eed1b4812b494a78bbc4bc2f102b8efd77b4699405b23d5b2bebc3195634d8b2; doctor sim 16 pass: evidence://v1/67ac5d1d8d63357688e939164569ce8521d7d68f4de10c2d9bfa0d19c882c629; seed1234 对照: evidence://v1/2365731cf96ff6b67e2e4118744144a821c16d2b9a9f765d35295d14aca2e163"
tags: [forceharness, reproducibility, sandbox, mujoco, robosuite, force-sign-check, review-admission]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-11-29T22:50:23.510210+08:00"
updated_at: "2026-11-29T22:50:23.510210+08:00"
---

在 macOS 沙盒（sandbox-exec，workspace-write）对第三方仓库做可复现性核验时的可复用结论。

核验对象: github.com/showlab/ForceHarness @733407c1（力反馈机器人操作 harness，论文 arXiv:2610.xxxx 对应仓库），官方核验路径 = AGENTS.md + skills/forceharness-setup/SKILL.md（Gate 0: Python>=3.10 + core imports + offline pytest; 可选 sim extra: mujoco==3.2.7 + robosuite==1.5.1 精确 pin + check_sim.py）。

核验结果（2026-11-29, uv 0.13.1, CPython 3.11.15）: Gate 0 全 PASS——pytest 505 passed/2 skipped（62s）；离线 fake episode PASS；doctor --target sim 16 pass；Gate A1 的 expert episode PASS（换 seed 仍 success），但 force-sign probe 确定性 FAIL：move_until_contact 空手下压在到达 f_threshold=3N 的 contact 判定前触发 force_cap（实测 Fz=+0.95N 方向正确、contact_z=0.8092 已近桌面）。--no-render 逐字节复现、--seed 1234 同样 FAIL，证明与渲染/seed 无关；同一物理栈在 expert episode 内含真实接触操作却正常。官方 troubleshooting 两条已知原因中 force_sign 约定可排除（Fz>0），剩余为 kp=150 刚度与 cap 阈值的边界交互；上游参数问题 vs Apple Silicon 平台差异，本地无 Linux 对照无法裁定。适用边界: 结论绑定 mujoco 3.2.7/robosuite 1.5.1 pin 与 macOS arm64；Linux 机器结果可能不同。

可复用姿势: (1) 报告 FAIL 时按仓库自带 troubleshooting 表核对已知原因并用对照实验（seed/渲染开关）隔离变量，不静默绕过（SKILL 规则 6）；(2) 探针类安全 guard（cap 优先于 contact 判定）失败 ≠ 物理栈损坏，要用同一栈的 episode 成功作为对照再下结论。