---
method_id: pin-cwd-root-then-bounded-exact-find-after-locate-stall-9ebc7db4d356
name: pin-cwd-root-then-bounded-exact-find-after-locate-stall
description: 最早的扩散点：search_files 60s 超时后，未先解决“真实根目录是什么”这个未知量，就接连从虚构根 /workspace、家目录 ~ 发起三轮失败搜索（参数错误、再次 60s 超时、退出码 1），最后靠 pwd&&ls 钉住真实工作区根后一条有界 find 才命中。方法：把定位失败的回执类别当范围诊断——60s 超时=全树无界遍历在此环境停滞，重试必须换确切文件名+深度上界；“workdir 不是有效目录”=所设根是虚构，先用一次 pwd/ls 回执钉住真实根再搜。禁止超时后原样重试、换措辞再跑无界搜索、或当任务范围是工作区时却从 ~ / / 全量扫。
aliases: 找文件卡住了怎么办, 从家目录乱扫找不到, 限定搜索深度找文件, 先确认当前目录再搜索, 生成产物在哪个隐藏文件夹
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a9b5778e-4414-47cb-966f-b4616f7316fb:100:e4e2fdd36ed1b24e7943
evidence_refs: learning:learn:dc567136a1dd
created_at: 2026-11-28T14:58:27.820461+08:00
updated_at: 2026-11-28T14:58:27.820461+08:00
---
## Trigger
按用户给定的确切文件名在工作区定位文件时，第一次定位调用超时（全树遍历停滞）或回执拒绝所设 workdir（“不是有效目录”）之后的重试决策点。

## Discriminator
失败回执的类别在重试前就已可判别：“工具超过 60s 未完成”=全树无界遍历在此环境停滞，下一次必须 -iname 确切名 + -maxdepth 有界；“[参数错误] workdir 不是有效目录”=所设根目录是虚构，真实 cwd 用一次 pwd/ls 回执即可读出。这两条事实都出现在被浪费的重试之前，本可把候选根从 {/workspace, ~, /, 真实根} 缩成一个。

## Short path
- 首次用确切文件名发起定位（search_files 或一次有界 find）；未知量=文件路径。
- 收到 60s 超时或 workdir 无效回执：不原样重试、不猜新根；未知量转为=真实工作区根是什么。
- 发一次 pwd && ls 回执钉住真实根目录（顺带暴露隐藏目录线索）。
- 从已钉住的根发一条有界、名字确切的 find：find . -maxdepth N -iname '<确切文件名>'；不扫 ~ 或 /，隐藏目录也在覆盖内。
- 多命中时一次 ls -la 元数据核实（重复嫌疑再补一次哈希比对），报告规范路径+副本身份，停止。

## Stop conditions
- 直接对精确路径的 ls/元数据回执确认了目标文件位置——“在哪”类问题到此为止，不再扩大搜索
- 全部命中已清点且（如需）哈希比对完成，副本身份有回执背书

## Verification
- 最终路径必须由对精确路径的直接 ls/元数据回执背书，不能只靠 find 的 stdout
- 宣称“两份相同/任取一份”前必须有 md5/sha 回执，不能凭同名推断

## Counterexamples
- workspace 很小、search_files 一次即命中：不要例行加 pwd/钉根仪式，本方法只在停滞或误范围回执之后触发
- 回执是具名路径的 EPERM/Operation not permitted：属授权类失败，按权限拒绝退役该访问路径，加深度上界无济于事
- 目标是文件内容/标识符而非文件名：应做精确标识符检索并按命中分布分流，文件名 find 与深度上界都解决不了词表错误
- 同名副本内容可能不同且用户关心以哪份为准：“任取一份”不成立，需先做差异分析，超出本方法范围
