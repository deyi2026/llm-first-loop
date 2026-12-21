---
method_id: named-record-attr-via-producer-chain-not-repo-sweep-080c19216cbd
name: named-record-attr-via-producer-chain-not-repo-sweep
description: 对一个已被点名的受管记录（lane/工单/任务 id）要做 CAS 状态推进、而只缺一个当前属性（version/状态行）时：在先证据的 provenance 已点名该记录的生产者工具（如 source=lane_open:tool:lane_open），回执里甚至逐字打印过注册行。此时沿这条权威链做一次定点读取即可：生产者工具的读取接口，或其源码声明的唯一权威账本路径，只认主工作区实例。对有版本语义的记录做全仓 rg/文件名级 find 是双输：慢（search_files 超时、rg 89 文件、find 81 命中）且必然翻出 worktree/tmp 陈旧副本，读错副本=拿到过期 version=CAS 必拒。全仓枚举只留给没有任何权威边的裸目标。
aliases: lane 的版本号该从哪读, 别为查一条记录全仓翻文件, 账本副本满天飞信哪份, 顺藤摸瓜按证据来源定点查状态
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:f4291526-b71f-4997-a075-c6fea884089a:1159:1ee612575df3ec1f0c34
evidence_refs: learning:learn:19d798dc5170
created_at: 2026-12-21T10:47:34.402235+08:00
updated_at: 2026-12-21T10:47:34.402235+08:00
---
## Trigger
需要已命名受管记录的当前 version/状态行来推进门禁（CAS 更新/状态机推进），且手头证据已用 provenance 或注册回执把该记录绑定到某个生产者工具/权威账本。

## Discriminator
证据 provenance 已显式点名记录的生产者 source（如 lane_open:tool:lane_open），或手头原生读取工具已被证明能返回该类记录的 version 字段（队列读取回执就带 version）——权威边当时已存在，未知量只剩一次定点读。

## Short path
- 把未知量收敛为一条：该记录当前 version/status 行（id/branch/base 已由在先证据逐字给出）
- 沿 provenance 读点名回执（lane_open receipt）或调用原生 lane 读取接口拿当前行，一次定点读
- 若需要存储路径，只读该生产者源码的存储声明（如 lane.py 中 lanes.jsonl 双账本声明），只取主工作区权威实例，忽略 worktree/tmp/backup 副本
- 用读到的 version 做 CAS 更新；被确定性拒绝时以回执自述的真实值重试一次
- 身份字段匹配即在发现层面停止，直接推进后续门禁动作（merge_review_start 等）

## Stop conditions
- 权威行已取得且 id/branch/base 与在先注册证据逐字一致 → 停止发现
- CAS 拒绝回执自述真实状态 → 用它重试一次，再拒即停并交人工裁决
- 权威链断裂：生产者工具报存储损坏/配置缺失/探针 unknown → 此时才升级到更宽发现

## Verification
- 读到的行身份字段与在先注册证据一致（同 id/branch/base）
- CAS 所用 version 出自唯一权威实例的一次读取，而非任何副本
- 发现动作数应≤2：出现全仓 token 扫描或 search_files 超时即说明方法未被遵循

## Counterexamples
- 目标记录没有任何 provenance/生产者线索（裸标识符、无回执）→ 全仓内容发现是正确的第一步，本方法不适用
- 权威读取自身报损坏或不可判定（账本 corrupt 记录、repo_root 未配置导致探针 unknown）→ 先修配置或交叉验证，不硬信单次读
- 缺的属性不在注册行而在异步产物（独审 PASS、子代理终态、审批回执）→ 查点名的 child/回执通道，而不是账本
