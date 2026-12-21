---
method_id: locate-emitting-module-via-logger-name-not-repo-content-search-6b634c2d4e16
name: locate-emitting-module-via-logger-name-not-repo-content-search
description: 需要定位产生某条运行时日志/拒绝消息的源码时，日志行里已显示的 logger 名是现成的结构化 provenance edge：Python logging 惯例下它等于点分模块路径（如 llm_loop.tools.escalation → tools/escalation.py，容许 src/ 等布局前缀差异），首次读到日志时就已把候选从“全仓库文本”缩到一个具名文件。正确动作是由它做文件名级定位、单文件定点 grep 日志原文、直读判定逻辑区段；只有映射断裂（自定义/动态 logger 名、代码在第三方包内）才回退全库内容搜索。本集该线索自 web.log 首屏可见，却被先后两次全库内容搜索绕过（各 60s 超时），最后靠 find -name 'escalation*.py' 一步命中。
aliases: 从报错日志定位源码文件, 日志前缀就是模块路径, 全库搜日志字符串卡住超时怎么办, 按 logging 模块名反查代码, 运行日志指向哪个 py 文件
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:afeff9f6-2c4c-4ed8-bde2-ac538ea2d567:37:e91f8ed797640ed95690
evidence_refs: learning:learn:f813a03b1962
created_at: 2026-12-20T23:45:24.412171+08:00
updated_at: 2026-12-20T23:45:24.412171+08:00
---
## Trigger
排查某个运行时症状（某条拒绝/过滤/警告消息为何发生），需要找到发出该消息的源码，且日志回执行首已可见 logger 名/模块限定名。

## Discriminator
日志行自带的 logger 名按 logging 惯例直接等于点分模块路径（llm_loop.tools.escalation → llm_loop/tools/escalation.py），是当时已可见、零猜测的文件定位线索——无需构造搜索词根，也无需内容级检索。

## Short path
- 从已在手的日志回执提取 logger 名；当前未知量：过滤/判定逻辑在哪个文件
- 由点分名推导文件名与包路径，一次小深度 find -name '<尾段>*.py'（或直接按推导路径读取，容许 src/ 前缀差异）
- 只在该单文件内定点 grep 日志原文关键词，拿到判定逻辑行号
- 直读相关区段确认机制（本集：每进程随机签名密钥→他进程记录只读且审批拒绝；恢复走见证桥三条件）
- 仅在需要运行时事实时做定点数据检查（如见证请求目录/义务账本），条件齐备即停止发现

## Stop conditions
- 已在推导出的文件中逐字命中所观察的日志原文，并读懂其判定/过滤条件
- 文件名/路径推导无命中（自定义或动态 logger 名、目标在第三方包内），此时才允许回退到内容级全库搜索

## Verification
- grep 命中行与日志原文逐字一致，且文件路径的包层级与 logger 名对应
- 由该文件读出的机制能同时解释已观察到的正反事实（本集：pending 过滤端点返回空 + 完整列表可见目标单 + 更早的单曾成功获批）

## Counterexamples
- 日志使用自定义短名（如 getLogger("app")）或运行时动态拼接的 logger 名，不对应任何模块路径，映射失效
- 目标代码位于第三方依赖/site-packages/打包产物内，工作区文件名查找无法命中
- 未知量不是“哪段代码”而是运行时状态（哪个进程持有密钥、某内存值、某进程是否重启过）——文件定位无法回答，需定点运行时探测
