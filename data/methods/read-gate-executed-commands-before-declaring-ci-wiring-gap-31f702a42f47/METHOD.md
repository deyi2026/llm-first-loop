---
method_id: read-gate-executed-commands-before-declaring-ci-wiring-gap-31f702a42f47
name: read-gate-executed-commands-before-declaring-ci-wiring-gap
description: 对门禁/CI 配置做 token 空 grep，不构成'具名测试/特性未接线'的证据：整目录收集、整源构建式门禁（pytest 全目录、vitest run、npm run build）从不逐项枚举工作负载，逐项命名缺席是预期噪音。决定性证据只能是门禁入口脚本逐行层实际执行的命令文本（收集哪些目录、build 是否覆盖全 src）与候选内已有的具名 wiring 测试。仅当执行面证据也显示未覆盖时才可报缺口，且报告必须附脚本行号+逐字命令。否则空 grep 会升级成假 P0，浪费独立裁决方多轮反驳。
aliases: grep 搜不到不代表没被收集, 流水线会不会跑这个测试, 疑似缺集成怎么核实, 整目录收集的门禁不会在配置里逐项列名
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:3237:5b1d29148c5df4fd8573
evidence_refs: learning:learn:51ca7a74776b
created_at: 2026-12-08T02:42:30.169121+08:00
updated_at: 2026-12-08T02:42:30.169121+08:00
---
## Trigger
取证中需要判断'具名测试/特性/工件是否接进 CI/流水线/构建'，而手头第一手证据是在门禁配置/入口文件里 grep 该名字为空，诱使直接写下'不在覆盖内、缺口真实'。

## Discriminator
门禁工作负载的发现方式决定 token 缺席的证据价值：整目录收集/整源构建式→命名缺席是噪音；显式枚举式→token 缺席接近强证据。第二判别点是门禁入口脚本逐行层的实际命令文本，以及候选内是否已存在具名 wiring 测试（其存在说明接线问题已被固化验证）。

## Short path
- 把未知量明确为'X 是否被该门禁真实执行/覆盖'，而不是'token 是否出现在配置文件里'
- 打开门禁入口脚本，逐行层读它实际执行的命令：pytest/vitest 收集哪些目录、build 是否整 src、是否全量收集
- 若候选内已有具名 wiring 测试，核对其断言与执行命令是否互相印证
- 仅当执行面证据也显示 X 未被覆盖时才写'缺口真实'；否则记为'待逐项验证'并按指令证据标准交正式裁决

## Stop conditions
- 门禁脚本执行命令行已证明 X 被覆盖或未被覆盖（拿到逐字命令+行号）
- 已有具名 wiring 测试断言了接线关系，且确认其运行在门禁收集范围内
- 达到要求的证据标准（实际源码+真实测试行证据），移交独立裁决方正式裁决

## Verification
- 结论必须挂脚本行号+逐字命令文本；空 grep 结果不得作为缺口结论的证据出现
- 用一句话复述门禁发现约定（整目录收集 vs 显式枚举），确认与结论方向一致

## Counterexamples
- 门禁配置确实是显式枚举式（逐项列出测试/路由/工件），确认该风格后 token 缺席可作未接线的强证据
- 配置文件读取回执本身 source_partial/长度未知——此时先适用既有'部分覆盖下的否定存在'门
- 问题纯属'某命名串是否出现在文档/提示文本中'——直接 grep 即可，无需读执行命令
- 门禁入口无法定位/不可读且无 wiring 测试可锚定时，只能标'未验证'，禁止写'缺口真实'
