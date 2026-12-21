---
method_id: preflight-gated-command-via-deployed-validator-require-chain-614d54a5ebef
name: preflight-gated-command-via-deployed-validator-require-chain
description: 把『给运营者交接一条门控签发命令（sudo/人工见证）』从反复重验改为对照式预检：部署正确性由用户会话内已贴出的第一方输出直接关闭（安装体与源码 sha 相等、mode 标记行号、备份在位），不再重复验证；剩余未知量交给部署体自身的校验链——读目标函数及其调用的 check/validate 函数，把每条 require(...)(含命名失败码)转成一次权威账本定点只读核验；全部通过后按代码参数签名组装交接命令并停止，签发本体不自我执行。整段脚本载荷会被守卫硬阻断，逐事实单行只读命令即可完成同一预检。
aliases: 给运营者的签发命令怎么预检, require 失败码当核对清单, 门控操作前置账本核对, 别重复验证已贴出的哈希, sudo 命令交给用户前先核对签发端校验
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:8530926d-4759-44d7-a76d-4d1511e93e02:85:3fac3a22e378efaca98a
evidence_refs: learning:learn:927fc971ae97
created_at: 2026-12-20T23:41:08.922874+08:00
updated_at: 2026-12-20T23:41:08.922874+08:00
---
## Trigger
需要把一条门控操作命令（sudo install、运行时人工输入批准短语、Web 复核等）交接给运营者执行，且该操作的可执行体源码就在本机可读（部署自同一仓库的同一 commit）

## Discriminator
①用户粘贴的会话输出已含安装体==origin/main 的 sha256 相等、mode 标记（844/868 行）及备份路径——部署轴未知量当时已闭合，重跑相同验证是纯冗余；②部署体函数自述『从账本重新推导一切，请求本身不构成证据』，其 require() 链逐条点名账本事实与失败码——这份代码即权威预检清单，逐项核对即可预判交接命令能否成功

## Short path
- 从用户粘贴的第一方终端输出关闭部署未知量（sha 相等/权限/mode 标记/备份在位），不再重跑相同验证
- grep 定位目标模式与函数，读函数体及其校验依赖（本集为 check_witness_request、witness_state），提取 require() 链作为前置事实清单
- 对清单逐项定点只读核验：请求/回执文件 sha、review 内容哈希==冻结 review_sha256、lane 行状态与全部绑定字段、候选义务与 diff sha、源请求仍 pending
- 按函数签名组装交接命令（--mode/--review-receipt/--request-sha256、私有目录属主与权限），附批准短语与 Web 端人工复核动作
- 交付命令后停止；签发本体留给运营者与 Web 侧

## Stop conditions
- 清单每条 require 事实都取得权威账本直读回执 → 输出交接命令并停止
- 任一事实与代码要求分歧 → 不交付命令，按命名失败码定位分歧项并报告
- 事实面不可读（如 0700 私有目录 Permission denied）→ 不枚举探测，把该动作原样并入交接命令交给有权限的一方
- 整段脚本载荷被守卫硬阻断 → 不再尝试等价整脚本，拆成逐事实只读单行命令

## Verification
- 每条 require 失败码都能指认一次对应的账本直读回执（lane 行、escalation 行、sha 计算输出）
- 交接命令中每个 flag 取值可回指一条本会话已验证事实（如 --request-sha256 来自本次 shasum 输出）
- 本会话未执行签发本体、未写任何受保护面，输出中显式保留人工批准与 Web 复核环节

## Counterexamples
- 部署体与所读源码不同版本（sha 未证相等或运行时自更新）→ 代码推导清单可能断言过时事实，必须先钉住运行版本
- 粘贴来源不可信或非本机本会话第一方输出（跨机/过期转录）→ sha 等部署事实必须本地重验，不能当已闭合
- 剩余前置依赖代码外状态（Web 卡片是否出现、人类能否在 TTL 内批准）→ 清单证明不了，只能作为剩余风险显式移交运营者
- 操作小且可自助执行、无人工门 → 直接执行读回执，不要为交接仪式拉长路径
- 校验逻辑在远端服务或编译产物内、本地不可读 → 无法镜像 require 链，改按接口文档或直接试跑+失败码诊断
