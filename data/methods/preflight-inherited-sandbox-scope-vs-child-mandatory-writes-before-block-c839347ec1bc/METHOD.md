---
method_id: preflight-inherited-sandbox-scope-vs-child-mandatory-writes-before-block-c839347ec1bc
name: preflight-inherited-sandbox-scope-vs-child-mandatory-writes-before-blocking-waits
description: 启动继承当前会话沙盒的长跑子进程（CLI 会话/后台 job）前或刚拿到启动回执时，把回执已枚举的沙盒写范围与该子进程必做的首类写入（账本/审计/受管目录）机械对表：若必写路径落在白名单外，首次写入即注定失败（先于模型 warmup），应改用短超时 fail-fast 探测或直接上报预测阻断，而不是用多轮 120s 阻塞等待去换一个可预判的 EPERM。拿到点名受管路径的真实错误回执后按环境性阻断分类收口，不循环重启；exit0 或进程终态不作为登记成功证据，以账本/回执内容为准。与『EPERM 即环境阻断』卡互补：那张管收到错误后的解读与替代通道，这张管启动前/等待开始前的预判与等待形态。
aliases: 子进程继承沙盒先对写白名单, 启动长任务前预判EPERM, 审计目录写保护会挡登记吗, 别用阻塞等待换可预判的失败, exit0不等于登记成功看账本, 后台job被沙盒挡住怎么办
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:60178c68-fce2-4139-ab20-8de4cd35fa3c:5761:1c69f67e2bbb684a4381
evidence_refs: learning:learn:6fe676ac9000
created_at: 2026-11-27T00:13:37.569105+08:00
updated_at: 2026-11-27T00:13:37.569105+08:00
---
## Trigger
准备启动（或启动回执刚在手）一个继承当前会话沙盒/权限限制的长跑子进程，其任务目的必须写账本/审计/受管保护类记录（登记 Goal/Task/Lane、git 索引、audit ledger 等），且接下来打算用阻塞等待换其终态。

## Discriminator
启动回执本身已枚举沙盒写范围（本集：『仅允许写工作区与缓存目录；受管审计目录写保护已启用』），而该 job 的必做首写恰是账本/审计类路径（登记→audit ledger tmp），落在白名单外；同一 run 此前已有受保护路径 EPERM 实证（git index.lock EPERM）证明限制真实生效。三者在等待开始前即足以把『能否登记成功』缩成『首写必被拦』。

## Short path
- 读启动回执枚举的沙盒写范围与已知降级项，不凭权限视图默认可写
- 列出子进程任务目的要求的必做首写路径类别（登记→audit ledger、commit→.git/index.lock），与白名单逐项对表
- 白名单外：按『首写必失败』预判——用户已点名精确命令则照跑一次，但首段等待用短超时 fail-fast（失败先于 warmup 出现），不做多轮 120s 阻塞等待
- 拿到点名受管路径的真实错误回执后：按环境性阻断分类、原样上报实际错误、按用户预设的阻断分支结束该准备轮，交接给非沙盒执行者
- 以账本/回执内容而非进程退出码作为登记事实，不换措辞重启同一 job

## Stop conditions
- 必做首写全部落在回执枚举白名单内（仅工作区/缓存）→ 正常阻塞等待，不套用本卡
- 回执未给出任何写范围信息 → 预判无依据，按未知处理正常等待，出错后再走 EPERM 解读卡
- 已取得终态回执（成功或点名路径的真实错误）→ 分类、上报、收口，不再重启重试
- 存在经批准的可写替代通道/账本 → 不提前宣布阻断，先走替代通道探测

## Verification
- 真实错误回执点名的路径类别与预判一致（本集 data/audit/.goals.jsonl tmp EPERM），且失败出现在 warmup 完成前的首写阶段
- 同 run 此前受保护路径 EPERM 实证与本次限制方向一致，排除偶发
- 对账成本：预判分支相对实际错误出现时刻省下的阻塞等待时长（本集约两轮 120s+warmup）

## Counterexamples
- 子进程有独立权限面（宿主/用户终端直接启动，如用户实测 chat --help 成功）→ 不继承沙盒，白名单判别不成立，正常等待
- job 的必写全是普通工作区文件、白名单覆盖 → 无结构性预判，走正常流程
- 启动回执不含沙盒范围枚举 → 无 discriminator，不得凭感觉跳过启动或缩短等待
- 启动本身就是廉价探测、目的就是拿真实错误回执 → 单次短超时探测是正确形态，本卡只管等待形态与收口，不禁止单次探测
