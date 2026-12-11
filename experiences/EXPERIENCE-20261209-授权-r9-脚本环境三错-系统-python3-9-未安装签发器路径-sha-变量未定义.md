---
title: 授权/R9 脚本环境三错：系统 Python3.9、未安装签发器路径、SHA 变量未定义
scenario: V13 P0-1/2 交付轮（2026-12-06~09+08）：Owner 授权请求与 R9 准备阶段反复出现三类脚本错误——①误用系统 Python3.9（无 StrEnum，跑不了 .venv 3.13 代码）②引用未安装签发器路径 /Library/LFL-TaskHostIssuer/bindings（真实为 task-authority/bindings/<sha256(session_id)>）③SHA/lease_id 变量未定义先引用导致脚本失败或空值；完整 R9 job-e592d3dae40a4e578f1b 曾因 I001 格式失败（非PASS），修复（1行空行）后重跑
root_cause: 凭训练先验拼环境路径与解释器版本，未先取当前机器证据（issuer 源码常量、.venv 实际版本、变量定义顺序），违反 LFL 核心认知「可核事实先取当前证据」
solution: ①解释器一律用任务 worktree 内 .venv/bin/python（实测 3.13）；任何系统 python3 调用前先 --version 核；②签发器路径以 scripts/host_task_lease_issuer.py 源码 _BASE 常量为唯一真值（grep 后引用），绑定目录=bindings/<sha256(session_id)>/，机检走 RootOwnedTaskAuthority.discover_for_session 权威入口而非手拼路径；③脚本内 SHA/路径变量先定义后引用，一次性脚本按 RULE-AI-36 先落盘再执行；④R9 真实失败（如 I001）修复后重跑完整 R9，不把旧失败冒充 PASS
evidence: "job-e592d3dae40a4e578f1b 因 I001 失败（非PASS）回执；discover_for_session 权威机检 lease-b2ca5242/lease-672287fd 成功回执；ls /Library/LFL-TaskHostIssuer/bindings/ No such file or directory 回执；grep issuer 源码 _BASE=Path(\"/Library/LFL-TaskHostIssuer/task-authority\") 回执"
tags: [environment, issuer-path, python-version, rule-ai-36, v13]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-09T17:24:17.944598+08:00"
updated_at: "2026-12-09T17:24:17.944598+08:00"
---

环境三错连发，全部有真实回执：①Python 版本：系统 /usr/bin/python3=3.9 无 StrEnum，跑 V13 模块直接 ImportError——正确入口永远是任务 worktree 的 .venv/bin/python（3.13）；②签发器路径：/Library/LFL-TaskHostIssuer/bindings/ 不存在（ls 回执），真实绑定根是 issuer 源码 _BASE=/Library/LFL-TaskHostIssuer/task-authority（bindings/leases/states/public_key.pem/trust.json），引用外部路径前必须 grep issuer 源码取 _BASE 常量，不凭记忆拼 /Library 路径；③SHA 变量：脚本引用未定义变量导致静默空串/报错——凡 sha256/lease_id/head 变量先赋值后引用，一次性脚本先落盘再执行（RULE-AI-36），不用长 -c 内联。后续收口归属：现有 V13 恢复专项；不因本教训修改冻结候选外业务代码。