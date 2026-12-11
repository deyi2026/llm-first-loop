---
method_id: reconcile-vcs-tracked-vs-disk-manifest-before-issuing-gate-receipt-d735126aab9b
name: reconcile-vcs-tracked-vs-disk-manifest-before-issuing-gate-receipt
description: 组合/候选工件在『显式 path→sha256 清单 == 磁盘集合』这一身份面上 PASS，不等于身份完整：同一工件常被下游门禁以另一身份面消费（git ls-files 跟踪集、构建指纹、runtime fail-closed 源绑定）。发验收回执/授权前，先做一次集合差：未跟踪但被应用 import 的文件既不进任何哈希清单，又会被下游拒绝。闭合用最小可逆操作（git add -N 意图加入，零内容变化、可撤销、不提交），随后用消费方自己的检查复核，回执绑定补齐后的完整身份（指纹 sha + 绑定 sha/文件数）。
aliases: git ls-files 漏掉未跟踪文件, 清单校验过了但源绑定会拒, 指纹没盖住新增的 import 文件, 发回执前对齐两套覆盖集合, untracked 文件逃过 sha 清单, 校验面和绑定面不一致
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:edb5895a-15dd-4903-bba6-4b9850b0ccd5:2297:dd80f0cf6f4582c30af0
evidence_refs: learning:learn:51480ba86669
created_at: 2026-12-05T01:10:15.431714+08:00
updated_at: 2026-12-05T01:10:15.431714+08:00
---
## Trigger
刚对组合根完成增量同步并通过清单自校验（如 _verify_manifest PASS），准备据此签发门禁回执或准入授权，而已读材料中已可见另一身份面消费者（函数名含 tracked 的指纹函数、'git ls-files 指纹'、runtime 源绑定 fail-closed）。

## Discriminator
同一工件存在两个当时均已可见的身份面：①清单面要求指纹前缀（src/、webui/src/）磁盘集合与清单键完全相等，而清单是刚从磁盘重算的，必然包含未跟踪文件；②VCS 跟踪面（git ls-files）只覆盖跟踪文件。凡 on-disk 存在但未跟踪的文件必然落在两面之差——这是无需新信息、一次集合运算即可检验的事实，不检验就会把'清单 PASS'误当成完整身份。

## Short path
- 列出该工件的所有身份面消费者（清单校验、git 指纹、runtime 绑定），未知量：各面覆盖集合是否一致。
- 对指纹前缀做机械集合差：on-disk rglob 集合 vs git ls-files 集合，得到未覆盖文件清单。
- 逐个分类差集文件：grep 应用入口 import 判定是否真实构建输入（如某 ts 被 3 个组件 import），还是生成物/孤立项。
- 真实输入→最小可逆闭合：git add -N（不提交、内容零变化、可 git rm --cached 撤销）；非输入→不动索引，仅在披露中记录。
- 复核后签发：跟踪数变化、ls-files --others=0、原清单校验仍 PASS，回执绑定补齐后的完整身份而非仅清单 sha。

## Stop conditions
- 集合差为空：两身份面一致，直接签发。
- 补齐后 others=0 且消费方自己的检查仍 PASS：停止动作，签发。
- 差集全为生成物/设计内忽略对象：不改索引，披露后签发。
- 环境禁止索引写或闭合需提交级操作：停在权限边界，披露缺口等裁决。

## Verification
- 用消费方自己的校验函数复核，而不是自写等价检查。
- 指纹前缀内 git ls-files --others 计数为 0。
- 每个补入文件有 import 可达证据（importer 文件：行号）。
- 内容零变化且可整体撤销：补入前后文件 sha 一致，git rm --cached 可完全回退。

## Counterexamples
- 所有消费者共用同一身份面（下游也校验同一 {relpath: sha256} 清单，无任何 VCS 依赖）→ 差集无关紧要，不做任何 git 操作。
- 差集文件全是 node_modules/__pycache__/构建产物 → 排除正是预期行为，add 反而污染指纹。
- 差集文件无法证明被应用入口引用（孤立脚本、纯文档）→ 不足以按'真实输入'闭合，先分类或仅披露。
- 只读检出或并发进程拥有 index → git add -N 不可用，改为披露并等待授权，不强行闭合。
