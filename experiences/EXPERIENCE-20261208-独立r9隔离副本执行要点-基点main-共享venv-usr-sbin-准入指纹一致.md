---
title: 独立R9隔离副本执行要点：基点main、共享venv、/usr/sbin、准入指纹一致
scenario: Owner授权独立执行方在非注册隔离副本上为冻结候选执行正式R9（review_admission full_test + bash scripts/ci_gate.sh）；副本从worktree克隆、依赖/PATH需自行准备、准入对workdir材料形态有确定性要求。
root_cause: ""
solution: 按准备清单逐项执行（见body）；两次环境缺口失败均据根因修正后经新准入干净重跑，终局CLEAN。
evidence: job-e98adb76149640ec99a2（uv-lock venv缺mujoco收集ERROR）、job-24db7c93286143fbbc5e（PATH漏/usr/sbin→lsof假红+D-B2-09对账阻断）、job-c43656c1ee444c4fa429（修正后CLEAN）、review_host_admission.py源码merge-base基点逻辑（候选树6480-2300行段）与full_test_no_delta两次拒绝回执
tags: [R9, ci_gate, review_admission, 隔离副本, env-i, mujoco, usr-sbin, no_delta]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-08T22:28:47.212016+08:00"
updated_at: "2026-12-08T22:28:47.212016+08:00"
---

在受管隔离副本（非注册冻结树）上执行正式R9全量门禁的完整方法与两个实测坑：

【准备清单】
1. 副本：git clone --no-hardlinks <冻结worktree> <.tmp-ci下唯一目录> → checkout --detach <候选HEAD> → 复核 rev-parse HEAD/'HEAD^{tree}' 与候选一致、porcelain为空。
2. 依赖面：直接用 ci_gate 自身定义的主仓共享 .venv（脚本PY解析与PYTHONPATH=$ROOT/src钉树逻辑），命令里显式 PY=<主仓>/.venv/bin/python。不要用 uv sync --frozen 私建venv替代：实测 uv.lock 不含 mujoco 等带外依赖，embodied_m1/m2 测试收集即 ModuleNotFoundError（16文件ERROR）。
3. env -i 白名单必须含 /usr/sbin:/sbin：macOS lsof 在 /usr/sbin/lsof，漏掉会使 test_browser_attestation_v01::test_attest_dead_port_fail_closed_real 等真实执行lsof的测试出 FileNotFoundError 假红（全套18364仅此1红，D-B2-09串行复现→红数对账0登记→fail-closed阻断）。推荐：PATH=/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin:/usr/sbin:/sbin。
4. 私有HOME/TMPDIR/空LFL_RUNTIME_ROOT 三个空目录预置于 .tmp-ci（workspace内、gitignore内），确保不触生产数据。
5. 关键坑：full_test准入的审查基点=merge-base(HEAD, 裸名"main")（裸名只解析本地refs/heads/main；解析失败则base=HEAD→delta恒空→full_test_no_delta拒绝）。从worktree克隆的副本只有fix分支，必须 git branch main origin/main（=主仓main，零伪造）后准入才受理。
6. 流程纪律：命令（含env -i形态）变更即变更准入指纹→必须重新review_admission start→新PASS后才执行；执行与准入workdir/command逐字节一致；失败轮如实归因，不豁免不登记红项不钓鱼重跑——仅"确定性环境缺口已修正"才构成重跑正当性。

【验证】lane-0f8ba329候选8397a363（tree de6c09fb）：第3轮准入 subagent_02052ed71edb PASS + job-c43656c1ee444c4fa429 exit=0 CLEAN（18153 passed/208 skipped/3 xfailed，pyright complete）。