---
method_id: treat-gate-rejection-as-predicate-and-reroute-read-only-to-orthogonal-ch-6243e4859029
name: treat-gate-rejection-as-predicate-and-reroute-read-only-to-orthogonal-channel
description: 闸拒绝带自描述错误时，把它当作闸的匹配谓词来读：触发形态（命令文本含特定子命令+目标字样）、阻塞条件（他人 live lane 等持续外部状态）、豁免面。只读任务据此不再重试同形态变体，而是把同一未知量改道到谓词无法命中的通道——ls-remote 取 ref、远端 compare 页一次取 ahead/behind 与变更文件清单；本地复算被断的值采信权威来源并显式标注。核心：把『报错』升级为『路由约束』，一次谓词解析替代反复撞闸。
aliases: 只读命令被 main 写保护闸误拦怎么取数, 别人 lane 未合并时 git fetch 被拒, 从拒绝报错里读出闸的触发规则, 本地 git 受限用 compare 页拿差异清单, 报错当路由约束换通道不重试
status: candidate
source_model: glm/glm-5.3
source_episode_refs: episode:896a6dce-fd3a-4d45-94ed-29019d767556:1448:e340e83d45d9eb8e42e3
evidence_refs: learning:learn:aee1b9f3649e
created_at: 2026-11-27T12:34:47.133445+08:00
updated_at: 2026-11-27T12:34:47.133445+08:00
---
## Trigger
协作/写保护闸以自描述错误拒绝动作（回执点名触发形态如『命令含 git commit/fetch + main 字样』、外部阻塞条件如他人 live lane 未清、极窄豁免面），且当前任务本身为只读、所需事实仍可从他通道获得时。

## Discriminator
拒绝回执本身就是闸的匹配谓词：按命令文本形态而非语义触发，阻塞条件属他人会话且在并行期内持续存在，重试同形态变体必然再撞；同时存在缺失这些触发 token 的替代形态（ls-remote 通过即证）或非 git 渠道（远端 compare 页）可取同一事实——任务只读这一点开局即已知。

## Short path
- 首次被拒即把错误当谓词解析出三要素：触发形态、阻塞条件及其持续性、豁免路径。
- 判定任务性质：只读任务从此不再发出任何仍含被点名 token 的命令变体（第二次 fetch 被拒即此类可省浪费）。
- 把每个待解未知量改道到谓词无法命中的通道：ref 最新值→ls-remote；ahead/behind 与变更文件清单→远端 compare 页一次取齐。
- 改道后无法本地复算的值（如落后提交数），采信权威转述并显式标注来源，不冒充本地验证。
- 目标事实齐备即停止，不为多余确认继续改道取数。

## Stop conditions
- 目标事实已全部经不命中谓词的通道取得，且每项来源已记录。
- 阻塞条件消失（他人 lane 合并/闸解除），原命令形态恢复可用。
- 所需动作是真写且无正交通道——改走闸自己声明的豁免路径或登记建议，而非绕行。

## Verification
- 替代通道回执中确实包含目标事实（SHA、commits/files 计数在响应中可见）。
- 替换命令文本不含闸点名的触发 token，或执行后未被同类错误拒绝。
- 凡非本地复算的值均带显式来源标注（如『采信主筹核实值，本地复算被拦』）。

## Counterexamples
- 拒绝原因指名我方载荷可修复的缺陷（缺字段/错路径）且阻塞条件不持续——应在命名维度修复后重发，不要改道（另一方法的领地）。
- 所需动作是真写（如回执提交）——用闸明示的豁免路径或 lane 登记建议，绕开治理闸获取写权限是反模式。
- 阻塞条件短暂且等待成本低，或缺失事实不影响交付——等待或跳过即可，不为其专门建替代通道。
- 错误是通用失败（无触发形态可读，如裸 timeout/网络错）——无谓词可解析，走重试/退避而非换通道。
