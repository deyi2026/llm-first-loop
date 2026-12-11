---
method_id: gated-action-identity-frozen-command-verbatim-512626e2cceb
name: gated-action-identity-frozen-command-verbatim
description: 闸门/资格系统按精确命令串的指纹绑定授权（回执 target 形如 …:command:<sha>）时，被冻结的命令串就是身份本身：启动受闸动作必须逐字提交，不许为方便加壳（; echo EXIT=$?、tee、timeout 前缀等）；任何一字节差异都生成新指纹，被指纹类理由确定性拒绝，还可能危及一次性资格。需要退出码、日志等可观察性时，从闸门自身回执与 job 报告读取，而不是从 shell 装饰获取。收到 identity/fingerprint 类拒绝时，与冻结串逐字节 diff、剥掉装饰、逐字重发一次；enum/缺字段/权限类拒绝走各自的参数/授权路径，不适用本卡。
aliases: 加了echo退出码就被门禁拒了, 命令指纹和冻结的不一致, 门禁只认被审过的那条命令, PASS资格绑定的命令不能改, 交接给的命令要原样跑
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:790:e8b78780f3689a12939b
evidence_refs: learning:learn:922ac70b1f6e
created_at: 2026-11-30T21:00:52.883217+08:00
updated_at: 2026-11-30T21:00:52.883217+08:00
---
## Trigger
要启动由审查/准入/资格系统把关的动作（R9、ci gate、受审 job），命令串与 workdir 已被任务交接或资格回执冻结，PASS 资格锚定在该命令指纹上；此刻想为了方便对命令加壳或改写后再提交。

## Discriminator
启动前已可见：start/资格回执的 target 字段内嵌 command:<sha>，证明该闸门按命令串逐字节哈希绑定身份与资格；交接文本给的也是逐字命令。因此任何包装（追加 echo、管道、env 前缀）必然改变指纹并与被审身份失配。

## Short path
- 从交接文本或最近回执中取冻结命令串与 workdir，逐字复制，不做任何增删改。
- 需要退出码/日志等可观察性时，预先确认闸门 job 会回执终态（exit、阶段/用例明细），把可观察性规划在闸门报告侧而非 shell 侧。
- 逐字原样提交一次；若被 target_mismatch/指纹类理由拒绝，将提交串与冻结串逐字节 diff，剥除装饰后重发一次。
- 终态与细节一律从闸门回执/job 报告读取，不再用 shell 层手段二次推导。

## Stop conditions
- 闸门回执给出真实终态（exit code、失败阶段/用例）即停止，退出码不从 shell echo 补取。
- 逐字重发 accepted 后进入既定等待/查询协议，不再触碰命令串。
- 若逐字命令确实不可运行（路径/解释器缺失），停止并报告，申请对真正需要的命令重新签发资格，而非原地变形蒙混。

## Verification
- 拒绝理由属 identity/fingerprint（target_mismatch 类）而非 enum/缺字段/权限类 → 才走恢复逐字路径；属后者则本卡不适用。
- 重发回执 accepted，且其绑定/消费的指纹与冻结值一致（回执 command:<sha> 比对）。
- 退出码与阶段明细能在闸门 job 报告中复核，与 shell 层无关。

## Counterexamples
- 拒绝理由是命名参数不可用或缺失字段（如 scope 枚举、缺 paths）→ 用合同差分/换更宽合法值/补字段方法，不是指纹问题。
- 闸门绑定面明确不含命令串（只绑 kind+workdir，接受自由命令）→ 加壳无害，echo 退出码是正常做法。
- 无闸、无资格绑定的普通 shell 任务 → 包装命令获取退出码完全合理。
- 冻结命令本身失效、必须改参数才能跑 → 应重新审查/重新签发新指纹的资格，而不是原地包一层绕过。
