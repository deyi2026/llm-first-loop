---
method_id: locate-runtime-store-via-accessor-declared-path-not-filesystem-sweeps-a9b71ac44d58
name: locate-runtime-store-via-accessor-declared-path-not-filesystem-sweeps
description: 需要读取运行时实体（lane/goal/task 类账本记录）的持久化内容而未给出存储路径时，把读写该实体的源码当作权威地图：一次内容检索命中 accessor 后，其 docstring/代码已逐字声明规范存储路径模式与根变量解析（如『单一数据源: audit_dir/lanes.jsonl』『audit_dir = Path(data_dir)/audit』）。此后唯一剩余未知量是根变量取值，只允许沿 accessor 自身消费的解析点（构造参数、其读取的 env/config 名）定点解决，然后直读精确文件、按目标 id 取最新记录。路径声明在手后，按实体 id 拼文件名、ls 猜根目录、find ~ 全盘扫等盲探不再提供链外信息，纯属噪声；本集在声明已出现后仍执行了 find ~ 与多处 ls 猜测，即是可压缩的摩擦。
aliases: 数据文件到底存在哪儿, 找不到审计目录在哪, 先搜代码再找文件, 别全盘扫主目录, 模块注释里写了数据源路径
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:2818:ca480c54c9357951e8c2
evidence_refs: learning:learn:b49a2ca6f8cb
created_at: 2026-12-01T07:00:50.366625+08:00
updated_at: 2026-12-01T07:00:50.366625+08:00
---
## Trigger
需要定位某运行时实体的持久化文件（状态/账本 store）但未给出路径，且当前可检索到读写该实体的源码。

## Discriminator
源码检索命中里已含终局声明：accessor 模块逐字写出 store 路径模式与根变量（本集：『单一数据源: audit_dir/lanes.jsonl』、path = Path(audit_dir)/lanes.jsonl、audit_dir = Path(data_dir)/audit）。这些命中先于后续盲探出现，当时已足以把『在全盘找文件』缩成『解析一个根变量』。

## Short path
- 一次源码内容检索（以 store 文件名或实体 id 为检索词）；未知量=该实体持久化在哪个文件
- 命中 accessor 路径声明 → 固定 path 模式与根变量名；未知量=根变量从哪解析
- 只读 accessor 自身消费的解析点（构造参数、其读取的 env/config 名、路径组装处）定根；不发起 find/ls 盲扫
- 直读声明的精确文件，按实体 id 取最后一行记录，取得 worktree/branch/paths 等绑定
- 转入任务原有的只读核验；记录取得并核对即停，不再扩大发现

## Stop conditions
- 已从声明路径的文件中取到目标实体 id 的最新记录且字段核对通过
- 源码检索无任何 accessor 命中 → 本方法不适用，转入有界文件/配置发现
- accessor 点名的解析来源查尽后仍剩多个候选根 → 仅允许在这些候选根之间做有界存在性检查

## Verification
- 实际打开的文件路径与声明模式逐段一致（根/audit/文件名每一级都吻合）
- 记录内实体 id 与目标一致，且取 last-write-wins 语义的最后一行

## Counterexamples
- 闭源或无源码可检索：accessor 地图不存在，只能做有界文件发现
- 路径纯由部署注入（CLI/env 传入且 repo 内无默认）而 accessor 点名的来源不可见：允许对被点名的那个具体变量做一次定点查询，但拼测根目录与 find ~ 仍是反模式
- 实体不落盘、由在线工具/API 提供：代码检索仍有效（用于定位服务它的工具），任何文件探查都是错方向
