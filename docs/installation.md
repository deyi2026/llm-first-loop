# LFL 安装与升级

此文描述 Linux 用户级稳定发行、macOS Apple Silicon 安装包与源码/uv wheel 安装。可下载的稳定版本以 GitHub 已公开发布且包含 wheel 和 `SHA256SUMS` 的 Release 为准；Draft/Prerelease 不可安装。已有源码安装继续使用原入口。当前不承诺独立桌面客户端、自动更新、包仓库上架或 Windows 运行支持。macOS Apple Silicon `.pkg` 是否完成签名、公证并可供普通用户安装，以同版本 GitHub 公开稳定 Release 的实际资产和验收结果为准；发布前的本地候选不得分发或绕过 Gatekeeper。

**安装 v0.6.68**　从 [v0.6.68 发行页](https://github.com/deyi2026/llm-first-loop/releases/tag/v0.6.68) 选择对应平台的文件。也可查看 [当前最新稳定版](https://github.com/deyi2026/llm-first-loop/releases/latest)。请勿混用不同版本的安装脚本、软件包和校验清单。

## Linux 用户级安装器（稳定发行）

Linux 安装器采用用户级安装，不要求 `sudo`，不改写 shell 启动文件。若 systemd 用户管理器可用，安装器会准备用户级服务。使用 `--no-start` 可暂缓启动与启用服务。
Ubuntu `x86_64` 和 `aarch64`（glibc）均有独立的 GitHub Actions 原生安装、回滚和卸载检查。Alpine/musl 和其他架构
会在写入前拒绝。安装脚本需要系统提供 `curl`、`python3`、`getconf` 和 `sha256sum`；不要求预装
Python 3.13 或 `uv`，缺少 `uv` 时会从官方发布下载并核验其 SHA-256，再由 `uv` 准备 Python 3.13。

**只从已公开的稳定 Release 安装**。普通用户下载并运行安装脚本（脚本自动选择 GitHub 最新稳定版本）：

~~~bash
curl -fsSL https://raw.githubusercontent.com/deyi2026/llm-first-loop/main/scripts/install_linux.sh -o lfl-install.sh
bash lfl-install.sh
lfl doctor
lfl start
~~~

脚本只安装已发布的稳定 Release（不安装 GitHub Draft/Prerelease），并核验 Release 的 `SHA256SUMS`
和 wheel 摘要。摘要验证检查下载完整性，**不等于发布者数字签名或独立来源认证**。在仓库还没有
公开稳定 Release 时，脚本会安全拒绝且不切换活动版本；本地候选使用 `--candidate FILE
--expected-sha256 SHA256`，仅供维护者隔离验收，不是普通用户安装方式。

### 指定版本与已有安装

使用 `bash lfl-install.sh --version 0.6.68` 安装指定的公开版本。升级前请备份配置和数据，停止正在使用旧版的进程。如果已安装本地构建的 `0.6.68`，请先比对 wheel 的 SHA-256。摘要不同时保留现有版本，等待下一版本升级，避免破坏回滚目录。

使用自定义 systemd 用户配置时，请检查 Web、飞书和 Learning 的 `LFL_RUNTIME_ROOT` 与受管运行目录是否一致。独立工作区可通过 `LFL_WORKSPACE_ROOT` 保留。切换前确认各服务读取的配置和数据目录符合预期。

### 弱网与断网可靠性

安装器的所有下载共用一套弱网传输策略，慢速链路不再被总时长上限腰斩：

| 类别 | 默认预算 | 说明 |
| --- | --- | --- |
| 连接建立 | `--connect-timeout 120` | 慢 DNS/TLS 握手不被误杀 |
| Release / uv 元数据 API | `--max-time 300` | 原为 30 秒 |
| 校验清单（`SHA256SUMS`、`uv.sha256`） | `--max-time 600` | 原为 120 秒 |
| wheel 与 uv 归档等大文件 | `--max-time 0`（不限总时长） | 只要还在传就不中断，并显示进度条 |
| 停滞判定 | `--speed-limit 1 --speed-time 300` | 连续 300 秒无有效传输才判失败并重试 |
| 重试 | 最多尝试 10 次（含首次），退避递增且有界 | 只有 `rc=0` 且 HTTP 200 算成功；429/408/5xx 有界重试，永久性 4xx 不重试 |

- **断点续传**：大文件下载中断后保留分片，重试与下次运行都用 `-C -` 续传；服务器不支持
  Range（curl 退出码 33/36）时删除分片安全地完整重下。分片已完整时服务器返回 HTTP 416
  （curl 退出码为 0），安装器先按官方摘要校验分片，命中即发布，不再整片重下。
- **跨运行缓存**：已完成并通过摘要校验的下载按官方 SHA-256 命名保存在私有缓存
  （默认 `$LFL_HOME/cache/downloads`，权限 `0700`），后续运行直接复用、不再重下；缓存条目
  每次命中前都重新校验摘要，并拒绝符号链接、非本人属主与硬链接。摘要不符一律拒绝安装。
- **分片写入前校验**：下载分片在 curl 写入、哈希与发布之前都必须通过同一组安全校验
  （普通文件、非符号链接、本人属主、无硬链接、权限收紧为 `0600`）。不安全的分片只删除
  该名字，绝不写穿符号链接或硬链接的另一端；非普通文件（例如目录）一律拒绝且不删除。
- **缓存路径检查**：缓存目录本身必须是本人属主的真实目录；任何可被其他用户替换的祖先
  目录（对其他用户可写且无 sticky 位）都会被拒绝，位于此类目录下的符号链接同样拒绝；
  组可写的祖先只告警不阻断。
- **多个 LFL_HOME 共享同一缓存**：分片按 `LFL_HOME` 隔离命名（`<sha256>.part.<root-id>`），
  互不追加破坏；已校验条目按摘要原子发布，命中前重新校验摘要，因此并发安装互不写坏。
- **下载在安装锁内进行**，同一 `LFL_HOME` 的并发安装器互斥；下载失败不切换活动版本，
  `--rollback` 仍保持纯离线。失败清理只在本次进程持有安装锁且目录确为本次创建时撤销
  新建的 `LFL_HOME`，绝不删除其他进程的锁与数据。
- **uv 同步放宽**：安装 Python 3.13 与依赖时，若用户未显式设置 `UV_HTTP_TIMEOUT` /
  `UV_HTTP_RETRIES`，安装器分别使用 300 秒与 10 次；用户显式配置的值不会被覆盖。

全部策略参数可用环境变量覆盖（非法值会在任何网络或文件变更前直接拒绝）：

~~~bash
LFL_INSTALL_CONNECT_TIMEOUT=120     # 连接超时（秒）
LFL_INSTALL_API_TIMEOUT=300         # 元数据 API 总时长（秒）
LFL_INSTALL_CHECKSUM_TIMEOUT=600    # 校验清单总时长（秒）
LFL_INSTALL_DOWNLOAD_TIMEOUT=0      # 大文件总时长（0=不限）
LFL_INSTALL_STALL_TIMEOUT=300       # 无有效传输多久判停滞（秒）
LFL_INSTALL_STALL_SPEED=1           # 低于该速率（字节/秒）视为无有效传输
LFL_INSTALL_RETRIES=10              # 最大尝试次数（含首次）
LFL_INSTALL_RETRY_DELAY=2           # 退避基数（秒，第 n 次等待 n×基数）
LFL_INSTALL_UV_HTTP_TIMEOUT=300     # uv 未显式配置时的 UV_HTTP_TIMEOUT
LFL_INSTALL_UV_HTTP_RETRIES=10      # uv 未显式配置时的 UV_HTTP_RETRIES
LFL_INSTALL_CACHE_DIR=/abs/path     # 下载缓存目录（必须是绝对路径）
~~~

### 可选开发模式（`--dev` / `--enable-dev`）

标准 Wheel 安装默认行为不变：不带开发参数时安装器**不会**下载任何源码，也不会创建开发目录。
需要在本机改源码、跑测试时，再显式选择开发模式（需要系统提供 `git`，缺失时在任何文件变更前拒绝）：

~~~bash
# 首次：完成标准安装后，追加独立的 Git 源码工作区与开发依赖
bash lfl-install.sh --dev
# 已有安装：只追加开发工作区，不下载、不安装、不切换任何 release
bash lfl-install.sh --enable-dev
~~~

`--dev` 可与 `--version` / `--candidate` / `--no-start` 组合；`--enable-dev` 不能与任何安装模式、
`--dev` 或 `--rollback` 组合（非法组合会在任何文件变更前被拒绝）。开发环境全部落在 `$LFL_HOME/dev`
下，与生产运行环境隔离：

| 路径 | 用途 |
| --- | --- |
| `$LFL_HOME/dev/src` | 独立 Git 源码工作区（detached HEAD，固定到可核验的 ref） |
| `$LFL_HOME/dev/venv` | 开发虚拟环境（`uv`，Python 3.13），以 editable 方式安装 `.[dev]` |
| `$LFL_HOME/dev/home` | 开发运行使用的 `LFL_HOME`，开发运行不写生产数据 |
| `$LFL_HOME/dev/bin/lfl` | 开发入口（固定 `LFL_HOME=$LFL_HOME/dev/home`） |
| `$LFL_HOME/dev/.lfl-dev-source.json` | 来源与版本记录：`source_url` / `ref` / `commit` / `source_version` |

隔离与安全保证：

- 开发步骤**不改写**生产 release 目录、`.LFL-active-version` / `.LFL-previous-version` 指针、
  `~/.local/bin/lfl` 启动器与 systemd user 单元；`--enable-dev` 也不下载任何 release。
- **不覆盖脏源码**：源码工作区存在未提交改动时直接拒绝；工作区已存在但不是 Git 仓库、
  或其 `origin` 与 `LFL_DEV_SOURCE_URL` 不一致时同样拒绝。
- **来源与版本可核验**：默认 ref 是与已安装版本一致的 tag `v<版本>`；检出后记录完整 commit，
  并要求 `pyproject.toml` 的工程名是 `llm-first-loop`、声明版本与固定的 tag 一致
  （显式覆盖 ref 时只记录来源，不强制版本一致）。
- **私有仓库授权不泄露**：URL 中带凭据（`https://user:token@host/...`、`ssh://user:pass@host/...`）
  一律在联网前拒绝，错误信息不回显该 URL；请改用 git credential helper、SSH agent 或 `GIT_ASKPASS`。
- **不自动安装 Host**：安装器不会安装任何 Host 侧组件（task lease issuer、桌面自动化等）。
- **失败不破坏生产**：开发步骤失败时如实报告并保留已安装的生产版本与活动指针，可用 `--enable-dev` 重试；
  本次新建的源码工作区会被撤销，不留半成品。
- **重复执行幂等**：来源、ref、commit 与开发入口都一致且工作区干净时直接报告已完成，不再联网。
- **卸载不动开发工作区**：`uninstall_linux.sh` 只删除受管的应用版本与启动入口，`$LFL_HOME/dev`
  下的源码工作区属于用户工作，会被保留；不需要时由用户自行删除。

开发模式可用环境变量（非法值同样在任何文件变更前拒绝）：

~~~bash
LFL_DEV_SOURCE_URL=https://github.com/deyi2026/llm-first-loop.git  # 源码仓库（https://、ssh://、git@host:path）
LFL_DEV_SOURCE_REF=v0.6.68          # 覆盖默认 ref（tag/分支/SHA；拒绝以 - 开头或含 .. 的值）
LFL_DEV_SOURCE_ALLOW_FILE=1         # 仅在离线镜像或测试时允许 file:// 本地仓库
~~~

应用版本分别保存在 `$LFL_HOME/releases/`，默认 `$XDG_DATA_HOME/lfl/releases/` 或
`~/.local/share/lfl/releases/`；配置和用户数据在这些版本目录之外。重复运行脚本会复用相同
版本，不会覆盖现有数据。升级会保留旧版本并原子切换活动版本；升级、回滚和卸载前应先退出
正在运行的 LFL 服务/命令。安装器会拒绝已识别的托管版本或旧 `uv tool` 进程仍在运行的切换。

~~~bash
# 更新到最新已发布稳定版本（使用先前下载的脚本）
bash lfl-install.sh
# 离线回滚到保留的前一版本
bash lfl-install.sh --rollback
# 卸载应用文件；交互时需要输入 yes，配置与用户数据保留
curl -fsSL https://raw.githubusercontent.com/deyi2026/llm-first-loop/main/scripts/uninstall_linux.sh -o lfl-uninstall.sh
bash lfl-uninstall.sh
~~~

如果 `~/.local/bin` 不在 `PATH` 中，安装器会明确提示缺失目录并给出**可复制命令**；
安装器不会擅自编辑 `.bashrc` 或 `.profile`。补 PATH 的两种方式：

~~~bash
# 仅当前终端立即生效
export PATH="$HOME/.local/bin:$PATH"
# 永久生效：把同一行追加到 ~/.bashrc（或 ~/.profile）后重开终端
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
~~~
卸载只删除由安装器管理的应用版本和启动入口，不删除 `.env`、`data/`、Methods、Experiences
或 `uv` 引导工具。[GitHub Actions](https://github.com/deyi2026/llm-first-loop/actions) 分别记录 Ubuntu x86-64 和 ARM64 的验收结果。详见 [GitHub 版本与发布流程](releasing.md)。

## 普通 macOS 用户：保持安装简单

在 Apple Silicon Mac 上，请从 [v0.6.68 发行页](https://github.com/deyi2026/llm-first-loop/releases/tag/v0.6.68) 安装已签名并公证的版本。

1. 下载单个 `LFL-0.6.68-macos-arm64-signed.pkg`，双击打开 macOS 安装器。
2. 按系统安装器提示点“继续/安装”完成安装；不需要自己准备 Python、uv、Git 或 Node。
3. 双击 `/Applications/LFL Start.command`，在终端向导中填写模型服务地址、模型名（可留空）和隐藏输入的 API Key。最后只需确认一次 `yes`；配置通过本机诊断后，向导会启动 Web。

这条路径不要求用户手动运行升级、备份、签名或验收命令。若下载页尚未提供正式签名版，
请暂缓公开安装，不要把下方的 wheel/开发者流程当作普通用户安装步骤。安装器默认
只安装应用，不自动删除用户数据；卸载应用也保留独立用户数据目录。

## 高级/临时备用：使用 wheel（需 Python 3.13 和 uv）

安装 uv 后，下载目标 Release 的 wheel 与 SHA256SUMS，核对文件摘要。
将 VERSION 替换为实际下载版本；用户侧不需要 Git、Node 或开发依赖。

~~~bash
uv tool install --python 3.13 ./llm_first_loop-VERSION-py3-none-any.whl
lfl --version
lfl check-install
lfl paths
lfl doctor
~~~

check-install 校验当前资源文件与包内清单一致性；这不是发布者签名或来源可信认证。
uv 会为应用建立独立 Python 环境；wheel 的运行依赖由包管理器安装，
仓库 uv.lock 不自动约束这次安装的全部传递依赖。

选择模型服务后，配置其 LLM_API_KEY、LLM_BASE_URL、LLM_MODEL，
或使用 --config 指定自己的环境配置文件。不要把真实凭证写进安装包。

~~~bash
lfl --config /absolute/path/to/lfl.env chat "你好"
lfl --config /absolute/path/to/lfl.env web
~~~

**首次启动建议直接运行 `lfl start`**：如果尚未配置，先调用现有 `lfl init`
交互向导；向导写入配置后会做一次模型连通性检测并给出排障建议，随后调用
`lfl doctor` 复核，就绪后使用原有 Web 启动入口。
`start` 仅在最后写入前要求一次明确确认，不新建服务控制平面；联网只发生在
`lfl init` 写入后的那一次检测，`start` 本身不额外联网。
再次运行 `lfl start` 可复用现有配置；Web 仍遵循原有认证、地址和工作目录绑定，
按 Ctrl+C 退出。`lfl start --plan` 或 `lfl start --plan --json` 可离线只读预览，
不会启动模型或 Web。非交互环境缺配置时明确拒绝，绝不静默生成密钥。

## 首次使用诊断（P1 doctor）

~~~bash
lfl doctor
lfl doctor --json
lfl doctor --online
lfl --config /absolute/path/to/lfl.env doctor --json
~~~

doctor 默认是**离线、只读**预检：不装配 Engine、不访问 Provider、不启动/重启服务、
不创建用户目录、不写入环境变量。检查安装包资源清单（源码运行时标明不适用）、
配置文件的存在与可读取性、必需模型配置键是否设置、数据目录和工作目录可用性、
以及自定义技能/文档/界面资源目录是否有效；还会报告本次会话将加载的
规则/方法/经验/技能数量（上下文资产）。

`--online` 额外发起**一次**最小真实请求（约 15 秒超时），验证 `LLM_API_KEY`、
`LLM_BASE_URL` 与 `LLM_MODEL` 是否真的可用；失败时按 401/403、404、429、
网络超时/DNS/TLS、HTTP 5xx 等分类给出可执行的修复建议，且响应与错误信息中
的密钥会被替换为 `***`。不带 `--online` 时绝不触网。

JSON 输出遵循 `lfl.doctor/v1`，含 `ready/status/read_only/online/sources/checks`；
配置项只报告来源（命令行/进程环境/配置文件/默认），**绝不回显配置值、密钥或配置路径**。
每条诊断使用 `pass/warn/fail` 与可执行修复建议；全部通过返回退出码 0，
有任何待配置或失败项返回 1，非法命令参数返回 2。`--online` 失败同样返回 1。

doctor 不能证明额度、并发或长期可用性，也不是来源签名验证。
诊断通过后仍需由用户明确选择启动方式；doctor 不自动修复配置或覆盖旧数据。

## 首次使用配置向导（P1 init）

本命令仅在包含 P1 init 功能并完成成品验收的版本中提供。先在本地预览：

~~~bash
lfl init --plan
lfl init --plan --json
lfl init
~~~

`--plan` 始终离线只读、可在脚本/非交互环境运行；`--json` 只与 `--plan` 搭配，
输出配置来源、是否已有文件与需要的键，不输出配置值或绝对路径。`lfl init` 仅在
终端交互时运行，先填写模型服务地址、可选模型名和隐藏输入的 API Key，再查看摘要，
只在最后输入一次 `yes` 才会尝试写入。默认只新建应用根 `.env`，已存在或为符号链接时拒绝
覆盖；通过 `--config` 可指定**父目录已存在**的新文件。路径上的合法祖先符号链接将先解析成真实父目录，写入前显示实际目标供确认；目标文件自身若为符号链接仍拒绝。配置以 `0600` 模式原子创建，
应用默认新建目录以 `0700` 模式创建。无终端、取消、非法输入或目标竞争失败时
不会覆盖任何已有配置。出现残余临时目录/文件时应停止，切勿自动清空用户数据。

单独运行 `lfl init` 会配置并在写入成功后做一次模型连通性检测；它不启动 LLM、
Web、Learning 或 Feishu，也不安装扩展。检测失败时配置仍已保存，命令打印分类原因
（凭据、模型名、限流/配额、网络/代理/TLS 等）和修复建议并返回退出码 1；按建议修正后
运行 `lfl doctor --online` 复检，或再次运行 `lfl init`（不会覆盖已有文件）。
通过安装器启动的 `LFL Start.command` 使用 `lfl start`：配置写入后先做本机诊断，
只有就绪才启动 Web；若只想配置而不启动，请直接运行 `lfl init`。

web 复用原有 Web 入口、认证与生命周期清理，默认绑定本机环回地址。
运行目录与用户工作目录分别绑定，身份守卫继续生效。
数据目录与现有业务路径显式分开；这条独立应用启动路径不替代源码工作区的受管发布/重启流程。

## 自定义模型 provider（providers.local.json）

`lfl init` 覆盖单 provider 的标准配置。当 `runtime.toml` 里使用带前缀的模型名
（如 `model = "glm/glm-5.3"`）而该前缀**不在内置 provider 注册表**中时，运行时会把
整串全限定名当作模型代码发给服务端，典型症状是服务端返回"模型不存在"
（例如智谱 API 的错误码 1211）——这不是密钥问题，是 provider 前缀未注册。

补注册三步（无需改代码，重启对应服务后生效）：

1. 密钥放应用根 `.env`（不要写进任何会进仓库的文件）：

   ~~~bash
   LLM_API_KEY=<你的密钥>
   ~~~

2. 在 `data/providers.local.json` 注册该 provider。该文件已被 `.gitignore` 覆盖，
   属本机配置、不会随仓库分发。以智谱 GLM 为例：

   ~~~json
   {
     "glm": {
       "base_url": "https://open.bigmodel.cn/api/coding/paas/v4",
       "api_key_env": "LLM_API_KEY",
       "default_model": "glm-5.3",
       "models": {
         "glm-5.3": { "thinking": true, "cost_tier": "mid" }
       }
     }
   }
   ~~~

3. 确认 `runtime.toml` 的 `model` 前缀与注册名一致（`glm/glm-5.3` 的前缀必须
   对应上面的 `"glm"` 键），然后重启对应服务（web / 飞书桥各自启动时重读注册表）。

验证：`lfl doctor --online` 复检，或直接发一条消息，不再返回"模型不存在"即注册生效。

Web 面板（模型与服务商）可直接管理 `data/providers.local.json`。若旧安装把
`MODEL_PROVIDERS` 写在应用根 `.env` 中，Web 面板会将其视为本地可写配置：首次保存
时把该 JSON 原子迁入 `data/providers.local.json`（若已有被覆盖的旧本地快照，会先
保留 `providers.local.json.bak-env-migration-*` 备份），并移除 `.env` 中的
`MODEL_PROVIDERS` 行。若 `MODEL_PROVIDERS` 来自进程外部环境（如 systemd 显式
`Environment=`），仍保持环境变量最高优先级，Web 只读并明确提示。

## 安装后的会话上下文

安装完成后，每次会话的稳定前缀除 SOUL 与通用核心认知外，还会加载一份**有界索引**
（`llm_loop.runtime.briefing`）：

- **规则**：`docs/ai_rules.md` 中核心 RULE-AI 的编号与标题（完整正文仍按需读取）；
- **经验**：本安装已有的方法/经验数量与前若干方法索引，并提示用
  `search_records(kind=method|experience|lesson, query=…)` 检索；
- **工具与技能**：工具参数以 API schema 为真值、陌生工具先读 schema，以及
  `skill_list`/`skill_load` 的入口与已安装技能名称。

索引只包含文件名、标题和计数，不含凭据或用户内容；资源不变时字节稳定，
可继续命中前缀缓存。资源缺失时降级为入口提示而不是报错，`lfl doctor` 的
“上下文资产”一项会报告实际加载到的规则/方法/经验/技能数量。

## 数据与资源

- macOS 默认应用目录：~/Library/Application Support/LFL。
- Linux 默认应用目录：$XDG_DATA_HOME/lfl；未设置时为 ~/.local/share/lfl。
- LFL_HOME 可显式指定应用目录。默认持久数据在其 data/ 下，默认配置文件为其 .env。
- 全局参数置于命令名之前；命令名之后的参数保持对应子命令原有语义。
- --data-dir 优先于 DATA_DIR/LFL_DATA_DIR 与默认目录；--workspace 优先于 LFL_WORKSPACE_ROOT，
  未指定工作目录时使用调用时的当前目录。
- --config 优先于 LFL_ENV_FILE 与默认配置。进程已有环境变量优先于文件值。
  配置文件内相对路径按配置文件目录解析，命令行相对路径按调用目录解析。
- 应用内部的技能、方法种子、必要规则文档及编译后的界面放在只读包资源区。
  用户可通过 SKILLS_DIR、METHOD_SEED_DIR、DOCS_DIR、UI_V2_DIR 指定自己的资源位置。
- paths 仅展示选定的路径绑定，不展示模型密钥。check-install 不加载用户配置或启动模型。

内置文档只包含 ai_rules、configuration、DEVELOPMENT_REPAIR_SAFETY 和 card-lifecycle；
完整开发设计与历史报告仍查阅源码仓库。运行产生的会话、经验、方法候选与凭证不随应用分发。

## 更新与卸载

对已下载并核验的新 wheel，再执行 uv tool install --python 3.13 <wheel路径>，
然后执行 lfl check-install 与 lfl --version。数据目录在应用虚拟环境之外，更新不搬迁该目录。
本 MVP 不自动迁移数据，不承诺跨不兼容数据格式的降级恢复。

### P1 升级前检查、冷备份与隔离恢复

在提供此 P1 功能且完成安装成品验收的版本中，可以使用以下**离线**工作流：

~~~bash
lfl upgrade --plan --json
lfl upgrade --plan --candidate /absolute/private/llm_first_loop-0.6.68-py3-none-any.whl --expected-sha256 SHA256 --json
lfl upgrade --plan --candidate /absolute/private/llm_first_loop-0.6.68-py3-none-any.whl --expected-sha256 SHA256 --require-trust --json
lfl backup --plan --json
# 先从运行态核对并停止受影响 Web/Feishu/Learning 与其他持久化写入进程
lfl backup --to /absolute/private/snapshots/before-upgrade --confirm-services-stopped
lfl backup verify --from /absolute/private/snapshots/before-upgrade --json
# 仅恢复到一个从未存在的新位置，不覆盖生产 data 或 .env
lfl rollback --from /absolute/private/snapshots/before-upgrade --into /absolute/private/staged-restore --confirm-services-stopped
~~~

`--plan` 与 `verify` 不读取网络、不修改软件环境、不自动启动模型或服务。

升级 `--candidate` 检查仅读取本地 wheel、核对 SHA256、包身份和版本，且始终
报告 `stage_eligible=false`、`candidate_trusted=false`；即便完整性通过也**绝不
证明可信发布者来源、数据格式兼容、服务已停止或允许安装**。`--require-trust`
和 `--require-data-compatibility` 在没有独立权威证明时必定安全拒绝，不会执行
`uv`、访问网络、创建 staging 或切换应用程序。正式自动升级的 `prepare`、
`commit`、`abort` 尚未实现，不能使用这些命令开展生产切换。

**可用的升级前隔离候选管理（无需停机）：**

~~~bash
lfl upgrade --stage --candidate /absolute/private/llm_first_loop-VERSION-py3-none-any.whl --expected-sha256 SHA256 --json
# 记录输出的 24 位 stage_id：
lfl upgrade --verify-stage --id STAGE_ID --json
lfl upgrade --abort --id STAGE_ID --json
~~~

`--stage` 只将通过完整性检查的 wheel 复制到应用私有 `upgrade-staging`，
`--verify-stage` 只读重新计算复制品摘要，`--abort` 仅删除结构和字节均经过复核的
本应用暂存候选；有新增文件、内容篡改、目录非私有或非本应用交易时**拒绝删除**。
这三项不启动候选代码、不安装软件、不读取真实密钥、不影响活动版本或用户数据，
也不要求暂停 Web/Feishu/Learning。它们**不代表自动升级已经执行**：暂存文件仍
是未获来源认证的隔离字节，不承诺用户已安装到目标版本。`--require-trust` 和
`--require-data-compatibility` 用于隔离暂存时也会安全拒绝，因为当前没有可信签名
和完整数据 schema 兼容性证据。

`--prepare`、`--commit` 保留明确的安全阻断：没有权威服务停机和所有外部写入者
退出证明时只报告拒绝，不改版本指针或生产环境；`--abort --id` 只撤销**未执行过
切换的隔离候选**，不能恢复已经切换的生产代码。需要实际恢复用户数据时继续使用
上面的 `backup verify` 和 `rollback --into NEW_DIR`，绝不覆盖原 data 目录。

冷备份及隔离恢复必须显式确认受影响服务已停止；**该参数只是操作者声明，程序尚未证明服务真的
停止**，运行中的数据复制可能不一致。先通过现有运维/服务控制通道确认停机并协调
其他写入者，必要时暂缓操作。备份目录和恢复目录必须以前从未存在且父目录可访问，
不会强制覆盖。备份仅包括配置、选定数据及可解析的 Experience/Method 根，
始终标记 `selected_roots`，不自称全量；相应独立根、schema 兼容性及未知写入者
需要管理员额外核对。

如果默认 Method 目录嵌套在 data 内，快照只保存一次 `data/methods`，
manifest 用 `sources.methods="alias"` 和 `aliases.methods` 记录原始角色。
显式配置的外部 Methods 目录仍单独备份，先前旧版 manifest 中的双份实体目录仍
可以通过验证并隔离恢复。恢复时如有别名，应查看 manifest 确定真实文件所在的
`payload` 子目录，不能将别名误认为额外恢复了一份数据。

快照内的 `.env` 和用户数据为**未加密明文**，权限限制为 `0700` 目录、`0600` 文件；
不得放在公开共享位置、随 wheel 发布、上传不可信平台。SHA256 验证检测快照
意外损坏，并**不能证明备份的真实来源、发布时间或完整信任链**。manifest 只有在
完成备份后才出现；中断时遗留的私有目录不可作为可恢复快照，不会被自动清理。

隔离恢复只建立一个新的可检查副本；不会自行运行 `uv tool install`、删除既有
用户目录、降级数据库、修改 service_control 的期望版本，或重启服务。若确实需要
回退软件，先核验先前 wheel/SHA 与数据格式相容性，再单独批准包安装、恢复目标
切换和受控服务启动；不保证旧程序能读新数据。

uv tool uninstall llm-first-loop 移除应用环境，保留独立数据目录。
用户需要删除数据时，应先备份并明确选择目标目录。

扩展更新按组件类型与名称保留原启停状态。全部组件已禁用的安装，更新新增组件也保持禁用；
部分启用安装中的新组件保持既有默认策略。插件实例数据在更新与卸载安装记录时保留。
本变更不新增插件凭证授权、跨版本依赖求解或完整插件管理界面。

### 本地扩展管理入口（P1）

~~~bash
lfl extensions list
lfl extensions list --json
lfl extensions inspect /absolute/local/plugin-directory
lfl extensions install /absolute/local/plugin-directory
lfl extensions disable demo-plugin
lfl extensions enable demo-plugin
lfl extensions update /absolute/local/plugin-directory
lfl extensions remove demo-plugin
~~~

`inspect` / `list` 只读；变更类命令在交互终端要求输入 `yes`，非交互运行
需要显式添加 `--yes`。只支持**本地已取得的扩展目录**，不会自行下载远端包
或执行安装 hook。安装前可 `inspect` 查看组件兼容性，MCP Server 后续是否运行
继续遵循现有启动和权限规则。管理入口复用 `DATA_DIR/extensions` 的安装记录、
修订号 CAS、禁用状态及实例数据目录。`remove` 只移除安装记录，**不删除插件数据**。

## 构建与验收

### Apple Silicon 原生 `.pkg` 候选（免用户安装 Python/uv）

构建者可在 **macOS arm64** 上，从已经完成代码审查、完整测试及来源核验的
wheel 离线构建带 Python 3.13 运行时的自包含安装包。`pkgbuild` 只在私有临时
目录工作，生成的 `.pkg` 默认**不签名、不公证、不执行系统安装**。安装包包含
`/Applications/LFL.app` 和双击打开终端向导的 `LFL Start.command`，不用用户
自行准备 Python、uv、Git 或 Node；内部仍复用 `lfl start` 和原有服务权限。

~~~bash
python scripts/build_macos_cli_pkg.py --wheel /absolute/private/llm_first_loop-VERSION-py3-none-any.whl --expected-sha256 WHEEL_SHA256 --out-dir /absolute/never-before-existing/pkg-output
python scripts/verify_macos_cli_pkg.py --pkg /absolute/pkg-output/LFL-VERSION-macos-arm64-unsigned.pkg --expected-sha256 PKG_SHA256 --report /absolute/private/pkg-smoke.json
~~~

验证器会**仅解包到临时目录**、检查应用结构、跨目录独立 Python 可执行、
`lfl --version`、`check-install`、首次启动只读预览，以及模拟配置下真实 Web
health/UI 200；只停止验证时由它启动的服务。不得以此替代真实系统安装测试。

**正式面向公众发行的阻断条件：**需经过经授权的 Apple Developer ID
代码签名、Installer 签名、公证和 Gatekeeper 验证，复核安装目标碰撞、卸载后
用户数据保留及签名成品真实安装；没有签名密钥时，此 `.pkg` 仅是本地验收候选，
**禁止声称已上架、已公证或已公开发布**。当前仅 arm64；Intel、Windows
和其他架构未验收。

构建者需要 Node 与 Python 构建环境：

~~~bash
cd webui
npm ci --ignore-scripts
npm run build
cd ..
uv build
python scripts/verify_install_distribution.py --wheel dist/llm_first_loop-VERSION-py3-none-any.whl
~~~

标准构建同时生成 wheel 与 sdist，sdist 携带已编译界面，重新构建 wheel 不需要 Node。
editable 开发安装保留源码布局，不要求预先构建界面。

成品脚本创建不共享 site-packages 的临时虚拟环境、安装声明依赖，从非 Git 目录验证入口、
资源清单、存储目录和真实 Web health/UI/静态资源。测试禁用 Learning 与 Reflection，
仅使用虚构凭证，Python 网络探针拒绝 Provider 与外部连接；测试只停止自己启动的 Web 进程。
Release 工作流在 `vX.Y.Z` tag 的门禁通过后创建同 tag 的 Draft 并附加 wheel、sdist、Linux 脚本、真实安装验收报告和 SHA256SUMS；维护者核对全部成品后才将 Draft 发布为稳定 Release。发布前的 Draft 不可作为普通用户的安装源。

自动升级执行/原地恢复、桌面安装器、OCI 和生态目录仍为后续执行单元；
冷备份/验证/隔离恢复的 P1 命令不等同于自动生产升级或发布功能。

### 从精确 Git 提交构建可信候选

日常开发工作树可能有尚未提交的源码（包括其他 Agent 正在处理的模块）。
**不得从这样的工作树直接 `uv build` 并发布产物**：setuptools 会扫描 Python 包
目录，可能把未提交代码带入 wheel，即使对应 Git commit 本身不包含它。

请使用干净提交态构建入口；即使调用处存在未提交文件，也只读取指定 Git 提交：

~~~bash
python scripts/build_committed_distribution.py \
  --ref HEAD --out-dir /absolute/new/private/release-candidate
~~~

该入口先从指定 commit 创建短命 detached Git worktree，只复用本机已安装的
`webui/node_modules` **依赖二进制**，在隔离工作树重新执行源码绑定 WebUI build，
再使用 `uv build --offline` 生成 wheel 和 sdist。它逐项比对 wheel 内 Python 模块
与该 commit 跟踪的 `src/llm_loop/*.py`，并在新目录写入 `provenance.json`（源
commit、WebUI 来源 SHA、wheel/sdist SHA）。目标目录必须从未存在，不覆盖旧产物。

这只证明**代码来源于指定已提交快照、构建未用调用者未提交源码**；复用的
本机 Node 依赖不等于独立证明软件供应链来源和版本锁闭合，构建回执也不等于
发布者签名。Release 仍须完成受管代码审查、原版完整 R9、依赖哈希资格、
隔离虚拟环境安装和人工批准；不能直接推送、发布或重启生产。

## Linux 桌面环境排障记录（Deepin 25，与 LFL 本身无关）

把 LFL 部署到 Linux 桌面机并用向日葵等远控工具访问时，两个发行版/远控环境问题
容易被误判为 LFL 故障（2026-10 实测记录，不含任何主机标识）：

1. **远控全程黑屏、但 SSH 正常**：Deepin 25 默认 Wayland（treeland）会话，
   向日葵 Linux 客户端在 Wayland 下无法采集屏幕。在登录界面的会话菜单选择
   X11（deepin）会话登录即可恢复采集。
2. **登录后黑屏、桌面其实在渲染**：Deepin 25 X11 自动登录后 `dde-lock` 可能
   残留一个全屏黑窗（进程在但窗口不退出）。SSH 进去执行
   `kill $(pgrep -f dde-lock)` 立即恢复画面；若每次重启复现，需在系统设置里
   关闭自动锁屏/唤醒锁屏（属发行版问题）。

诊断手法（无需远控画面）：SSH 从桌面进程环境取 DISPLAY/XAUTHORITY——
`tr '\0' '\n' < /proc/$(pgrep -f dde-session-daemon | head -1)/environ | grep -E '^(DISPLAY|XAUTHORITY)='`，
导出后用 `xwininfo -root -children` 找全屏遮挡窗口、
`ffmpeg -f x11grab -i "$DISPLAY" -frames:v 1 /tmp/shot.png` 截一帧看亮度，
即可区分"桌面没渲染"与"被窗口遮挡"两种黑屏。


## Linux wheel 的三服务受管身份

wheel 安装版使用 `version + wheel_sha256 + release_dir`，不伪造 Git SHA。
`bash install_linux.sh --candidate /absolute/candidate.whl --expected-sha256 SHA --no-start`
会安装候选、切换活动指针并准备校验用户级 units，但不重启或启用任何服务。
该步骤应在已建立维护屏障、备份并确认旧服务空闲的维护窗口执行。
随后从该 release 的 venv 执行
`python -m llm_loop.runtime.service_control publish-wheel --lfl-home /absolute/lfl-home --expected-generation N`，
再执行 `python -m llm_loop.runtime.service_control restart --data-dir /absolute/lfl-home/data --target all`。
`all` 明确仅覆盖 Web / Feishu / Learning，不包含 WeCom。
服务控制器使用独立 systemd transient unit，Web 重启不会杀死重启 worker。
成功须同时具备真实新进程 manifest、版本/摘要/路径一致及 succeeded 重启回执；
仅有 HTTP 200、相同版本号或手工 systemctl restart 不构成受管部署闭环。
受控重启成功后，还必须显式启用四个用户级 units（不再次启动进程），并逐项确认
均返回 `enabled`，才可关闭首次迁移窗口：

```bash
systemctl --user enable lfl-recovery.service lfl.service lfl-feishu.service lfl-learning.service
systemctl --user is-enabled lfl-recovery.service lfl.service lfl-feishu.service lfl-learning.service
loginctl show-user "$USER" -p Linger --value
```

任一启用失败都保留维护窗口并修复，不能仅以当次健康检查成功收口。
无人值守开机还要求最后一条命令返回 `yes`；若未开启 linger，需由具备权限的
运维人员启用后重新核验。`--no-start` 保持准备阶段不启用、不重启的语义，
`restart` 本身不替代上述持久启用步骤。
历史源码进程和数据目录的迁移需先逐项对账、保留副本，不能通过安装器覆盖它们。
