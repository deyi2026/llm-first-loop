---
method_id: align-hash-algorithm-and-path-before-frozen-fingerprint-comparison-cc885d5ea241
name: align-hash-algorithm-and-path-before-frozen-fingerprint-comparison
description: 核对冻结/检查点记录与当前 worktree 的文件指纹时，先归一到同算法、同路径再比较：40 位（git blob hash）与 64 位（sha256）摘要机械上不可能相等，跨口径不一致不构成『候选被改』的证据；记录路径打不开时用同一回执里的树内文件清单做唯一后缀匹配定位真实路径。只有归一后仍不一致，才按真实漂移/并发写处置。防止把口径差误判为篡改，触发不必要的冻结记录考古、误上报或不敢动本来完好的 lane。
aliases: 哈希对不上是不是有人动过代码, 40位和64位摘要没法直接比, 检查记录里的路径在树里找不到, 两串长度不一样的哈希怎么核, 先确认算法一致再比指纹
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:693:efa1d9d9af6024b02795
evidence_refs: learning:learn:8b0f49897e11
created_at: 2026-12-05T00:16:45.060584+08:00
updated_at: 2026-12-05T00:16:45.060584+08:00
---
## Trigger
需要核对某个 checkpoint/冻结记录所载文件指纹与当前树是否一致（以决定该 lane 或冻结候选能否继续操作），且比对出现『值不一致』或『记录里的路径不存在』时。

## Discriminator
两侧摘要的算法标签或长度不同（如 40 位 git hash-object vs 64 位 sha256），或记录路径拼写与树内实际路径不同——这类差异在比对当下即可观察：长度不同的 hex 串不可能相等，且同一命令输出的 git status 清单已列出真实文件位置；它们是口径差，不是修改证据。

## Short path
- 从冻结记录提取三元组：声明的哈希算法、路径、摘要值
- 记录路径在树内不存在时，用同一回执中的 git status/文件清单做唯一后缀匹配定位真实路径，不凭空改拼
- 按记录声明的算法重算一次指纹（算法不明则 sha256 与 git hash-object 同算），并记录 mtime
- 同口径精确比对 + mtime 早于 checkpoint 时间交叉验证
- 匹配即冻结完好，立即回到原任务；不匹配才进入真实漂移/并发写处理流程

## Stop conditions
- 同口径比对一致且 mtime 早于 checkpoint：核验完成，停止一切『是否被改』的调查
- 归一后仍不一致：放弃口径假设，按真实修改/并发写上报处置，不再换第三种算法碰运气

## Verification
- 下『不一致』结论前，两侧算法与摘要长度已确认一致
- 路径映射有清单级唯一依据，而非猜测性改名
- 至少一项独立旁证（mtime、字节数）与『未被改』结论不矛盾

## Counterexamples
- 同算法、同路径、值不同：真实漂移或并发写入（如协作者并发编辑同一文件），必须按 drift/作废处理，不得用『口径差』解释掉
- 记录未声明算法且两侧长度无法区分（如同为 64 位）：机械判别失效，应询问记录作者或同时按两种算法重算，不得凭单次不一致下篡改结论
- 冻结记录本身是审查对象（怀疑记录被篡改）：不能以记录自报口径为比对基准，需要独立来源锚定后再判
