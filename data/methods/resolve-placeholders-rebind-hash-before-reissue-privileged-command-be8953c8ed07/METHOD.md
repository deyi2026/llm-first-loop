---
method_id: resolve-placeholders-rebind-hash-before-reissue-privileged-command-be8953c8ed07
name: resolve-placeholders-rebind-hash-before-reissue-privileged-command
description: 把带身份校验的特权/跨进程命令（sudo 专用 UID 签发、hash 校验入口）当作参数合同处理。失败回执逐字回显 /path/to 之类占位符，机械证明该参数从未被替换；工件重生成后，命令内嵌旧 sha 与同屏实测 shasum 不一致即绑定过期。重发前逐参数清点：占位符只从声明其权威值的安装/治理文档解析并核验存在与属主；身份参数一律取当前工件实测值；mtime 在有效窗口内；全部绑定后才输出命令，绑齐即停，不巡检与失败无关的源码/运行时内部。与 reason-命名缺失字段的差分重签方法互补：本方覆盖未被错误码点名的过期绑定与占位符残留。
aliases: 文档占位符命令怎么换成真实路径, sudo command not found /path/to, 重新生成请求后 sha 对不上, 旧哈希签发前先重绑, 特权命令交给用户前参数清点, 解释器路径从治理文档取
status: candidate
source_model: glm/glm-5.4
source_episode_refs: episode:2c0393c3-4281-4adc-b6fe-130c19cad63f:369:83d26919e50ff9ac5e30
evidence_refs: learning:learn:74dfb8e5c007
created_at: 2026-12-07T17:17:14.561652+08:00
updated_at: 2026-12-07T17:17:14.561652+08:00
---
## Trigger
文档/模板来源的特权命令（sudo 跨 UID 签发、hash 校验入口）执行失败待重发，或即将交给用户终端执行；失败输出逐字含未替换占位符，或命令内嵌身份参数与当前工件实测值不一致。

## Discriminator
两个当时可见事实：(1) 失败回执逐字含 /path/to、$VAR 等占位符字样——直接证明该参数是文档占位而非真实值；(2) 同屏 shasum 已给出当前文件实测 hash，与命令内嵌旧 sha256 不同——证明工件重生成后绑定过期。两者在重发前就把未知量从'整个安装环境哪里不对'缩成'两个参数的真实值'。

## Short path
- 未知量1＝占位符的权威真实值：只读声明该值的安装/治理文档段落，不枚举目录、不巡检实现源码
- 未知量2＝工件身份：取当前文件实测 sha（重算或同屏回执值），核对 mtime 在签发有效窗口内；过期则先重生成再重绑
- 一次 ls 核验解释器/脚本路径存在且属主符合文档（root/专用 UID），必要时核对安装副本与声明源码一致
- 逐参数清点重发命令：占位符零残留、嵌入 hash 与将经 stdin 喂入的文件一致后输出
- 参数全部绑定即停止，不再扩展验证面

## Stop conditions
- 重发命令全部可变参数已绑定实测/权威值，路径存在性与属主核验通过
- 回执显示请求过期或拒签（stale 类错误码）：转入重生成→重算 hash→重绑流程，不修补旧命令

## Verification
- 对最终命令文本机械扫描：无 /path/to、$VAR、尖括号等占位符残留
- 嵌入的 sha256 与即将经 stdin 喂入文件的当前实测 sha256 逐字一致
- 解释器与脚本路径 ls 存在、属主与文档一致（root/专用 UID），安装副本与权威源码一致
- 请求文件 mtime 在签发有效窗口内

## Counterexamples
- 失败是权限不足/文件不存在等运行级错误且所有参数均已是具体值：按该具体拒绝原因处理，占位符机制不适用
- 占位符由同一命令内 shell 变量自洽赋值的探索脚本（F=...; sha "$F"）：合法写法，无需实体化
- 治理文档标注候选/未安装且系统无已安装副本：先走安装引导流程，不得把占位符换成猜测路径硬发
- 准入工具返回 accepted:false 且 reason 已命名缺失字段：套用 reason-合同差分重签方法；本方只补其不覆盖的未命名过期绑定与占位符残留
