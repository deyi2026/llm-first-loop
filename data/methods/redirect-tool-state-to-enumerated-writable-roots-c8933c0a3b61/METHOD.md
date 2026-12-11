---
method_id: redirect-tool-state-to-enumerated-writable-roots-c8933c0a3b61
name: redirect-tool-state-to-enumerated-writable-roots
description: 本地工具/进程因 EPERM 写不进自己的状态/配置文件而启动失败，且环境横幅已显式枚举允许写入的位置类别（如'工作区+缓存目录'）时：用一条 scope 回执排除会话级写限制，随后对枚举出的其余允许类别各做一次探针写，把工具的状态/XDG/home 根重定向到已验证可写的那一类，再原样重跑同一命令。不要在被阻塞的子树里逐路径铺探针刻画失败边界，也不要把'哪里还能写'当作开放未知量全盘枚举。状态重定向只动落盘位置，模型/二进制与命令文本保持不变。
aliases: 仓库突然变只读怎么继续, 服务状态目录搬到缓存, 沙箱下 XDG_STATE_HOME 改到哪, 启动报 Operation not permitted 的绕法, 哪里还能写
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:17e1fee1-016d-4add-84cd-7e9c8a8568c8:255:496de095df9645b07e58
evidence_refs: learning:learn:85fe9eeca519
created_at: 2026-11-27T18:30:41.209218+08:00
updated_at: 2026-11-27T18:30:41.209218+08:00
---
## Trigger
工具或服务启动/运行中报 Operation not permitted/EPERM，失败点是要写自己的 launch/state/config/tmp 文件；环境横幅或策略文本枚举了允许写的位置类别，且其中一类刚被实测证伪。

## Discriminator
三件当时已可见的事实合并：①失败回执点名了具体状态文件路径（证明是状态落盘问题，不是交付物/数据问题）；②沙箱横幅在每次回执里都写明允许写类别={工作区, 缓存目录}，即备选落盘位置早已被环境自己指名；③scope 回执显示会话写侧未收紧（current_write_scope=None/全量），说明阻塞在环境层而非本会话——环境的成文契约就是 relocation 候选全集。

## Short path
- 从失败回执提取工具需要写的状态根（未知量：这个工具还能在哪里持久落盘）
- 核对横幅/scope 回执，排除会话级限制，得到枚举候选={已证伪类, 剩余类}
- 对剩余枚举类别做一次探针写，验证可写
- 在该类别下建状态根，写一份 env 仅重定向工具的状态/XDG/home 变量，其他路径不动
- 用同一命令文本+新 env 原样重跑
- 确认 Ready/端点健康且新状态文件落在重定向根下，停止

## Stop conditions
- 工具进入 Ready/serving，且其引擎日志/launch 状态确认落在重定向根下
- 枚举的所有允许类别均被探针证伪不可写：停止铺探针，向用户升级或请求修权限
- 失败点其实是任务要求的交付物路径（必须留在原工作区）：换修属主/ACL/sandbox profile，不改道

## Verification
- 重跑后进程存活、Ready 端点可达
- 新产生的状态/日志文件路径与 mtime 位于重定向根内
- 后续回执不再出现同路径 EPERM

## Counterexamples
- 工具状态路径硬编码、无 env/flag 可重定向：此时应修源（repair-access/chown/沙箱 profile），重定向法无效
- 供应商自带一键修复（如 strata repair-access）可执行且廉价：按厂商意图修源优先，不改道
- EPERM 落在任务交付物上（用户明确要求文件写回原仓库）：状态改道解决不了交付路径问题，需另行修权限
- 环境没有任何成文的写许可契约（无横幅、无枚举）：判别事实缺失，本方法不适用，改做最小边界探针（工作区/tmp/家目录缓存各一次）
