---
method_id: live-emitter-runtime-first-pivot-socket-to-cdp-before-repo-artifact-swee-aa72f0f396f6
name: live-emitter-runtime-first-pivot-socket-to-cdp-before-repo-artifact-sweeps
description: 外部轮询/错误注入被证明实时发生时，先回答『谁此刻在发』，再问『代码在哪』：用日志行内 client addr/port 做 socket 归属（lsof 服务端口 + ps 扫 harness 类进程）。若唯一活跃发射体是运行时容器（浏览器页面）且精确串在当前源码零命中，发现面就从仓库切到该运行时的自省通道（调试口列页面清单→锁定发射页面）。dist/releases/审计账本/git -S 等仓库侧检索降级为报告用的 provenance 核验（至多一次），不做发现性枚举——负源码命中＋活发射体已钉死时，仓库产物不可能是活行为的宿主。对他人页面的停止/刷新决定权留给 owner，识别≠处置。
aliases: 线上400一直新增到底谁在刷, 哪个标签页在偷偷发请求, 页面里残留旧脚本找源头, 轮询来源不在代码库里, 日志里客户端端口对到进程
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1717:9c1593cd2638defd8eb0
evidence_refs: learning:learn:de60460e4629
created_at: 2026-11-29T06:01:29.877951+08:00
updated_at: 2026-11-29T06:01:29.877951+08:00
---
## Trigger
log/access log 显示某类错误或请求正被外部客户端实时持续产生（尾部仍在新增、源端口连续递增），任务是定位该 harness/客户端来源，且约束为不动服务端校验、不终止他人任务

## Discriminator
当时已同时在手的三条事实：①日志尾部数行内仍有新增且源端口连续递增＝单一活跃客户端快速轮询；②lsof/ps 显示无独立 perf 进程、仅浏览器进程持有到服务端口的 ESTABLISHED 连接；③精确 ID 串在当前源码检索零命中。三者合取⇒活跃发射源是运行中页面而非任何入库代码，权威下一观察面是发射体自身的运行时状态，而非继续枚举仓库产物

## Short path
- 从生产日志尾部确认：错误仍在实时新增、全部同一 ID、源端口连续递增＝单一客户端
- lsof 抓服务端口 ESTABLISHED ＋ ps 扫 perf/load/bench：把发射体归类为独立进程还是浏览器页面
- 对当前源码做一次精确串检索作证伪：命中→直读实现走 identifier-first 分支；零命中→进入运行时面
- 发射体为浏览器且源码阴性时，经其调试通道列打开页面清单，按 URL/session 锁定发射页面
- 可选收尾：一次 git -S 全历史＋已核检索面清单，作为『非入库代码』的 provenance 证据而非发现手段
- 报告来源与处置选项（关/刷新页面即止），停止权交 owner；服务端校验只核对不修改

## Stop conditions
- 已在运行时状态锁定发射页面（URL/会话与轮询行为及连接归属吻合）——发现结束
- lsof/ps 显示发射体是仓库内独立进程——直读其 cmdline/cwd，不进入运行时自省分支
- 日志不再实时增长——活跃发射体可能已消失，转历史归因，运行时自省无从观察
- 精确串在当前源码命中——harness 在库内，切换为直读命中实现

## Verification
- 发射页面与日志源端口/连接归属交叉一致（同一进程 ESTABLISHED、端口范围吻合）
- 最终报告区分两类断言并各附证据：『活发射源＝某页面』用运行时证据；『非任何入库代码』列出已核验检索面及其覆盖，防 partial-coverage 误判不存在
- 未终止/未刷新他人页面，处置权上交 owner；服务端校验行为仅核对未改动

## Counterexamples
- 错误只是历史遗留、tail 无新增：运行时自省观察不到任何东西，应做时间分布等历史归因
- ps/lsof 显示发射体是仓库脚本独立进程：直读其命令行与 cwd 即可，调试口页面清单无关
- 精确串检索在 src 命中：harness 在库内，走 exact-identifier-first 直读实现，不需要运行时 pivot
- 运行时无可用自省通道（调试口关闭/不可达）：只能回退到各 release bundle 对比验证 stale-bundle 假设，此时仓库产物面才是唯一观察面
