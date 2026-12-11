---
method_id: not-implemented-declaration-ends-executor-hunt-execute-in-managed-envelo-d1689bec32e7
name: not-implemented-declaration-ends-executor-hunt-execute-in-managed-envelope
description: 受管流水线中找不到执行物理动作（merge/部署/推送）的自动化器、正准备做全库内容扫描或深读邻近流程工具时：若该层自己的声明合同（store 模块接口/具名错误类/docstring）显式写着『未实现』并注明防误认自动化，这份声明就是对『隐藏执行器是否存在』的权威否定答案——停止发现。执行者接缝=本 run 被授权的操作者本人；受管信封=该层实际提供的保护（confirm 状态迁移持有全局串行槽、CAS 版本字段、终态记账入口）。物理动作只在信封内做：confirm 抢槽→带旧值 CAS 的原子动作→done 回写释放槽；不发明第二把锁、不做裸写、不再用解释器载荷探针。
aliases: store 说不做 merge 那谁来执行, 找不到合并执行器要自己动手吗, 没有自动化执行器就抢槽自己干, 显式未实现是权威答案别再扫库, 在受管信封内手工执行物理动作
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:209:91ad2f9f6927d8abc83a
evidence_refs: learning:learn:063704c29af1
created_at: 2026-12-09T07:38:15.297296+08:00
updated_at: 2026-12-09T07:38:15.297296+08:00
---
## Trigger
任务需在受管队列/账本流水线中完成一个物理步骤（合并、部署、推送），但被点名的正式入口工具链看似不含执行该步骤的自动化器，搜索开始向全库内容扫描（机制关键词）、超时/无命中扫、邻近流程工具整文件深读扩散

## Discriminator
受管层自身声明合同中出现『显式未实现』+具名拒绝错误类（docstring 明言防止误以为已自动化）——当时即可读作：无自动化执行器可找，执行者角色归被授权操作者；同份合同还显示互斥由状态迁移本身承载（confirm→merging 即持有全局槽），无需再取进程内第二把锁

## Short path
- 从被点名正式入口所属的 store/模块出发，一次代码结构查询读其声明接口（动作集、错误类、docstring、槽语义），不做全库内容扫
- 把『显式未实现+具名错误类』读作权威否定：没有隐藏执行器，本操作者即执行者
- 列出信封保护：哪个状态迁移持有/释放全局槽、CAS 版本字段、终态记账方法
- 槽内执行：confirm 抢槽 → 物理动作带旧值 CAS 原子完成（如 update-ref 旧值=当前 main）→ 独立命令复核真实结果 → done/回写释放槽
- 回执与声明合同逐项对账：状态迁移、版本号、槽释放均符合预测

## Stop conditions
- 已读到 store/门禁层声明合同：动作集、具名错误类、槽语义齐备——机制发现即止，转入执行
- 物理动作已在槽内以 CAS 完成、独立复核与预期一致、done 已回写且槽释放——不再追加确认动作

## Verification
- 物理动作后用独立命令复核真实结果（rev-parse/log）等于 CAS 预期值
- 账本终态与声明状态机一致（merging→merged、version+1、slot 空闲），共享工作树与其他 lane 零副作用

## Counterexamples
- 『未实现』声明已过时或仅限 store 层：环境中实际存在可达且已授权的执行器/服务（如文档提到的 P2b 执行器真实部署）——应调用它而非亲自执行
- 物理动作超出本 run 授权信封（受保护远端 push、缺部署审批的发布）——『未实现』不构成亲自执行许可，须走精确审批/正规申请
- 拒绝是条件式（能力存在但本情形被禁，如缺凭证/身份门槛）而非 blanket 未实现——那是待满足的缺口，按权限面合同方法处理，不适用本方法
- 声明合同本身缺失或矛盾、无法读到权威接口时——本方法前提不成立，需先做有界定位发现
