---
method_id: governed-registry-precheck-via-receipts-and-design-docs-not-source-excav-14c0d3790f1c
name: governed-registry-precheck-via-receipts-and-design-docs-not-source-excavation
description: 对受管多会话账本（Goal/Lane 等）在 create/登记前做去重预检时：先用回执已证明会枚举账本的受管查询面做查询——status/queue 工具的全量枚举、写守卫错误免费点名的记录（lane/branch/goal）；对回执未覆盖的账本细节，打开首轮文件检索回执里已列出的该子系统设计/playbook 文档，从中提取数据文件路径或专用查询工具名，一条命令完成读取。不要为定位数据文件而对持久层源码逐层逆向（store 类→构造行→宿主适配器→config 属性）：该路径多花数倍调用、宽搜索易超时，且被 stale clone/worktree 重复树污染。
aliases: 登记前先查有没有已有 Goal/Lane, lane 账本在哪, 读账本别翻源码, 避免重复立项登记检查, 查现有 lane 和历史记录
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:0:11e0e48d525c3d45e360
evidence_refs: learning:learn:4fd27fb65682
created_at: 2026-11-29T19:10:28.292134+08:00
updated_at: 2026-11-29T19:10:28.292134+08:00
---
## Trigger
任务要求在 create/登记前先对受管多会话登记簿（Goal/Lane 等）做同主题去重预检，且系统存在受管 status/查询工具，其回执已枚举或点名过账本记录。

## Discriminator
knowledge-at-time 即有两种已见事实可把『账本在哪/哪个工具能读』缩成一跳：(a) status/queue/写守卫回执已完整枚举或点名 goals/lanes，证明查询面覆盖此账本；(b) 首轮 search 回执已列出声明存储方案的子系统设计/playbook 文档。任一事实成立时即应停止源码考古。

## Short path
- Goal 半边去重：直接用 status 工具的全量枚举按标题/owner 判断，零文件读取
- 收集回执免费携带的 lane 事实（写守卫错误点名的 live/已回收 lane 及分支）
- 打开检索回执已列出的设计/playbook 文档，提取账本路径或专用查询工具名
- 按该路径一条命令读取或调用查询工具，完成同主题裁决（含 closed 记录作基线确认）
- 取得登记回执后，与回执点名记录交叉核对无矛盾 → 停止

## Stop conditions
- 去重裁决完成：status 枚举 + 账本/专用查询覆盖到的登记记录已全部比对
- 设计文档无法解析存储方案（路径读空/缺失）时才切换到源码考古，且直奔 store 类构造行（赋值数据文件那一行），不做逐层枚举

## Verification
- 由账本推出的 lane/branch 事实必须与回执已点名的记录（写守卫错误、queue 状态）一致无矛盾
- 去重结论只引用实际读到的登记记录；『本会话 get_goal 为空』不得当作无重复的证据

## Counterexamples
- 系统没有任何 status/查询工具且回执从不携带登记事实——此时源码考古就是首选路线，不违反本方法
- 已给出精确资源 id、要裁决其运行时状态 → 用该资源类的专用查询接口（另一方法），不做文档→账本读取
- 设计文档相对代码已过期（路径读空/内容不符）→ 一次验证失败后改从源码 store 类构造行定位
- 问题是精确标识符的占用裁决（命中即零写入停止）→ 走共享账本占用门路径，本方法不负责停止决策
