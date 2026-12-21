---
method_id: decode-gate-exit-code-via-inner-cli-semantics-before-reacquiring-logs-ce1c27986dd2
name: decode-gate-exit-code-via-inner-cli-semantics-before-reacquiring-logs
description: 门禁/包装脚本报出的终态码先用内层工具自己的退出码语义表解码，它是失败层级判别器而非严重度：pytest 1=用例失败、4=usage error（含 no tests ran）、5=未收集到用例。码命中非测试失败语义时，问题在包装层拼装的调用上，而非测试本身；下一个未知量收敛为『包装层拼了什么命令』，其权威证据就是已在手的失败步骤日志（内层实际命令与自身报错都印在其中）加包装脚本源码的失败文件提取段。不要为定位该码去下载全量日志 artifact，也不要在源码树 grep 字面退出码——参数化退出（exit "$RC"）必 miss，字面码还会误中语义完全不同的其他脚本。
aliases: 门禁退出码4什么意思, pytest no tests ran 是谁的锅, CI红了先解码退出码再翻源码, 失败日志到手还要不要下载artifact, 包装脚本拼错命令还是测试真红
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:b5319fe8-3ce7-43bb-a8c5-fee0e6300d80:1745:1ce2537b96422e3fb6b4
evidence_refs: learning:learn:c0731ed7244c
created_at: 2026-12-18T20:57:52.880980+08:00
updated_at: 2026-12-18T20:57:52.880980+08:00
---
## Trigger
CI 门禁/包装步骤失败且终态码非 0/1，失败步骤日志（gh run view --log-failed 或等效回执）已在手；需定位这次失败属于测试层还是包装层。

## Discriminator
终态码命中内层 CLI 文档化的非测试失败语义（pytest：4=usage error/no tests ran），或包装层汇总口径与内层汇总计数不一致（称红 5 文件而 pytest 实报 4 failed）——两条事实在取日志当下就已可见，足以把『哪些测试坏了』缩成『包装层拼装是否出错』。

## Short path
- run 列表/run view 确认失败 run 已完成、非 runner 失联；未知量：失败在哪一步、什么码
- 一次 --log-failed 拿全失败步骤日志；未知量：内层实际发生了什么——读到 pytest 汇总、串行复核的拼装命令及其自身报错
- 用内层退出码语义解码终态码：码与 no-tests-ran 类报错互证 → 判定失败在包装层拼装；不再下载全量 artifact、不在源码树 grep 字面码
- 只读包装脚本源码中失败文件提取/拼装段，确证机制（如把任意 ERROR 开头日志行当测试标识收进重跑清单）
- 归因真正的测试失败：对失败文件与变更范围做 diff（为空 → 与本变更无关），再用基线自身历史 run 验证早已红
- 本地复现判定平台不对称，再沿不对称读守卫实现定位真实缺陷；证据链闭合即停

## Stop conditions
- 已在手日志中看到内层实际调用与自身报错、且与终态码语义互证 → 停止一切补充取日志动作
- 包装脚本对应源码段已读、机制可一句话复述 → 停止源码侧搜索
- 终态码无法用内层工具语义表解释 → 改按包装脚本自身文档/字面解码，本方法分支终止

## Verification
- 内层报错类型（file or directory not found / no tests ran）与终态码在内层语义表上互相印证
- 包装层提取出的『失败文件』路径在仓库中并不存在（是模块路径而非文件路径），可复现拼装缺陷
- 包装层汇总计数与内层汇总计数不一致，确证汇总层口径不可信

## Counterexamples
- 终态码=1（真实用例失败）：串行复核等重试机制合法、包装层无责，直接进入红测试归因（diff 变更面/本地复现），不套用本方法
- 包装脚本对退出码有自定义命名空间（如备份恢复类脚本字面 exit 4 表示检测到冲突）→ 必须先读该脚本自身文档解码，不能默认 pytest 语义
- 失败步骤日志完全不可得（runner 失联/log not found）→ 『日志已在手』前提不成立，改走 check-run annotations 等替代证据面
