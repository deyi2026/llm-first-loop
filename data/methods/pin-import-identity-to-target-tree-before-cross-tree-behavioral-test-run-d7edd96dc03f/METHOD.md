---
method_id: pin-import-identity-to-target-tree-before-cross-tree-behavioral-test-run-d7edd96dc03f
name: pin-import-identity-to-target-tree-before-cross-tree-behavioral-test-runs
description: 在已安装同名包（editable/部署版）的共享 venv 里，对一份导出/拷贝的代码树跑测试或探针时，测试文件摆放位置并不钉住被测模块——裸 import 会经导入系统解析到已安装树，首轮 pass/fail 计数可能测的是部署版而非目标树，整轮证据被迫作废重跑。方法：任何测量前先跑一行身份检查，import 包、打印并断言其解析路径以目标树根为前缀；不符先修绑定（PYTHONPATH 指向拷贝的包根）再测。结论只引用身份行匹配轮次的计数。一行断言把'测错树→结论重建'压成'绑定错误当场暴露'。
aliases: 测试跑的是部署版不是目标源码, editable 安装劫持 import, 先确认测的是哪棵树再跑测试, venv 装过包导致离线验证跑偏, pytest 结果和分支代码对不上
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a01b2fac-e88d-4664-9a09-bf7e0c1c9ee1:3023:2b1ffb034e1756753c7d
evidence_refs: learning:learn:1d2a980c88e9
created_at: 2026-12-03T19:56:59.749862+08:00
updated_at: 2026-12-03T19:56:59.749862+08:00
---
## Trigger
需要对一份导出/拷贝/检出的特定代码树（如 origin/main 导出、发行树、分支 worktree）做行为级验证，而执行环境是项目 venv、其中已安装同名包（editable 安装或部署版）时。

## Discriminator
当时可见的仓库布局事实：包位于 <copy>/src/<pkg>（src-layout）。由此推出：除非显式把拷贝的 src 根放进 PYTHONPATH 并验证，裸 import 必然解析到 venv 已安装树；被测模块与测试文件经导入系统独立解析，摆放位置互不钉住。

## Short path
- 导出目标树后，由仓库路径布局机械推出拷贝内包根（如 <copy>/src/<pkg>）。
- 跑任何测量前先执行一行身份检查：import 包、打印并断言解析路径以拷贝包根为前缀；失败即修 PYTHONPATH/包根，不先解读任何计数。
- 绑定验证通过后，再跑行为探针与测试套件并解读 pass/fail。
- 结论与勘误只引用带匹配身份行的回执轮次。

## Stop conditions
- 身份断言通过且目标测量完成，行为结论已可下。
- 绑定反复失败或环境存在不可调和的导入冲突：如实报告环境问题，停止解读计数。

## Verification
- 每轮测量回执包含解析到的模块文件路径，且以目标树根为前缀。
- 跨轮/跨树对比计数前，两轮的身份行都已核对一致。

## Counterexamples
- 问题本身就是'当前部署版的行为'——此时 editable 解析到部署树恰是正确目标，不要去改绑定。
- 测试经显式文件路径加载被测模块（spec_from_file_location 或 conftest 已把拷贝 src 插入 sys.path），导入歧义不存在，身份检查属冗余。
- 包经命名空间/插件机制动态加载，顶层 __file__ 不代表实际执行来源，应改用该机制自身的来源探针而非路径前缀断言。
