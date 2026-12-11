---
method_id: port-sibling-env-seed-recipe-rederive-anchors-in-target-99cb4fde2200
name: port-sibling-env-seed-recipe-rederive-anchors-in-target
description: 需要向同谱系中较新的隔离环境（新 ISO）播种夹具、而它自身没有 seed 工具时，把兄弟环境的 seed 脚本当『配方＋锚点清单』移植，而不是当可执行件复用。判别核心：兄弟脚本里硬编码的自身绝对路径、resolve(strict)、『data 为空不重复夹具』『与产线数据互斥』等断言，既证明它不能直接跑，又逐条列出了移植时必须在目标环境重新推导的锚点。做法：一次词根 glob 定位兄弟工具簇；读共享 bootstrap 与目标场景 recipe 拿权威写入口序列与幂等键；对目标读 runtime 配置并在其 code 里 grep 入口符号，重derive每个锚点；重写脚本、原样保留隔离 guard 与回读断言，只播授权行数；执行后用写入口同源的权威 API 回读逐项验证即停。切勿原样执行兄弟脚本；锚点对不上时改查目标自身契约，不现场硬改、不扩大写面。
aliases: 新环境没播种脚本怎么补测试数据, 旧环境的初始化脚本能直接拿来跑吗, 换了个沙箱怎么重新造夹具, 移植上一版的造数脚本要改哪些地方, 隔离包里补一条测试记录
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:abad92e4-a3c8-4d61-b885-457cc461a56e:2657:b62ac5757c8a2966eba2
evidence_refs: learning:learn:4e15e71f7907
created_at: 2026-12-06T06:31:47.198348+08:00
updated_at: 2026-12-06T06:31:47.198348+08:00
---
## Trigger
目标隔离环境（版本化谱系中的新实例）需要写入夹具/种子数据，但目标自身无 seed 脚本；同谱系兄弟环境存在完整 seed_tools 时。

## Discriminator
当时已读到的兄弟脚本事实自证不可移植运行：seed_common.py 硬编码 ISO = Path('…/lfl-v12d2-25-iso').resolve(strict=True) 并断言 data 为空、与产线 data 互斥——这同时枚举出锚点清单（ISO 根、data 状态、HOME/cwd、code/src 身份、产线隔离 guard）；目标 runtime.toml 已给出自身 data_dir/port/sessions_root，目标 code grep 可确认入口符号，二者就是重derive的权威来源。

## Short path
- 目标根目录一次 ls：确认无本地 seed 入口；用目录大小/链接数识别空目录并直接跳过，不再枚举空目录。
- 以词根（seed*）一次 glob 覆盖兄弟环境，拿到完整工具簇（共享 bootstrap、场景 recipe、report/state 约定）。
- 读共享 bootstrap＋目标场景 recipe（不必精读仅最小编排的入口脚本），提取权威写入口序列、幂等键与断言链。
- 对目标重derive每个锚点：读目标 runtime 配置取 data_dir/port/sessions_root；在目标 code 中 grep 入口函数与签名。
- 以目标锚点重写脚本，原样保留隔离 guard 与回读断言，只播授权行数；执行后用写入口同源的权威 API 回读逐项断言，全过即停。

## Stop conditions
- 权威回读全部通过（recorded=true、duplicate=false、目标状态字段齐），播种即终止，不做补充扫描。
- 锚点重derive失败（符号缺失/签名不符/路径越出目标根）→ 停止移植，改查目标自身的代码/测试契约，不现场硬改。
- 执行触发授权外写面（如改 workspace 注册表、清空既有数据）→ 改只读复用现有记录，不扩大写面、不重播。

## Verification
- 新脚本所有路径 strict resolve 落在目标根内，无指向兄弟环境或产线数据的残留路径。
- 兄弟脚本的隔离 guard（产线数据互斥、data 空/身份断言）被保留并在目标环境实际执行。
- 回读使用与写入口同源的权威 API，逐项断言且幂等键 duplicate=false。
- script/report/state 落盘目标 evidence 目录并带内容哈希。

## Counterexamples
- 目标与兄弟之间入口已重构（grep 无同名符号或签名不同）：recipe 序列失效，改读目标代码/测试的当前契约，不强搬旧序列。
- 目标环境自带 seed 入口或夹具测试：先用本地权威入口，不从兄弟移植。
- 兄弟工具簇无共享 bootstrap、无断言（一次性 opaque 脚本）：没有锚点清单可移植，按目标文档重建。
- 任务只读验证、无写入需求：不适用，本方法只覆盖授权内的夹具写入。
