---
method_id: per-claim-authority-probe-reconciliation-for-help-requests-0ad20aae7ecd
name: per-claim-authority-probe-reconciliation-for-help-requests
description: 跨会话协助/对账请求已给精确请求id并逐项点名待核事实（交付归属、旧线关闭、上游PR吸收、范围授权、成果保留）时：第一步按id直读请求记录而非枚举收件箱（大集合截断未必含目标条目）；再把正文逐项断言映射到各自权威面——lane账本按lane id、PR按编号、远端按ref、本地按worktree——每项一条定点只读探针，同类探针合并单个后台job一次往返；全部回执闭合且相互一致（如PR mergeCommit与远端main指针吻合）才按原通道逐项回执；任一面不可达或与断言矛盾即如实列缺口并停，不把请求方转述当证据，也不启用边界外动作补证据。
aliases: 收到对账求助怎么逐条查证, PR合没合进主线怎么确认, lane归属归谁账本说了算, 旧范围线关闭了没去哪查, 查不实就别硬回如实说明
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:1795:ef869bd428858e9ef91b
evidence_refs: learning:learn:77143c820d27
created_at: 2026-11-29T23:06:51.993550+08:00
updated_at: 2026-11-29T23:06:51.993550+08:00
---
## Trigger
任务或跨会话请求要求对某条已投递的协助请求做对账（核验交付归属、旧线关闭、上游吸收、范围授权、暂存成果保留），任务文本已逐字给出请求id/lane id等精确标识，且限定回复通道（按原请求回执）并列明禁止动作。

## Discriminator
当时已可见的两条收窄事实：(1)请求id逐字写在任务文本里，记录按id键址存放，可直读、无需集合枚举（首轮收件箱列表120条截断50条且不含目标，这次漏检本身就是转向直读的信号）；(2)请求正文逐项列出待核断言，且每项在环境里有唯一权威面（共享账本、PR编号、远端ref、本地worktree），每项一次定点只读探针即可闭合。

## Short path
- 按任务文本中的精确id直读请求记录（如 pending/<id>.json），拿到逐项断言清单、回复通道与动作边界；未知量：要核验什么、怎么回执。
- 断言→权威面映射：归属/唯一性/旧线关闭→按lane id在共享账本grep取最新记录；上游吸收与主线现状→gh pr view <编号> + git ls-remote；暂存成果与对象保留→本lane worktree的git status/cat-file。
- 同类探针合并为单个后台job（远端类一条命令链、本地类一条命令链），各一次往返取回全部回执。
- 用回执字段逐项闭合断言并交叉核对（PR mergeCommit==ls-remote main；请求点名的CI三文件⊆lane paths登记）。
- 全闭合→经原通道逐项回执并附凭证；任一项不可达或矛盾→如实列明缺口、停在动作边界内，不伪造闭合。

## Stop conditions
- 每项断言均有绑定权威面的回执（SHA/mergedAt/status/paths）且相互一致→回执完成即停。
- 任一权威面不可达、回执与断言矛盾且边界内无法闭合→如实披露缺口并停，等待裁决。
- 下一步将进入请求禁止的动作面（开发/提交/推送/部署）→立即停。

## Verification
- 结论表每行都能指出具体回执来源（账本行、gh JSON、ls-remote输出、git回执），无一行只靠请求方转述。
- 交叉一致性检查：PR mergeCommit与远端main指针吻合；请求点名的文件范围⊆lane paths登记。
- 回执后确认原请求state=resolved（或如实暂停），且本run零边界外副作用。

## Counterexamples
- 任务未给精确id、只有主题描述，或需要发现相关/重复请求时：集合枚举或搜索才是正确入口，'按id直读'不适用。
- 断言没有点名权威面、或只剩请求方转述：逐项定点核验无对象，须先定位权威面或如实说明不足，不得照抄转述回执。
- 多条候选lane/记录对同一交付存在竞争声明，或账本与远端回执相互矛盾：需要跨面交叉裁决流程，单点探针不足以闭合。
- id键址/store布局未知、手头工具仅支持搜索：先解析命名方案再定点，不能凭空猜路径。
