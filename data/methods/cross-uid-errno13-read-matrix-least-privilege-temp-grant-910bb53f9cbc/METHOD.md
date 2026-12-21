---
method_id: cross-uid-errno13-read-matrix-least-privilege-temp-grant-910bb53f9cbc
name: cross-uid-errno13-read-matrix-least-privilege-temp-grant
description: 跨身份执行（sudo -u 服务账号/隔离解释器）返回 HOLD 且 reason 为 OS 级 "[Errno 13] Permission denied: <精确路径>" 时，错误行加两条观察即可关闭全部未知量：① ls -l 该文件确认属主/模式，id <helper> 确认是否存在共享组；② grep 工具源码的 audit_dir 读点，确认同权限下还会读哪些文件。修法＝对且仅对这些文件临时 chmod 640（共享组可读）、运行后立即恢复 600；执行位置由环境事实决定——沙箱横幅已声明该目录写保护、sudo 需真实 TTY，故把 chmod/运行/恢复三连逐字交运营者粘贴，不在沙箱内做任何 chmod/ACL 实验。
aliases: 以别的用户身份跑工具报文件读拒绝, EACCES 权限矩阵诊断, 临时放开组读跑完恢复原权限, 沙箱写保护目录的变更交给运营者终端, 属主私有文件其他账号怎么读
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:92e0a995-8245-4ace-a79b-97f9011d3902:741:af7ebb284fcda7810dfa
evidence_refs: learning:learn:9eca3f32fa5c
created_at: 2026-12-21T00:03:13.462897+08:00
updated_at: 2026-12-21T00:03:13.462897+08:00
---
## Trigger
以 sudo -u 服务账号/隔离身份执行的门控签发工具返回 HOLD/fail，reason 是 OS 级 Permission denied 并点名精确路径，而交互属主自己能读同一棵树。

## Discriminator
三条当时已知事实合并即可直接算出修法：(1) HOLD 行本身给出精确路径 + errno 13——是读权限被拒而非文件缺失；(2) ls -l 显示该文件 0600 属交互用户、helper 账号 id 显示与属主同组（共享组存在，组可读即可解）；(3) 每条工具回执横幅声明本沙箱对受管审计目录写保护，且用户开场已声明 sudo 必须在真实 TTY 内跑——任何沙箱内 chmod/ACL 变更注定 EPERM，应一开始就把变更交给运营者终端。

## Short path
- 从 HOLD reason 解析精确路径与 errno → 未知量：该文件 owner/mode 与 helper uid/groups 是否构成读拒绝。一条 ls -l + id <helper> 关闭（当时显示 0600 yyj:staff、UID462 同在 staff 组）。
- 未知量：该模式下工具还会读哪些同权限文件 → 只定点 grep 工具源码中 audit_dir 的读点（witness_state/public_bytes/read_rows 调用），不做全文件精读、不做 docs 宽搜。
- 计算最小授权：存在共享组 → 对且仅对 errno 点名文件 + 源码读点确认的同权限文件临时 chmod 640，运行后立即恢复 600；不放宽目录、不 world-readable、不改 issuer 命令本身。
- 执行位置由环境事实决定：沙箱写保护 + sudo 需真实 TTY → 把 chmod 640 / 运行 / chmod 600 三条命令逐字交给运营者在自己的终端粘贴，不在沙箱内尝试任何变更或 ACL 探针。
- 交付后停止；仅当返回新 HOLD 时索要完整回执，按新 reason（多为应用层 require 码）转向源码定位。

## Stop conditions
- 运营者回贴结果：SIGNED 即止；新 HOLD 则按新 reason 重新定位，不再追加权限放宽。
- 授权集合恒等于 errno 点名 + 源码读点确认的文件，一旦出现目录级/全局放宽的冲动即停。
- 运行结束必须恢复 0600，未恢复不视为完成。

## Verification
- ls 复核被改文件已恢复 0600、属主与组未变。
- 被临时授权的文件集合与 errno 点名 + 源码读点得出的集合完全一致，无多授权。
- issuer 命令逐字未变（仍 -I -S、原路径原参数），排除以改命令方式绕权限。

## Counterexamples
- errno 2 / 文件不存在：是寻址或 store 布局问题，查路径与命名方案，不是权限矩阵。
- EACCES 文件属主是 root，或 helper 与属主无共享组：普通 chmod 640 不可行或不充分，需提升上下文做 chgrp/ACL，另立方案。
- HOLD reason 是应用层 require 码（如 witness_lane_untrusted、review_not_structured）而非 OS errno：权限无关，直接定位抛出该码的源码检查。
- 文件已 0644/world-readable，或 helper 本身就是属主：无需任何授权变更，失败原因在别处。
- 沙箱对目标目录无写保护且无需 sudo：直接在会话内完成变更与运行，不必交接运营者。
