---
method_id: unresolvable-reason-probe-resolver-namespace-then-materialize-local-ref-3012a9aa646a
name: unresolvable-reason-probe-resolver-namespace-then-materialize-local-ref
description: fail-closed 门禁以『命名项 unresolvable』拒收后，第一未知量不是『再猜缺什么』，而是『解析器在哪个命名空间按名找这个项』。先做一次确定性存在性探针（symbolic-ref / show-ref / branch --list）定案：为钉死 SHA 准备的 detached clean clone 天然缺目标本地分支 ref，物化（checkout -b 到已验证 commit，不产生新内容）后原样重试即通过。第二次同码拒绝且上一次修复已确认生效（fetch 成功却仍拒）＝命名空间假设被证伪的判别信号，切换下一命名空间并同样先探针。与『缺字段→机械补值重发』的合同差分（ec5de70cbb1c）属不同拒因类别，勿混用。
aliases: git push 说找不到来源分支, 建本地分支再重新送审, fail-closed 拒收后的存在性检查, 同样的拒绝码第二次出现怎么办, 审查说引用无法解析
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:2ba8615b-77fb-4650-b17d-704bf66e24a2:712:8832536a465e10c66e14
evidence_refs: learning:learn:eddcaf38f56b
created_at: 2026-11-29T06:41:57.084392+08:00
updated_at: 2026-11-29T06:41:57.084392+08:00
---
## Trigger
受管/fail-closed 门禁拒收动作，回执 reason 是『某具名项不可解析』类自述错误码（如 push_source_commit_unresolvable_fail_closed），而非缺字段或策略违规；工作区是为钉死特定 SHA/commit 准备的隔离 clean clone，动作即将原样重试。

## Discriminator
拒因点名的是『解析器找不到的具名项』而非缺失字段；HEAD 本身可解析（rev-parse 成功）而 push source 解析失败，说明缺的是操作按名查找的 ref 而非 commit 本身；钉死 SHA 场地的 clone 天然无本地分支。一次确定性探针即可定案：git symbolic-ref HEAD / git show-ref --heads / git branch --list <branch>。第二次同码拒绝且 fetch 已成功建好远端 tracking 却仍拒，即证伪『缺 remote-tracking』假设、把缺失面锁定在本地分支命名空间。

## Short path
- 读拒因并分类：unresolvable 型→走本方法；缺字段/策略型→机械差分修复，不探针
- 一次确定性存在性探针，确认解析器命名空间（本地分支 ref）中该具名项是否存在
- 不存在→在已验证 commit 上物化（git checkout -b <branch>，不产生任何新内容）；已存在→跳过物化直接重试
- 原样重试被拒动作，参数不变
- 若再现同码且上次修复已确认生效，把上次命名空间假设记为被证伪，切到下一命名空间（本地 ref→远端 tracking→凭据/权限）并同样先探针再动

## Stop conditions
- 探针显示具名项已存在且指向已验证 commit → 直接重试，不再物化任何东西
- 具名项存在但指向与已验证 commit 不一致 → 停止，先裁决分叉/远端头，勿 checkout -b 或强推
- 拒因转为合同/策略差分（缺字段、须整量受审）→ 切换差分修复，停止探针循环
- 两个命名空间假设均被证伪且无可继续探的面 → 停止重试，走回执/权威通道升级

## Verification
- 重试回执 accepted:true，且回执中的 push_src_commit/push_remote_commit 与本地已核 SHA 对逐一相等
- 物化后的本地分支 HEAD == 已验证 commit 且 git status 干净，无新增内容
- 每次假设切换都引用上一条工具回执作为证伪证据，不凭感觉换方向

## Counterexamples
- 拒因是命名缺失字段且取值可从上下文机械补齐（合同差分类，如缺 paths/缺 tag）→ 直接补值重发，探针是浪费
- 解析器查找面在远端/权威侧（如 push_remote_commit_unresolvable、远端分支无权限创建）→ 本地物化无效，走回执点名的补救通道
- 本地分支已存在但指向与已验证 commit 分叉 → 不可盲目建分支，先做分叉裁决再定动作
- 同动作从未被该门禁拒过且 clone 非钉死 SHA 场地 → 无缺 ref 先验信号，先读拒因字面量再决定是否探针
