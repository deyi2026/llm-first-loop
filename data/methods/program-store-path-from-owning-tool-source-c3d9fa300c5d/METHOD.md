---
method_id: program-store-path-from-owning-tool-source-c3d9fa300c5d
name: program-store-path-from-owning-tool-source
description: 程序自管 store（收件箱/账本/注册表）的列表回执被截断、或全树搜索超时后，不要换姿势继续枚举目录：回执头部署名的工具组件就是 store 布局的权威 provenance——其实现源码必然写明根目录与文件命名规则。一次定点 grep 组件名＋一次读源码即可把『未知目录』缩成精确路径。裸 id 的内容 grep 只会命中 audit/action_trace 等日志回声（它们记录的是『谁提过这个 id』，不是记录本体），全树 find 在大 data 树上注定超时。适用于已知名录 id 但不知物理位置的场景。
aliases: 收件箱回执截断了怎么找到那条消息文件, 知道 id 不知道存在哪个目录, 全盘 find 超时后定位系统记录, 顺着回执署名的工具反查它的存储位置, 搜到的全是审计日志不是原始记录
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:ef19b98b-a401-41d3-9bc9-31d5cd6ff0e1:2053:cc78e1bee8e018c82300
evidence_refs: learning:learn:cfc0edb10fce
created_at: 2026-11-27T12:39:22.917688+08:00
updated_at: 2026-11-27T12:39:22.917688+08:00
---
## Trigger
需读取程序自管持久 store 中已知 id 的一条记录（协助收件箱/账本/注册表等），但列表回执截断且不含物理路径；或对该 store 所在 data 树的宽搜索（search_files/find 全盘扫描）已超时或明显昂贵。

## Discriminator
回执头部已点名生成它的工具组件（如『[help 收件箱]』），该组件的实现源码必然定义 store 根目录与文件命名（root/Path 拼接/pending_path 之类）——这是当时已存在的一跳 provenance 边。同时当时可判：全树枚举在大型 data 树上会 60s 超时；对裸 id 做内容 grep 只会命中 audit/action_trace 等日志回声而非记录本体。

## Short path
- 回执截断→唯一未知量是 store 的物理根目录与命名规则，不做全树枚举
- 用回执头署名的组件名（如 help_inbox）在 src 内定点 grep 一次，定位实现文件
- 读实现中的 root/目录拼接/pending_path 逻辑，得出确切目录与文件名格式
- 按推导路径直接 read_file（先验存在），核对文件内 id/ts 与目标一致
- 取得记录原文后立即转回原任务，停止一切发现动作

## Stop conditions
- 已按源码推导路径读到 id 匹配的记录原文
- 推导路径在磁盘上不存在→改查运行时 data_root 的配置/env 来源，或用工具自带的过滤/分页参数重查，而不是继续猜目录

## Verification
- 记录文件路径与源码定义的 root＋命名规则逐段吻合，且文件内 id 与目标 id 一致
- 取到的内容是记录本体而非日志回声（不含『谁在何时提过它』的 trace 形态）

## Counterexamples
- store 非程序自管（用户任意文件、无拥有组件）→不存在源码 provenance 边，宽搜索才是正解
- 运行实例的 data_root 来自 env/配置且部署树与源码版本不一致→源码默认路径可能失效，必须先做存在性验证
- 列表未截断或工具本身支持按 id/topic 过滤→直接用工具自身参数重查，无需读源码
- data 树很小、一次 grep 秒回且直接命中记录本体→直接 grep 更省
