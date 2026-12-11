---
method_id: canned-gate-error-locate-emitting-check-derive-sanctioned-fix-258d9cf7f266
name: canned-gate-error-locate-emitting-check-derive-sanctioned-fix
description: 发布/CI 门禁以固化文案失败（如『依赖缺失，先离线预装』）时，把报错当指针而非结论：①用逐字报错串全仓 grep 定位发射检查（常在被调 gate 模块，而非调用入口脚本）；②读发射行邻近窗口，提取精确前置条件、回落链（是否自指回隔离 clone）与脚本注释声明的设计约束（离线/只复用 canonical worktree/禁联网）；③按脚本自己许可的复用方式补前置，先机械核实复用安全：复用源存在、依赖清单（package.json+lock）与 clone HEAD 零 diff；④可选依赖确认 skip 容忍，保证重跑一次过。禁止把文案指令直译成违反门禁设计的联网安装。
aliases: 门禁报依赖缺失怎么修, CI gate 报错定位发射脚本, 隔离 clone 缺 node_modules 复用主 worktree, worktree list 回落指回自己, 离线预装依赖过前置门禁, 把报错信息当指针找检查点
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1521:526f14aa1c0b35cd2d86
evidence_refs: learning:learn:def8ab590443
created_at: 2026-11-29T00:34:38.034927+08:00
updated_at: 2026-11-29T00:34:38.034927+08:00
---
## Trigger
某发布/CI/前置门禁以固定 canned 错误文案失败（如 dependency unavailable、preinstall offline before gate），需要给出精确修复且不得违反门禁自身设计约束（离线、不联网、不动主区）。

## Discriminator
回执中的逐字报错文案是全仓唯一锚点：grep 它一步定位发射检查的 file:line；其邻近源码窗口同时给出——精确失败前置（如 -d 测试某依赖目录）、回落链是否自指回隔离 clone 自己（如 worktree list 首行）、注释写明的设计语义（只复用 canonical worktree 已装依赖、gate 内绝不联网）。这些事实在给修复命令之前就已全部可见。

## Short path
- 未知量：哪段检查发出该报错——直接全仓 grep 逐字文案（调用入口脚本只做快速试探或跳过；发射点通常在被调 gate 模块）
- 未知量：精确前置条件与许可的修复方式——读发射行 ±20~30 行窗口，提取失败谓词、回落链与设计约束注释
- 未知量：回落是否自指失败——若回落链（如 worktree list 首行）解析回隔离 clone 自身，判定必须预先在 clone 内建立该产物
- 未知量：复用是否安全——机械核实：主 worktree 依赖目录存在（ls -d）、package.json+lock 与 clone HEAD 零 diff（git diff --stat）、可选依赖按配置 marker 确认缺失即自动 skip 不阻塞
- 给出镜像脚本自身同款操作的最小宿主命令（如脚本自己对 canonical worktree 用的 ln -s），换新回执后缀重跑并保留失败回执；全部前置核实后即停止

## Stop conditions
- 发射检查的全部前置条件已逐一核实为真且安全（复用源存在、依赖清单零 diff、可选项 skip 容忍）
- 修复动作与 gate 脚本自身在许可路径上执行的操作同类（如同为 ln -s 复用），不引入脚本明文禁止的行为（联网）
- 重跑不会再因第二个前置缺口失败（软依赖已确认容忍缺失）

## Verification
- 逐字文案 grep 唯一命中发射 file:line；多命中则改用稳定子串并回退入口调用图追踪
- ls -d 确认复用源存在；git diff --stat 确认依赖清单与 clone HEAD 零 diff（版本一致性）
- pyproject/配置中的 marker 注释确认可选依赖（如浏览器二进制）缺失即自动 skip，不阻塞门禁

## Counterexamples
- 报错文案是模板动态拼接（含运行时路径/ID）：逐字 grep 落空，应改抓稳定子串或沿入口脚本调用图追踪，不套用本方法
- 门禁设计本身允许联网安装依赖：直接在 clone 内按 lock 安装即可，无需复用等价性核实
- 复用源存在但依赖清单与 clone 非零 diff：symlink 会注入不匹配版本，前置核实应拦下捷径，改为在 clone 内离线安装 pinned 依赖
- 失败并非前置检查而是真实测试/源码失败：读 gate 源码无助于修复，应回到代码修复路径
