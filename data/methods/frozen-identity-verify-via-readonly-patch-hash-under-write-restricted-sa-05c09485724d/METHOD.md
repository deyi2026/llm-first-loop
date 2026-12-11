---
method_id: frozen-identity-verify-via-readonly-patch-hash-under-write-restricted-sa-05c09485724d
name: frozen-identity-verify-via-readonly-patch-hash-under-write-restricted-sandbox
description: 在写受限沙盒里核验冻结候选身份时，把『用哪个冻结工件核』当作先决未知量：合同若同时冻结 tree、patch、路径清单，优先选纯只读命令即可重算的面——git diff --cached | sha256sum 对冻结 patch= 逐字符比对，加 --name-only 清单对账，即可只读绑定 staged 内容身份；而 write-tree 等索引/树 plumbing 的锁文件位于父仓库 .git/worktrees/<name>/ 下（沙盒可写区之外），每条回执横幅早已声明『仅工作区与缓存可写』，其失败可预判，不应发起。无法只读复算的冻结值显式注记核验缺口，以等价只读面绑定身份，不静默弱化。
aliases: 沙箱里核身份别先碰要写索引的git命令, index锁权限被拒后改用只读哈希对账, 启动正式门禁前怎么只读确认staged内容没变, 树哈希只读算不出时用补丁哈希绑定身份, 冻结SHA在受限环境里的最省核验路径
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:5242:5a0e931d774db7d5ad7b
evidence_refs: learning:learn:f716623482c5
created_at: 2026-11-28T08:01:36.668771+08:00
updated_at: 2026-11-28T08:01:36.668771+08:00
---
## Trigger
合同冻结了同一候选身份的多个值（tree、patch、路径清单/计数），需在启动正式/昂贵门禁前核验身份并复用既有资格，而当前环境是写受限沙盒（每条工具回执横幅已声明仅工作区与缓存目录可写）。

## Discriminator
发起树复算前当时已有两条事实：(1) 前序回执横幅明确沙盒写权限仅覆盖工作区与缓存，而索引树复算必须锁父仓库 .git/worktrees/<name>/index.lock，在可写区之外——写型核验命令的权限失败可预判；(2) 合同自始冻结 patch=<sha>，它正是 git diff --cached | sha256sum 纯只读即可重算的同一身份面，配合 name-only 路径清单可等价绑定 staged 内容，无需写型 plumbing。

## Short path
- 第1步只跑只读核验：branch/base/staged计数/未跟踪项，随后 git diff --cached | sha256sum 与冻结 patch= 逐字符比对、--name-only 清单与冻结路径数对账——解决『staged 内容是否等于冻结候选』这一未知量
- 不发起 write-tree 等需写索引/对象库的 plumbing：其锁在沙盒可写区外；树值若只读算不出，在回执中注记『以 patch 哈希+路径清单等价绑定身份』而非硬试
- review_admission(action=status) 查询复用既有 PASS，比对 candidate_sha256 与冻结值一致——解决『旧资格是否可消费』
- 身份+资格均通过后按合同原样启动后台门禁（全门禁保留、从冻结路径生成精确白名单、独立回执文件、xdist 预算），回报 job_id 即结束短 Run
- 任一只读比对失配 → 直接 HOLD 报告真实差异，不进入启动分支，不改候选不重审

## Stop conditions
- patch 哈希与路径清单均与冻结值精确一致、既有 PASS 可消费 → 身份核验完成，按合同原样启动门禁
- 任一只读比对失配 → HOLD 并报告差异，不改代码、不重审、不启动
- 正式入口要求新的合法授权而旧资格不可消费 → HOLD 并报告真实拒绝原因，保留现有 PASS 与候选

## Verification
- git diff --cached | sha256sum 输出与冻结 patch= 值逐字符相等
- git diff --cached --name-only 清单与冻结路径逐行相等且计数一致（本集 24/24）
- review_admission status 回执的 candidate_sha256 与冻结值一致且 qualification=PASS、scope 覆盖将执行的面
- 无法只读复算的冻结值（如 tree）在最终回执中显式注记核验缺口与替代绑定依据，不静默弱化

## Counterexamples
- 环境对 .git 有正常写权限（无沙盒写限制）→ write-tree 直接复算索引树是合法首选；本方法的前提判别（横幅声明的写策略）不成立时不适用
- 合同只冻结 tree 哈希、无 patch/路径清单等只读可复算的替代面 → 不得用更弱的面静默替代，应注记缺口并按合同走有界提权请求或 HOLD
- 要核验的是行为/运行属性（测试是否绿、服务是否健康）而非内容身份 → 只读哈希无法替代实际执行，本方法不适用
- 核验与启动之间 worktree 可能被并发写者修改 → 单次只读对账不足以绑定启动时刻身份，需启动前再快检或配合锁机制
