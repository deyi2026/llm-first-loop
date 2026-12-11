---
method_id: resolve-imported-module-at-artifact-root-before-mirror-probe-a9a1144ab7c1
name: resolve-imported-module-at-artifact-root-before-mirror-probe
description: 多根检出（主工作区镜像 + .worktrees/*）中核实或修改某个实现时，被引模块的物理路径可一跳推导：紧邻回执 header 已展示当前 artifact 的绝对路径根，artifact 源码内显式 import 给出模块逻辑路径，两者拼接即唯一精确读取目标。应直接在该根下 read，不要先探主镜像的同逻辑路径——尤其当失败回执带『该路径此前已登记不存在(TTL)』标记时，该探针已花掉、重发零信息；也不要一失败就退化为全工作区文件名搜索或读取前的跨 ref blob 比对。根+import 推导失效（无根线索或同根 miss）时，才按登记建议做一次定位搜索。
aliases: import 的模块在 worktree 里怎么定位, 主镜像读不到文件去哪个根找, 按回执里的路径定根拼文件路径, 已登记不存在的路径别再重读, 多根仓库 import 路径解析, 读依赖模块先看当前文件在哪个根下
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:3554:2a6ea78303baf1e1dfea
evidence_refs: learning:learn:5006725aa8f8
created_at: 2026-12-05T14:07:53.077859+08:00
updated_at: 2026-12-05T14:07:53.077859+08:00
---
## Trigger
在含 worktree 的多根检出中核实/修改某实现，需要读取它显式 import 或显式引用的模块/文件，且上一条代码结构/读取回执已展示该 artifact 的绝对路径。

## Discriminator
回执 header 的绝对路径根与 artifact 内 import 语句的逻辑路径可机械拼出精确物理路径（当时已可见）；同时失败回执自带的『此前已登记不存在, TTL 24h』标记说明对其他根同逻辑路径的重探无新信息，应停止该路径。

## Short path
- 从最近一条回执 header 提取被查 artifact 的绝对路径，取其所在仓库根（如 .worktrees/<lane>/）；未知量：被引模块在哪个根下。
- 从该 artifact 源码的显式 import 取出目标模块逻辑路径；未知量：物理文件在哪。
- 在同一根下拼接精确路径，一次 read 直接取契约，不先探镜像根、不先做版本比对。
- 契约到手后如需权威面确认，再做一次定向版本/blob 核对，不阻塞主未知量。
- 仅当同根未命中且无根线索时，按缺失登记建议做一次文件名定位搜索。

## Stop conditions
- 已从 artifact 所在根读到被引模块全文，且 import 列出的符号在文件中可对应。
- 用户所需契约/事实已到手，转入缺陷定位与修复，不再扩展发现面。

## Verification
- 读取命中路径的前缀与回执 header 展示的 artifact 根一致。
- import 语句中的每个符号都能在该文件内找到定义，证明解析根正确。

## Counterexamples
- import 所在 artifact 与目标模块可能跨根（artifact 在 worktree、模块仅 main 有）：header 根不可直接套用，先确认解析根或两根各读一次（至多一次）。
- 没有任何回执展示过绝对路径根，或同根拼接路径读取 miss：此时 search_files/寻址方案求解才是正路，不应硬拼路径。
- not-found 登记已过 TTL，或失败回执明确提示『文件刚被创建请重新 read』：重发探针合法。
- 目标是开放发现（不知哪些文件含某内容）而非读取一个已具名的被引模块：应改走精确标识符/词根检索类方法。
