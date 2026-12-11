---
method_id: css-scrollbar-signature-oracle-for-nested-wheel-acceptance-8fb1b69e0f8c
name: css-scrollbar-signature-oracle-for-nested-wheel-acceptance
description: 嵌套滚动容器内的 wheel 验收中，紧凑回执缺少 scroll.scope/before/after 几何字段，status=completed/match_count=1 只证明动作派发，不证明'滚到了目标容器'。以服务端 CSS 已声明的容器滚动约束（max-height+overflow-y:auto）推导该容器自带滚动条的唯一几何签名（轨道高≈视口CSS高×上限比例×DPR），把'wheel 实际作用于哪个容器'和'新 CSS/bundle 是否生效'两个未知量压成一次二元观察：容器区域内有无这条签名滚动条、滑块是否随 wheel 位移。页面级内容位移/页面滚动条移动不是容器被滚动的证据，不得充当验收依据。
aliases: 滚轮到底滚进了哪个滚动条, 滚动回执完成但按钮还是看不见, wheel 之后画面动了按钮没动, 嵌套滚动容器怎么证明滚到位, 40vh 队列滚动条核对前端新版本, scroll 回执缺 scope 用什么当证据
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:3214:ae9a87c046e553638b06
evidence_refs: learning:learn:49b37e9aefbe
created_at: 2026-12-06T11:43:48.661537+08:00
updated_at: 2026-12-06T11:43:48.661537+08:00
---
## Trigger
实机验收需要用 wheel 让嵌套滚动容器（CSS 含 max-height+overflow-y:auto，如队列卡片列表）内的目标按钮可见，而操作回执为紧凑格式、不含滚动作用域与前后几何，无法从回执判断滚轮落在哪一层容器。

## Discriminator
滚动前已获得的服务端 CSS 明确写出目标容器的滚动上限（如 max-height:40vh;overflow-y:auto），据此可唯一预测该容器自带滚动条的特征：轨道高度≈视口CSS高×40%×DPR（本集 797pt×0.4×2≈638px）。该容器区域内'有无这样一条滚动条、滑块是否位移'是二元几何事实，在第一次 wheel 之前即可换算出来。

## Short path
- 读服务端 index/CSS，提取目标容器的 max-height/overflow 规则，换算出容器自带滚动条的预期轨道高度与所在区域。
- 首帧视觉快照：在目标容器区域寻找该签名滚动条并量测轨道高度，与预测值比对——相符即新 bundle/CSS 生效；不符则停止行为验收，报告疑似旧 bundle 或规则被覆盖。
- wheel 定向作用于容器区域，滚动前后对比该容器滚动条滑块坐标（不以回执 status/match_count 作为生效证明，也不以页面级位移作证）。
- 签名滚动条滑块到位且目标按钮 bbox 全部可见无截断 → 该验收项得证，停止继续滚动。

## Stop conditions
- 容器签名滚动条存在、轨道高度与 CSS 预测相符，且滑块位置随 wheel 发生位移——滚动作用域已证。
- 目标按钮 bbox 全部进入可视区、同行单行无截断/重叠——到达性已证，停止滚动。
- wheel 已确认作用于容器区域但实测轨道高度持续不符预测——判定旧 bundle/样式未生效，停止行为验收并如实报告差异。

## Verification
- 几何换算核验：实测轨道高度(px) ≈ 视口CSS高 × max-height比例 × DPR（本集 797×0.4×2≈638px，与实测 638px 一致）。
- 同一 snapshot 链内该容器滑块坐标在滚动前后发生位移，且证据链中不再引用页面级滚动条位移作为容器生效证明。
- 目标按钮 bbox 保存截图/裁剪核验；紧凑回执的局限（缺 scope/before/after）在结果中如实声明，回执与视觉证据各证各的事实，不互相冒充。

## Counterexamples
- 页面只有单一文档级滚动、无嵌套 overflow 容器时，页面滚动条位移就是正确证据，无需容器签名。
- CSS 只有 overflow-y:auto 而无可换算定值上限（百分比、内容驱动高度）时，无法预测轨道高度，应改用容器元素自身的 DOM 几何而非滚动条签名。
- 回执本身包含 scroll.scope/before/after/max 时，直接以回执判定作用域，无需视觉仲裁。
- 目标元素位于 fixed/overlay 层、不在任何滚动容器内时，滚动本身就是错误动作，应改用元素坐标定位。
