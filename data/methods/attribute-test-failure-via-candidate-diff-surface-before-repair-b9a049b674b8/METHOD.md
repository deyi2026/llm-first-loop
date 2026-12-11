---
method_id: attribute-test-failure-via-candidate-diff-surface-before-repair-b9a049b674b8
name: attribute-test-failure-via-candidate-diff-surface-before-repair
description: 在存在未提交候选改动的工作树中遇到既有测试稳定失败时，第一个未知量不是『怎么修』而是『谁破坏的』：用一次 git log+status/diffstat 把失败测试文件与其渲染/导入依赖面的改动状态核对。测试文件与主组件零改动、而渲染被断言控件的依赖组件在候选改动面中 → 候选经间接依赖破坏；再读该 diff 判断是有意契约变更（文案更名+新端点接线）还是意外回归。有意变更 → 把测试对齐新契约（mock 补新端点、断言换新文案/新 API）同时逐条保留原用例的行为意图；意外回归 → 修组件不改测试；依赖面零触碰 → base 既有失败，只上报不编辑测试。本集 9 次调用零失败零重复直达修复，方法即编码这条最短路。
aliases: 测试挂了先查是不是候选改出来的, 未提交改动弄挂旧测试该修谁, vitest 找不到按钮先看 git diff, 区分候选破坏还是主干本来就挂, 改了组件文案旧测试跟着改还是修组件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:83179e63-a587-4572-b471-aab9a38ce37e:2331:e9af2a07ffb336fd15cf
evidence_refs: learning:learn:d36fa8b60f61
created_at: 2026-11-30T16:54:12.714650+08:00
updated_at: 2026-11-30T16:54:12.714650+08:00
---
## Trigger
存在未提交候选改动的工作树/仓库中，既有测试稳定失败，失败断言指向某个 role/name 的元素缺失（如 getByRole 找不到按钮、DOM 有输入框但无目标按钮），需要先决定：修测试、修组件、还是上报既有失败。

## Discriminator
git status/diffstat 中失败测试文件及其依赖组件的改动状态这一当时可见事实：失败 trace 给出测试文件与缺失元素，status 回执显示测试文件与 CoordinationChannel.tsx 零改动、而渲染该按钮的依赖组件 CoordinationAction.tsx 在候选改动面中——它把『候选破坏 vs base 既有失败』和『修谁』一次定死，无需读组件实现或全库搜索。

## Short path
- 从失败 trace 取得测试文件路径与失败断言（缺失元素的 role/name）；未知量：候选破坏还是 base 既有失败
- 一次 git log + status/diffstat 核对候选触碰面 vs 失败测试的依赖面；命中：测试文件零改动、渲染该控件的依赖组件被改
- 读该组件 diff；未知量：有意契约变更还是意外回归——label 更名 + 新 task-center 端点接线 = 有意设计变更
- grep/read 测试文件定位绑定旧契约的失败用例与旧断言
- 编辑测试对齐新契约：mock 补新端点、按钮名换新文案、旧 API 用例改写为新语义，同时逐条保留原用例的行为意图（如『不切换当前会话』的断言）
- 请宿主验证 tsc --noEmit + 单文件 vitest，预期全绿后停止

## Stop conditions
- diff 显示失败测试的整个依赖面（测试文件、被测组件、渲染依赖）零候选触碰 → 判定 base 既有失败，只上报，不编辑测试
- 组件 diff 显示是意外回归（控件被误删/条件写坏/断链 import）而非有意契约变更 → 修组件，不改测试断言去迁就 bug
- 失败断言所需事实已被对齐后的类型检查 + 单文件测试全绿验证，停止

## Verification
- tsc --noEmit 零输出；vitest 单文件全绿（如 Tests 7 passed (7)）
- 逐条核对改写后的用例仍断言原始行为意图（如 currentSessionId 不变、POST body 关键字段不变），不是仅把文案换成能过的字符串
- 新增 mock 端点的 URL/method 与组件 diff 中实际发起的请求一致

## Counterexamples
- 干净工作树（无候选改动、HEAD 即已审 base）：diff 归因法没有输入，失败属于 base/环境问题，应走复跑确认、二分或环境核查，而不是对齐测试
- git status 显示失败测试文件本身就在候选改动面中：失败是候选自带的测试 bug，按其新意图直接修测试，候选 vs base 归因这一步不适用
- 组件 diff 显示控件缺失是笔误或回归（如文案被删无替换、渲染条件被改坏）：不能把测试改成绕过 bug 的样子，应修组件
- 失败是 flaky（重跑即绿）或时序类（findBy 超时类）：归因前先复跑确认稳定性，稳定失败是本方法的前置条件
