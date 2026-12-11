---
method_id: classify-api-rejection-layer-by-response-shape-then-read-served-code-con-8660ef5403e8
name: classify-API-rejection-layer-by-response-shape-then-read-served-code-contract
description: 调用自托管服务的 HTTP API 被拒时，用响应体形状判层：框架式 404（detail:Not Found）=路由层未命中，未知量唯一化为『路由表』——对发行树中实际服务模块做一次 @router 装饰器 grep（路径取自既有回执/钉定命令），不在仓库根猜路径；处理器式结构错误（ok:false + 命名检查失败，如 invalid coordinator token）=已到处理器，未知量唯一化为『鉴权契约』——直读同文件相邻的 gate 函数拿 header 名与 settings 字段，再机械推导 env 变量名到项目 .env（使用不回显）。带精确契约重发成功后，先读回执 payload_declared/终态字段裁决继承计划的分支条件，字段使前置为空则宣布该分支不适用。每层一次定点读，替代 URL/源码路径轮盘。
aliases: curl 返回 Not Found 是路径错还是没带鉴权, 接口报 invalid token 去哪找凭据, 去 .releases 发行目录翻路由代码, 接口被拒先判哪一层再改请求, API 凭据从 .env 取且别回显
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:1723:0a76a262062dbfbb9ca1
evidence_refs: learning:learn:40521f076684
created_at: 2026-12-03T17:34:37.495169+08:00
updated_at: 2026-12-03T17:34:37.495169+08:00
---
## Trigger
调用已知端口上的自托管服务 API 收到结构化拒绝——404 Not Found，或点名检查失败的业务错误（invalid token、缺参数）——且任务必须继续依赖该 API 取得状态。

## Discriminator
响应体形状区分拒绝层：{"detail":"Not Found"}=框架路由未命中（路径/动词错）；{"ok":false,"error":"<命名失败>"}=处理器已执行到，属鉴权/业务闸。且已部署代码根（.releases/<sha>/… 路径约定）在既有回执的钉定命令中已可见，仓库根 src/ 是过期猜测。

## Short path
- 404 形状 → 唯一未知量是路由表：对发行树（路径取自回执钉定命令）中的服务模块 grep @router 装饰器一次，确认精确路径、动词与是否存在 token 守卫
- 鉴权错误形状 → 唯一未知量是鉴权契约：直读同文件相邻的 gate 函数，取得 header 名（如 X-Coordinator-Token）与 settings 字段名
- 由 settings 字段名机械推导 env 变量名（框架前缀+大写字段），在项目 .env 定位，经 shell 变量引用、绝不回显
- 以精确路径+header 原样重发请求；成功后先读回执的 payload_declared/终态字段，据此裁决继承计划的条件分支
- 回执字段使计划前置为空（如 candidate_sha256=null、无 ci_wait）→ 宣布计划分支不适用，按回执判定真实生命周期，不重启 Job、不扩搜索

## Stop conditions
- 所需状态事实已从权威 GET 回执取得（found:true、payload_declared、queue_status），继承计划分支已据此裁决
- 凭据不可用或端点 fail-closed 禁用 → 转授权/提交流程，停止源码 grep
- 目标 API 是外部 SaaS、无服务端源码可读 → 改查官方文档/OpenAPI

## Verification
- 重发请求的路径、动词、header 名与 @router 装饰器及 gate 函数代码逐字一致
- token 取自权威来源但在命令输出与回执中无明文回显（掩码比对）
- 最终状态结论引用回执 payload_declared/终态字段而非旧计划文本

## Counterexamples
- 外部第三方 API（无服务端源码）：404/鉴权错应查文档与密钥管理，不适用本方法
- 路由存在已被代码/文档证明，404 是资源级 miss（查询 id 确实不存在）：Not Found 即权威答案，不应改路径重试
- 瞬时失败（超时、connection refused）：先探服务健康，不读代码定契约
- token 已知过期或应轮换：走正式授权签发/提权，不得悄悄沿用 .env 旧值
- 业务处理器自定义返回 404：形状判别器失效，需以路由代码或文档确认后再行动
