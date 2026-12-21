---
method_id: cross-check-receipt-base-identity-then-classify-drift-by-ancestor-probes-e2327cffb70f
name: cross-check-receipt-base-identity-then-classify-drift-by-ancestor-probes
description: 复用既有验证回执（gate/审查/账本）为以当前 main..head 为目标的动作背书时，回执内钉住的每个身份字段（candidate/head/tree 之外还有 base_sha）必须与当前已核实的基准逐一比对，不能只核对手方断言过的字段。任一字段不等即是第一判别事实：用两条 merge-base --is-ancestor 双向探针把关系唯一分类为落后（main⊂base）/领先/分叉（互不为祖先），再用 diff main..base 量化差异路径占 main..head 的比例作为证据覆盖缺口。不得把 exit-0 回执默认当作覆盖当前基准的证据。
aliases: 回执base和main对不上, gate回执基准过期, 旧回执能背书当前合并吗, merge-base双向探针定方向, 本地main落后交付基线
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:1244:7edd2651625885efaeef
evidence_refs: learning:learn:19944b1182f5
created_at: 2026-12-18T17:30:58.517224+08:00
updated_at: 2026-12-18T17:30:58.517224+08:00
---
## Trigger
任务依赖一份既有回执/账本记录支撑以当前集成分支（main..head）为基准的动作，且该回执 JSON 同时钉住 base 与 candidate（或 head/tree）多个身份字段，而交接方只断言了其中部分字段一致。

## Discriminator
读取回执当下即可机械比对的字段值：回执 base_sha 与已核实 main SHA 逐字不等（本集 82c8dca0 vs c5d72ace）——两个值在同一次 read_file 前后均已在手，无需任何后续信息。

## Short path
- 先完成点名的身份核实（rev-parse main/HEAD/tree）与 plan 查询，取得当前基准值
- 直读交接给定的回执路径（r9_gate_last.json 与 *.exit 标记文件），不做目录级枚举
- 逐字比对回执内全部身份字段；发现 base_sha ≠ main 即停住，把『方向』当唯一未知量
- 两条 merge-base --is-ancestor 双向探针（base→main、main→base）分类落后/领先/分叉，必要时第三条补 base→head 闭合证据链
- diff main..base 枚举差异路径并与 main..head 求交集，量化回执未覆盖的范围
- 把不一致作为前提偏差写入报告交人工裁决，issuance 类后续动作维持阻断

## Stop conditions
- 回执全部身份字段与当前基准逐字一致 → 正常继续流程，无需探针
- 方向已分类且覆盖缺口已量化 → 上报即止，不重跑 gate、不移分支、不 fetch（未授权时）
- 双向探针显示互不为祖先（真分叉）→ 升级为冲突上报，不尝试本地调和

## Verification
- 两条探针的退出码均留痕，分类覆盖全部三种拓扑（落后/领先/分叉）
- 覆盖缺口用 main..base 与 main..head 的路径交集数量表达（本集 6/8 条路径在回执基准前已变更）
- 报告将 base 失配明确标为『与前提不符、需用户裁决』，不默认回执有效覆盖当前 main..head
- 比对前先做全长 SHA 归一化，避免缩写/大小写造成假阳性或假阴性

## Counterexamples
- 回执只有单一身份字段（纯产物哈希、无 base 字段）→ 无从比对也不造基准，按 candidate 比对即可
- 任务本身就把回执的 base 钉为本次集成分支（即 base 是既定基准）→ 字段本应相等，方向探针多余
- candidate_sha ≠ head（回执绑定另一候选）→ 属证据整体失效需重跑/重审，不是拓扑分类问题，本方法不适用
- 浅克隆或历史改写环境使 merge-base 不可靠 → 改用权威源的显式比对，不采信本地探针
