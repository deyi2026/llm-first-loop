---
method_id: restricted-daemon-restart-truth-and-inherited-sandbox-attribution-via-lo-26b896fa0b9e
name: restricted-daemon-restart-truth-and-inherited-sandbox-attribution-via-log-birth-record
description: 受管守护进程/Web 服务的自身操作持续 OS 级被拒（写自己的审计/数据目录、裸 exec 系统命令全 EPERM），且执行回执明示『本进程不能再套内层沙箱』时，先把故障归类为『进程出生即受限』，而不是怀疑具体路径或权限。『重启是否生效』以服务自己的落盘启动记录裁决：日志文件 birth time ＋全文件启动横幅条数（横幅数=进程生数），不用 ps（其本身也被拒）、不轻信口头重启。若启动链（脚本→launcher→server）无沙箱代码，则限制来自启动上下文并随子进程继承：在受限进程内再重启仍带枷锁，修复必须由用户在干净外部上下文执行，并用探针先区分继承性 vs 机器级限制。日志按次截断轮转、启动链合法自带沙箱、或仅单一路径报权限错时不得套用。
aliases: 重启没生效怎么验证, ps 也报 Operation not permitted, webui 进程启动时间怎么看, 守护进程账本写入被拒, 启动横幅条数, 谁用沙箱把 web 拉起来的
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:9370aa26-f1b0-426f-b1de-2e84977f4f83:682:2dc37dd8164ce09f1dcc
evidence_refs: learning:learn:f6624e177124
created_at: 2026-11-29T01:04:23.977885+08:00
updated_at: 2026-11-29T01:04:23.977885+08:00
---
## Trigger
对常驻守护进程下达重启后，进程自身操作仍大面积 OS 级 EPERM（写自己的审计/数据目录、裸 exec 系统命令），执行回执明示进程不能嵌套沙箱；且从进程内部无法用 ps 等枚举来确认重启是否生效。

## Discriminator
当时已可见的两类事实：① 异质自否认签名——嵌套沙箱被拒＋写 EPERM＋裸 exec EPERM 同时出现 ⇒ 进程级 OS 限制（如 seatbelt 继承），排除探针 bug、路径错、单点权限问题；② 守护日志落盘出生证明——文件 birth time ≈ 当前唯一进程生命的起点，且全文件恰有一条启动横幅；birth time 早于口头宣称的重启时刻 ⇒ 那次重启从未实际发生。

## Short path
- 跑一次最小写探针，逐字读失败回执：EPERM＋『不能套内层沙箱』即立『进程出生即受限』框架，不先怀疑具体路径
- 补一个异质否认探针（如裸 exec ps）：同样被 OS 拒 ⇒ 确认限制是进程级、进程枚举不可用，证据面切到落盘产物
- 把守护日志当出生证明：stat birth time ＋ grep 启动横幅 ＋ wc -l；横幅条数=文件诞生以来进程生数 → 裁决宣称的重启是否生效
- 检索并读一次生效的沙箱 profile，核对否认条款与观测签名一一对应（如 deny file-write* ↔ 写 EPERM）
- 读启动链入口脚本确认无沙箱代码；没有即归因为『启动上下文受限、随子进程继承』——在受限进程内重启永远洗不掉
- 把修复路由给用户：一步 touch 探针区分继承性 vs 机器级，一步干净终端重启；停止再从进程内部继续探查

## Stop conditions
- 落盘启动记录已裁决『重启是否发生』（birth time＋横幅条数）
- profile 的否认条款能完整解释进程观测到的失败集合
- 启动链确认无沙箱代码，限制来源归因于启动上下文继承
- 用户侧探针结果已分类继承性/机器级，修复路径已交给干净外部上下文

## Verification
- profile 条款与失败签名一一对应（deny file-write* ↔ touch/append 的 EPERM；exec 限制 ↔ ps 拒绝），不得只凭单一签名归因
- 重启裁决双证齐全：文件 birth time 早于宣称重启时刻 且 全文件恰一条启动横幅，两条都要明说，不许凭感觉推断
- 用户在干净上下文重启后，复测写探针并读取新横幅时间，确认枷锁随新进程消失

## Counterexamples
- ps 与普通写操作都正常、仅某一具体路径报权限错 ⇒ 属常规权限/TCC 问题，不套『继承沙箱』框架
- 日志文件每次启动即截断/轮转 ⇒ birth time 与横幅条数失去裁决力，改用横幅时间戳序列判断进程生数
- 启动链里明确自带 sandbox/seatbelt 配置 ⇒ 是有意的限制设计，应修 profile/config，而不是把用户引向干净终端重启
- 失败回执是 ENOENT/EACCES 且能指到具体路径原因 ⇒ 直接处理该路径，不升级为进程级受限叙事
