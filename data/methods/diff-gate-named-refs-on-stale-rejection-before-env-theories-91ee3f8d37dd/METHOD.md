---
method_id: diff-gate-named-refs-on-stale-rejection-before-env-theories-91ee3f8d37dd
name: diff-gate-named-refs-on-stale-rejection-before-env-theories
description: 前置/准入闸以自描述的值失配错误码（如 *_stale）拒绝刚登记的候选，而本方提交的 base/head 值刚被同 run 权威回执（ls-remote、上游回执）证实为当前值时，剩余未知量只有一个：闸实际读取的共享引用此刻的值。第一检查是对拒绝码点名的每个维度做一次定向读取并逐字比对登记值；分歧维度若与权威远端一致而本地引用不同，即判定为并行会话覆盖共享引用，恢复权威值后原样重发受理。不要先进入部署绑定、release 版本、repo_root 等环境假设链——那些假设每个都需要多次探索才能证伪，而一次引用读取即可裁决。
aliases: 闸报 stale 先读引用实值, 并行会话覆盖了本地 main 指针, 受理被拒别急着翻配置文件, stale 错误是不是环境漂移, 先比对该闸点名的 SHA 再谈绑定理论
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:6861:7e1eb241138ab409a89e
evidence_refs: learning:learn:67e40a57f93b
created_at: 2026-11-27T22:37:28.841697+08:00
updated_at: 2026-11-27T22:37:28.841697+08:00
---
## Trigger
准入/受理闸返回 *_stale、*_mismatch 等点名比较维度的错误码，且本方刚提交的值（base/head SHA）有同 run 权威远端或回执背书

## Discriminator
拒绝码点名了比较维度（base/head）+ 本方值被权威来源证实仍为当前值 ⇒ 未知量收窄为『闸侧共享 ref 的实际当前值』，一次定向读取（rev-parse / 读 ref 文件）即可裁决，无需任何环境假设

## Short path
- 把错误码机械翻译为待比对维度清单（本例：head、base）
- 对每个维度做一次定向读取（rev-parse 或直接读 ref 文件），与登记值逐字比对；一次可覆盖本地 heads 与远端跟踪两类引用
- 确认本方值仍与权威远端一致（ls-remote 输出），分歧仅在本地共享引用上
- fetch + update-ref 把被覆盖的引用恢复为权威远端的值（不是另一本地会话的值）
- 原样重发受理调用；成功即停止，不生成部署/配置类假设

## Stop conditions
- 重受理成功且回执回显的 base/head 与权威远端值逐字一致
- 定向比对显示本方登记值本身已过时（远端确实前进、无并行覆盖迹象）⇒ 改走基线更新/rebase 的正常路径，不修共享引用
- 两类引用比对全部一致 ⇒ 错误另有原因，升级为新的未知量而非继续假设枚举

## Verification
- 恢复后的引用值来自权威远端输出（ls-remote/fetch 回显），而非另一本地写者或记忆值
- 重受理回执逐字回显预期 head/base SHA
- 后续同闸回执不再复现同一错误码

## Counterexamples
- 错误码是缺失/非法字段类（accepted:false 带命名缺失字段）⇒ 走『拒绝理由=差分』直接补字段重发，不做引用漂移侦查
- 本方提交值没有任何权威回执背书 ⇒ 先建立本方 ground truth，漂移假设暂不成立
- stale 真实含义是本方基线落后（远端单写者下已前进）⇒ 更新候选基线，不是修复环境
- 错误属瞬态类（timeout、锁竞争、网络抖动）⇒ 有界重试语义，不做引用比对
