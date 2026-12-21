---
method_id: resolve-named-cli-tools-via-path-identity-before-repo-sweeps-332bc0f70929
name: resolve-named-cli-tools-via-path-identity-before-repo-sweeps
description: 当任务的对比/运行/对齐对象是用户点名的已安装命令行工具（hermes、claude 这类命令名）时，第一个未知量是『程序本体在哪、是什么、什么版本』，用一条身份链探针（which/command -v → ls -l 符号链接目标 → file 类型 → --version）一次解决；不要先拿工具名做全仓文本扫描——仓库命中只是第三方提及（体验记录、清单、changelog），不承载工具自身 UI/行为真值。身份闭环后再从工具自身 artifact（实机 PTY 运行、其安装目录源码）取证对比。
aliases: 先 which 确认命令在哪, 工具名不是搜索关键词, 对比外部 CLI 先确认版本与安装位置, 程序本体不在当前仓库里, 命令名先解析成真实路径再行动
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:b63978ff-d9ea-4e7f-a98d-11c3b84bf0ef:213:b5e641fa5fcf96389557
evidence_refs: learning:learn:9a4900cfe90e
created_at: 2026-12-19T20:46:46.126696+08:00
updated_at: 2026-12-19T20:46:46.126696+08:00
---
## Trigger
用户目标直接点名若干命令名作为对比/运行/对齐对象，需要的事实是这些程序自身的身份、位置、版本与实际终端行为（如『对比 a、b 两个 CLI 的终端模式并本地对齐』）。

## Discriminator
目标里的名字是可执行命令名而非仓库内代码标识符：一步 `which <name>` 即可判定存在性与真实位置，比全仓内容扫描更窄且更权威；同时第 1 步 ls 已表明当前仓库（src/llm_loop/ 的 Python 项目）是被对齐一方，不是被比工具的来源——工具 UI 真值必在仓库之外。

## Short path
- 从目标逐字提取被点名的命令名；未知量=程序是否存在/在哪/是什么：一条组合探针完成身份链 which → ls -l 符号链接 → file → --version（本集即时得到 claude=Mach-O v2.1.204、hermes=bash 包装→~/.hermes/hermes-agent git 安装 v0.20.6）。
- 未知量=两工具终端模式实际渲染：在 tmux 真 PTY 实机运行各自 CLI 截屏取证；被沙箱挡住的子模式（hermes --tui）降级为其安装目录内源码并显式标注证据边界，而不是改去仓库扫名字。
- 未知量=本地对齐落点：定向定位实现面（src/llm_loop/terminal/），只读与本任务相关文件。
- 实现对齐后以完整终端单测+架构守卫+lint+PTY 截图复核；对比表与验证证据齐即停。

## Stop conditions
- 每个被点名工具的身份链闭环：真实路径、二进制/脚本类型、版本三者互证一致。
- 对比所需行为证据已取自工具自身 artifact（实机 PTY 运行输出或其安装目录源码），而非仓库内第三方提及。
- 本地实现面已定位，对齐改动通过测试与真 PTY 复核。

## Verification
- 交叉核对身份链：symlink 目标、file 输出、--version 版本互证，识别包装脚本指向另一真实安装的情况。
- 每条关于外部工具 UI/行为的结论可指回其自身 artifact 来源；仓库文本命中一律不作为 UI 真值引用。
- 对齐改动有测试回执与真 PTY 截图证据，而非仅源码自述。

## Counterexamples
- 名字是预期存在于仓库内的代码标识符或项目自有 CLI 入口（如某字段名、启动本项目命令）→ 应用精确标识符工作区搜索/声明面入口方法，PATH 解析不适用。
- 任务问的是仓库内对该工具的集成/调用点 → 工作区内容搜索才是正确动作，程序本体不是对象。
- 工具未安装本机、对比本就基于文档或上游源码 → which 落空，直接转上游权威来源，不要反复重试 PATH。
