---
method_id: mock-echo-client-generated-id-contract-on-success-locator-timeout-69906dba834f
name: mock-echo-client-generated-id-contract-on-success-locator-timeout
description: 前端组件测试在『动作成功后的提示/回执 UI』上以 locator 超时（无 expect diff）失败时，第一未知量不是渲染或异步环境，而是『成功分支被哪道响应校验门挡住』。定位组件中设置该文案前的校验（如 r.data.case_id !== id 即走错误分支），再核对 mock 同端点回包：凡组件要求服务端回显客户端生成值（幂等回执契约，id 来自 crypto 随机数），写死固定值的 mock 必然恒不等、成功分支不可达；修法是让 mock 从 init.body 解析并原样回显契约字段（case_id/session_id 等），组件零改动。反例：组件无字段校验、失败是断言 diff、mock 已动态回显仍超时。
aliases: 前端单测只挂一条：成功提示等不到, mock 假数据被组件判定挡在门外, 客户端生成的单号服务端要原样退回, locator 超时先别怀疑 timers 和异步, 回包要按请求内容回给组件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:2351:783a2e02229fa57bf635
evidence_refs: learning:learn:da6730952474
created_at: 2026-11-30T16:57:05.477538+08:00
updated_at: 2026-11-30T16:57:05.477538+08:00
---
## Trigger
前端组件测试失败表现为 findByText/findByRole 等待超时（无断言 diff），期望产物是触发动作成功后才设置的提示/回执文案，且该动作会向 mock 端点发 POST 并校验响应字段。

## Discriminator
组件成功分支存在响应校验门（如 `r.data.case_id !== id` 即走错误分支），被比较值由客户端随机生成（crypto.getRandomValues 等）；而 mock 的同端点 POST 回包是写死的固定值——固定值与随机值恒不相等，成功分支永不可达，这同时解释了为何只有该用例超时而其余用例通过。

## Short path
- 读失败输出先分类：locator 超时而非 expect diff → 成功 UI 未渲染；未知量=渲染前哪道门没过，不先去调 timers/act/异步环境。
- 读测试中该 locator 之前的流程与 mock 分支：未知量=触发动作打哪个端点、mock 回了什么（此类故障在 mock 固定回包处往往已可见）。
- 在组件中 grep 期望文案字符串，定位设置它之前的响应校验门：未知量=成功分支被什么条件挡住。
- 读校验门中被比较值的来源：未知量=该 id 从哪来；若是客户端随机生成 → 判定 mock 违反回显契约，根因定型。
- 只改 mock：从 init.body 解析请求字段并原样回显（case_id/session_id 等），组件不动；同批核对文件内依赖该 mock 的其他断言不受影响。
- 交宿主终端用原命令复跑，预期全绿后停止，不追加多余确认动作。

## Stop conditions
- mock 已按请求体回显全部契约字段，且组件侧无其他未满足校验门（status 与其余字段比较均已过）。
- 诊断发现组件成功分支并无响应字段校验，或被比较值并非客户端生成 → 本方法不适用，转向 timers/act/store/触发条件等其他门。
- 根因已由源码证据定位、修复已落盘且不影响其他用例，等待宿主复跑验证即停，不做重复运行。

## Verification
- diff 只落在测试 mock 分支，组件源码零改动（组件语义本正确）。
- 逐一核对同文件其他用例：非 POST 分支返回不变、依赖 POST 请求载荷的断言仍成立、不触发该端点的用例不受影响。
- 宿主终端按原命令复跑，Tests 全 passed 才算闭环。

## Counterexamples
- 组件成功分支只看 status===200、无响应字段校验 → 超时根因在别处（fake timers、act 环境、store 初始化、触发条件不满足如 urgent 缺 run_generation），回显式 mock 无效。
- 失败是 expect 断言不匹配且给出 diff → 校验门已经通过，属断言与实现不一致，应走对齐断言/契约的路径而非改 mock 回包。
- mock 已动态回显请求字段仍超时 → 另有门未过（allowed 标志、pending 状态机、session store 空值等），不要重复套用本方法。
