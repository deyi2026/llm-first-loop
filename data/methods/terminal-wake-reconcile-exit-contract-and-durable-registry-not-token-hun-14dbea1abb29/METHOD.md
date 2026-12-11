---
method_id: terminal-wake-reconcile-exit-contract-and-durable-registry-not-token-hun-14dbea1abb29
name: terminal-wake-reconcile-exit-contract-and-durable-registry-not-token-hunt
description: 后台作业以自带终态字段的唤醒（job_state/exit_code/observation + hint-only 权威标记）要求核销时，结论已随 payload 送达，核销只是两源对账：① 实际执行它的那棵树里生产者脚本的退出码映射（区分真失败终态 vs hold/超时路径）；② 生产者写入的无凭证可读持久登记记录（队列/注册表文件，核对身份四元组、command 绑定、有无 hold）。不要为'额外细节'（如具体哪个 workflow 失败）去打需要凭证的 live API：401/fail-closed 凭证墙对非结论承载项就是'该通道终止'信号，如实声明缺口即可。两源一致即出结论并停止，不再追读注册表内部实现。
aliases: CI 失败 exit 1 是真挂了还是超时, 收到 job 终态通知要重新调接口吗, coordinator token 拿不到还要不要查详情, 后台任务回执核销, 唤醒报 failed 还要不要再查一遍
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:1949:adbafe950668afebd255
evidence_refs: learning:learn:78e965e0eebd
created_at: 2026-12-03T18:13:26.803895+08:00
updated_at: 2026-12-03T18:13:26.803895+08:00
---
## Trigger
收到后台作业的终态唤醒/接续：payload 自带 job_state、exit_code、observation=terminal 与 authority（如 hint-only）标记，并指示'核对真实回执后继续；失败/HOLD 只处理异常、不授权合并'一类。

## Discriminator
进入摩擦点前已同时在场的事实：payload 已给出终态分类（failed + exit_code=1 + terminal_observation）；已读到生产者脚本退出码合同（0=全部成功，1=终态且至少一失败，缺结论走 HostHoldError=hold/超时）；被凭证拒绝的 API 请求只是可选细节（哪个 workflow 失败），不改变结论。三者把任务缩成'两源对账'，凭证墙不应触发凭证追猎。

## Short path
- 读状态回执，只取 launch/queue 绑定事实（job_id、逐字命令、部署树前缀）——确定要核对的对象
- 按状态里已给出的部署树前缀定点定位生产者脚本，读其退出码映射——未知量：收到的 exit_code 在合同里是失败终态还是 hold/超时
- 用工作区自己的无凭证路径读持久登记记录（队列辅助脚本同款的注册表文件），核对 payload 四元组 + command_sha256 + 无 hold——未知量：服务端登记是否与唤醒一致
- 两源与 payload 一致即出结论（真实失败终态、不授权合并、不重试），把未取到的细节显式声明为'非结论承载项'，停止；任何一步遇凭证墙只记'通道不可用'，不进入追猎

## Stop conditions
- payload、退出码合同、持久登记记录三方一致 → 结论成立，输出核销报告并停止，不再读注册表/调度内部实现
- 细节通道返回凭证类拒绝（invalid token / fail-closed 401）且该细节非结论承载 → 终止该通道，如实声明缺口
- 退出码合同把收到的码映射为 hold/超时（HostHold 路径）→ 切换为阻塞处置，不按失败终态报告、不循环重启
- 持久登记记录与 payload 身份不一致或带 hold 标记 → 先对账差异本身，不单信 payload

## Verification
- 身份四元组（pr/base/head/job_id）在 payload 与持久登记记录间逐字一致，command_sha256 绑定实际执行的脚本
- 退出码语义来自实际执行那棵树里生产者源码的退出码映射行，不是凭经验假设
- 报告把未取到的细节显式标为'未核、不影响结论'，而不是暗示已全覆盖
- merge_authorized/authority 结论由 payload 字段与脚本合同双重确认（观察信号 ≠ 合并授权）

## Counterexamples
- payload 不含终态字段（无 job_state/exit_code）或 authority 明确要求重新拉取真实回执 → live 查询才是第一未知量，本方法不适用
- 被凭证墙挡下的细节是结论承载项（如必须点名失败 workflow 才能决定修复或放行）→ 应走正规提权获取凭证，不得声明即停
- 退出码合同把该码映射为 hold/超时 → 这是'未取得结论'的阻塞而非失败终态，套用本方法会误报失败
- 持久登记与 payload 矛盾（身份不符、hold 非空）→ 存在真实分歧需先解决，不能两源对账了事
