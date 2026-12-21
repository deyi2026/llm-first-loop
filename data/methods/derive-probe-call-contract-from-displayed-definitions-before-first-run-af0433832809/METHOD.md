---
method_id: derive-probe-call-contract-from-displayed-definitions-before-first-run-af0433832809
name: derive-probe-call-contract-from-displayed-definitions-before-first-run
description: 手写探针/临时验证脚本首跑前，把脚本对目标代码的 API 假设与本会话已展示的定义面机械对照：构造器返回类型（dataclass 用属性/to_dict，不要下标取值）、import 布局（src-layout 需显式插入 release 的 src 路径）、断言复用已展示的逐字报错文案。仍未知的构造器行为用一段有界 span 补读，而不是靠运行报错迭代。目标是单次执行通过，消除『跑挂→改→再跑』的枚举循环。
aliases: 探针脚本首跑前核对返回类型, dataclass 不能下标取值, ModuleNotFoundError 先查 src 布局, 临时验证脚本 import 路径踩坑, 写测试脚本前先看构造函数签名
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:5678b03f-10ec-4369-ba9c-3293d8263186:2332:33fc9bb7600137b49eeb
evidence_refs: learning:learn:41ae9d095404
created_at: 2026-12-20T12:45:01.983147+08:00
updated_at: 2026-12-20T12:45:01.983147+08:00
---
## Trigger
同一会话已经展示过目标模块的定义面（grep/sed 回执含类字段语法、方法签名、to_dict、src 路径布局），接下来要手写探针/临时脚本对其行为做首次执行验证（如验收要求应拦输入实测）。

## Discriminator
首跑前就有两条可核对的已展示事实：(1) grep 回执显示 Goal 是 dataclass 字段语法（如 status: str = "active"）且定义了 to_dict ⇒ create/update 的返回应按对象属性访问，脚本里 g["id"] 式下标假设与定义面直接矛盾；(2) 全部命中路径为 <release>/src/llm_loop/... ⇒ 裸 python3 直接 import 必然 ModuleNotFoundError，必须先 sys.path.insert 指向 release 的 src。脚本假设与这两条任一矛盾即应在执行前修正。

## Short path
- 从已展示定义面导出调用契约：构造器签名/返回类型、字段访问方式、模块路径布局
- 对仍未确认的构造器行为，补读一个有界 span（如 create 函数体/dataclass 头），不猜
- 写单个探针：显式插入 src 路径、属性或 to_dict 访问、断言逐字复用已展示的拒绝文案，覆盖验收的合法/非法迁移各一
- 一次执行；全 PASS 即采证收口，若失败仅按报错对定义面做一次差分修正

## Stop conditions
- 探针对验收列出的每条合法迁移与每条非法迁移都拿到确定性回执（逐字拒绝文案或成功字段落位）
- 已取得 acceptance 要求的实测证据（部署树上的应拦实测），无需再读源码或重跑全量测试

## Verification
- 首跑前脚本内不残留与已展示定义矛盾的假设（对 dataclass 下标访问、缺 src 路径 insert、断言文案与源码不一致）
- 探针在隔离 tempfile 沙箱内运行、指向部署树代码，不写共享 store，命令形态不触发 main 提交哨兵
- 拒绝/成功断言与源码回执逐字一致，回执可作为 evidence refs

## Counterexamples
- 目标代码定义面尚未展示且无法低成本获得（外部二进制/黑盒服务）：探针迭代本身就是获取契约的正当手段，不适用预检
- 已展示的只是设计文档或与运行版本可能不一致的旧源码：必须以运行面实测为准，不得从源码反推 API 跳过实测
- 一行 REPL 即可完成且失败零成本：预检的开销大于收益
