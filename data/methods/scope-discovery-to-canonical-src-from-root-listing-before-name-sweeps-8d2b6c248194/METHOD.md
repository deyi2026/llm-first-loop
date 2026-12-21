---
method_id: scope-discovery-to-canonical-src-from-root-listing-before-name-sweeps-8d2b6c248194
name: scope-discovery-to-canonical-src-from-root-listing-before-name-sweeps
description: 根目录清单已显示『唯一规范源码根 src/ + work/ 等任务克隆区』的工作区里定位模块/制品时，清单本身就是判别器：克隆副本随任务成批累积，全库文件名/关键词 sweep 的命中排名必被克隆按数量压制，活文件可能整体落在截断窗口之外（本集前 20 命中全是 work/*-clone，活文件缺席）。因此跳过全工作区 token sweep，直接对规范根做模块级 ls 拿文件簇，读相关模块后立即转入实现；宽搜索只留给清单无结构信号或目标确在克隆副本中的场合。把『宽搜→被噪音淹没→再纠偏』压成『读清单→模块级 ls』两跳。
aliases: 搜索命中全是旧拷贝, 活代码在哪一份, 先 ls 再动手, 别一上来就全库搜, 历史任务目录刷屏
status: candidate
source_model: minimax/DeepSeek-Flash
source_episode_refs: episode:d1cb12f8-dad5-4d8a-af5e-5a4bba2a84f8:58:b6e2de716335e649cb16
evidence_refs: learning:learn:ab7f4cd9d313
created_at: 2026-12-20T21:21:06.455592+08:00
updated_at: 2026-12-20T21:21:06.455592+08:00
---
## Trigger
需要定位目标模块/制品以开始实现或修改，且根目录清单（pwd && ls 类输出）已在手：清单同时显示唯一规范源码根（src/）与任务工作区/克隆目录（work/ 等），目标能力属于规范根内模块。

## Discriminator
清单给出的结构事实：src/ 是唯一规范源码根（随后一步直接引用该路径即证当时已知），work/ 等是按任务成批累积的克隆/副本区。由此可先验判断：全库文件名/关键词 sweep 的命中会被克隆副本按数量压制，活文件可能被截断挤出局外——该 sweep 先验低信息量，不应发起。

## Short path
- 读取已有根清单，识别规范源码根与任务克隆区；未知量＝活源码在哪。
- 对规范根做一次模块级 ls（如 ls src/<pkg>/<subsys> && wc -l）；未知量＝目标能力由哪些文件承载。
- 只读目标相关模块文件，用 import/调用边确定集成面与改动落点。
- 进入实现与测试；发现阶段终止，不再换关键词做全库 sweep。

## Stop conditions
- 模块级清单已给出承载目标能力的文件簇，且相关模块已读齐——发现即止。
- 目标被证实不在规范根内（任务显式指向某克隆副本/镜像）：转按指名路径取证，本方法让位。

## Verification
- 确认所选模块路径位于规范根前缀（src/）之下、属 git 跟踪活树（近期 mtime，非 work/、.tmp 前缀）。
- 若已发生宽 sweep，用回执命中分布复核其信息量：命中几乎全为克隆目录且活文件缺席，即证该次调用无信息量。

## Counterexamples
- 干净仓库或无克隆污染：全库文件名/关键词 sweep 本身就是高效发现手段，直接用，不套本方法。
- 任务显式要求改动某个 work/* 克隆或镜像中的副本：规范根假设不成立，按指名路径走。
- 目标恰是统计或批量处理所有副本（克隆群即目标对象）：宽搜索正确。
- 根清单尚未取得且上下文无任何布局事实：先读一次根清单再判断；若清单也无规范根/克隆结构信号，宽搜索合理。
