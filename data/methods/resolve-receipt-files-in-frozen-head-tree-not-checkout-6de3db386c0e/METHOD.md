---
method_id: resolve-receipt-files-in-frozen-head-tree-not-checkout-6de3db386c0e
name: resolve-receipt-files-in-frozen-head-tree-not-checkout
description: 审查/门禁回执把被审内容绑定到 frozen_head（具体 commit SHA）并同时给出 repo_head 时，若两者不同，被审增量新增的文件只存在于 frozen_head 的树中、必然不在当前 checkout。定位或读取该增量引用的文件（提交清单、声明、测试等）应直接用 git plumbing 对 frozen_head 树寻址（cat-file -e / git show），而不是对工作区做 search_files 或目录枚举——后者对增量内新文件结构上注定 miss，随后会诱发全目录扫描、分支巡检和无意义的 main 直写尝试。
aliases: 按回执锚定的提交号直接取文件, git show 历史提交里的文件, 工作区搜不到刚合入的文件, 审查绑定快照版本寻址, 落后 checkout 查增量文件
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:2100:54ac3e6b0a95902b1233
evidence_refs: learning:learn:b3edd78023be
created_at: 2026-12-01T00:20:15.929851+08:00
updated_at: 2026-12-01T00:20:15.929851+08:00
---
## Trigger
需要定位/读取一份被审增量引用的文件，而审查回执已同时给出 frozen_head 与 repo_head 两个不同 SHA，且目标文件属于该 committed_delta

## Discriminator
回执首段就写明 frozen_head=…、repo_head=… 且不等：checkout 落后于被审树，工作区级搜索对增量内新文件必然无匹配；一次 `git cat-file -e <frozen_head>:<路径>` 即可裁决存在性

## Short path
- 从回执提取 frozen_head 与 repo_head，判断二者是否相等
- 不等且目标文件属于被审增量 → 直接对 frozen_head 树做 git 查询：cat-file -e 验存在、git show 取内容
- 读取内容核对审查引用的缺口（如未声明路径/组件缺失）
- 需修改时在包含该文件的基上开 lane/分支提交，不做 main 直写
- 复跑机检 checker 以 PASS 收口

## Stop conditions
- cat-file 确认存在且 git show 已取回与审查引用一致的内容 → 停止发现，进入分析/修改
- pinned 树中查无该对象 → 假设证伪，此时才扩大（fetch 完整对象库或改从回执引用面定位）

## Verification
- cat-file -e 退出码 0（EXISTS_IN_TREE）
- git show 取回的内容与审查回执引用的事实一致（同一 tree scope）

## Counterexamples
- 回执显示 frozen_head == repo_head（无领先增量）时，工作区搜索即可，不必付 plumbing 成本
- 目标文件是未入库的运行时产物/未跟踪文件：git 树里根本没有，必须搜工作区
- 本地是浅克隆缺 frozen_head 对象：cat-file 失败只是 fetch 信号，不能据此断言文件不存在
