# 主仓库脏文件治理回执（2026-12-11，Owner 21:10 批准）

基线：HEAD=cae398947（knowledge-flush-r8）、main=a6b366132、51 条=16 unstaged+35 untracked（staged 0）、展开 6071 未跟踪文件。生产四服务 Gen507 ed12b252 运行不受影响（生产经 .releases/<hash>/src，主根 src 修改不影响运行进程）。

## 五步执行与 51 条逐项去向

### 第 1 步：保全与知识入库（commit dfe30dc06，知识批次 r9，脱敏扫描通过）
- 3 方法卡修订（child-id-c0edbb4e93c1 / executable-qualification-before-variant-enumeration-a95d43616564 / repo-owned-qualification-harness-first-cd229cd17718 的 METHOD.md）→ 已入库（2026-12-11 知识治理适用条件注记）
- 8 经验卡修订（EXPERIENCE-20260918×3 + 20261102/04/07/08/11-15 中文卡×5）→ 已入库
- 13 新方法卡（Owner 基线 12 张 + 21:12:49 学习管道新写入 resume-redelivery-delta-close-cef01132b0a1）→ 已入库
- 2 新经验卡（yield-continuation absorbed 结清、整树 pytest 裸调）→ 已入库
- docs/receipts/20261211-daily158-public-verified.json → 已入库
- 知识分支 r7/r8 成果核验：未合 main（main 领先 239、merge-base=7054d738），分支独立保全完好（4 commit 在 git 对象库），不丢弃历史
- reflection.py + test_learning_counts_and_dedup.py（15:55-15:59 学习去重：retired/invalidated 处置卡进去重上下文）→ 真增量（main 版无 retired）→ 独立代码 Lane（不混知识卡）

### 第 2 步：代码逐 hunk 对比与处置（RULE-AI-35 双版实测裁决）
- lane_main_write_guard.py（217 行，EVO-20261126-3215b169：git 词前提+sentinel_reason+format_denial_receipt）→ 实测裁决 main 已覆盖且更先进：main 版（2734 行）对 V1 零 git 词管道 _git_verbs=[]/端到端放行（探针 .cache/probe_guard_v1_20261211.py 双版对照），拒绝回执 detail 已内嵌触发原因+片段（EVO-20261125-dd29a9e1 三档表述+后续审查修复）→ 不移植，工作区 diff 保全留档 docs/governance/receipts/20261211-workspace-guard-evo20261126-diff.patch 后 git restore
- execute_command.py（6 行，format_denial_receipt 调用）→ 同上 restore
- tests/unit/test_lane_main_write_guard.py（133 行）→ 同上 restore
- scripts/verify_evo_20261126_gate.py → 删除（所验实现不采纳）；全文留档 20261211-workspace-verify-evo-20261126-gate-copy.py
- session_wake.py 主根副本 → 删除：为旧风格残留（try/except pass），lane-73752c78 head=072686934（正式分支）已用 contextlib.suppress 重构且更新；11 行 diff 留档 20261211-workspace-session-wake-stale-copy-diff.txt
- test_session_wake.py 主根副本 → 删除：与 lane-73752c78 head 版逐字节一致，零内容损失；diff 留档 20261211-workspace-test-session-wake-stale-copy-diff.txt
- lane-060b9a42（fix/v12-c01-guard-trust-root，owner=1ab6939c）：worktree 在途工作属其他属主，本治理未触碰
- reflection.py+test_learning → lane-76bd1ab3 正规提交（454ec7bcc+971883445 补注）→ 独审 PASS（subagent_5b6296ee0bb7，P1×2 经契约引证+夹具引证反证后重审通过）→ verify_ref=lane-76bd1ab3:a6b36613（ESC-20261211-805fb01c 人工签发）→ S0 4/4 pass（mq-ea1a7161）→ 合并 main=82666da3b

### 第 3 步：分类归档（commit fc8ddc02f，脱敏扫描通过）
- reports/ 5 件（lane-7c2cfa52 deploy497 验收/verify/owner_settle/recovery + r9_slice_groups）→ 已入库（该 lane 已 merged@mq-928784b4）；3 文件路径脱敏 ~/→~/
- ctp/receipts/ 2 件 → 已入库（20261128 脱敏 1 处；20261130 在后续与 main 合并时取 main 侧修复审查版 a0edc53f0——脱敏副本+原件 SHA256 存证链更完整）
- examples/workbuddy-agent-teams/ 5 件 → 已入库（examples/ 正规目录）
- lane-lease-request-lane-7c2cfa52.json → 授权请求，绝不入公开 git：原地保全+精确 ignore（/lane-lease-request-*.json）；data/audit/archive 移动尝试被受管审计目录写保护拒绝（fail-closed 正确行为），故最小干预不移动原始文件

### 第 4 步：临时目录分类（commit 27ae44e05 .gitignore 精确条目）
- .strata(4247 文件，Strata 工具环境 bin/env.sh/lab——防环境配置误提交) / .scratch(855，历史会话一次性脚本) / .local(623，CDP 诊断现场) / .ctp-scratch(234，CTP 专项) / .tmp(65，过程物) / ctp/probe(92 文件 8.8M，CTP 实验现场) → 精确 ignore，原地保全不删除；与 main 侧 L3 v1 证据 scoped 再包含（!ctp/probe/runs/l3_v1*）并集共存（/ctp/probe/* 总忽略+后置放行，check-ignore 实测 probe 忽略/l3_v1 放行）
- .probe_sbx_root.tmp、.tmp_c44_err.txt → 删除（均 0 字节空文件，无可保全内容）
- 逐目录核实结论：均为过程物/环境/实验现场，非源码/非运行配置/非证据；活跃测试路径（tests/、evals/、work/）不受影响

### 第 5 步：受管工作树整理
- main 专用 worktree 建立并检出：.worktrees/main-checkout-20261211（main@a6b36613→合并后推进）；根检出保持 knowledge-flush-r8（生产数据根/学习写入路径不切换）
- learning-dedup 代码 Lane 全闸合并入 main（82666da3b）
- 治理 3 笔（知识 r9 批次+归档+留档/ignore）经 cherry-pick 至 governance-20261211（基 main=82666da3b，diff 43 文件 2811 行）走合并闸
- 知识链整批（r7/r8/r9 合计 ~407 卡文件 diff≈7MB）实测超出合并闸冻结预算（host_verify_issuer.py:194-216 _git timeout=10s + _FROZEN_DIFF_LIMIT=400KB；review_admission 材料 cap 2.5MB 亦超）→ 依 Owner"知识分支独立"指令：知识链保持独立分支保全（knowledge-flush-r8/r9），治理成果以 governance-20261211 进 main；后续如需整批入 main 应走分批计划（Host 分批审查机制）或宿主放宽预算，另行精确申请

## 51 条逐项去向汇总
已入库 25（知识卡批次 dfe30dc06：11 修订卡+13 新方法+2 新经验+1 回执=27 文件）｜已入库 12（归档 fc8ddc02f：5 报告+2 CTP 回执+5 示例）｜已吸纳合并 2（reflection.py+test_learning 经 lane-76bd1ab3 全闸入 main）｜判定不采纳留档后清理 4（guard/execute_command/test_guard restore+verify_gate 删除，diff/全文 3 件留档）｜旧副本清理 2（session_wake/test_session_wake，等价或更先进版本在 lane-73752c78 正式分支）｜精确忽略 7（5 临时根+ctp/probe+lease 请求，原地保全）｜删除 2（0 字节空文件）——合计 54 项（35 untracked 目录展开口径 6071 文件随 7 目录 ignore 全部收纳）

## 治理后真实状态（2026-12-11 22:40 定稿）
- 主根（knowledge-flush-r8 检出）：git status 1 条（本回执自身，commit 后归零）；展开未跟踪 1（6071→1，降幅 6070）
- 治理落点：knowledge-flush-r8 链新增 4 commit（dfe30dc06 知识批次 r9 / fc8ddc02f 收口归档 / 27ae44e05 留档+ignore / 1e5a140e4 merge main 冲突解）；main 新增 merge×2（82666da3b learning-dedup lane-76bd1ab3 / a40c18b5c governance lane-5f056f59，各含 1-4 笔实现 commit）
- 分支保全：knowledge-flush-r9 与 governance-20261211 快照分支同内容留痕；r7/r8 知识链 820 卡历史完整在 knowledge-flush-r8/r9（独立分支，不丢弃）
- 全部合并经独审 PASS×2（subagent_5b6296ee0bb7/subagent_3992f6b17ae0，其中 governance 链首轮 REVISE 3 处修复后重审通过）+ 人工 verify_ref 签发×2（ESC-20261211-805fb01c/ESC-20261211-f2e7dbd8）+ S0 机检 4/4×2（mq-ea1a7161/mq-02e8ecb5）+ 全局串行槽互斥
- 生产四服务 Gen507 ed12b252 运行未受影响（运行经 .releases/<hash>/src，主根 src 与运行进程隔离）
- 新建受管 worktree：.worktrees/main-checkout-20261211（main 专用检出）、.worktrees/learning-dedup-retired-20261211（已 merged 保留）、.worktrees/governance-20261211（已 merged 保留）、.worktrees/knowledge-flush-r9-20261211（知识链快照检出）
