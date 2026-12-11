---
method_id: gate-classifier-rejection-read-local-validator-source-not-guess-retry-403184c66e5e
name: gate-classifier-rejection-read-local-validator-source-not-guess-retry
description: 准入/闸门工具以'输入形态不匹配判定规则'类拒绝码打回（diagnostics 带判定器工件指纹与 canonical 类布尔标志，requested vs classified 的差维可读），且判定器就是本工作区源码中的确定性代码时：把拒绝回执当索引用——用 reason 码/判定符号精确 grep 到判定函数，读出确切的接受谓词，据此一次性构造合法输入后重发。不要对同一 reason 连续换参猜测（本集两次同因拒绝、第三次才读源码）。与'缺字段按上下文补'的卡分工：字段缺失补值即可；值形态由本地代码定义、上下文推不出时，读定义面。谓词要求的值只在用户侧（如实际发射命令）时，读源码确认形态后向 owner 索取精确值一次。
aliases: 闸门连续拒收别再换花样重试, 规范命令格式去哪查, 拒绝回执当索引进源码找判定, 错误码定位判定函数读谓词, 补不出的值问代码不问运气
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1843:08a4aa28c88a60aa7389
evidence_refs: learning:learn:4b0d25e53202
created_at: 2026-11-29T08:48:32.116549+08:00
updated_at: 2026-11-29T08:48:32.116549+08:00
---
## Trigger
准入/闸门类工具返回 accepted:false，reason 是命名'形态/命令不匹配判定规则'的错误码（如 *_command_mismatch），diagnostics 同时暴露判定器工件（classifier_code_sha256、canonical_*＝false、requested_kind 与 classified_kind 的差），且该判定器实现位于本工作区源码中可读。

## Discriminator
拒绝指向'判定谓词未满足'而非缺失字段：diagnostics 中的判定器代码指纹+canonical 标志证明裁决由一份确定性、版本化的本地代码做出——这份代码可当即定位并读出精确接受条件；同时上下文中并不存在该值形态（若存在，首次调用就不会被拒），继续换参重试只会重复命中同一谓词失败。

## Short path
- 首次拒绝即解析 diagnostics：requested vs classified 的差维、canonical 标志，把未知量定为'判定器接受什么形态'而非'再试一个变体'
- 用 reason 码/分类器符号名对工作区源码做精确 grep，一次跳转到判定函数（不读全文件）
- 读谓词：何种命令/参数组合被判为匹配或规范形态、绑定哪个运行态锚点
- 按谓词一次性构造输入；谓词要求的值若只存在于用户侧（如实际发射的命令文本、运行 pid），向用户/owner 索取一次精确值，不猜
- 重发一次；受理拿到 child_id 后按既定 waiting protocol 轮询至终态，回执指纹绑定冻结候选

## Stop conditions
- 判定谓词已从源码读出且输入已按其逐条构造（可引用谓词代码行）
- 判定器源码不可达，或谓词绑定代码之外的运行态值 → 向 owner/用户索取一次后停止枚举
- 重发后出现不同 reason → 按新维度另行路由，不再沿用本卡
- 审查已受理（child_id 下发）→ 转入终态轮询，不再修改输入

## Verification
- 构造的输入与源码谓词逐条对应，能引用判定代码行作依据
- 重发一次即 accepted，不再出现同因拒绝
- 终态回执的 candidate/材料指纹与冻结候选绑定一致

## Counterexamples
- 判定器是远程/闭源服务，工作区内无其实现 → 本卡不成立，改查工具 schema/文档或直接向 owner 要规范值
- 拒绝是 schema 已自述的缺失/非法字段 → 按任务上下文补字段即可（属'缺字段补值'卡辖域），无需读实现
- 谓词完全绑定运行时状态且代码不含值（如必须逐字等于用户历史发射命令且无处可取）→ 只能向发射方索取，读源码仅能确认形态
- 目的是让被禁/未授权动作绕过拦截 → 严禁套用；本卡只服务'已获授权动作的规范合规形态'，护栏生效宣称仍须实测拦截验证
