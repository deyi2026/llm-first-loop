---
method_id: producer-return-shape-sweep-callsites-and-fakes-before-asserting-0aacc5ad737c
name: producer-return-shape-sweep-callsites-and-fakes-before-asserting
description: 复核/回执点名「生产者返回键型 vs 消费者取值键」错配时，正确顺序是：先直读生产者返回语句一次钉死权威键型；再机械枚举该 API 的全部调用点，逐一改成一致键型；最后把所有编码同一契约的测试替身/fake 从生产者真身形状重新导出，才允许跑断言矩阵。替身和生产者实现同一个接口契约，契约错了替身必然也是错的——回执里『不 mock 错误键、用真实队列回归』就是明示的 harness 约束。跳过扫点直接造新机制或拿旧 fake 跑矩阵，失败只回声旧契约（本集 16 failed 根因即 fake queue 契约错位），测不出修复本身。
aliases: 测试桩沿用了旧bug的契约, 接口键型对不上怎么批量改调用点, fake契约和真实现不一致断言全挂, 先看返回语句再定取值键, 回归要用真队列不能拿假桩凑
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:3991:3d59a0956867268d81fa
evidence_refs: learning:learn:35f0930c15b6
created_at: 2026-12-01T14:41:37.036665+08:00
updated_at: 2026-12-01T14:41:37.036665+08:00
---
## Trigger
回执或审查已点名某 producer API 的返回结构与调用方访问键不一致（如返回 str 键 dict、调用方用 tuple 取值），且修复要求以真实 producer 的回归验证冻结

## Discriminator
动手前即可获得的双重判别事实：①生产者源码返回语句直读一次即钉死键型（本集 operation_statuses 明确 out[op]=…，str 键）；②回执原文已明示回归必须用真实生产者写终态回执、mock 的键是错的——即任何替身默认继承旧错误契约，跑其断言前必须先重导

## Short path
- 直读 producer 返回语句，钉死权威键型（解决未知量：真契约是什么）
- grep 该 API 名，机械列出 src 内全部调用点与 tests 内全部替身实现（解决未知量：哪些制品编码了此契约）
- 调用点逐个改为一致键型，替身按同一形状重写，一次性做完
- 按回执要求让真实 producer 写原 operation terminal receipt 跑最小回归
- 此后再跑定向矩阵，剩余失败才映射真实代码缺口
- 命名点修完+回归绿+既有通过证据保留即冻结

## Stop conditions
- 生产者键型已从源码验证一次，不重复读、不靠猜
- grep 确认调用点与替身均无残留旧键访问
- 真实 producer 回归通过，新增失败可归因到真实缺口而非替身契约
- 替身契约未重导前，不对其发起新一轮断言

## Verification
- grep 证伪：无残留 tuple 键访问该 API 返回值
- 回执证据：真实队列写终态 receipt → settle 断言跟进命中，非 mock
- 替身返回形状与 producer 源码逐字段比对一致

## Counterexamples
- producer 是外部服务、本地无源码可读：改用其 schema/文档加一次真身探针钉键型，不得按想象扫点
- 替身故意偏离真契约以覆盖错误路径（如模拟畸形返回）：偏离本身是测试对象，重导它会毁掉测试
- 修复不改变契约解释（同形状的重构/性能改动）：调用点键型无需翻查，替身无需重导
