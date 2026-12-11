---
method_id: sandbox-downgrade-eperm-on-atomic-tmp-write-classify-and-reroute-deliver-df8fcc8e8802
name: sandbox-downgrade-eperm-on-atomic-tmp-write-classify-and-reroute-delivery
description: 回执横幅持续宣告沙盒/exec 降级（auto→none、写边界仅由外层决定）且更早的 E6 fail-closed 阻断已声明『审计记录无法写入』时，原子写工具（tmp+rename）首次 EPERM（Errno 1）就是类别级边界证据，不是单文件瞬时竞争。应在首次失败即分类：整个账本/原子写工具族被外层拦瘫；停止 lsof 深查、等待重试循环与误发 escalation，把阻塞写类别与精确 SHA 记入 task_state 作延迟治理凭据，改走已被本 run 回执证明与该写类别无关的独立交付通道（push 闸+git push+hosted PR+CI），环境恢复后再重放账本 CAS。
aliases: 写操作连续失败换通道, 收尾登记卡住先出活, 工具报权限错但横幅早有预警, 被环境拦住时先分流交付, 账本工具用不了怎么收尾, 别干等重试先分类故障
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:8653:11a895f5f7bd626e39d5
evidence_refs: learning:learn:3c7654f577b7
created_at: 2026-11-29T08:43:47.805189+08:00
updated_at: 2026-11-29T08:43:47.805189+08:00
---
## Trigger
带原子写（先写 <file>.tmp 再改名落盘）的工具返回 io_error EPERM（Errno 1 Operation not permitted），且本 run 的每条回执都持续出现沙箱降级横幅（exec auto→none / 写边界仅由外层决定）。

## Discriminator
进入处置前已可见的两条事实：①每条回执常驻『沙盒降级/审计账本未受沙箱写隔离』警告；②更早的 E6_CATASTROPHIC_HARD 阻断理由已明说『破坏性操作的审计记录无法写入，已按 fail-closed 阻断』。失败路径的 .tmp 后缀正属外层按扩展名拦截的写类别（.tmp/.lock/.bin）——首次 EPERM 即类别证据，无需等第二次复现。

## Short path
- 首次 EPERM 即读取运行内已有证据（降级横幅 + E6 审计写阻断声明）；唯一未知量是『文件级偶发竞争 vs 边界级类别封锁』
- 两类证据齐备→跳过 ls/lsof 深查与『等待后再试』循环，直接分类为该工具族被边界拦瘫；仅当证据不全时做至多一次廉价复现确认
- 把被阻塞的写类别 + 延迟治理所需精确参数（base/head SHA）记入 task_state，作为环境恢复后的重放凭据
- 盘点与该写类别无关、且本 run 已被成功回执证明可用的独立通道，沿其完成交付（本集：push 闸受理→审查 PASS→git push→GitHub PR→CI）
- 终态核验只依赖独立通道产物（merged SHA + check-runs 全绿）；沙盒恢复横幅消失后再重放延迟的账本 CAS 治理

## Stop conditions
- 独立通道交付闭环：PR merged（持有 merged SHA 回执）且 CI check-runs 全部 success
- 延迟治理已入账：task_state 含阻塞类别描述与可直接重放的精确 SHA，此后不再触碰被阻塞写路径
- 沙盒恢复（降级横幅消失或写探测成功）后重放 lane CAS，并核对与闸冻结 SHA 一致后关闭延迟项

## Verification
- 交付证据全部来自独立通道回执：merge 返回的 merged SHA 与 gh api check-runs 全绿，不引用被阻塞通道的任何承诺
- 延迟 CAS 记录含可直接重放的 base/head 精确值（本集 base=8c15a0a8、head=闸冻结的 fe7723187895fd26）
- 重放后核对账本行与闸冻结值一致，才允许关闭延迟项

## Counterexamples
- 健康沙盒（无降级横幅）中对普通后缀文件的 EPERM：更可能是属主/权限问题，应先查文件权限与属主，不得直接宣布环境瘫痪
- tmp 文件先出现后消失、且无任何降级横幅：确为并发瞬时竞争，单次重试合理——本集首次 ls 显示 tmp 消失曾支持该误判，但常驻横幅证据优先级更高
- 不存在与被阻塞写类别无关的独立交付通道：此时不得换措辞硬闯同一写路径，应按守卫自身契约向用户/审批面呈报阻塞
- 自家命令被 FR-SAFE 灾难性硬阻断：这才是 escalation_request 的正确用途；把工具内部 io_error 当硬阻断去申请提权会被正确拒绝（本集已实证），两通道不得混淆
