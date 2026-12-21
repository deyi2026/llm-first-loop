---
method_id: decompose-command-form-on-main-write-sentinel-rejection-0d1ac7ce9756
name: decompose-command-form-on-main-write-sentinel-rejection
description: 治理仓库中 main 直写哨兵以『形态无法静态判定』整体拒绝复合命令时，拒绝回执已逐字点名触发片段（命令替换/引号折叠载荷）并自述未解析出 commit/push 动词：这是形态误伤而非写权限缺失。正确动作是把动态表达式抽成独立只读命令先单独求值，再用字面值、纯数据形态重写后重发；若命令确需提交/推送，则不再修补形态，直接走 lane 登记/合并队列通道。避免把保守拒绝误读为权限问题而反复换措辞重试同一复合形态。
aliases: 命令替换触发保守哨兵, 复合命令被误判成 main 提交, 先单独求值再代入, 哨兵说形态无法静态判定, shell 一行流在治理仓库被整体拒绝
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:1217:93ac548379b5a41ccc93
evidence_refs: learning:learn:299d50e1b837
created_at: 2026-12-21T08:27:14.014439+08:00
updated_at: 2026-12-21T08:27:14.014439+08:00
---
## Trigger
在带 main 直写保守哨兵的 lane 治理仓库中执行合并/收口流程时，含命令替换（$(…)）、引号折叠载荷等非纯数据形态的复合 shell 命令被 lane_main_write_conflict 类回执整体拒绝。

## Discriminator
拒绝回执本身已给出全部所需事实：逐字点名触发片段（如 echo "main=$(git rev-parse main)"）、自述『未解析出 commit/push 动词、保守按 main 上的 git commit 处理』，并附机械修复建议（命令替换先单独求值再代入、引号折叠载荷拆成独立命令）。这证明是命令形态触发保守分类，而非真实提交意图或权限被夺。

## Short path
- 读拒绝回执，确认『未解析出 commit/push 动词』→ 判定纯读/纯数据意图被形态误伤
- 把触发片段中的动态表达式抽成独立只读命令逐条执行（rev-parse、status 各自单独发）
- 用取得的字面值重写原命令，去除命令替换与引号折叠，以纯数据形态重发
- 仅当确认命令确含提交/推送意图时，放弃形态修补，改走 lane_open / 合并队列通道

## Stop conditions
- 拆分重发后命令成功返回所需事实（退出码 0）
- 确认命令确实要写 main → 停止改形态，转 lane/队列登记通道

## Verification
- 重发命令退出码 0 且后续不再出现 lane_main_write_conflict
- 新命令文本中已不含 $( )、反引号与引号折叠载荷

## Counterexamples
- 回执明确解析出真实 commit/push 动词（确实在写 main）→ 不是形态问题，不得用拆命令绕过，走 lane 登记或等对方 lane 合并
- 拒绝来自沙箱能力契约（setuid EPERM、权限违例等）而非形态 → 拆分无效，应按能力契约换执行通道
- 无哨兵治理的普通环境 → 复合命令与命令替换无需拆分，强拆只是浪费调用
