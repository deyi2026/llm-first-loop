---
method_id: pre-screen-external-artifacts-against-content-gates-before-first-commit-386c9109bfd9
name: pre-screen-external-artifacts-against-content-gates-before-first-commit
description: 把上一会话/外部上下文产出的报告类产物并入受管仓库时，产物按撰写环境约定书写，最常携带本机绝对路径、用户名等会被仓库内容准入钩子（如 git_security_scan 的路径规则）拒绝的内容；这些痕迹在读取产物时已可见，仓库的受管属性（治理回执提交、规则文档、lane 账本）也已可见。因此『仓库拒绝哪些提交内容』是首次提交前的先决未知量：用一次有界 grep 规则文档/扫描器配置拿到准入清单，对产物做语义不变的最小脱敏并自检零命中后再首次提交，而不是把预提交钩子当发现机制、靠被拦一轮再回炉排查。
aliases: 报告带本机路径提交被钩子拦, 并main前先脱敏绝对路径, 外部报告入库前查准入规则, 提交前先看安全扫描拦什么, 上一会话产物合并的合规预检
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:068f700c-1a64-4f60-97f2-6d84edb963dc:1453:ecb47f17ba72a85290c8
evidence_refs: learning:learn:8518af41233a
created_at: 2026-12-19T19:54:57.700622+08:00
updated_at: 2026-12-19T19:54:57.700622+08:00
---
## Trigger
要把外部上下文或上一会话撰写的产物（报告/清单/JSON）首次提交进带内容准入钩子或治理规则文档的受管 git 仓库。

## Discriminator
产物读取时已可见本机痕迹（/Users/…、/home/… 绝对路径、主机名、用户名），且目标仓库受管属性已可见（安全扫描钩子、治理规则文档在手、lane/合并回执账本）；两者都是提交前已存在的事实，足以把『先提交再看拦不拦』改为『先按准入清单预筛』。

## Short path
- 读产物时同步记下本机痕迹类内容（绝对路径、用户名、主机名）
- 一次有界 grep 仓库规则文档与扫描器配置，确认内容准入规则拦哪些特征
- 按清单做语义不变的最小脱敏（/Users/xx → <repo_root> 类占位符），原始稿留存库外保可追溯
- 首次提交前用同特征 grep 自检 0 命中（或显式跑扫描器 check 模式）
- 通过后再提交；若仍被拦，按拒绝 reason 做精确差分修复，不盲改重试

## Stop conditions
- 规则检索与特征自检均 0 命中 → 直接提交，停止预筛
- 仓库无内容准入规则且无扫描钩子 → 本方法不适用，正常提交
- 命中规则但脱敏会改变关键事实语义（路径本身是数据）→ 停止自动改写，升级属主/人工裁决

## Verification
- 首次提交未被 git_security_scan 类预提交钩子拒绝（exit 0）
- 脱敏后产物对路径/用户名/主机名特征的 grep 为 0 命中
- 脱敏前后行数与结构一致，结论、计数、sha256 等语义点未变

## Counterexamples
- 仓库无内容准入扫描、规则文档也无路径类规则 → 预筛无对象，不要为预筛而预筛
- 产物由本仓库自身模板/流程生成、已按仓库约定脱敏 → 直接提交
- 提交目标是不进 git 历史的临时载体（/tmp 脚本、未跟踪草稿）→ 不经过准入面，不适用
- 钩子只查密钥不查路径而产物只有路径 → 该钩子不会拦，预筛范围须与实际规则一致，过度脱敏反而破坏数据溯源
