---
method_id: immutable-version-digest-collision-check-before-managed-upgrade-c785bde6dabf
name: immutable-version-digest-collision-check-before-managed-upgrade
description: 向实行『同版本号不同字节禁止覆盖』不可变安装契约的受管主机部署新构建时，第一个未知量不是『怎么装』而是『身份是否冲突』：先从目标主机受管 status 面取 live desired 版本+wheel 摘要（CHANGELOG/旧 submission 的版本记载是历史快照，已在本集证实滞后于主机），再与候选构建摘要比对。同版本且摘要不同→先做最小版本身份递增（identity surfaces 清单已在最新 governance submission 写明），过常规门禁后从合并 main 正式构建，再走受管安装链。合同被点名后不再对仓库做 deepin 关键词扫荡（只会命中陈旧 worktree 副本和无匹配）。
aliases: deepin 升级前要不要换版本号, 同版本装不上去被拒怎么处理, 发版前先查目标机上跑的版本和摘要, wheel 摘要对不上能不能覆盖安装, 版本身份递增还是直接装
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:f4291526-b71f-4997-a075-c6fea884089a:1551:314376cde7fde46dc2e1
evidence_refs: learning:learn:fbdc48139ff7
created_at: 2026-12-21T13:13:53.238060+08:00
updated_at: 2026-12-21T13:13:53.238060+08:00
---
## Trigger
任务要求向某受管主机部署/升级新构建，且该主机安装器实行不可变版本身份契约：拒绝用不同字节工件覆盖相同版本号。

## Discriminator
目标主机 live 的版本号+wheel 摘要（来自受管 status 面）与候选工件摘要的比对结果，这一对比在任何仓库扫荡之前即可完成：同版本不同摘要=必须先递增版本身份；版本不同或摘要相同=直接安装。当时已可见：submission 的 evidence 字段正是这种摘要比对格式，pyproject 给出当前候选版本。

## Short path
- 查目标主机受管 status：desired generation、版本、wheel 摘要、服务健康；以此为准，不沿用 CHANGELOG/旧 submission 的版本记载（本集 submission 写 gen24/0.6.62，实际 live 已是 gen26/0.6.64）
- 确定候选身份：工作区当前版本+从目标 HEAD 构建候选 wheel 取摘要，与 live 摘要做同版本冲突比对
- 无冲突→直接进入受管安装链；同版本不同摘要→只改 identity surfaces（submission 已列清单：pyproject/uv.lock/SERVICE_VERSION/README×2/CHANGELOG）发身份递增 PR，走常规审查/CI/资格门禁
- 从合并后 main 用官方构建脚本出正式 wheel，记录权威摘要
- 目标机受管链：停服务→installer --candidate --expected-sha256 --no-start→publish 指定 expected generation→restart target all→独立验收脚本按 expected version/generation/sha 校验
- status 面复核 desired=live=新代数、服务 match、barriers 空；完成即停，不再补扫仓库

## Stop conditions
- 独立验收器以 expected version/generation/sha 全部匹配返回 PASS 且回执落盘
- status 面显示 desired=live=新代数、三服务 healthy match=True、admission_barriers=[]
- digest 比对显示无冲突且安装链一次通过时，不追加身份 PR 或额外检索

## Verification
- 验收脚本回执中的 version/generation/sha 与计划值逐项相等
- status 面的 desired 与各服务 live 版本/代数一致
- 跨主机部署时核对 WebUI 工件指纹一致性作为旁证

## Counterexamples
- 安装器无不可变版本契约、允许任意覆盖升级的系统：不存在同版本冲突，不需要身份递增，直接部署
- 候选与 live 摘要相同（同一 commit、同一构建产物）：同版本可直接覆盖，不要发身份 PR
- 目标主机状态不可读（远程访问不可达）：digest 未知量无法闭环，先恢复访问或交 operator，不要凭 CHANGELOG 猜当前版本
- 版本号只是展示元数据、与工件字节无绑定的系统：摘要比对与身份递增机制均不适用
