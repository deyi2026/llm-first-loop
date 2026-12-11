---
method_id: cold-start-delitem-isolation-for-frozen-module-gate-test-pollution-c809ed3a4220
name: cold-start-delitem-isolation-for-frozen-module-gate-test-pollution
description: pytest 进程内跑『模拟真实服务启动』的闸门/一致性用例失败，失败签名显示门禁比对中的写方视图根来自测试进程已导入真实模块的 import 时冻结态（指向进程 env 的仓库级 data 根），而非用例的临时授权根——这是测试进程污染，不是生产行为。修法：在失败用例内做局部冷启动隔离，仅当 sys.modules 中该模块为真实 ModuleType 时 monkeypatch.delitem（显式冻结桩是普通对象，不受影响），让被测代码在用例授权 env 下走真实加载路径；同时把桩喂给门禁的授权值与 conftest 注入的环境根对齐同根。保留冻结桩负例，不削弱门禁，也不以放宽授权根或改生产代码的方式消红。
aliases: 启动闸单测被门禁误拒, 测试进程污染而非生产故障, 先卸载真实模块再跑启动用例, fixture 注入根与桩取值对齐, 单测红了先看是哪边的根
status: candidate
source_model: minimax/MiniMax-M4
source_episode_refs: episode:1ab6939c-2820-4ab4-85fa-118232e1787e:5234:7dbc2a9d9a3e8ceaafb7
evidence_refs: learning:learn:3a984af722bf
created_at: 2026-12-06T20:26:02.730660+08:00
updated_at: 2026-12-06T20:26:02.730660+08:00
---
## Trigger
编写或修复『模拟真实服务启动』的单测时，失败签名（如 writer_root_mismatch view=…）点名的视图根等于 pytest 进程已导入真实模块的 import 冻结根（进程 env 派生，指向仓库 data），而非用例临时授权根

## Discriminator
签名中 mismatch 的远端与进程级冻结态吻合（运行回显 PRELOADED_FROZEN、兄弟用例注释已记录『本进程 env 指向仓库 data 会被误判写方分裂』），且已知真实新进程在闸前不加载该模块 ⇒ 污染源是测试进程内已导入的真实模块，不是生产缺陷

## Short path
- 从失败签名拆出门禁比对两端：一端是用例临时根；另一端若等于进程 env 派生的冻结根，即测试进程污染
- 核对既有冷启动实测事实/兄弟用例注释：真实新进程在闸前不加载该模块，失败不指向生产代码
- 在失败用例内加守卫式隔离：仅当 sys.modules 命中真实 ModuleType 时 monkeypatch.delitem(raising=False)，显式冻结桩（普通对象）保留不动
- 把桩喂给门禁的授权值与 fixture 注入的环境根对齐同根（如 report.data_dir=tmp_path/'data'）
- 定向重跑该用例与相邻冻结桩负例：目标用例转绿且负例仍生效，再按原计划收口提交

## Stop conditions
- 目标用例 GREEN 且相邻负例（已加载/冻结态必须被拒的反例）仍通过，证明门禁未被削弱
- diff check 与 lint 通过，工作树只含预期文件改动
- 提交回执与账本自动推进各核验一次，不重复 CAS 或重复提交

## Verification
- 改前 RED 签名必须点名模块冻结视图（远端=进程 env 派生根），改后同一用例 GREEN，证明隔离只移除了污染
- 运行回显冻结预载事实（如 PRELOADED_FROZEN 路径）确认污染源确实存在于本次运行
- grep 确认没有其他用例依赖『闸前该真实模块已加载』这一前提

## Counterexamples
- mismatch 两端都是用例自建的临时路径 ⇒ 只是桩取值写错，直接对齐桩值即可，无需卸载模块
- 真实入口在闸前确实会加载该模块 ⇒ 卸载模块会制造假绿，应改用显式冻结桩构造权威事实
- 用例本身验证『已加载模块的冻结态必须被拒』的负例 ⇒ 卸载恰好摧毁被测对象，禁止套用
- 签名指向生产代码自身解析授权根出错 ⇒ 修生产代码，不要用测试隔离掩盖
