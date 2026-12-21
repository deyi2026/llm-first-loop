---
method_id: resolve-recorded-hash-binding-before-mismatch-escalation-a5d77c0bef33
name: resolve-recorded-hash-binding-before-mismatch-escalation
description: 核验证据清单/回执时，若对某文件复算的哈希与清单里某条记录不符，第一未知量不是"证据是否被动过"，而是"这条记录到底绑定哪个 artifact、什么规范形式"。清单自身的字段命名与兄弟字段就是绑定声明（如 r9_log_sha256 / probe_sha256 / probe_junit_sha256 按 artifact 各自认领，互不重叠），按字段名找到指名文件复算即可消歧；只有正确绑定的复算仍不匹配，才升级为真实证据冲突。同理，对名称规范化字段（lockfile 包名）做存在性检查应一次用大小写不敏感匹配，避免把规范化差异当缺失。把"这个哈希指哪个文件"的枚举排查压缩成一次字段名映射。
aliases: 哈希对不上先查记的是哪个文件, 校验和与文件不一致别急着当篡改, 清单字段名就是哈希的归属, sha 记的是脚本还是日志, 复算不一致先消歧再排查
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:2220:0d631918952110333188
evidence_refs: learning:learn:93d71e0e5d38
created_at: 2026-12-18T23:20:30.809861+08:00
updated_at: 2026-12-18T23:20:30.809861+08:00
---
## Trigger
正在复核带多条已记录哈希的回执/证据包，对某个 artifact 的复算值与某条记录不符，准备宣布"证据差异"并开始大范围排查。

## Discriminator
清单字段名已按 artifact 各自命名且互不重叠：r9_log_sha256 已认领 R9 日志、probe_junit_sha256 已认领 junit 输出，因此 probe_sha256 只能绑定探针定义物（probe.sh），根本不含你刚复算的 exact-probe.log——该绑定事实在哈希计算之前的清单读取中就已可见，无需任何排查。

## Short path
- 读清单，用字段名+兄弟字段把每条已记录哈希映射到其指名 artifact；未被任何字段认领的文件不参与哈希比对
- 一次 ls 证据目录定位指名 artifact 的真实路径（probe.sh、probe.xml、gate log）
- 对指名 artifact 逐个复算哈希并与同名字段比对；base/head/tree 与 rev-parse 实测逐字核对
- 未被认领的文件只核其内容断言（如末行 4 passed 无 skip），不对其哈希下差异结论
- 对名称规范化字段做存在性检查时一次用大小写不敏感匹配（如 uv.lock 中的 pyyaml）
- 仅当正确绑定的复算仍不匹配、或字段命名/文档无法消解绑定时，才按真实证据冲突升级排查

## Stop conditions
- 全部已记录哈希与其字段名指名的 artifact 复算一致、候选身份字面一致 → 证据包自洽，停止排查，转入下一义务
- 正确绑定的哈希仍不匹配，或字段命名与文档都无法消解绑定 → 停止推断，作为真实差异上报并排查

## Verification
- 每个哈希字段对字段名所指 artifact 复算一致：probe_sha256↔probe.sh、probe_junit_sha256↔probe.xml、r9_log_sha256↔gate log
- base/head/tree 与 rev-parse 实测逐字一致；未把未被任何字段认领的文件的哈希不匹配计为差异

## Counterexamples
- 清单只有一条未命名哈希且唯一候选 artifact 明确：不匹配即真实差异，直接上报，不做绑定消歧
- schema/文档明文定义了哈希的绑定对象（如"probe_sha256=探针日志的哈希"）：文档语义压倒命名推断，不匹配就是差异
- 字段名通用（checksum_1/2）且无兄弟字段可对照：命名推断不成立，应直接排查而非套用本方法
- 哈希算法或编码不对齐（sha1 vs sha256、hex vs base64）：先对齐算法编码，这是编码问题不是绑定歧义
