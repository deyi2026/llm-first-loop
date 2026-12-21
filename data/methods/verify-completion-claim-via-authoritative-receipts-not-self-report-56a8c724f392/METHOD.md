---
method_id: verify-completion-claim-via-authoritative-receipts-not-self-report-56a8c724f392
name: verify-completion-claim-via-authoritative-receipts-not-self-report
description: 泛化续跑指令（如『继续完成』）到来、而上一轮只有自述完成且当前窗口看不到支撑回执时：不采信也不推翻自述，把任务账本里的 acceptance/done_when 清单当核对面，每条可独立核对的项做一次具名权威读取（远端 ref==本地冻结 tip、保护配置与开窗前基线 jq -S 归一 diff 为空、合并回执可 git show、settlement/pending/子代理/授权面各一条状态回执）。只有程序性 checkpoint 佐证的批级细节明确标注『未独立复验』，不重跑管线。上轮已显式挂在用户确认上的不可逆动作（如清理）不因泛化续跑而获授权，按风险排序列选项交裁决。
aliases: 上次说做完了怎么核实, 续跑前核对完成状态, 完成声明没有回执, 收口核验验收清单, 清理删除要不要先问用户
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:676bf20e-173b-4c50-ba6d-c2ed05374531:2901:05c9c5965ca768ed65e0
evidence_refs: learning:learn:812eb95372c9
created_at: 2026-12-18T07:15:35.506829+08:00
updated_at: 2026-12-18T07:15:35.506829+08:00
---
## Trigger
泛化续跑指令（如『继续完成』）到来，上一轮已自述任务完成，但当前上下文看不到支撑该声明的工具回执；同时任务账本存有可逐项核对的 acceptance/done_when 条目与各收尾面状态回执。

## Discriminator
完成声明的每类支撑事实当时都有单点权威可查：ls-remote==本地冻结 tip、保护配置有开窗前基线快照可做 jq -S 归一 diff、合并回执有落库路径可 git show、settlement/pending_actions/子代理/自主授权面各有状态回执；而自述本身无回执。批级细节（限流重投、逐批扫描）只有程序性 checkpoint 佐证，不具独立核对面。

## Short path
- 读任务账本的 acceptance/done_when，列出哪些项可独立核对（未知量：完成声明哪些部分可当场裁决）
- 每条可核对项做一次具名权威读取：ls-remote 与本地 tip 串等值；保护配置现值与基线快照 jq -S 归一 diff；合并回执 git show 存在且 PASS；settlement/pending_actions/子代理/自主授权各一条状态回执
- 只有 checkpoint 程序记录佐证的批级细节，明确标注『未独立复验』，不重跑审查或推送管线
- 上轮已显式挂在用户确认上的不可逆动作（清理/删除）不执行；按风险从低到高列清理档位交用户裁决
- 全部可核对项一致且收尾面零残留时，宣布收口成立并停止

## Stop conditions
- 全部可独立核对的验收项与权威来源一致，且 pending/子代理/授权/结算面均无残留 → 收口结论成立，停止核验
- 任一可核对项与权威来源不一致 → 停止『已完成』结论，改报精确失配值与差异项

## Verification
- 每条验收项能指认本次读取的权威来源与回执（如 ls-remote 哈希==冻结 tip；归一 diff 两侧字节数相等且输出为空）
- 最终结论区分『已独立复验』与『仅 checkpoint 程序记录佐证』两类证据，不把后者写成已复验

## Counterexamples
- 完成声明本身就附有当窗口工具回执（如推送输出就在上下文里）→ 回执即证据，无需再跑 ls-remote 等全套复核
- 验收项没有任何当前可查的权威来源（只剩自述或人工流程）→ 不得宣布一致，标『无法核验』交用户，不得反向 fabricated 确认
- 续跑指令明确点名不可逆动作（如『把临时目录删掉』）→ 授权已给出，走清理流程；本卡『不扩权』分支不适用（唯一副本类基线仍需警示）
- 账本显示任务未终态（open task、pending_actions>0）→ 这是续跑问题而非完成核验，改用对应续跑方法
