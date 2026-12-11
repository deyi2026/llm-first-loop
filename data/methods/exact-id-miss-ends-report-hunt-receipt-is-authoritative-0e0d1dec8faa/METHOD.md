---
method_id: exact-id-miss-ends-report-hunt-receipt-is-authoritative-0e0d1dec8faa
name: exact-id-miss-ends-report-hunt-receipt-is-authoritative
description: 终态回执是审查结果的权威载荷；它缺期望字段时，先确认载荷结构（至多一次无等待复核），对可能的报告产物只做精确身份探针：按已知命名约定精确文件名读取一次，再用完整child_id精确glob收尾，每候选位置各一次。精确身份否定加机器"停止该路径"提示即构成缺席结论——更宽的前缀/通配枚举无法复活一个全ID已缺席的记录，只会扫出一堆他人文件并烧掉预算（本集含一次60s超时）。缺席即如实上报，不编造内容。
aliases: 终态结果没带findings去哪拿, PASS后哪里看P0P1明细, 报告文件404还继续找吗, 通配符大扫除有用吗, 搜不到就明说没有
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:39d101a5-492b-44d8-881d-137c38013caa:66:ce8069e0e7c677d4b869
evidence_refs: learning:learn:996d844f4e9f
created_at: 2026-11-29T08:18:52.530819+08:00
updated_at: 2026-11-29T08:18:52.530819+08:00
---
## Trigger
异步审查/准入闸类工具已返回终态回执（如 qualification=PASS），但回执不含期望的细节字段（P0/P1、findings），需要判断是否还有可取的报告产物。

## Discriminator
当时已知且可审计：终态回执两次status结构一致、字段自洽，本身即该child审查结果的权威完整载荷；同时按已知命名约定（child_id+kind）的精确文件名读取与完整child_id精确glob均已返回否定，并附"路径已登记不存在、停止该路径搜索"的机器提示——否定针对这个身份本身，不是搜索方式不对；任何更宽的前缀/通配pattern都无法产生一个全ID已缺席的记录。

## Short path
- 终态回执缺字段→先假设回执即完整权威结果，至多做一次无等待status复核确认载荷结构，不先假设"另有报告文件"
- 确需产物时，按已知命名约定做一次精确文件名读取（每候选store位置至多一次）
- 为排除命名变体，用完整child_id精确glob一次收尾；遇"路径已登记不存在"提示不再对同路径换pattern
- 精确探针均否定⇒把"该数据不可获取"记为已核事实，向用户如实报告缺席，不编造内容
- 停止；不跨工作区做前缀/通配枚举

## Stop conditions
- 权威回执结构已确认不含该字段，且覆盖该身份的精确探针（精确文件名+全ID glob）均为否定→记缺席并停止
- 任一权威来源（回执新增字段、显式report_path、工具文档）给出该数据→立即沿edge获取并停止搜索
- 收到机器"路径已登记不存在/停止搜索"提示→不再对同一路径换措辞或pattern重试

## Verification
- 负存在结论必须只由覆盖该完整身份的探针支撑（全child_id glob命中0，且同位置可见同类记录证明命名约定成立）
- 最终报告明确区分"已核缺席"与"未核验项"，缺席表述不携带任何推断出的内容
- 若要下更宽的否定（全树无相关产物），必须先确认搜索覆盖了该身份可能注册的全部位置，否则降级为"已探位置内缺席"

## Counterexamples
- glob为有界/截断搜索且命中列表未覆盖该ID（coverage标partial）→不能下缺席结论，应求证用户或先解决store命名方案
- 回执缺字段源于调用形状错误（child_id传错、把child_id当job_id传给wait）→先修正调用形状，缺席推断不适用
- 回执或上游明确给出报告产物路径/引用（显式provenance edge）→直接沿edge读取，不做缺席推断
- 多个审查并行共享文件名前缀、完整ID尚未探测→前缀sweep对区分其他child有意义，但目标身份的缺席结论仍须全ID精确探针
