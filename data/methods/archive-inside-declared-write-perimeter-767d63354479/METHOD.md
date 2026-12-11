---
method_id: archive-inside-declared-write-perimeter-767d63354479
name: archive-inside-declared-write-perimeter
description: 沙箱化受管 run 中为测试临时目录/产物选持久化落点时，先消费回执自带的环境策略声明（write isolation 仅覆盖已登记 task roots），把可写位置先验缩到周界内；规范落点在周界外时不逐一外点试探，任一周界外 Operation not permitted 即改判整类外点不可写，改为在周界内选 gitignore 覆盖的对应目录做非破坏 mv，周界外搬移留给 Owner。纠正的浪费模式：第一次外点被拒后换自造缓存目录再做同类外点尝试。
aliases: 沙箱写不进去归档放哪, mv 被拒 Operation not permitted, 临时测试目录怎么收不脏树, 家目录缓存也写不进去, Seatbelt 写隔离落点
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:2757:7734145623e1c851fdaa
evidence_refs: learning:learn:1d6ab2ef1535
created_at: 2026-12-07T22:14:10.892814+08:00
updated_at: 2026-12-07T22:14:10.892814+08:00
---
## Trigger
需要在沙箱化会话内归档/隔离临时产物（如 pytest tmp 目录），且每条工具回执持续携带写隔离策略声明，任务指定或惯例落点（主仓库数据目录、家目录缓存）位于声明周界之外

## Discriminator
回执每条都出现的环境策略行本身就是可写周界的权威声明（本次：仅 task roots 可写、读/网络放行）；任一周界外路径的 Operation not permitted 证明的是该类路径全部不可写，而非个别目录权限问题

## Short path
- 从回执策略行解出可写周界，先判定规范落点在界内还是界外
- 界外落点至多一次确认性尝试；任一周界外拒绝即改判该类路径全部不可写，不换第二个外点
- 核实目标静默：mtime 推进或新子目录出现=仍有活跃写入，先挂起归档
- 在周界内选被 gitignore 覆盖的对应目录，一次 check-ignore 确认不脏树后 mv 非破坏归档（零删除）
- 回执确认树 clean、子目录数/体积完整；周界外规范落点如实上报留待 Owner 搬移，不代签越界写

## Stop conditions
- 目标位于周界内且 check-ignore 确认不脏树，mv 成功即停止，不再寻找更优落点
- 周界内无可写/被忽略落点，或周界内也拒写→停止自试，升级请求 Owner 非破坏性保全
- 发现目标仍有活跃写入→挂起归档，先完成静默判定

## Verification
- 归档后 git status 显示树 clean、原路径消失
- 新路径子目录数与体积与归档前一致（完整迁移，零删除）
- 归档全程周界外路径未被第二次尝试写入

## Counterexamples
- 回执无写隔离声明、且以往写同类外点路径成功→仍优先规范落点，正常试探
- 规范落点本身在周界内→直接使用，不引入替代目录
- 目标资产必须物理位于周界外（主仓库共享数据、跨会话可见）→不自行落替代点制造二次搬移，直接走 Owner/正式通道
- 文件可能仍被并发测试写入（新子目录/时间戳推进）→本方法不解决静默性，先取证再落点
