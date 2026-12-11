---
method_id: inspect-deployed-code-in-manifest-release-tree-not-stale-checkout-b51e0709a9e1
name: inspect-deployed-code-in-manifest-release-tree-not-stale-checkout
description: 受管服务部署后要查看或检索『运行中的机制代码』（确认文件/函数是否存在、读实现、找触发入口）时，部署回执里的 code_root（.releases/<sha> 发布树）与 git_head 就是运行代码的位置与身份锚点。仓库主工作区 checkout 常停留在旧提交，在那里得到『文件不存在/grep 无命中』只证明检出过期，不证明运行代码缺失。先锚定发布树取证，再用一次 git rev-parse refs/heads/main 对比部署 git_head 判定分支与检出是否同步；运行代码相关事实只在发布树内取证，避免对过期检出做反复 grep/git 枚举。
aliases: 服务实际跑的是哪份代码, 工作区里没有的文件去哪找, 部署 release 目录里读源码, 本地 checkout 过旧误判代码缺失, 发布版本和 main 分支对不上
status: candidate
source_model: glm/glm-5.3-flash
source_episode_refs: episode:07398327-6b66-4b42-87fe-cbd3de33685a:1150:7f6d52911d4fc00c702b
evidence_refs: learning:learn:c589d9c88409
created_at: 2026-12-03T12:35:44.627919+08:00
updated_at: 2026-12-03T12:35:44.627919+08:00
---
## Trigger
受管服务环境中需要核实或读取正在运行服务的机制代码（某文件是否存在、其实现、触发入口），且部署状态回执已给出独立的 code_root 发布树与 git_head；主工作区 checkout 可能落后于部署版本。

## Discriminator
部署回执的 deployment.code_root 与 deployment.git_head 在动手前已精确命名运行代码的位置与身份；因此主工作区内的『No such file / 无引用命中』不能推出运行代码缺失，只能推出该检出 ≠ 部署 HEAD。

## Short path
- 从部署状态回执抄下 code_root 与 git_head，锚点即确定（未知量：运行代码在哪份树——清单已答）
- 验证机制存在性/读实现：把 grep 与读文件直接根植于 code_root 发布树内（未知量：机制是否存在、如何触发）
- 用一次 git rev-parse refs/heads/main 对比清单 git_head（未知量：分支与部署是否同步、检出是否过期）
- 在发布树内读机制文件与全部调用点，确定入口契约（手机通道→队列→Worker Job）
- 若 rev-parse 一致而工作区缺文件 ⇒ 判定 checkout 过期，代码检索全程留在发布树；入口定位完成即停止

## Stop conditions
- 清单已给出 code_root+git_head 后，不再做『代码在哪个树』的额外发现动作
- 发布树内已定位目标机制文件及其触发/入口契约
- refs/heads/main == deployment.git_head 核对完成，检出过期问题关闭

## Verification
- 每条被引用的命中路径必须位于 code_root 发布树下
- 目标文件的存在性以部署 git_head 对应 tree（或 rev-parse refs/heads/main==git_head）为准，不以工作区为准
- 任何『文件不存在』结论给出前，先核对检索根是否等于 code_root；不相等则该结论作废

## Counterexamples
- 目标是修改或评审待提交代码、开发新功能：权威面是工作区分支，发布树是只读运行面，不应在那里取证要改的代码
- 清单显示 code_root==runtime_root==工作区根（服务直接从检出目录运行）：工作区检索本来就正确，无需切换
- 问题本身是分支/合并历史（谁合了什么）而非运行行为：以分支 ref 与 git 历史为权威，发布树不能替代
- 部署回执缺失或无 code_root 绑定：此时前置判别不存在，才需要先做树发现
