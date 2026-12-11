---
method_id: tiered-stop-verification-owned-endpoints-over-machine-wide-residuals-0e4a82d49ada
name: tiered-stop-verification-owned-endpoints-over-machine-wide-residuals
description: 刚停掉本地模型/后台服务、需要回答『停干净了吗/内存释放了吗/残留读数是不是没停干净』时，按证据所有权分层裁决，而不是追加探测或把全机指标当故障信号：①进程自有信号——服务自身 status 端点不可达、按进程名 lsof 零命中、端口 listeners=0——对『是否已停』有终局裁决力；②free 内存前后差值≈引擎自报常驻量，即证明释放完成；③swap used、compressor、loadavg 是全机聚合量，混有其他应用的占用与平台回收语义（macOS 交换文件惰性归还），只能作上下文，不得据其重开『没停干净』的调查。各层信号互相冲突才是需要行动的分支。用一条捆绑只读命令即可同时取齐三层证据，把三个未知量压进一次回执裁决。
aliases: 模型退出了swap还占着70多G正常吗, 怎么确认服务真的退干净了, 关掉之后可用内存没涨谁占着, 压缩内存30G是别的应用的吗, 停止模型服务后的内存核验
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:17e1fee1-016d-4add-84cd-7e9c8a8568c8:184:219570e7faf1f74b8556
evidence_refs: learning:learn:cfc48c8e4f90
created_at: 2026-11-27T18:02:02.187464+08:00
updated_at: 2026-11-27T18:02:02.187464+08:00
---
## Trigger
已对本地模型或后台服务执行停止，或用户以内存占用为由追问是否停掉；回执中同时可见服务级/进程级信号与全机内存指标，且全机指标（swap/compressor）仍显示高占用。

## Discriminator
证据所有权分层：进程自有信号（status 端点 URLError/不可达、lsof 按进程名零命中、端口 listeners=0）足以闭合『已停』；全机聚合量（swap used、compressor）混有其他进程占用与惰性回收语义，对『是否停干净』无裁决力——当时回执已同时给出两层事实，无需新增探测即可完成裁决。

## Short path
- 一条捆绑只读命令同时取三层信号：服务自身 status 端点、按进程名的 lsof 命中数（沙箱禁 setuid ps 时用 lsof/sysctl 替代）、free 内存读数
- 先裁生命周期：端点不可达 + 零进程命中 → 『已停』闭合
- 再裁释放：free 内存差值与引擎自报常驻量量级相符 → 『已释放』闭合
- 机器级残留逐项归因：swap=平台惰性回收、compressor=其他应用 → 解释为非问题，不追加探测
- 作答并停止：不做 swap 清理、不猎杀进程、不发起第二轮复核

## Stop conditions
- 进程自有信号全为负且 free 差值达到引擎自报常驻量级 → 立即作答，不再探测
- 残留读数已用所有权+平台语义解释完毕 → 不重开生命周期调查

## Verification
- 分层一致性核对：任一进程自有信号为正（lsof 仍命中/端口仍有 listener）即裁决冲突，须转孤儿/挂起进程处理而非宣布已停
- free 内存增量与引擎先前自报常驻量量级相符（如十几 GiB）
- 对每个被宣布『非问题』的残留读数，给出所有权或平台语义依据（归属其他应用/惰性归还），而非仅断言正常

## Counterexamples
- lsof 仍命中引擎进程但 status 端点不可达：证据冲突，可能存在挂起/孤儿进程继续占内存，本方法的『宣布已停』不适用
- 停止后 free 内存并未上升：内存被其他持有者占着（子进程、第二实例），此时全机指标升级为待查目标
- 服务由 wrapper 自动重启托管：status 瞬时不可达不代表已停，端口 listeners 计数才是可信的自有信号
- 用户问的是整机内存状况而非该服务：全机聚合量本身就是答案对象，不是需要解释掉的残留
