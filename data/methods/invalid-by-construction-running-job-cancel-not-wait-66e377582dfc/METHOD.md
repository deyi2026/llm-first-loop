---
method_id: invalid-by-construction-running-job-cancel-not-wait-66e377582dfc
name: invalid-by-construction-running-job-cancel-not-wait
description: 长时后台验证 job 是否值得等待，可在读到第一条回执时由命令行形态一次性裁决，无需先诊断'是否卡死/还要多久'：当命令是 `cmd | tail` 类末段管道且无 pipefail/PIPESTATUS（真实退出码被尾段恒成功掩盖，同命令族前例已实证真实失败被伪装 completed）、输出只在进程结束时一次性可见（长时间 output=0 属设计而非异常）、且非官方门禁入口时，该 job 的最终结果在结构上不可能构成质量资格——已运行时长与'尚未失败'不增加证据价值，'接近结束可复用'分支因零输出无法证实且结果本身不可复用而不成立。此时若还挤压生产资源，应立即走正规取消入口精确终止该 job，核终态回执、逐 PID 验证进程死透、核资源释放；不重启同类非官方全量，真实验证需求改走官方门禁脚本（真实退出码+全量日志），先核现有证据可否复用。仅当'结果结构上合格且确近结束'才允许有界跟进等待。
aliases: 测试job跑了一个多小时没输出要不要杀, 后台验证任务零输出别干等, 长跑job的结果不算数直接取消, 全量测试占内存跑不完怎么处置, 没有进度日志的job不值得守着
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:4d443578-66bf-4154-b0ef-0dd286411702:8602:8787eaf7ba18881e4645
evidence_refs: learning:learn:d1593b9babcb
created_at: 2026-12-11T19:40:12.396828+08:00
updated_at: 2026-12-11T19:40:12.396828+08:00
---
## Trigger
长时后台测试/验证 job 运行远超常规时长，回执显示命令以 tail 类末段管道收尾且长时间 output=0，CPU/内存大量占用挤压生产服务；未证实死锁，等待还是取消悬而未决。

## Discriminator
第一条 job 回执里的命令行本身就是判决：末段 tail/grep 类管道且无 pipefail → 真实 exit 永远被尾段 0 掩盖；输出只在结束时一次性可见 → 中途 output=0 是设计而非卡死信号，'接近结束'不可证实；非官方入口 → 即使跑完也不构成质量资格。三条在决定等待与否之前就已成立；'跑了 61 分钟还没死'与 CPU/内存占用不改变裁决，只是加大立即取消的收益。

## Short path
- 读 job 回执一次，提取命令形态、output 行数、已运行时长——据此裁决，不做进程/队列级宽探查
- 命令形态结构性无资格且资源挤压生产 → 走正规取消入口，只精确终止该 job
- 核回执终态：状态为 killed/终态且 cancel_requested=true，而非仅'信号已发送'
- 对回执记录的全部 PID（bash/worker/尾段管道全链）逐一复核进程消失，核 swap/内存释放
- 不重启同类非官方全量；指名官方门禁脚本（真实退出码+pipefail+全量日志）承接真实需求，先核现有 lane 证据可否复用，回报终态与剩余必要验证

## Stop conditions
- 终态回执 + 全部相关 PID 复核 rc=1 + 资源压力解除 → 处置完成，立即回报并停止，不做额外确认轮
- 回执显示 output>0、命令形态有资格、且可确证接近结束 → 不杀，转有界跟进等待
- 取消入口失败或 job 无 cancel 能力 → 停止重试并升级给有权限方，不绕过正规入口

## Verification
- job 状态为终态（killed）且 cancel_requested=true
- 对已记录的每个 PID 复核进程消失（如 lsof rc=1），覆盖 bash/worker/尾段管道全链
- swap/内存不再被测试进程占用；其他 lane 在途证据未被触碰
- 后续验证已落到官方通道并指名脚本与日志纪律，未重发原命令

## Counterexamples
- job 输出实时流式落盘且命令带 pipefail/真实退出码——它可观察且有资格：按 duration prior 轮询等待，杀掉是自毁证据
- 结果确需复用且可见进度证明已近结束（如已跑到 1400/1418 文件）——杀掉浪费已投入的真实工作，应有界跟进而非盲杀
- 命令形态合格的 job 疑似死锁——先用 CPU 时间推进/最后活动验证活性，不能凭怀疑就杀（Owner 明示'不是已证实死锁…不盲杀'）
- 开发回路 tier0/--quick 快检——本就不是资格门禁，按资格标准裁决会误杀有价值的分钟级反馈
