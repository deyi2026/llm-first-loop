---
method_id: opt-in-cli-wiring-structural-default-off-trusted-host-facts-76344c850978
name: opt-in-cli-wiring-structural-default-off-trusted-host-facts
description: 把候选签发函数接进兼容冻结的 fail-closed CLI（旧模式零改动、默认OFF）时，先用四个已观察事实定死设计再动手：①main 是扁平 --mode 枚举+if 链→新增显式 opt-in 模式、老分支零修改，默认兼容是结构性的而非参数默认值；②候选函数自声明的 facts 来源契约（'facts 必须来自受信 Host 读受保护账本、main 正式安装前不得调用'）→CLI 层成为信任边界：密钥只经已安装信任根校验路径加载，生命周期事实从真身文档/真实账本推导，绝不采信请求自述，缺证据即 HOLD 稳定码；③既有测试的信任根隔离模式→新 CLI 测试注入临时信任根与临时密钥，永不触碰生产路径。集成面四点（枚举/签名/信任加载/测试隔离）核完即停止阅读整文件，直接接线，最后用既有 legacy 测试全量回归证明老路径未被扰动。
aliases: 兼容冻结的命令行怎么加新模式, 候选签发接入CLI入口, 密钥只从安装信任根加载, 事实不从请求自述里拿, 临时信任根测CLI新模式, 加子命令不动老分支
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:d1fee8e0-a62f-4807-a41f-df2e865fe8b6:1658:dddb8c29143f66ab8136
evidence_refs: learning:learn:512d61db12dc
created_at: 2026-12-07T08:38:02.228819+08:00
updated_at: 2026-12-07T08:38:02.228819+08:00
---
## Trigger
已批准把 fail-closed 签发器的候选函数（续签/恢复等真实签发）接入现有 CLI main，且约束为旧模式零改动/默认OFF、测试密钥与生产密钥隔离、不得自批

## Discriminator
三个当时可见事实：main 为扁平 --mode choices 枚举+分支链（加枚举值与新分支即天然结构化默认OFF）；候选函数 docstring/注释明确 facts 必须来自受信 Host 读保护账本、主签发路径正式安装前不调用（决定 CLI 是信任边界而非透传层）；既有测试用 monkeypatch _BASE/tmp_path 注入临时信任根（决定测试走隔离根而非生产密钥）

## Short path
- 一次 grep 定位 main 的模式枚举与参数 schema（未知量：现有 CLI 面是什么）
- grep 候选函数精确签名，只补读缺失跨度不整读文件（未知量：CLI 必须桥接的接口与 HOLD 语义）
- 读候选辅助段的 facts 来源契约注释（未知量：facts 由谁收集）
- 读信任加载/安装校验路径与既有测试隔离模式（未知量：真密钥从哪来、测试如何隔离）
- 以新增 opt-in 模式接线：密钥仅从安装信任根加载、事实从真身文档/真实账本推导（缺失→HOLD 稳定码）、请求摘要绑定防篡改
- 新 CLI 正反例测试走临时信任根；既有 legacy 测试全量回归通过即停止

## Stop conditions
- 集成面四点（枚举/签名/信任加载/测试隔离）已核实即停止阅读，转入编辑，不枚举剩余文件
- legacy 旧模式测试原样通过＋新正反例测试通过＋lint 干净 → 接线完成，停止
- 正式启用/安装涉及信任根变更 → 停在候选态交 Owner 审批，不在本消息授权内自签

## Verification
- diff 检查旧模式分支零修改，新入口为纯新增 opt-in 模式
- 新 CLI 测试同时含正例（真实账本端到端签发）与反例（伪造 goal 在 CLI 层拒、revoked/expired prior HOLD、账本缺证据 HOLD）
- 测试环境构建器只引用临时信任根/临时密钥，无生产信任路径引用
- 全部既有测试原样通过，证明行为兼容未回退

## Counterexamples
- 旧模式无字节/行为冻结要求时：干净的共享重构可能优于复制式 opt-in 分支，不必为结构化默认OFF牺牲可维护性
- 候选是纯 shadow/plan 函数（不签名不改状态）时：无需信任根接线，直接单元测试即可
- 尚无已安装信任根的纯开发工具：安装校验门会挡死一切调用，应走显式开发密钥路径而非照搬
- CLI 本身运行在非特权/不可信侧（面向最终用户）：不得把事实收集与信任校验下沉进它，应保持在特权 Host 边界之后
