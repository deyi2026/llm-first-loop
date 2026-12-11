---
method_id: exact-equality-coverage-artifact-must-declare-itself-94ea807353cb
name: exact-equality-coverage-artifact-must-declare-itself
description: 编写或修复被门禁按『声明路径集合 == 独立计算的变更路径集合』精确等值校验的清单型工件时：按校验器自己的 diff 口径（同一 base、rename/copy 两侧都计）本地算出完整参考集，声明集合 = 全集 ∪ 清单自身路径（N+1 而非 N——新写的清单一旦落盘就进入它自己的参考集）；再以与远端相同的 base/head 本地复跑校验器，PASS 后才花 push/审查预算。不要只列本次新改的业务文件，也不要照抄旧样例的路径清单形状。
aliases: 门禁报 found 0 该补哪个清单文件, 清单声明的路径总差一个和 diff 对不上, 照抄旧清单样例还是过不了门禁, 按 PR 变更全集写声明清单
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:90c63e89-f509-4036-b59a-5073aa5eb5e5:3840:7647f46eac9ac3188d2c
evidence_refs: learning:learn:065a057980df
created_at: 2026-11-27T09:51:42.013034+08:00
updated_at: 2026-11-27T09:51:42.013034+08:00
---
## Trigger
需要编写或修复一个清单型交付工件（coverage manifest、attestation、登记清单），且门禁报错/语义是精确等值覆盖：expected exactly one changed ... manifest; found 0、coverage: missing changed path、coverage: manifest path not changed 等双向对称错误。

## Discriminator
校验器源码显示覆盖校验对 changed−declared 与 declared−changed 两个方向都报错，且参考集合由校验器自己从 git diff --name-status（rename/copy 两侧都算）按给定 base 计算——这是闭世界等值校验的机械信号，而非『至少覆盖我改的文件』的子集校验。

## Short path
- 读校验器源码的覆盖校验段，确认等值语义与参考集合口径（diff 类型、base 参数、rename/copy 处理、各组件 paths 是否并集成单一集合）
- 用同一 base 与同一 diff 口径本地计算完整变更路径全集，而不是只枚举本次改动的业务文件
- declared = 全集 ∪ 清单自身路径；组件分组只影响组织，不影响等值判定
- 以与远端相同的 base/head 运行校验器 CLI 本地复跑并留存 PASS 回执，之后再进入 push/独立审查等一次性预算动作

## Stop conditions
- 校验器以相同 base/head 本地 PASS，双向差集为空（含清单自身路径）
- 发现门禁并非等值语义（如只要求 declared ⊇ changed、或把清单目录/文档排除在参考集外），改按其实际语义构造，不强行自我包含

## Verification
- 以远端相同 base/head 参数本地复跑校验器并保存 PASS 回执
- 分别核对 changed−declared 与 declared−changed 两个差集为空（rename/copy 两侧路径都计入）

## Counterexamples
- 门禁只要求子集覆盖（允许多余声明）时，自我包含并非必需，硬凑全集反而可能触发其他预算/风格门禁
- 校验器把清单所在目录或文档路径从变更集排除时，把自身算进声明会制造 declared−changed 误报
- rebase 或换 base 后参考集漂移，必须按新 base 重算并重跑校验器，不能沿用旧清单的整集声明
- 工件尚未提交而门禁按已提交 diff 计算时，本地验证需用含未提交变更的口径或先落盘再验
