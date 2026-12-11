---
method_id: attribute-polling-load-by-frequency-times-per-request-cost-c41d48e44cb8
name: attribute-polling-load-by-frequency-times-per-request-cost
description: 在线服务 CPU/RSS 持续偏高、access log 显示多个端点被重复轮询时，不要把请求次数最多的端点或 sample 里最显眼的 C 层热点直接当主因。先把各端点计数除以进程运行时长得请求速率，再读各 handler 源码分类单次调用成本——内存查询（毫秒级）、每次新建 store 并全量 parse（O(file)）、外部写者使游标/序号变化而触发全量 rebuild（单次可达秒级）——用速率×单次成本排序找真实代价；profile 中单个热点栈的采样占比给任何单因归因设上限，占比过低只能是伴随热点；对最高嫌疑只做一次定向低扰动测量，其余环节以源码与文件证据推断并标注置信度。
aliases: 高频轮询接口是不是元凶, 请求次数最多就最耗CPU吗, 日志频次乘以单次开销估算负载, 服务CPU打满怎么定位真正热点, 采样里占比很小的热点能定罪吗, 外部写进程触发全量重建读放大
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1628:8b6800a6ab8fb560324a
evidence_refs: learning:learn:b287f5bc20a1
created_at: 2026-11-29T05:30:42.981186+08:00
updated_at: 2026-11-29T05:30:42.981186+08:00
---
## Trigger
在线服务 CPU/RSS 持续偏高，access log 可按端点统计出重复轮询频次，profile sample 只见零散 C 层热点（如 JSON scan/GC/GIL 等待），需要在低扰动预算内归因重复轮询/重复解析的真实代价。

## Discriminator
任务早期即可得的三类事实组合：①按端点的请求速率（access log 全量计数 ÷ 进程启动以来的时长，进程启动时间在 sample 报告头部）；②handler 源码揭示的单次成本类别——内存查询 O(1)、每次新建 store 并全量 parse O(file)、或外部写者使 last_seq 变化触发全量 rebuild；③sample 中单个热点族的采样占比——若仅占忙样本个位数百分比，它不足以解释接近满核的 CPU，不能被指为主因。

## Short path
- 用 access log 按端点计数（grep -c），以 sample 报告中的进程启动时间为分母求各端点速率——解决『谁在被高频调用』
- 按速率降序逐个读 handler 源码，分类单次成本：内存查询 / 每次全量 parse / rebuild 的触发条件——解决『高频是否等于高代价』
- 对 O(file) 端点核对数据文件大小与外部写者迹象（数据文件 mtime 在采样窗口内变化 ⇒ 每次轮询都可能触发全量重建）——解决『重复解析的放大器在哪』
- 仅对速率×单次成本最高的嫌疑做一次定向冷测量取得实测数字；其余端点引用源码与文件证据做推断并明确标注置信度
- 输出『速率×成本』排序的归因链，用 sample 各热点占比做一致性校验后停止；不追加并发/压力采样

## Stop conditions
- 每个 top 速率端点都已分类单次成本，freq×cost 排序能解释（或以 sample 占比界定）观测到的 CPU/RSS
- 每个嫌疑只消费一次定向测量；再加压或重复采样不会改变结论时立即停止
- 归因链中所有推断环节已显式标注（如 access log 无单请求耗时字段 ⇒ 交叠全量重建只能标为高置信推断而非实测）

## Verification
- 归因链每一环都有实测数字或源码行级出处：速率、单次成本、数据文件大小、外部写者 mtime
- 被指认主因的热点在 sample 中的占比不得低于其所声称的份额——占比只有个位数百分比的热点只能列为伴随热点
- 最终报告区分『实测』与『推断』两类断言；只给修复方向不实施，与低扰动/不另开开发任务的约束一致

## Counterexamples
- profile 中单个 Python 层函数占一半以上 on-CPU 样本：直接由 profile 定位该函数，freq×cost 排序不会改变结论，不必套用
- access log 不含端点路径或时间戳（被聚合/代理改写）：速率不可计算，先补最小 instrumentation 再谈归因
- 一次性脚本/批处理任务没有轮询维度：直接采样分析单次执行即可
- handler 源码不可得或动态生成、无法分类单次成本：改为黑盒单次测量并停止沿源码枚举
