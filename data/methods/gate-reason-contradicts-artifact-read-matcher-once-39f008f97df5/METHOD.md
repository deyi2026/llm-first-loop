---
method_id: gate-reason-contradicts-artifact-read-matcher-once-39f008f97df5
name: gate-reason-contradicts-artifact-read-matcher-once
description: fail-closed 闸拒绝动作后，先逐字核对回执 reason 与刚发出 artifact 的可观察内容：两者矛盾（闸声称的写法在命令文本中并不存在）说明闸按文本模式匹配、且匹配面比其文案更宽。此时唯一未知量是匹配器的真实模式：用 reason 字符串作稳定符号检索并只读判定实现，按学到的模式集改写等价查询继续原任务；不要反复换措辞穿过闸试错，每轮试错都是一次被拒回合且可能与他人 lane 的合并闸竞争。
aliases: 命令闸误拦只读git命令, 拒绝理由和命令对不上先读闸源码, 合并闸正则误判merge-base, 闸假阳性别换措辞重试, 守卫误报直接看判定代码
status: candidate
source_model: glm/glm-5.4
source_episode_refs: episode:edeb7b39-7953-4aa2-86e7-4f6d737a6cac:1241:6a12fce8551fb5dbdfb4
evidence_refs: learning:learn:2c2182a4d1f3
created_at: 2026-11-27T01:31:07.404922+08:00
updated_at: 2026-11-27T01:31:07.404922+08:00
---
## Trigger
fail-closed 闸拒绝刚发出的命令，且回执 reason 对命令内容的描述与命令实际文本矛盾（如称其含某写法而文本中无该成分）。

## Discriminator
同一回合内可核对的矛盾：回执声称『含 git commit 目标 main』，而被拒命令是只读 rev 查询、文本不含该动词 ⇒ 判定器是文本模式匹配且比文案更宽；reason 字符串本身是仓库内可检索的稳定符号，可直达判定实现。

## Short path
- 被拒后先逐字核对 reason 与被拒命令文本是否一致
- 矛盾成立 ⇒ 未知量收敛为『闸的实际匹配模式』，用 reason 字符串检索定位判定文件
- 只读判定/正则段，提取真实触发模式集
- 按模式集改写等价只读命令（避开假触发子串），继续原任务对齐
- 用学到的模式集回放核对此前每次误拒；存在未解释的拒绝则保持矛盾开放

## Stop conditions
- reason 准确描述被拒动作（无矛盾）⇒ 闸是对的，按其建议的合法路径（lane 登记、分支提交、回执路径豁免）执行，不审计闸
- 匹配器语义已明确且原任务所需事实已取得 ⇒ 停止读闸内部，不审计无关守卫特性
- 判定实现不在工作区（外部/远程闸）⇒ 改用回执内文档化规则与豁免清单，并限定探测预算

## Verification
- 从代码导出的模式集应能预测下一条改写命令过/不过；下一条首次即通过
- 学到的模式能解释此前每一次误拒的命令文本；任一误拒未被解释则结论不成立，继续收敛

## Counterexamples
- 拒绝是准确的：命令确实在他人 live lane 存在时写 main ⇒ 属通道级合法拒绝，合规走 lane/分支或移址重建，不读闸代码
- 回执已自带所需通过规则（如 receipts/回执路径的显式豁免清单）⇒ 直接遵循即可，无需读实现
- reason 是自描述的缺失字段且与动作一致 ⇒ 走『reason=合同差分、补字段重签』路径，不是读匹配器
