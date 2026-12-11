---
method_id: git-d9f2bec1ef39
name: 已知标识符定位走git原生命令而非内容搜索
description: 跨会话续跑中上轮账本/状态引用读取失败（not found）后，需重建工作现场事实（worktree 路径、远端基线、diff paths）时，若分支名/lane id/commit sha 等精确标识符已出现在用户指令或首轮状态回执中，第一跳应选领域原生的"名字→位置"映射命令：一次枚举路径↔分支关系的 git 定位命令、以及只读远端直查。内容语义搜索工具与"路径定位"这个未知量错配，在大工作区极易超时；本地 remote-tracking 值只是缓存快照，fetch 受沙箱写权限拒绝时并不代表无法核实真远端。
aliases: 账本跨会话失效重建现场, search_files 超时换定位办法, 按分支名找工作目录, 真远端 main 直查不信任本地缓存, 上轮引用丢失重定位事实, fetch 被沙箱拒绝怎么核远端
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:a880e99e-9067-4ac2-9159-0f4fa3fb97ee:135:bedb6130a97d4ebb01ea
evidence_refs: learning:learn:16b84e2e7f22
created_at: 2026-12-01T17:18:03.120955+08:00
updated_at: 2026-12-01T17:18:03.120955+08:00
---
## Trigger
上轮 task_state/账本引用在本会话不可读，需要重新定位 worktree 路径、远端 base/head、diff paths 等事实；而分支名或 commit sha 等标识符已可从指令文本或首轮状态查询回执中获得。

## Discriminator
待定位对象存在"标识符→位置"的原生映射命令（worktree 清单一次给出路径与分支/HEAD 的对应；ls-remote 直查远端 ref），而非只能靠内容语义匹配；且该标识符在进入搜索之前已经出现在指令或回执里——此时宽内容搜索是工具错配而非必要手段。

## Short path
- 从指令与首轮状态回执提取已知标识符（branch、lane id、base/head sha）
- git worktree list 一次定位 worktree（不做全工作区内容搜索）
- 在该 worktree 内 rev-parse HEAD、git diff base..head --name-only 得 head 与精确 paths
- git ls-remote origin refs/heads/main 直查真远端；fetch 因沙箱写 FETCH_HEAD 被拒时，不把本地 remote-tracking 值当真远端
- 重建事实与授权给定值逐项比对全部成立后，才进入门控写序列；每步以工具回执为准，冲突即停

## Stop conditions
- 任一重建事实与指令给值不符或前置不成立（远端 main 已前进、队列版本漂移、head 已实际并入远端）→ 停步上报精确失配，不执行写操作
- 定位命令输出中找不到与已知标识符对应的行 → 才升级到更宽的发现手段
- CAS/机检/版本冲突回执 → 停，不盲重试

## Verification
- 每个重建事实都能指到本轮工具回执原文（远端直查输出、worktree 清单对应行、diff 路径清单）
- 写序列完成后做一次只读终态复核：双状态到位、owner 非空且等于授权指定值、唯一槽、版本号一致、机检全 pass

## Counterexamples
- 标识符未知，只有内容特征（报错文本、符号名、日志串）→ 内容搜索才是合法第一跳
- 单工作目录仓库（不使用 worktree），worktree 清单无目标行 → 直接在 cwd 用 rev-parse/diff
- 要找的是工具自管账本的落盘位置 → 应读 owning 模块源码里的路径常量，不适用本方法
- 上轮引用仍可读且带内容身份标识 → 按有界 span 定点重读即可，无需重建现场
