---
method_id: forward-supersede-unverifiable-prior-delivery-not-inbox-archaeology-814c5f23aaa7
name: forward-supersede-unverifiable-prior-delivery-not-inbox-archaeology
description: 多会话协调环境中，上一轮交接投递的收件归属被质疑时：归属问题归权威 goal/coordination 归属面回答，且该映射若已在已取回回执中就直接消费、不再发起新发现。消息收件箱是无索引、常截断的非权威历史面；当对旧投递路由的追溯被证明不可复核（列表截断/无命中）时立即停止考古，改为向前解决——向权威 owner 发送新投递并在正文逐字声明取代旧投递 ID，同时如实记录残余未复核项。向后追溯换不来确定归属，向前取代+显式声明才能让交接收敛且可审计。
aliases: 上一轮交接收件人对不上, 投递ID核不出来怎么办, goal属主用协调回执查, 别在消息历史里考古, 交接对象session存疑
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:2419:d0cb398dc1d572aa30b2
evidence_refs: learning:learn:dcde1c7b2cb8
created_at: 2026-12-05T22:42:55.933666+08:00
updated_at: 2026-12-05T22:42:55.933666+08:00
---
## Trigger
需要把新交付物正式交接给某 lane/goal 的 owner session，而上一轮投递的收件归属存疑（投递记录与目标 owner 对不上，或历史列表截断无法复核）时。

## Discriminator
两个当时已可见的事实：① 权威归属面（coordination/goal 回执）已把目标 goal 映射到 owner session，且该事实早于收件箱遍历就已出现在屏上；② 收件箱是无索引、截断式列表（如 162 项只列前 50），对旧投递去向的追溯实测零命中、不可复核。权威面已给出答案 + 历史面被证有损 → 停止向后追溯，改为向前取代。

## Short path
- 从已取回的 coordination/goal 回执直接读取目标 goal→owner 映射，确认交接对象，不为此发起新检索
- 若仍想交代旧投递，先判断可用历史面是否可核：截断列表/无 ID 索引即判不可复核，立即停止追溯
- 向权威 owner session 发送新投递，正文逐字引用旧投递 ID 并声明本投递取代之
- 在回执中如实记录残余未复核项（旧投递实际去向未核实），不包装成已核实
- 交接以新投递回执 + 权威归属回执双证收口，停止

## Stop conditions
- 目标 owner 已由权威归属面确认，且带取代声明的新投递已送达并取得回执
- 权威归属面本身缺失或自相矛盾——此时取代不能产生授权，转为向用户/统筹升级询问

## Verification
- 新投递回执的 to_session 与权威归属面给出的 owner 一致
- 投递正文包含对旧投递 ID 的显式取代声明，可被后续会话检索到
- 回执把未能复核的项如实列为未验，而非断言已核实

## Counterexamples
- 争议的是旧投递的载荷内容而非路由，且载荷带授权/凭证语义——必须先取原文审计，不能只靠取代声明了事
- 权威归属面查不到 owner 或存在多个候选 owner——取代动作不建立授权，应先升级澄清再交接
- 消息存储支持按投递 ID 精确定向查询（非截断式列表）——先用一次 ID 查询可能直接解决路由疑问，不应跳过这一步
