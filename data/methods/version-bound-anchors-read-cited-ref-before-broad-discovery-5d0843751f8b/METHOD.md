---
method_id: version-bound-anchors-read-cited-ref-before-broad-discovery-5d0843751f8b
name: version-bound-anchors-read-cited-ref-before-broad-discovery
description: 任务或审核意见以行号/符号/片段锚定代码位置时，锚点绑定在对方当时查看的 ref/部署版上；若已核实本地 checkout 的 HEAD≠该 ref（旧分支、工作树脏），从工作树读到的必然是旧内容。行号对不上时，第一假设应是『版本不匹配』而不是『功能在别的组件』：先用 git show <ref>:<path> 或基于该 ref 的隔离 worktree 读同路径文件核对锚点是否复现；复现即停止发现、在该 ref 上开隔离 lane 实施。只有该 ref 上也找不到锚点时，才升级为组件/分支级宽发现。反面教训：把旧分支的 150 行文件误标成权威版，引出全目录 grep、无关组件通读、分支枚举等多轮宽发现，而权威 ref 的 892 行版本本就复现全部锚点。
aliases: 用户说的行号按哪个分支数的, 老 checkout 里找不到用户新讲的功能, 读源码前先确认分支对不对, 代码位置和描述对不上的排查顺序, 部署版和本地源码不一致怎么核对, git show 指定版本再动手
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:6909:14f9079f24c685968801
evidence_refs: learning:learn:49e8f075f1a8
created_at: 2026-12-11T13:30:51.457106+08:00
updated_at: 2026-12-11T13:30:51.457106+08:00
---
## Trigger
任务指令或审核结论以行号/符号/代码片段锚定某文件内的功能位置，而本地 checkout 的 HEAD/分支已被 git 回执证实不等于这些锚点所属的 ref（checkout 在旧分支、工作树脏）；按工作树内容核对锚点出现行号或内容对不上，正准备推断『功能在别的组件/分支』时。

## Discriminator
当时已在手的 git 状态回执：HEAD=cae398947@knowledge-flush-r8 ≠ main=73af8442b1d8，且工作树脏 26 文件；owner 的行号（389/582）明确来自其已核过的 main/部署版。该事实足以把『工作树 150 行版找不到锚点』解释为『读到旧版本』，而非『三区在别的组件』——在该 ref 上读同路径文件即可让锚点复现，无需任何宽发现。

## Short path
- 核 queue/git 状态：确认 main 等于 owner 所指 SHA、当前 checkout 在旧分支且脏 → 判定 owner 行号绑定 main/部署版，而非本地工作树
- 在该 ref 上读同路径文件（git show <ref>:<path> 或建基于该 ref 的隔离 worktree 后读），核对 389/582 等锚点是否复现
- 锚点复现 → 打开隔离 lane + 基于该 ref 的 worktree，实施最小 UI 改动与可达性修复，不碰主工作树脏状态
- 单测/tsc 通过后，用 worktree dev server 代理真实后端做浏览器 AX 实测（名称唯一命中、折叠/展开同步）
- 汇报含未验边界（手机视口、非0场景等如实标注），排队合并，停止

## Stop conditions
- owner 所指 ref 的同路径文件复现全部行号/符号锚点 → 『功能在哪里』未知量已解决，停止发现进入实施
- 已在基于该 ref 的隔离 worktree 完成最小改动并通过测试+真实浏览器验收 → 停止，不扩大改动面

## Verification
- 锚点复现检查：ref 版本文件在引用行处确含 owner 描述的符号/结构（expanded、projections 等）
- 部署一致性：.releases/<sha> 快照与 git archive <ref> 逐文件 diff 一致后，才宣称部署源无漂移
- 实施验收：单测+tsc 通过；AX 名称唯一命中且真实可点击；折叠/展开时 AX 树同步增删；原轮询/恢复语义未被破坏

## Counterexamples
- checkout 干净且 HEAD==owner 所指 ref：行号对不上才应怀疑功能在别处或 owner 行号过时，此时组件/分支级宽发现是合理的
- owner 只描述行为现象（如『三区常展开』）而未给行号/符号锚点：无版本绑定信息，应按功能语义检索定位，不适用本方法
- 工作树读到的内容已复现全部锚点：说明无版本错位，直接按常规流程实施
- 锚点出自构建产物或 minified bundle：行号与源码不一一对应，应改读产物或 sourcemap，而非机械套用 git show
