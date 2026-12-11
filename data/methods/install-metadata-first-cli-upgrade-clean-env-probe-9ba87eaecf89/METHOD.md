---
method_id: install-metadata-first-cli-upgrade-clean-env-probe-9ba87eaecf89
name: install-metadata-first-cli-upgrade-clean-env-probe
description: 升级/对齐本机已安装 CLI 到部署版本时，先读包管理器元数据而不是搜安装文档：入口 symlink 与 bin 启动脚本、direct_url、dist-info 一次读取即同时回答安装机制、代码根、可编辑性三个未知量。editable 安装的版本元数据会陈旧（dist-info 版本落后于其指向的源码树），真实加载树必须用去除会话继承 PYTHONPATH 的 import/paths 探针确认，--version 不作数。升级用该机制自身的 reinstall 动词加载从目标 release 树构建并核 SHA 的 wheel。包管理器目录写 EPERM 属宿主写面硬边界：登记最小缺陷并移交宿主精确命令，不重试、不换措辞全库搜索。
aliases: 升级本机命令行工具到部署版本, 查 CLI 实际加载哪份源码, 版本号与部署对不上是谁在生效, 工具 editable 安装指向共享工作区, 会话环境变量污染安装探针
status: candidate
source_model: deepseek/deepseek-v4-flash
source_episode_refs: episode:6aad9d83-5beb-41e2-873f-e148e7a1ef6b:3180:1cd8dc7a1d784233dea0
evidence_refs: learning:learn:d68f068776d4
created_at: 2026-12-01T07:48:58.925476+08:00
updated_at: 2026-12-01T07:48:58.925476+08:00
---
## Trigger
任务要求把本机安装的 CLI 工具升级或对齐到与部署一致的版本（如"核实真实启动入口/代码根，按现有正式安装机制单独升级"类指令），且未给出安装机制与升级入口。

## Discriminator
入口目录一次 ls 所见 symlink（指向 uv tool venv）与随后一次读取所得 bin 启动脚本/direct_url（editable=true 指向具体工作区目录）/dist-info 版本差，已把"机制/代码根/需升级"三者定死；此时同一会话环境还可能带着会污染探针的 PYTHONPATH（本集曾据此误判加载树，env -u 后才见真相）。这些事实在手后继续做全库内容搜索或阅读签名 pkg 构建脚本，即为搜索空间扩散。

## Short path
- 一次 ls -l 入口目录：解析工具 symlink 指向哪个包管理器目录（未知量：安装机制）
- 读该工具 bin 启动脚本与 direct_url/dist-info 元数据（未知量：代码根与当前版本绑定）
- env -u PYTHONPATH 跑 import 解析或工具自带 paths 探针，并对指向目录 git rev-parse（未知量：editable 实际加载哪棵树、是否脏工作区）
- 从目标 release 树构建 wheel 并核对 SHA256（未知量：升级材料可信）
- 调用该机制自己的 reinstall 动词安装该 wheel（未知量：如何换版本指针）
- EPERM 写包管理器目录→按宿主写面硬阻断处理：登记最小缺陷、移交含去污染复验的宿主命令并停止；成功→用同一去污染探针复验后停止

## Stop conditions
- direct_url 与去污染探针已回答机制/代码根/实际加载版本三问→停止发现，直接构造升级命令
- 升级回执为权限类错误（Operation not permitted 写包管理器目录）→不重试、不换措辞再搜，登记缺陷并移交宿主入口
- 探针显示 editable 已解析到目标 release 树且版本一致→无需升级，仅复验

## Verification
- 安装后用 env -u PYTHONPATH 的同一探针复验实际加载模块路径与 paths 输出，不只看 --version
- wheel 的 SHA256 与构建回执一致后方可安装；升级后核对 dist-info 版本与加载树 HEAD 同代

## Counterexamples
- 工具为非标准安装，无 symlink/包管理器元数据可读→此时才需要文档与全库搜索定位安装机制
- 会话环境未设置可能污染探针的 PYTHONPATH 类变量→普通探针即可，不必 env -u
- 用户明确要求改走新分发通道（签名 pkg/正式发布）而非现有机制→pkg 构建与签名流程阅读才在范围内
- 工具实为 launchd/systemd 管理的受管服务→走服务控制面动作而非包管理器 reinstall
