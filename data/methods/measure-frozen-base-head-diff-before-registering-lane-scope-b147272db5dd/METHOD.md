---
method_id: measure-frozen-base-head-diff-before-registering-lane-scope-b147272db5dd
name: measure-frozen-base-head-diff-before-registering-lane-scope
description: 在受管多 lane 仓库为已冻结候选（base、head 均为精确 SHA，合同声明改动路径数）登记 lane 时，paths 字段必须来自一次机械查询 git diff --name-only base..head，不得凭上下文记忆推断。合同给的只是路径数量，数量吻合校验不了内容；登记回执回显的是你刚填的输入，不构成独立核对。本集推断 8 条错 5 条，多花 diff+lane_update 两个动作纠偏并让独审重绑修正版。先测后登把三个动作压成一个，避免治理元数据与真实改动面漂移。
aliases: lane 改动文件清单别靠猜，先 diff 实测, 登记范围和真实改动对不上怎么纠, 候选分支到底改了哪几个文件, 冻结分支的路径清单从哪拿, 治理登记路径填错了怎么修正
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:6945:6bf9b2d8ee7ff0abdba8
evidence_refs: learning:learn:cbc1007f6efd
created_at: 2026-11-28T00:03:48.915178+08:00
updated_at: 2026-11-28T00:03:48.915178+08:00
---
## Trigger
受管仓库里为冻结候选登记/更新 lane 或填写任何必须与某改动面精确一致的治理范围字段，且 base、head 两个端点都已钉死为可本地查询的 SHA。

## Discriminator
base..head 已冻结且可查：git diff --name-only <base>..<head> 一步即得权威路径清单；合同只声明了条数（如 8 paths），数量吻合不代表内容正确；lane 登记回执只是输入回显，不是真值凭据。

## Short path
- 从冻结合同与已核回执取 base、head 精确 SHA；未知量：候选真实改动面是什么
- git diff --name-only base..head 一次实测；未知量：lane paths 字段取什么
- 实测清单条数与合同声明的改动路径数对照，首登即正确版本
- 若已误用推断清单登记，立即以实测清单更新 lane 版本，独审与闸链绑定修正后范围
- head 漂移或闸判 stale 时旧清单作废，重测后再登记

## Stop conditions
- lane 回执 paths 与实测清单条数、内容逐条一致即停止，不再枚举候选路径
- base 或 head 漂移/被判 stale：不沿用旧实测清单，重测后再登记

## Verification
- diff --name-only 实测条数等于合同声明的 changed paths 数
- lane 回执 paths 与实测清单集合差为空（条数+内容双核对）
- 后续独审回执绑定的 base/head 与冻结值一致

## Counterexamples
- 目标范围是未提交的在途工作（无冻结 head）：diff base..head 查询不存在，应改由 git status --porcelain 全清单驱动（属另一方法领地）
- 合同或上游回执已直接给出权威 paths 清单且附来源：直接采用即可，无需再测（登记前可比对条数）
- head 只存在于远端且未 fetch 到本地：先取回再测，不能用记忆清单顶替
- paths 字段不参与闸机校验、仅作自由描述时：错列无治理后果，按需简洁填写即可
