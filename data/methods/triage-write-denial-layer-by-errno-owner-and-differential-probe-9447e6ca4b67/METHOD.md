---
method_id: triage-write-denial-layer-by-errno-owner-and-differential-probe-9447e6ca4b67
name: triage-write-denial-layer-by-errno-owner-and-differential-probe
description: 写入被拒时先分层裁决再动手：① errno 分层——EACCES(13)=经典 Unix 权限层；EPERM(1)且属主可写、无 uchg/schg 不可变标志=权限之上的策略层（进程沙盒/系统隐私授权/provenance 归属）。② 只读探针固定证据：id -un 对属主、ls -lO、xattr、沙盒状态。③ 同进程内非破坏通道差分写入：他处可写而目标不可写→拒绝是路径定向而非进程全局。④ 被拒目标正是审计账本时，破坏性/变更类探针会被 fail-closed 闸硬拦（审计写不进→破坏性操作不放行），不要再造写入变体重试，阻断回执本身就是证据。⑤ 结论落在用户侧（同宿主重启/系统授权）即停止探测，如实声明未落账状态。
aliases: Operation not permitted 但属主明明可写, errno 1 和 13 怎么区分, macOS App Management / TCC 拒写文件, 审计流水写失败闸门硬拦操作, 换了启动方式后写不了之前的文件, 沙盒降级 none 警告排查写权限
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:596:46bb558ecce900e1d859
evidence_refs: learning:learn:5811f70153d4
created_at: 2026-11-29T00:17:01.510917+08:00
updated_at: 2026-11-29T00:17:01.510917+08:00
---
## Trigger
对某目标文件/账本的写入或 append 报 PermissionError，且表面 Unix 权限无异常：目录属主可写、文件 mode 属主可写（如 rw-------）、当前 uid 即属主；需要先裁决拒绝发生在哪一层，再决定由谁修复。

## Discriminator
回执中的 errno 值是首要分层事实：Errno 1 (EPERM) 而非 Errno 13 (EACCES)，叠加『属主==当前 uid、ls -lO 无 uchg/schg、wrapper 报沙盒套用被拒/降级』，说明拒绝来自 Unix 权限之上的策略层（进程沙盒/系统隐私授权/provenance 归属），而非 mode/属主问题；文件带 provenance xattr 且上一实例曾成功写入（mtime 早于失败）进一步指向宿主 app 身份变更。

## Short path
- 读目录清单与文件 mode：未知量=Unix 权限能否解释失败；属主可写→排除该层
- 一次只读探针：id -un 对比属主 + ls -lO 查不可变标志 + xattr + 沙盒/wrapper 状态；未知量=文件级 EPERM(uchg) 还是策略级 EPERM
- 重试一次失败写入拿精确 errno：未知量=EPERM 还是 EACCES；Errno 1 + 属主匹配 + 无 uchg → 策略层
- 非破坏差分写入（另一 store，如记忆库）：未知量=拒绝是进程全局还是路径定向；成功→路径定向策略拒绝
- 合并 provenance xattr + 上一实例成功时间戳 → 收敛为宿主 app 身份/授权问题；交用户侧 5 秒对照探针与修复，停止

## Stop conditions
- 分层已裁决为策略层且修复动作归用户侧（同宿主重启或系统授权）→ 停止服务端探测
- 被拒组件正是审计账本且 fail-closed 闸阻断变更类探针 → 不再构造写入变体，把阻断回执当证据收口
- 差分写入已证明拒绝是路径定向（其他通道可写）→ 转入如实交付：声明哪些内容未落账
- errno 为 EACCES 或属主/uid 不匹配 → 策略层分支不适用，走常规权限修复

## Verification
- errno 逐字取自工具回执（Errno 1 vs Errno 13），不凭印象推断
- ls -lO 无 uchg/schg、xattr 清单已知、id -un 与文件属主一致，三项齐备才允许下策略层结论
- 差分结论须有同进程内另一通道写入成功的回执作对照证据
- 最终假设须同时解释：为何属主可写仍拒写、为何上一实例能写而当前实例不能、为何仅该路径被拒

## Counterexamples
- errno 是 EACCES(13) 或属主/uid 不匹配 → 经典 Unix 权限问题，直接修 mode/属主，不套 TCC/宿主归属假设
- ls -lO 显示 uchg/schg 不可变标志 → 文件级 EPERM，用 chflags 解决，与启动宿主无关
- 失败组件不是审计账本（fail-closed 闸不受影响）→ 可直接对目标目录做临时文件写探针，无需绕行非破坏差分
- 普通 Linux 环境无 provenance/隐私授权层 → EPERM 另有解释（capability、只读挂载、seccomp），宿主归属假设不迁移
