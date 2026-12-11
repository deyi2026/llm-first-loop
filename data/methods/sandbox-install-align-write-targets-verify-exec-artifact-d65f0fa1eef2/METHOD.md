---
method_id: sandbox-install-align-write-targets-verify-exec-artifact-d65f0fa1eef2
name: sandbox-install-align-write-targets-verify-exec-artifact
description: 在声明受限写范围的沙箱里安置工具时，把『安装器的写目标是否落在可写范围内、并与自设 PATH 一致』当作安装前的前置未知量：以上一份成功安装的落盘布局（或安装脚本默认值）为地图，预先重定向越界的 bin/data 目标；安装命令不得以管道尾命令收尾。装成与否以将要执行的产物本身判定（PATH 解析 + --version），写入拒绝行按命中目标是否为关键 exec 目标分类，非关键可忽略后继续。可把『装完找不到可执行文件后的多轮反查』压成安装前一次对齐加装后一次验证。
aliases: 沙箱装工具 ln Operation not permitted, install.sh 装完 command not found, 装完报 exit 0 其实没装上, 装到用户 bin 目录被沙箱拒, which 找不到命令, 安装输出只剩最后几行错误被截断
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:17e1fee1-016d-4add-84cd-7e9c8a8568c8:432:aa2b1a574dd6b573c09e
evidence_refs: learning:learn:b0d9a1a02930
created_at: 2026-11-27T20:06:03.610964+08:00
updated_at: 2026-11-27T20:06:03.610964+08:00
---
## Trigger
命令回执 preamble 声明写范围限制（如『仅允许写工作区与缓存目录』），需要在其中运行 install.sh/安装器安置工具；安装命令以管道收尾，或未显式设置安装器的 bin 目录变量。

## Discriminator
当时已可见三件事：(1) 每条回执反复声明仅允许写工作区与缓存目录，安装器默认往 ~/.local/bin 建链必然越界；(2) 上一次成功安装的布局已展示可执行文件符号链接的落点（<prefix>/.strata/bin/strata），而本环境 env.sh 的 PATH 指向的 bin 目录尚不存在；(3) 安装命令以 `| tail -6` 收尾，job 回执的 success 来自 tail 而非安装器，越界失败被掩盖。

## Short path
- 读 preamble 写范围声明，列出可写根（未知量：哪些写入会被允许）
- 以上一份成功安装的目录布局或安装脚本默认值为地图，枚举安装器写入目标（未知量：默认写去哪、哪几个越界）
- 把越界目标预先重定向/预创建到工作区并与 env.sh 的 PATH 对齐，再运行安装器；不用管道尾命令收尾，或显式 pipefail
- 装完立即验证将要执行的产物：command -v + <tool> --version（未知量：安装是否真的可用）
- 若输出出现写入拒绝：按命中目标分类——关键 exec 目标→对齐重跑；非关键（补全/遥测等）→记录后继续

## Stop conditions
- 将要执行的工具对其自检调用（--version 等）有响应，且解析路径在工作区内
- 写入拒绝仅命中非关键目标且关键产物已可执行
- 对齐后关键 exec 目标仍缺失→停止改参重试，直接读安装脚本定位 bin 目录变量

## Verification
- command -v <tool> 与自设 env 文件的 PATH 一致，且解析到工作区内路径
- 未截断的安装输出中，指向关键路径的行无写拒绝错误；存在的写拒绝行已逐条映射到具体目标并归类
- 安装器落盘产物与已知良好安装布局同构（bin 符号链接、data 目录位置一致）

## Counterexamples
- 无写限制，或安装器已通过 --prefix/变量把全部目标指进工作区：无需预推导目标地图，直接安装并验证产物即可
- command -v 失败但产物确实存在于预期路径：这是当前 shell 未加载 env 的 PATH 问题，修 PATH 即可，不要重装或重定向
- 尾部写入拒绝只命中非关键目标（shell 补全、缓存目录等）而关键 exec 产物已可用：不要判为安装失败、不要重装——按实际效果验证即可
