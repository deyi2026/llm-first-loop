---
method_id: deterministic-guard-as-read-only-probe-with-modality-matched-adjudicatio-c1a0e29b0762
name: deterministic-guard-as-read-only-probe-with-modality-matched-adjudication
description: 只读感知只给语义对象与 ref、不暴露坐标/几何时，别用语义通道（diff/hydrate）去追几何问题。①在动作工具契约里找『确定性前置拒绝』守卫（如 hover 对零面积元素确定性拒绝且零指针事件），每控件一次调用当零副作用探针，机械证明『非零面积+DOM 可寻址』；②屏幕可见性只走视觉证据通道（截图+sha/content_unchanged）；③点击生效用带外权威字段+内容级变化佐证，不采信回执 completed；④守卫通过≠人眼可达：本集反证是被视口与侧栏裁切的按钮元素级点击照样生效。守卫条款不编码、链外工具才能答的问题，记为显式边界即停，不升级探针。本集可省掉整条 diff→snapshot→hydrate 追遮挡的死分支（其 changed 元素实为页面根）。
aliases: 怎么确认网页按钮真的显示在屏幕上, 自动化点击没反应是看不见还是没点上, 拿不到元素位置时怎么验收控件, 用动作工具反查界面元素可达性, 脚本能点到但页面上看不见
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:2746:9d316f4ddccccd0cf3d6
evidence_refs: learning:learn:2b50243da75f
created_at: 2026-12-06T06:41:59.440669+08:00
updated_at: 2026-12-06T06:41:59.440669+08:00
---
## Trigger
浏览器/受管 UI 验收要求判定控件的几何或可达性事实（非零面积？屏幕可见？点击是否真生效？），而只读感知快照明确不暴露坐标/几何/selector，只给语义对象与 grounding_ref。

## Discriminator
动手前两份 schema 已同时给出两条机械事实：① perceive 快照声明『不暴露 selector/坐标』但提供 vision=evidence 视觉证据通道（PNG+sha256+content_unchanged）；② operate 的 hover 契约写明『零面积元素确定性拒绝 element_not_visible 且零指针事件』——即存在一条零副作用的确定性守卫，机械编码『非零面积+DOM 可寻址』。适用判据：缺失投影的属性是否恰好被某条确定性守卫机械编码。

## Short path
- 先完整读工具 schema，为每个未知量（几何/可见性/生效）标注由哪个契约条款机械编码；没有任何条款编码的当场记为边界
- pages 确认绑定页、snapshot 取控件 ref、读带外权威数据文件确立干净基线
- 每控件各发一次守卫型零副作用调用（如 hover）：completed=机械证明非零面积且 DOM 可寻址；守卫拒绝=机械证明不可达；此步绝无真实 mutation
- 屏幕可见性只走视觉证据通道：一张带 sha256/content_unchanged 的截图，人读判定可见/被裁切/被遮挡
- 授权点击的生效判定用带外权威字段回读+内容级变化（content_sha256/截图字节），不采信回执 completed 本身
- 剩余归因（遮挡 vs 裁剪）若需链外工具（getBoundingClientRect/elementFromPoint）即记录为显式不可判定并停止

## Stop conditions
- 每个控件的每个未知量都已落到三类之一：契约机械证明、视觉证据裁决、显式不可判定边界
- 出现只有链外工具才能回答的归因问题，且工具链不提供
- 授权范围耗尽（每控件一次、仅限本次夹具）

## Verification
- 每条裁决必须引用契约原文条款或截图证据，不得由推断补齐
- 『DOM 可点』与『人眼可达』必须分别引用守卫/回执与截图两类证据，禁止互相顶替
- 点击生效必须有内容级或带外权威佐证：本集反例是导航按钮点击 match_count=1 而世界 content_sha256 与截图字节均未变

## Counterexamples
- 守卫不是确定性前置拒绝（如 click 先派发真实事件再校验、或内置 retry）——借道当探针会制造真实 mutation，禁用
- 感知工具本身已投影几何/bounds（如桌面 perceive 的 status bounds）——直接读投影，不必借道动作工具
- 未知量是语义性的（元素是什么/状态是否变化）——diff/hydrate 才是原生通道，本方法不应排挤它
- 验收标准就定义为元素级点击可生效、与人眼可见无关（纯 DOM 自动化）——守卫+点击+权威回读即停，不必截图
- 截图/视觉证据通道被禁用或页面无渲染——此时不得宣称已裁决可见性，必须显式记为未知
