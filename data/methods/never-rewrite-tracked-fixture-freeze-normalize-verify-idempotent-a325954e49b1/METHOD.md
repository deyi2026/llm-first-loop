---
method_id: never-rewrite-tracked-fixture-freeze-normalize-verify-idempotent-a325954e49b1
name: never-rewrite-tracked-fixture-freeze-normalize-verify-idempotent
description: 测试运行把已提交的样本/golden 文件弄脏（git status 长期出现 M）时，不要 checkout 还原或放宽断言，而是让写入者与提交样本解耦：先做脏文件 vs HEAD 的字段级 diff 定位动态字段，再核下游消费方断言确认固化值安全；样本固化为确定性常量，测试改为对 live 载荷做全字段断言、动态字段归一到冻结常量后与其余部分深比较，原始输出只写临时目录；用连续两次运行且 git status 不变作幂等验收。
aliases: 测试把仓库样本跑脏了, 跑完测试 git status 变脏, golden 文件被测试覆盖, 快照测试自写自读污染, 动态字段归一化验收
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:3195:dc9a131c6e6addbad6a0
evidence_refs: learning:learn:39a05697745a
created_at: 2026-12-08T00:59:37.520163+08:00
updated_at: 2026-12-08T00:59:37.520163+08:00
---
## Trigger
git status 显示某个 tracked 测试样本/golden 文件被修改，或任务已明令禁止普通测试运行改动已提交样本文件。

## Discriminator
两个当时已可见的事实：1) 脏文件与 `git show HEAD:<同路径>` 的字段级 diff 恰好只隔离出每次运行变化的动态字段（生成 id、时间戳），其余逐字节一致；2) 对该文件精确路径做内容搜索可定位仓库内唯一写入点（测试重写后自读），且下游消费测试只断言字段存在性而非字面值——固化值不破坏跨端契约。

## Short path
- 读脏文件并 `git show HEAD:<同路径>`，字段级 diff 直接点名动态字段（解决：哪些值每次运行都变）
- 对样本文件精确路径做一次内容搜索定位写入点，读该测试上下文（解决：谁在改已提交文件）
- 检索下游消费测试对该样本的断言是存在性还是字面值（解决：固化值是否兼容契约）
- 样本动态字段固化为确定性常量，并在写入测试中定义同名冻结常量
- 重写测试：live 载荷全字段断言（含真实生成值）→ 动态字段归一 → 与已提交样本深比较 → 原始副本仅写临时目录
- 单文件连跑两次，要求两次全过且 git status 相对预期提交集无新增脏项

## Stop conditions
- 连续两次运行通过且 git status 只剩计划内修改（无样本 churn）即停，不做超出最小修复的重构
- diff 显示脏文件相对 HEAD 存在动态字段之外的结构性差异时停：这不是归一化可解的污染，重新界定范围

## Verification
- 同一测试文件连跑两次，第二次后 `git status --porcelain` 与第一次后完全一致
- 检索确认消费方测试无样本动态字面值断言，固化不改变契约
- 测试内深比较保证已提交样本与归一化后的 live 载荷等价

## Counterexamples
- 样本由显式 golden-update 工具/经批准工作流再生是契约本身时，不固化
- 下游测试断言具体字面值（如 id 等于某已提交值）时，单方固化会改契约，应同步消费方
- 脏文件由并发外部进程或非本仓库测试改写时，仓库内定位不到写入点，转并发写者排查，不套用本方法
- 动态字段承载被测真实生成行为的语义断言时，保留 live 值只把写路径改到临时目录并比较形状，不固化取值
