---
method_id: digest-bind-external-evidence-to-gated-artifact-fail-closed-d6c0e313a35e
name: digest-bind-external-evidence-to-gated-artifact-fail-closed
description: fail-closed 门禁/opt-in CLI 接受对具体冻结工件的事实断言型外部输入（env 指向的依赖边文件、JSON 事实文件：依赖图、scan PASS、receipts closed）时，文件存在或调用方声明不构成信任。门禁侧本就已计算工件身份（full diff sha256、changed_paths_sha256、pending 集 binding_digest）：要求输入 v2 schema 携带并匹配这些 digest；任一绑定缺陷（不可读/schema 错/旧格式/外来 digest/缺扫描器身份）→ 命名 reason 的 ValueError→保守回退全组合（单元只多不少）或 HOLD。门禁自己能实测的事实（真实 git ancestry/HEAD）应计算取得，不得包装成外部断言回流。
aliases: 外部证据文件怎么才算可信, 防任意依赖图被当权威, scan PASS 要绑定待推提交集, 调用方 JSON 伪造怎么挡, 证据绑定 digest 不匹配时保守回退
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:2069:1eb84be071bc0878a76e
evidence_refs: learning:learn:c5ca09bb1322
created_at: 2026-12-07T09:34:57.231515+08:00
updated_at: 2026-12-07T09:34:57.231515+08:00
---
## Trigger
fail-closed 门禁或 opt-in CLI 接受对具体冻结工件/待推集合做事实断言的外部输入（env 指向的边文件、CLI JSON 文件），且当前输入是无绑定的裸断言（任意依赖图、裸布尔 PASS）被视为可信权威。

## Discriminator
门禁代码路径/回执中已经存在工件的规范身份 digest（material/full diff 的 sha256、规范化变更路径集 digest、bind_pending_set 产出的 binding_digest）；任何对同一工件断言事实的外部输入都可被机械要求嵌入同值 digest 并匹配——『是否携带绑定字段』在信任决策之前即可判定，无需采信供方自述。

## Short path
- 用已在手的变更 SHA 做 git show --stat 拿显式路径清单，直接定位两个输入的消费点（env 变量与 CLI flag 所在文件），不按记忆猜路径。
- grep 具名接口符号到定义/消费行，只读消费区域与合同模块，列出每个输入断言的事实与门禁侧已计算的规范身份 digest 的对应关系。
- 设计绑定 schema：schema 标签 + material_sha256 + changed_paths_sha256 + 非空来源声明；scan 证据须带 objects_digest==本次 pending 集 binding_digest 与扫描器身份；closed 须引用具体 receipt_refs。
- 全部绑定缺陷一律命名 reason 后 fail-closed：边文件缺陷回退现行全组合计划（覆盖只增不减），preflight 证据缺陷 HOLD，不静默放行。
- 构造绑定缺陷正反例测试矩阵，跑定向测试+全模块回归+lint；lane 路径内显式提交，确认默认 OFF 路径字节级不变。

## Stop conditions
- 每个具名外部输入要么携带匹配绑定、要么 fail-closed 到回退/HOLD，不存在『给了文件就采信』的第三态。
- 绑定缺陷测试矩阵与全模块回归全绿；未 opt-in 的默认路径语义零变化。
- 已产出 lane 登记与提交回执；不得据此宣称功能已启用或任务 done（默认 OFF 未变）。

## Verification
- 构造五类缺陷（不可读/schema 非法/旧格式无绑定/外来 objects_digest/缺扫描器身份），逐一断言返回具名 reason 且结局保守：回退后单元集是旧计划的超集，或 HOLD 拒绝。
- 全模块回归与 lint 回执在案；diff 确认默认分支与未 opt-in 行为零改动。
- 回读 commit/lane 状态确认仅改动声明过的路径清单。

## Counterexamples
- 外部输入描述的对象在本地无法计算身份 digest（咨询性说明、人工 prose）：应改为供方 provenance/签名链裁决，而非伪造 digest 字段。
- 输入必须在工件冻结前评估（身份尚不可计算）：不能要求 digest 匹配，改用冻结后的分阶段绑定或补审。
- 事实由门禁自身可直接实测（真实 git ancestry/HEAD 查询）：应计算取得，不该引入外部断言文件，本方法不适用。
- 输入是普通配置（超时、开关值、阈值）而非对具体工件的事实断言：属参数校验范畴，无需工件绑定。
