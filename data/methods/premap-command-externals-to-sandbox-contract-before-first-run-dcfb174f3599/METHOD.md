---
method_id: premap-command-externals-to-sandbox-contract-before-first-run-dcfb174f3599
name: premap-command-externals-to-sandbox-contract-before-first-run
description: 当环境约束在命令回执头部预先披露（沙箱可写白名单=工作区与缓存目录＋已知降级清单＋平台差异）时，把该披露当作首次运行前的对表清单：逐条核对计划命令的外部写入目标（测试 runner 的 worker/IPC 临时目录建在系统 temp，位于白名单外）与平台专用依赖（GNU timeout 在 macOS 缺失），先映射进白名单/换等价物再执行。纯环境失败的运行对真正未知量（改动是否通过测试）零信息量，属浪费探针；映射后第一轮即得真实用例结果，残余缺口（解释器版本等）记录移交而非重试。
aliases: 沙箱里跑测试临时目录 EPERM, TMPDIR 指到工作区, 跑测试前对一遍沙箱可写白名单, macOS 没有 timeout 命令, 按回执头的环境降级清单预检
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:2732:2cadc9c8c1f3b1c10f89
evidence_refs: learning:learn:2cf907ec980b
created_at: 2026-12-10T11:21:17.038472+08:00
updated_at: 2026-12-10T11:21:17.038472+08:00
---
## Trigger
会话回执头部已披露执行环境契约（macOS sandbox-exec 仅允许写工作区与缓存目录＋已知降级清单），即将运行会自建临时/IPC 目录或依赖平台专用工具的命令（测试 runner、构建、脚本包装器）时。

## Discriminator
第一次测试命令发出前已可见的三条事实：①每条命令回执头部持续写明可写白名单='工作区与缓存目录'及已知降级清单；②所用 runner（vitest/jsdom 类）会在系统 temp（/var/folders/…/T）下建 worker/IPC 目录，必然越界；③平台是 macOS，无 GNU coreutils 的 timeout。三者把'这条命令能不能跑、往哪写'从运行后才知变成运行前可查表。

## Short path
- 未知量：受检改动能否通过定向测试——先读回执头部环境契约（白名单/已知降级/平台），再发命令
- 未知量：每条命令的外部写入落点与平台依赖——runner 的系统 temp 需求→在工作区内预建临时目录并把 TMPDIR 指入；GNU timeout→macOS 直接裸跑或换平台等价物
- 未知量：真实测试结果——第一轮运行即产出用例计数，而非纯 EPERM/命令缺失类输出
- 对真实失败做语义归因：断言缺陷 vs 产品行为（如 React 同值 setState 不重触发 effect、滚动计数应比基线而非比零），只修断言后重跑一次
- 超出白名单映射能力的缺口（如沙盒内系统解释器 3.9 缺 StrEnum 而工程要求 3.11+）——记录并路由到指定执行通道，不再重复探针

## Stop conditions
- 定向套件产出真实用例计数且全部通过，或失败已归因到被检改动本身并修复
- 归因到环境且超出映射能力的缺口已记录并移交指定通道，不再以同形命令重试

## Verification
- 运行前逐条核对：命令的外部写入目标是否全部落在披露白名单内、是否用到平台缺失的工具；临时目录落点确认在工作区内
- 运行后判定：输出含真实 tests 用例计数才计为验证结果；纯环境失配输出（EPERM/command not found/import 拒绝）不计为测试裁决，只触发映射修正

## Counterexamples
- 回执未披露白名单/无沙箱的普通开发机：预映射是猜测性动作，直接运行更省
- 工具的临时/缓存目录已被自身配置进白名单（如 cacheDir 指向工作区）时，无需再映射
- 探测沙箱行为本身即是未知量时，失败运行本身就是信号，本方法不适用
- 只读命令（读文件、状态查询）无外部写入，与白名单无关，无需预检
