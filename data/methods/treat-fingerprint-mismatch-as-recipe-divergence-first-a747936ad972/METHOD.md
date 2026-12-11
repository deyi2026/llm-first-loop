---
method_id: treat-fingerprint-mismatch-as-recipe-divergence-first-a747936ad972
name: treat-fingerprint-mismatch-as-recipe-divergence-first
description: 对声明方给定的内容指纹做准入核验时，指纹=内容×计算配方两个维度。配方（diff flags、序列化、归一化）随声明属主而变，不可从上一任务/lane继承；沿用旧配方复算不一致时，第一未知量是「声明值由哪个配方产生」而非「内容是否漂移」。用一条批命令对封闭的标准配方集逐一复算：某个配方精确复现声明值且其余声明字段（HEAD/tree/路径/账本）全部一致 ⇒ 判定配方分叉、无漂移，在报告中记录实际配方；全集合复现不出且其他字段也不一致 ⇒ 才按真实漂移/篡改流程处理。
aliases: 补丁指纹对不上是不是漂移, 声明的哈希值复现不出来怎么办, diff参数不同导致哈希不一致, 核验哈希先分清计算方式还是内容变了, 指纹校验不一致的两种原因
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a01b2fac-e88d-4664-9a09-bf7e0c1c9ee1:3373:7c85ea504a9e1b6c95e1
evidence_refs: learning:learn:a2738b198fcf
created_at: 2026-12-04T11:07:56.492627+08:00
updated_at: 2026-12-04T11:07:56.492627+08:00
---
## Trigger
准入前核验声明方（lane/属主/提交记录）给出的内容指纹（patch SHA256、文件哈希等）时，按自己沿用的配方重算出的哈希与声明值不一致。

## Discriminator
不一致出现当时已可见三件事：①除指纹外所有声明字段（HEAD、staged tree、路径清单、lane 账本）已逐一吻合；②本 lane 属主与上一条不同（任务书与 lane 账本均可见），旧配方属上一属主；③同一份 staged 内容在不同标准 diff 配方下必然产生不同但确定的哈希。三者合成：不一致的先验解释是配方分叉，不是内容漂移。

## Short path
- 一条批命令核验全部声明字段：HEAD、staged tree、status 行数/模式/路径、main、lane 账本，并按当前假设配方算指纹。
- 指纹不一致时，把未知量收敛为「声明值由哪个配方产生」：不告警漂移、不改候选、不重 derivation、不读无关文件。
- 用一条命令批算封闭配方集（默认 / --full-index / --binary / 组合 / diff HEAD / noprefix / -U 级别），逐个比对声明值。
- 找到唯一精确复现的配方 ⇒ 判定无漂移，报告中记录该配方与属主差异，随即进入正式准入动作。
- 若声明方记录（证据 manifest / 随补丁的 submission JSON）写明了配方，跳过枚举直接按该配方复算一次。

## Stop conditions
- 声明值被某个标准配方逐字符精确复现，且其余声明字段全部一致 → 无漂移，指纹分支收口，继续原任务。
- 封闭配方集无一复现，且 HEAD/staged tree/路径也有差异 → 真实漂移，按拒绝/回报流程处理，不发起准入。

## Verification
- 复现哈希与声明值全串一致（不是前缀），并在回报中记录所用配方/flags，供下一会话直接继承正确配方而非旧属主配方。
- 其余声明字段（HEAD、tree、路径、账本 owner/版本）与指纹分支独立核对，不因指纹匹配而跳过。

## Counterexamples
- 声明方记录已明确写出指纹配方（如备份 manifest 或 submission JSON 内注明 diff 规则）→ 直接按该配方一次复算，不做枚举；对不上即漂移。
- 合同/任务书明确要求特定配方（如强制 full-index binary）→ 按合同配方核验，不一致就是漂移，不借配方搜索开脱。
- 内容本身非确定性（含时间戳、随机序、未规范化换行）→ 本方法前提失效，应先与声明方确认规范化规则再谈指纹。
