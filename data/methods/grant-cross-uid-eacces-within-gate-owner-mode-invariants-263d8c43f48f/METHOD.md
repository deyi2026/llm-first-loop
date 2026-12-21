---
method_id: grant-cross-uid-eacces-within-gate-owner-mode-invariants-263d8c43f48f
name: grant-cross-uid-eacces-within-gate-owner-mode-invariants
description: 门禁/签发进程以专用服务账号跨身份运行，因 OS 级 EACCES（错误行含精确路径）被拒，且其源码对所读工件带属主/位模式 fail-closed 校验（如 st_uid 等式、mode 仅禁写位）时：放权通道必须从校验谓词反推——只选不改动被校验属性的通道（macOS ACL chmod +a 只读授权：属主与 mode 全不变，校验照常通过），文件集合按读取顺序一次定全：死点之前同校验已读过的文件是阳性对照（证明只缺读位），死点之后同权限 regime 的待读文件是下一堵墙，并入同一次授权；并预检死点后的相邻墙（如剥离 env 的 git 子进程），确认已被代码自预置化解才宣布闭合。跨身份读取属签发器设计的常驻需求时，授权是常驻最小桥，而非临时改+恢复的一次性补丁。
aliases: 专用账号读不到属主的0600文件怎么授权, Errno 13 权限拒绝但属主动不得, 签发器拒签权限问题怎么圈定放权范围, 修完一个文件权限又卡下一个文件, 给门禁只读权限不能碰mode位, macOS chmod +a 给服务账号开只读
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:afeff9f6-2c4c-4ed8-bde2-ac538ea2d567:107:a4c51f4c73feb6a1cc38
evidence_refs: learning:learn:26dfdd594a04
created_at: 2026-12-21T00:10:39.305619+08:00
updated_at: 2026-12-21T00:10:39.305619+08:00
---
## Trigger
sudo -u 专用服务账号运行的 fail-closed 门禁/签发器返回失败，reason 为 OS 级 "[Errno 13] Permission denied: <精确路径>"，且其源码对目标工件带属主/位模式校验（require 谓词如 st_uid==指定UID、mode&0o022==0）

## Discriminator
门禁自身的校验谓词＋读取顺序位置：① 源码 require 只禁写位、钉属主等式 → 排除改属主/加写位类修法，锁定『不改属主不改 mode 的只读通道』；② 死点之前同校验已成功读过的 0644 兄弟文件＝只有读位缺失的阳性对照；③ 死点之后同 regime 的 0600 待读文件＝必修下一墙。三者把『放权方式×文件并集』两个自由度同时钉死。

## Short path
- 从失败回执逐字提取 OS errno 与精确路径；stat 该文件得属主/模式，并从门禁常量/账号确认执行方 UID，闭合『为何 EACCES』
- 只读源码中该路径的读取点与 require 谓词（属主等式、mode 位掩码），产出放权通道的硬约束清单
- 用同校验下已成功读过的兄弟文件做阳性对照，确认缺的只是服务账号读位
- 沿读取顺序枚举死点之后同 regime 的文件，把下一堵墙并入同一次授权，避免修一个重跑一次再撞墙
- 预检死点后的相邻风险（如剥离 env 下 git 的 dubious-ownership）是否已被代码自预置（-c safe.directory）化解
- 以不改属主/mode 的通道（如 ACL 只读）对文件并集授权，连同原样重跑命令一并交运营者执行；若再失败，整行回执作为下一轮死点输入

## Stop conditions
- errno+精确路径已定位，且 stat 到的属主/模式与执行方 UID 的差值足以解释 EACCES
- 门禁所读工件全集与全部 require 谓词已从源码闭合，授权文件并集与通道已定
- 运营者执行授权+原样重跑后回执达到期望成功判定；若仍失败则整行 JSON 回传再拆，不盲目扩大授权面

## Verification
- 授权后 ls -le：ACL 行在场且 POSIX mode 与属主同授权前逐字一致（谓词不受影响的直接证据）
- 重跑命令逐字不变（同路径/同摘要/同确认短语），新回执 decision 与绑定字段对照期望值

## Counterexamples
- 门禁对工件无属主/位模式校验（普通 open 即读）→ 普通组授权/chmod 即可，无需 ACL 机器与谓词反推
- 校验严格到 mode 等式（==0600）或明确拒绝带 ACL/扩展属性的文件 → 任何 ACL 都会破坏 fail-closed，应改走以服务身份运行或设计层调整
- 一次性 helper 执行、跨身份读取非常驻设计需求 → 临时授权+立即恢复，不落常驻 ACL
- EACCES 根因在父目录缺遍历权（目录无 x）而非文件本身 → 只授文件无效，先核目录链权限
