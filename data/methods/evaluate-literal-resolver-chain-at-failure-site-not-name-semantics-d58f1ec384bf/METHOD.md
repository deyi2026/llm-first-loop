---
method_id: evaluate-literal-resolver-chain-at-failure-site-not-name-semantics-d58f1ec384bf
name: evaluate-literal-resolver-chain-at-failure-site-not-name-semantics
description: 当失败信息给出的是脚本已解析完成的最终路径（如解释器落在临时/probe 目录下不存在），且产生它的解析链在源码里是字面表达式（env 默认值、git worktree list 首行、pwd 等）时：在失败实际发生的 cwd/仓库语境里逐环机械求值这条链，并把结果与报错路径对齐，而不是把变量名/注释里的人话称谓（'主检出区''主仓'）直接映射到人类语义对象。在 fresh clone + detached probe 等非规范语境里，worktree list 首行是 owning common dir 的 clone 自身（干净检出、无 venv），注释所称的主检出区根本不在因果链上——按称谓诊断会对链外对象连开数枪（缺失？不可执行？symlink 断链？）。一次只读求值即可把整个假设簇塌缩成单一机械答案；逐环复算逐字吻合报错即根因闭合，随后只核修复前提。
aliases: 主仓回落没生效怎么查, 新 clone 门禁 venv 缺失, 脚本解析链逐环代入, 注释说的主区对不上, worktree 正主是谁
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:e9269691-b09a-44e7-ad22-5c1fe4997231:1506:29ad010f2c7d57cda168
evidence_refs: learning:learn:cc5fc81b6a4b
created_at: 2026-11-29T00:25:31.822266+08:00
updated_at: 2026-11-29T00:25:31.822266+08:00
---
## Trigger
报错显示脚本自己解析出的'不应存在'的路径（venv/解释器/配置落在临时检出、缓存、probe 目录），且产生该路径的解析链字面表达式在已读源码中可见或可推断。

## Discriminator
报错路径本身就是解析链的终点样本，链条每环都能在失败语境用只读命令机械求值；当时已可见回落表达式 `git worktree list --porcelain | sed -n '1s/^worktree //p'`，且已知运行发生在新 clone、probe 由该 clone `git worktree add` 挂出——'主 worktree'在此语境机械上=clone 自身（无 .venv），而非 venv 完好却从不被此链访问的人类主检出区。

## Short path
- 读出产生报错路径的解析链每环字面表达式
- 在失败运行的实际 cwd/仓库语境执行该字面求值：worktree list 首行=clone 自身
- 按求值结果检查该对象存在性：clone/.venv 缺失 → 回落必然失效、PY 停在 probe 路径，与报错逐字吻合，根因闭合
- 只核修复前提：clone 含 pyproject/uv.lock 且 dev extra 覆盖缺失模块；staged 清单未被 gate 写操作触碰
- 交付修复（该语境 uv sync 建 venv + 重发射且回执换名保旧证），停止

## Stop conditions
- 解析链逐环机械求值完毕，复算输出与报错中的最终路径完全一致
- 修复前提（依赖清单在场、写现场未被触碰）核实完毕，可交付指令

## Verification
- 把求值结果代回解析链复算，必须逐字符重放出报错里的路径（…/r9probe.*/.venv/bin/python）
- 一次重跑即可证伪：修复后同 gate 的解释器应解析到新建 venv 且依赖检查通过；仍指旧路径则链上还有未求值环节

## Counterexamples
- 运行发生在规范语境（主检出区直接跑、无 clone/probe 间接层）：注释称谓与机械解析一致，按注释直接诊断即可，无需逐环模拟
- 任务是你自己在 worktree 里为临时测量挑解释器，而非解释某脚本内部解析失败——此时'环境在主检出根'的取用启发式才适用，本卡不接管
- 报错只有模糊症状（超时、无日志、权限拒绝），没有给出已解析完成的终点路径：没有可对齐的终点，先补可观察事实再用分层/差分方法
- 解析链含本地无法复现的环节（容器内、远端、root 状态）：机械求值不可行，改用受控差分探针
