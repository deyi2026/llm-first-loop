---
method_id: materialize-substitutions-when-form-sentinel-rejects-command-4ff8a4f44fb4
name: materialize-substitutions-when-form-sentinel-rejects-command
description: 沙箱/主分支写保护守卫对复合 shell 命令返回『形态无法静态判定，保守按违规处理』类拒绝，且回执自描述触发片段与修复建议时，把修复建议立即上升为本次任务后续所有命令的构造约束：消除 $(…)、<(…) 等非纯数据命令词——中间求值先重定向物化为临时文件/变量，再拆成独立纯数据命令执行；命令确需提交/推送则改走分支登记流程而非改形态。防止同一保守哨兵对同类形态反复拒绝造成重复失败。
aliases: 哨兵误拦只读命令怎么改写, 复合命令拆开过守卫, bash 括号替换被保守哨兵拦下, 求值先落临时文件再比对, 主分支写保护误报重试
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:2438:dca965fe2a66e6fdada3
evidence_refs: learning:learn:600e461fdb93
created_at: 2026-12-20T13:40:12.614141+08:00
updated_at: 2026-12-20T13:40:12.614141+08:00
---
## Trigger
一条复合 shell 命令被守卫以『命令形态无法静态判定，保守按 main 上的 git commit 处理』拒绝；回执逐字列出触发片段（进程替换 <(…)、命令替换 $(…)、fd 子壳等）并给出修复建议（先单独求值再代入、拆成独立命令），且哨兵自述『只表示形态无法判定，不代表命令含提交』；命令真实意图是只读比对/清点，后续同类命令仍需执行。

## Discriminator
拒绝回执本身是修复说明书：当时已逐字可见『触发原因=进程替换 <(…)』『保守哨兵不代表命令含提交』『去掉触发形态、命令替换先单独求值再代入』。该事实当时即可判定失败原因是命令结构而非任务路径——正确动作是把求值物化（如先 git show main:… > /tmp/f.py 再 diff，或 git ls-tree --name-only main > /tmp/list.txt 后 grep -Fxf），而不是换措辞、换参数或放弃只读目标。episode 中第一次拒绝后第 3 条只读命令已用物化形态通过，但下一条仍内嵌 $(wc -l < …) 于 echo 字符串，同类哨兵再次拒绝，形成可避免的重复失败。

## Short path
- 读拒绝回执，提取触发形态与修复建议，确认哨兵自述仅为形态保守判定
- 消除触发形态：把求值段单独执行并重定向到临时文件（如 git ls-tree -r --name-only main > /tmp/main_files.txt），主命令段只保留纯数据命令词
- 执行物化后的独立命令完成原只读目标（如 grep -Fxf /tmp/main_files.txt /tmp/untracked.txt 求冲突交集）
- 后续所有比对/清点命令沿用同一构造约束，不再出现 $(…)、<(…)、反引号
- 若确认命令确实要 commit/push，停止改形态，改走 lane_open 登记并在分支提交，或等对方 lane 合并

## Stop conditions
- 物化后的命令通过守卫并返回目标只读信息（交集清单/计数/diff 结果），当前未知量已解决
- 确认命令确含提交/推送意图或拒绝并非形态误判 → 停止形态改写，转入分支登记/审批流程
- 拒绝回执不自描述（无触发片段、无修复建议）→ 本方法不适用，改走其他错误处理路径

## Verification
- 新命令文本不再包含命令替换/进程替换/未引用尖括号 token，且通过守卫
- 物化前后语义等价：比对对象、清单内容与计数同原意图一致（如路径交集仍为同一组冲突文件）
- 同类后续命令零次再触发同一哨兵

## Counterexamples
- 回执明确指出命令真的含 commit/push 或越权写（非形态误判）→ 改形态无效，必须走 lane 登记分支提交或等对方合并
- 失败是环境性错误（占位符导致的 syntax error、EPERM、404、timeout）而非形态哨兵 → 无触发形态可消除，应先实例化占位符或定位权威运行环境
- 结构化 API 返回 accepted:false 且 reason 是命名缺失字段的自描述错误码 → 属『拒绝原因=字段差分、补数据重发』的方法域，不是命令形态重构
