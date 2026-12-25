#!/usr/bin/env bash
# git_security_scan.sh —— 提交安全扫描（防 AI 自动提交误传敏感/私密/错误文件）
#
# 背景（2026-08-16）：本项目由 LLM-First Loop 自主迭代（AI 自动改代码/提交/推送），
# 无人工检查环节 → 敏感文件/本地路径/大文件必须程序化硬拦截。
#
# 三种模式：
#   --staged   pre-commit 钩子用：扫描暂存区（git diff --cached）——提交前拦截
#   --tree     CI 用：扫描整个已跟踪文件树（git ls-files）——推送后兜底
#   --range B H  pre-push 钩子/CI 用：扫描 B..H 提交集的增量 blob——推送前拦截
#   --tree-commit H 发行标签用：扫描 H 的完整快照（不重扫已接受的历史）
#
# 命中任一规则 → 打印命中项 + exit 1（提交/CI 失败，如实提示修复方式）。
# 规则保守防误报；确属测试夹具的可显式豁免（见 _allowlist）。

set -u
MODE="${1:---staged}"
RANGE_BASE="" RANGE_HEAD=""

# ── 规则 1: 禁止路径（暂存/跟踪中出现即拒；git add -f 绕过 gitignore 的兜底）──
BLOCK_PATH_PATTERNS=(
  '^data/'                # 运行时数据（会话/审计/分析结果——含私密信息，绝不入库）
  '\.env(\.[a-zA-Z0-9_-]+)?$'   # .env / .env.local / .env.bak-*
  '^\.feishu\.env$'       # 飞书密钥文件
  '\.log$'                # 运行日志（可能含任务文本/路径）
  '\.(pem|key|p12|jks|pfx)$'    # 私钥/证书
  '(^|/)\.git-credentials$'
)

# ── 规则 2: 高价值敏感内容模式（大小写不敏感；命中即拒）──
BLOCK_CONTENT_PATTERNS=(
  'BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY'   # 私钥
  'sk-[A-Za-z0-9]{16,}'                          # OpenAI 风格 API key
  'AKIA[0-9A-Z]{16}'                             # AWS access key
  'ghp_[A-Za-z0-9]{20,}'                         # GitHub PAT
  '(app_secret|api_secret|api_key|client_secret|access_token)["'"'"']?[:=]["'"'"'][A-Za-z0-9_\-]{12,}'
)

# ── 规则 3: 本地绝对路径痕迹（错误文件类：暴露本地用户名/机器路径）──
# 本规则是「通用绝对路径卫生」层：知识档案可经 _ABS_PATH_ONLY_ALLOWLIST 粒度豁免。
# 但用户名路径形态同时构成**身份隐私**——由规则 5 的静态模式独立拦截（不继承任何粒度豁免）。
# 净效果：知识档案可以如实记录本机路径，但不得带出**用户名**（两规则可同时命中同一文本，
# 仅报错信息与出处不同；命中即 exit 1，结论一致）。
BLOCK_ABS_PATH_PATTERNS=(
  '/Users/[A-Za-z0-9_]+/'
  # 前导边界 (^|[^A-Za-z0-9_.-])：家目录路径的 "/home/" 必定位于行首或分隔符
  # （空白/引号/括号/=/逗号）之后，不会紧贴字母数字。不加上界时，键名枚举这类
  # 以 "/" 作列表分隔符的文本（如 press_key 的 arrows/home/end/pageup/pagedown）
  # 会被 "home/end/" 误判为 Linux 家目录，误阻塞 push（2026-11-01 实测：577s 扫描后
  # 仅因该假阳性失败）。加上界后真实形态（/home/<user>/x、等号后、引号内、行首）
  # 仍全部命中，不放宽实际防护面。
  '(^|[^A-Za-z0-9_.-])/home/[A-Za-z0-9_]+/'
  # URL 内嵌形态：https://host/home/<user>/panel 中 /home/ 前紧贴主机名字母，
  # 上一条的前导边界会放过它。此条定向补齐，仅覆盖 http(s) URL 里的家目录段，
  # 不会重新引入列表分隔符假阳性（如 arrows/home/end/pageup）。
  #
  # 2026-11-02 独立审查 P2-3：原式把公开文档站路径（主机 + home 段 + 单段页面名）
  # 也算家目录泄漏，扩大 push 阻塞假阳性面。补一条**家目录段之后还有至少一段
  # 路径**的要求：主机/home/名字/子段 → 命中；主机/home/单段 → 不命中。
  # （此处刻意不写出可被本规则自身命中的字面 URL —— 脚本注释也在扫描面内。）
  # 真实泄漏几乎总带子路径（导出链接、panel、项目目录），防护面基本不变。
  #
  # 2026-11-02 前缀收窄（误报修复）：原前缀 [^[:space:]]* 允许 /home/ 落在主机之后的
  # **任意路径深度**，于是公开文档站的多段路径（主机/help/home/<段>/<段>，其中 home 只是
  # 文档路径里的一节）被当作家目录泄漏——实测假阳性，无需仓库内任何文件即可复现：
  # 直接把样本字符串喂给本模式即命中。改为「host 段不含 '/'」的前缀后，/home/ 只可能
  # 落在 URL 的 path 起始处：主机:端口/home/名字/子段、user:pass@主机/home/名字/子段
  # 仍命中；主机/help/home/段/段 不再命中（host 段不得跨过 '/'）。
  #
  # 已知残余误报面（如实登记，**未彻底消除**）：/home/ 恰位于 path 起始、但后段其实是
  # 文档页时仍会命中——站点把首页目录命名为 home、其下再挂页码/分类（主机 + home +
  # 名字 + 子段）与真实家目录在 ERE 层面完全同形（都是主机之后的 /home/<字母数字段>/
  # 另段），静态模式无法区分语义。任一侧再收窄都会连带放过真实泄漏形态（导出链接、
  # panel），故止步于此。现存豁免入口：确属公开文档页的文件按既有机制在 _ALLOWLIST
  # （全规则豁免）或 _ABS_PATH_ONLY_ALLOWLIST（仅跳过规则3）显式登记（先例：
  # tests/test_privacy_gate.py、experiences/）；不存在按内容自动识别的旁路，
  # 登记即具名、可审计。
  'https?://[^/[:space:]]+/home/[A-Za-z0-9_]+/[A-Za-z0-9_.-]+'
)

# ── 规则 4: 大文件（误提交二进制/数据导出）──
MAX_FILE_BYTES=$((1024 * 1024))  # 1MB

# ── 规则 5: 内网/身份隐私模式（2026-10-29 事故新增：知识卡携带内网 IP+用户名+免密 SSH 描述公开泄露约10分钟）──
# 与规则3（本地绝对路径）互补：规则3管用户家目录路径形态且被 experiences/ 粒度豁免；
# 本规则管 IP / user@host / 主机名形态，**不继承任何粒度豁免**（experiences/ 等知识档案入库前必须脱敏，
# 用户指示 2026-10-29：全量入库前做隐私处理，push 前过隐私规则）。动态注入当前用户名/主机名。
_ere_escape() {  # POSIX ERE 转义：用户名/主机名等动态串拼入正则前必须转义，防元字符静默损坏模式
  printf '%s' "$1" | sed -e 's/[][\.*^$(){}?+|\/]/\\&/g'
}
_PRIV_USER="${USER:-$(id -un 2>/dev/null || true)}"
_PRIV_HOST_S="$(hostname -s 2>/dev/null || true)"
_PRIV_USER_ESC="$(_ere_escape "${_PRIV_USER}")"
_PRIV_HOST_ESC="$(_ere_escape "${_PRIV_HOST_S}")"
BLOCK_PRIVACY_PATTERNS=(
  '\b(10\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}|192\.168\.[0-9]{1,3}\.[0-9]{1,3}|172\.(1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3})\b'  # 私网 IPv4（内网拓扑泄露）
  # 本地 macOS 家目录用户名路径形态（静态：任何用户名）——2026-10-30 push 闸 REVISE P1-1 修复。
  # 独立审查指控：规则3 被 experiences/ 粒度豁免 → 知识档案里的裸用户名路径直接放行；
  # 规则5 原先只有 IP / user@host / 主机名，管不到裸用户名路径 → 闸形同虚设。
  # 静态而非动态的理由：动态身份模式在 CI（通用账户 runner）会被跳过 → CI 恒漏；
  # macOS 家目录用户名不是通用服务账户；脱敏形态 /Users/<user>/ 因 '<' 不在字符类内不会误报。
  # 首字符强制为字母数字：省略号形态（/Users/.../ ，路径省略示例）不算用户名，避免误报。
  '/Users/[A-Za-z0-9][A-Za-z0-9_.-]*/'
)
# user@ 与主机名规则按当前机器动态生成（空值跳过，防误配；已 ERE 转义）
# 通用服务/CI 账户（GitHub Actions=runner 等）不是私有身份：其 user@/user-前缀动态模式在 CI 上
# 必然误报（CHANGELOG 的 "runner-proof"、方法卡名 "runner-silence-…"），跳过动态身份模式；
# 私网 IPv4 等静态规则不受影响，本机真实用户名仍全量生效（2026-10-29 CI privacy-scan 红根因修复）。
_PRIV_GENERIC_USERS=' runner github githubactions github-actions build builder ci jenkins circleci gitlab deploy root daemon nobody ubuntu test '
if [[ -n "${_PRIV_USER}" && "${_PRIV_GENERIC_USERS}" != *" ${_PRIV_USER} "* ]]; then
  BLOCK_PRIVACY_PATTERNS+=("[[:space:]/\"'=(]${_PRIV_USER_ESC}@" '\b'"${_PRIV_USER_ESC}"'-[A-Za-z0-9]')  # user@host / user-XXX 主机名前缀形态
  # 本地 Linux 家目录用户名路径形态（动态：当前用户）——用户名同样是身份；但 /home/ubuntu、
  # /home/root 等既是通用账户也是常见文档示例，静态规则会误报，故只拦当前用户。
  # macOS 家目录（/Users/<name>/）不在此列：它已由上方**静态**模式全域拦截（含 CI）。
  BLOCK_PRIVACY_PATTERNS+=('/home/'"${_PRIV_USER_ESC}"'/')
fi
[[ -n "${_PRIV_HOST_S}" && "${_PRIV_HOST_S}" != "localhost" ]] && BLOCK_PRIVACY_PATTERNS+=('\b'"${_PRIV_HOST_ESC}"'\b')

# macOS 家目录下的**系统公共目录**：不是家目录用户名，属合法路径形态，不算身份暴露。
# 独立审查 2026-10-30 P2-2：静态模式 /Users/<name>/ 会把 /Users/Shared/ 当用户名命中（未来文档提及即误报）。
_SAFE_HOME_DIRS='Shared'

# /Users/<name>/ 命中是否**全部**落在 _SAFE_HOME_DIRS（系统公共目录）→ 是则不算身份暴露。
# 规则3（绝对路径）与规则5（身份隐私）共用同一判定，避免两条规则对同一路径给出相反结论。
# 独立审查 2026-10-30 P2-2：/Users/Shared/ 是 macOS 系统共享目录，未来文档提及即被
# 当成家目录用户名误报（两版静态模式都会命中它）。
_home_hits_only_safe() {
  local blob="$1" h name hit_names real_hit
  hit_names="$(LC_ALL=C grep -oE '/Users/[A-Za-z0-9][A-Za-z0-9_.-]*' <<<"$blob" | sort -u || true)"
  real_hit=0
  while IFS= read -r h; do
    [[ -z "$h" ]] && continue
    name="${h#/Users/}"
    [[ " ${_SAFE_HOME_DIRS} " == *" ${name} "* ]] && continue
    real_hit=1
    break
  done <<<"$hit_names"
  [[ "$real_hit" -eq 0 ]]
}

# ── 豁免白名单（确属测试夹具/样例，无敏感值；路径子串匹配）──
_ALLOWLIST=(
  '.env.example'                         # 公开模板（占位符，无真实值）
  'tests/unit/test_workspace_store.py'   # 编码规则测试（用样例路径验证，无真实用户）
  'tests/unit/test_history_layering.py'  # 测试数据占位符
  'tests/unit/test_archive_search.py'  # archive 检索测试：2026-08 历史 blob 含虚构样例家目录路径（虚构用户名 me，无真实用户）；2026-12-25 用户裁决选项 a 登记全规则豁免——首推全历史扫描命中该存量历史 blob 曾阻断 trial 分支推送
  'tests/codearts/test_audit.py'  # 脱敏测试：夹具用 AWS 文档示例密钥验证 AK 不落日志
  'tests/unit/test_cache_block_reclassification.py'  # D-G4/G5 脱敏测试：虚构 sk- 样例验证 privacy BLOCK 保留          # 脱敏测试：夹具用 AWS 文档示例密钥验证 AK 不落日志
  'tests/test_privacy_gate.py'  # 隐私闸回归测试：虚构私网 IP/用户名样例验证规则5拦截（2026-10-29）。
                                # 规则5 不继承粒度豁免 → 本文件含裸用户名形态字面量，必须由
                                # 本**全规则**豁免覆盖，否则闸会自阻塞（独立审查 2026-10-30 P2-3）。
  'docs/local/'                          # 本地过程文档（不入库，此处兜底）
  'docs/WORKSPACE-CHANGE-PROTOCOL.md' 'docs/RESTART-GUIDE.md' # 工作区协议/重启指南（合法引用工作区路径，非泄露；2026-09-29 更名）
    "tests/unit/test_cache_guard.py"  # 缓存守卫测试样例（sk- 模式用例）
  'tests/unit/test_r824_final_gates.py'  # R9 六门哨兵：虚构 sk- 样例验证 privacy BLOCK 保留（同 cache_block_reclassification 先例，头部自文档化）
  'skills/mirror-restart/SKILL.md'  # 镜像重启标准操作技能（命令需绝对路径，同镜像协议文档先例，非泄露）【残余暴露登记 2026-10-30】本条豁免含裸用户名路径形态 /Users/<本机用户名>/：内容承重（等价对照/冻结实验定义/实测回执/sha256 背书）或为可执行命令，改写即破坏其证据或功能；残余暴露已知、具名、可审计，非疏漏
  'tests/fixtures/wire/'  # R9 行为基线 wire fixtures：生产报文如实固化快照（报文内含工作区路径记录，非泄露；等价对照用途内容不可改写）【残余暴露登记 2026-10-30】本条豁免含裸用户名路径形态 /Users/<本机用户名>/：内容承重（等价对照/冻结实验定义/实测回执/sha256 背书）或为可执行命令，改写即破坏其证据或功能；残余暴露已知、具名、可审计，非疏漏
  'data/calib/h1c_control_bank.json'  # Gate0 项2 fixture 版本化：测试 bank 入库（PROBE 提交态自足；hash 背书于 tests/guards/fixture_manifest.json；非运行时数据，评测只读资产快照）
  'tests/fixtures/trace_leak/isomorphic-replay-pair.jsonl'  # Gate0 项2 fixture 版本化：trace 泄漏实证报文如实固化快照（内含工作区路径记录=泄漏样本本体，非泄露；同 tests/fixtures/wire/ 先例，内容不可改写）【残余暴露登记 2026-10-30】本条豁免含裸用户名路径形态 /Users/<本机用户名>/：内容承重（等价对照/冻结实验定义/实测回执/sha256 背书）或为可执行命令，改写即破坏其证据或功能；残余暴露已知、具名、可审计，非疏漏
  'tools/smx/lab/config-b.card'  # SMX lab treatment 评测卡：冻结样例，绝对路径是实验定义本体（同 tests/fixtures/wire/ 先例，内容不可改写）【残余暴露登记 2026-10-30】本条豁免含裸用户名路径形态 /Users/<本机用户名>/：内容承重（等价对照/冻结实验定义/实测回执/sha256 背书）或为可执行命令，改写即破坏其证据或功能；残余暴露已知、具名、可审计，非疏漏
  'docs/promotion/zh13_article_verify.png'  # zh13 推广文章平台验证长截图存档（2428x11574 原分辨率保留证据价值；sips 重采样 w1400 仍 2.7MB 无法过 1MB 线，有损压缩不可接受；2026-10-14 CI 安全扫描暴露后登记）
  'evals/browser_smc_subject_v01/results/'  # subject_v01 measured 回执：引擎 provenance 路径记录=机器产物本体（同 tests/fixtures/wire/ 先例，回执不可改写；仅 summary.json 入库）【残余暴露登记 2026-10-30】本条豁免含裸用户名路径形态 /Users/<本机用户名>/：内容承重（等价对照/冻结实验定义/实测回执/sha256 背书）或为可执行命令，改写即破坏其证据或功能；残余暴露已知、具名、可审计，非疏漏
  'tests/unit/test_jev_policy.py'  # Jev P1a policy 守卫测试：虚构私钥/AKIA/ghp_/sk- 样例验证红线模式递归扫描（同 cache_block_reclassification 先例，2026-10-15 登记）
  'tests/test_net_guard.py'  # 私网拦截回归夹具：172.16/192.168 网段样本=被测本体（改值即失测），2026-10-29 登记
  'tests/test_browser_site_policy.py'  # 同上：私网地址夹具验证 navigate 拦截
  'tests/realtime/test_local_voice_stack_transport.py'  # 同上：私网网段夹具 URL
  'tests/unit/test_builtin_tools.py'  # 同上：私网网段夹具 URL
  'tests/unit/test_playwright_gate.py'  # 同上：私网网段夹具 URL
  'tests/unit/test_web_fetch_fake_ip.py'  # 同上：私网网段夹具 URL
  'tests/test_auth_hardening.py'  # 同上：XFF 头 10.0 网段夹具（与文档段 203.0.113/198.51.100 并列），2026-10-29 补遗
  'tests/unit/test_task_budget_admin_once.py'  # 同上：私网网段夹具（10.x 漏扫补遗）
  'tests/unit/test_task_budget_positive_operator.py'  # 同上：私网网段夹具（10.x 漏扫补遗）
  'tests/unit/test_secret_mask_boundary.py'  # 同上：私网网段夹具（10.x 漏扫补遗）
  'tests/unit/test_learning_foreground_independence.py'  # 同上：私网网段夹具（10.x 漏扫补遗）
  'tests/unit/test_web_fetch_ssrf_redirect.py'  # 同上：SSRF 重定向私网夹具（10.x 漏扫补遗）
  'tests/web/test_local_runtime_admin.py'  # 同上：私网网段夹具（10.x 漏扫补遗）
)

# ── 规则粒度豁免：仅跳过规则3（本地绝对路径）；规则1禁路径/规则2敏感内容/规则4大文件仍全量执行 ──
# 用于"路径痕迹是记录本体、但目录会持续新增内容"的知识档案：历史文件按原样保留，
# 新增文件仍必须过 secret/大文件安检，不能借目录逃逸（2026-09-18 审查：整目录全豁免属边界放宽）。
_ABS_PATH_ONLY_ALLOWLIST=(
  'experiences/'  # 经验档案：文档如实记录本机工作区路径=记录本体，非泄露；secret/大文件/禁路径检查不豁免
  'outputs/jev-p0b-20261015/digest_run_058dc3b8.json'  # Jev P0b 只读投影回执：provenance 嵌工作区路径=记录本体（同 experiences/ 粒度先例，2026-10-15 登记；secret/大文件仍全检）
  'outputs/jev-p1l-expand-20261015/jev_shadow_events_v2.jsonl'  # Jev P1b-L2 shadow 事件回执：attempt facts 嵌回执落盘路径=记录本体（同上粒度，2026-10-15 登记）
  'outputs/jev-p1l-expand-20261015/p1l_expand_report.json'  # Jev P1b-L2 R1 中止报告：报告路径字段嵌工作区路径=记录本体（同上粒度，2026-10-15 登记）
)

# ── 规则粒度豁免：仅跳过规则1（禁路径）；规则2敏感内容/规则3绝对路径/规则4大文件仍全量执行 ──
# 用于"路径前缀属历史禁区、但内容已定性为知识资产"的目录（复刻 _ABS_PATH_ONLY_ALLOWLIST 粒度模式，
# 2026-09-18 审查精神：不整目录全豁免；2026-09-20 首例 data/methods——.gitignore 09-18 已声明
# !data/methods/ 入库保全，270 文件内容全检通过后登记；后续新增文件仍过全部内容安检）
_PATH_ONLY_ALLOWLIST=(
  'data/methods/'  # 学习方法资产（METHOD.md 方法卡 + qualification.jsonl；embeddings-*.json 由 gitignore 排除）
)

# ── 规则粒度豁免：仅跳过规则5（内网/身份隐私）；其余规则仍全量执行 ──
# 门槛高于其他粒度豁免：登记前须完成内容脱敏审查，且仅限"字符串是功能/样例本体"的场景
# （如文档教用户配置 192.168.x 网段示例）。experiences/ 等知识档案**不得**登记于此——入库前脱敏。
_PRIVACY_ONLY_ALLOWLIST=(
  'docs/promotion/STATUS-20261010-first-batch.md'  # 知乎作者主页 slug（本机用户名派生）是去重工作流要引用的**公开**作者页 URL；平台侧本就公开，非本机身份（2026-10-30 登记；注记中不得写字面值，否则本脚本会拦自己）
)

_privacy_only_allowed() {
  local path="$1"
  for a in "${_PRIVACY_ONLY_ALLOWLIST[@]:-}"; do
    [[ -n "$a" && "$path" == *"$a"* ]] && return 0
  done
  return 1
}

# macOS/Linux 兼容的 stat 大小
_file_size() {
  if [[ "$1" == "Darwin" ]]; then
    stat -f %z "$2" 2>/dev/null
  else
    stat -c %s -- "$2" 2>/dev/null
  fi
}

_is_allowed() {
  local path="$1"
  for a in "${_ALLOWLIST[@]}"; do
    # 精确或后缀锚定匹配（堵 vendor/x.bak 类子串旁路；目录条目以 / 结尾保持前缀语义）
    if [[ "$a" == */ ]]; then
      [[ "$path" == "$a"* ]] && return 0
    else
      [[ "$path" == "$a" || "$path" == */"$a" ]] && return 0
    fi
  done
  return 1
}

# 规则粒度豁免：仅豁免"本地绝对路径"检查（experiences/ 等知识档案目录）
_abs_path_only_allowed() {
  local path="$1"
  for a in "${_ABS_PATH_ONLY_ALLOWLIST[@]}"; do
    [[ "$path" == *"$a"* ]] && return 0
  done
  return 1
}

# 规则粒度豁免：仅豁免"禁路径"检查（data/methods/ 等知识资产目录；内容/大文件/绝对路径检查不豁免）
_path_only_allowed() {
  local path="$1"
  for a in "${_PATH_ONLY_ALLOWLIST[@]}"; do
    [[ "$path" == *"$a"* ]] && return 0
  done
  return 1
}

_fail() {
  echo "❌ [git_security_scan] 命中安全规则（提交被拦截）: $1"
  echo "   文件: $2"
  echo "   修复: 移除该文件/内容后重试；确属测试样例需豁免时在脚本 _ALLOWLIST 显式登记。"
  exit 1
}

# ── 规则 6: 执行位降级（2026-11-10 事故新增）──
# git 对「没有执行位的钩子」是静默跳过：不报错、不提示。已跟踪的 100755 文件
# 被降为 100644 时，测试层（tests/unit/test_githooks_exec_bit.py）只在被跑时
# 发现；本条把同一不变量放在**提交动作处**：只要暂存区含 100755 => 100644 的
# 模式变更即拒绝。新增文件没有旧模式，不属降级（由测试层覆盖新增需可执行的场景）。
# 逃生口：LFL_MODE_DOWNGRADE_ALLOW=<路径1>:<路径2>（显式确认后放行并打印告警；
# 仅放行点名的路径，未点名路径仍硬拦）。
MODE_DOWNGRADE_ALLOW="${LFL_MODE_DOWNGRADE_ALLOW:-}"
_check_mode_downgrade() {
  local summary line path
  summary="$(git diff --cached --summary 2>/dev/null || true)"
  [[ -z "$summary" ]] && return 0
  while IFS= read -r line; do
    [[ "$line" =~ ^\ *mode\ change\ 100755\ =\>\ 100644\ (.*)$ ]] || continue
    path="${BASH_REMATCH[1]}"
    if [[ -n "$MODE_DOWNGRADE_ALLOW" ]] && [[ ":$MODE_DOWNGRADE_ALLOW:" == *":$path:"* ]]; then
      echo "⚠️  [git_security_scan] 执行位降级已显式豁免: $path" >&2
      continue
    fi
    _fail "执行位降级 100755 => 100644（git 会静默跳过钩子/丢失可执行位；chmod +x 后 git add 重试；确属有意请设 LFL_MODE_DOWNGRADE_ALLOW）" "$path"
  done <<< "$summary"
}

main() {
  # --range B H / --commit SHA / --tree-commit SHA：解析模式参数
  if [[ "$MODE" == "--range" ]]; then
    RANGE_BASE="${2:?--range 需要 BASE}"
    RANGE_HEAD="${3:?--range 需要 HEAD}"
  elif [[ "$MODE" == "--commit" ]]; then
    RANGE_HEAD="${2:?--commit 需要 SHA}"
  elif [[ "$MODE" == "--tree-commit" ]]; then
    RANGE_HEAD="${2:?--tree-commit 需要 SHA}"
  fi

  # 目标集：staged=暂存区；range=B..H 内**逐提交**的变更 blob（中间提交引入后被还原的内容
  # 也会随历史推送——净 diff 会漏，必须逐提交扫）；commit=SHA 可达的**完整历史**逐提交
  # （无可信基线的首推/CI 初始 push 推的是全历史，仅扫 tip 树会漏中间提交泄露）；
  # tree-commit=精确提交快照（标签目标已在远端受保护分支中时，不重复扫描已接受历史）；
  # tree=工作区
  local files=() f_line c list
  if [[ "$MODE" == "--staged" ]]; then
    # 规则 6 先于目标集解析：模式降级与文件内容无关，且必须在任何内容规则之前
    # 失败（钩子被降权后，本钩子本身将不再被 git 调用）。
    _check_mode_downgrade
    while IFS= read -r f_line; do files+=("$f_line"); done \
      < <(git -c core.quotePath=false diff --cached --name-only --diff-filter=ACM 2>/dev/null)
  elif [[ "$MODE" == "--range" || "$MODE" == "--commit" ]]; then
    # fail-closed：ref 不可解析 → 拒绝（而非空集静默通过）
    git rev-parse --verify --quiet "${RANGE_HEAD}^{commit}" >/dev/null 2>&1 \
      || _fail "无法解析待扫提交 $RANGE_HEAD（fail-closed）" "(refs)"
    if [[ "$MODE" == "--range" ]]; then
      git rev-parse --verify --quiet "${RANGE_BASE}^{commit}" >/dev/null 2>&1 \
        || _fail "无法解析基线 $RANGE_BASE（fail-closed）" "(refs)"
    fi
    local rl_args=("$RANGE_HEAD")
    [[ "$MODE" == "--range" ]] && rl_args=("${RANGE_BASE}..${RANGE_HEAD}")
    local seen="" key
    while IFS= read -r c; do
      # EVO-20261106-26e3a505：merge 提交不再退化全树扫描（实测含 merge 的
      # push 段 >60s 必超时）。-m --first-parent = merge 相对第一父的实际变更
      # （冲突解决引入的内容包含其中）；分支侧内容已由 range 内的分支提交自身
      # 覆盖。树与第一父相同的 merge（ours 策略）真实无新增 → 空集正确。
      # fail-closed：diff-tree 失败（坏对象等）→ 拒扫，不静默降级。
      if ! list="$(git -c core.quotePath=false diff-tree --root -m --first-parent --no-commit-id --name-only -r --diff-filter=ACM "$c" 2>/dev/null)"; then
        _fail "range 扫描 diff-tree 失败: $c（fail-closed，不降级全树）" "(refs)"
      fi
      while IFS= read -r f_line; do
        [[ -z "$f_line" ]] && continue
        key="$c"$'\t'"$f_line"
        if [[ "$seen" != *"$key"$'\n'* ]]; then
          seen+="$key"$'\n'
          files+=("$key")  # 复合键：源提交<TAB>路径（含 TAB 的文件名会被跳过——罕见，接受）
        fi
      done <<<"$list"
    done < <(git rev-list --reverse "${rl_args[@]}" 2>/dev/null)
  elif [[ "$MODE" == "--tree-commit" ]]; then
    git rev-parse --verify --quiet "${RANGE_HEAD}^{commit}" >/dev/null 2>&1 \
      || _fail "无法解析待扫快照 $RANGE_HEAD（fail-closed）" "(refs)"
    if ! list="$(git -c core.quotePath=false ls-tree -r --name-only "$RANGE_HEAD" 2>/dev/null)"; then
      _fail "提交快照文件清单读取失败: $RANGE_HEAD（fail-closed）" "(refs)"
    fi
    while IFS= read -r f_line; do
      [[ -z "$f_line" ]] && continue
      files+=("$RANGE_HEAD"$'\t'"$f_line")
    done <<< "$list"
  else
    while IFS= read -r f_line; do files+=("$f_line"); done < <(git -c core.quotePath=false ls-files 2>/dev/null)
  fi
  [[ ${#files[@]} -eq 0 ]] && exit 0

  # --tree spends most of its time spawning grep per rule per clean file.
  # Use the same EREs on the same blob as a conservative prefilter. A hit
  # still goes through every original case/allowlist/diagnostic decision.
  local -a tree_patterns=()
  local f blob src path size pat rc scan_os
  scan_os="$(uname)" || _fail "无法识别操作系统" "$MODE"
  if [[ "$MODE" == "--tree" ]]; then
    for pat in "${BLOCK_CONTENT_PATTERNS[@]}" "${BLOCK_ABS_PATH_PATTERNS[@]}" "${BLOCK_PRIVACY_PATTERNS[@]}"; do
      tree_patterns+=(-e "$pat")
    done
  fi
  for f in "${files[@]}"; do
    # 拆复合键（range/commit 模式带"源提交<TAB>路径"；staged/tree 为裸路径）
    if [[ "$f" == *$'\t'* ]]; then src="${f%%$'\t'*}"; path="${f#*$'\t'}"; else src=""; path="$f"; fi

    _is_allowed "$path" && continue

    # 规则 1: 路径（_PATH_ONLY_ALLOWLIST 仅豁免本规则；规则2/3/4 仍全量执行）
    _path_only_allowed "$path" || for pat in "${BLOCK_PATH_PATTERNS[@]}"; do
      [[ "$path" =~ $pat ]] && _fail "禁止路径匹配 [$pat]" "$path"
    done

    # 规则 4: 大文件。range/commit 已逐提交扫描变更 blob，维持既有口径；
    # tree-commit 扫发行快照，必须按该快照 blob 大小检查，不能依赖当前工作区。
    if [[ "$MODE" == "--tree-commit" ]]; then
      if ! size="$(git cat-file -s "${src}:${path}" 2>/dev/null)"; then
        _fail "提交快照 blob 大小读取失败（fail-closed）" "$path"
      fi
      (( size > MAX_FILE_BYTES )) && _fail "文件过大 (${size}B > 1MB)" "$path"
    elif [[ -z "$src" ]]; then
      [[ -f "$path" ]] || continue
      size="$(_file_size "$scan_os" "./$path")" || _fail "文件大小读取失败" "$path"
      (( size > MAX_FILE_BYTES )) && _fail "文件过大 (${size}B > 1MB)" "$path"
    fi

    # 规则 2/3/5: 内容扫描（staged=索引 blob；range/commit=对应提交 blob；tree=工作区；跳过二进制）
    if [[ -n "$src" ]]; then
      # fail-closed：历史 blob 读取失败不得静默跳过——跳过即等于该 blob 的全部内容规则失效，
      # 空扫描会"假通过"且不留痕迹。独立审查 2026-10-30 P2-1：原实现 `|| continue`。
      if ! blob="$(git show "${src}:${path}" 2>/dev/null)"; then
        echo "❌ [git_security_scan] 历史 blob 读取失败（fail-closed）：${src}:${path}" >&2
        _fail "历史 blob 不可读（fail-closed，拒绝静默跳过）" "$path"
      fi
    elif [[ "$MODE" == "--staged" ]]; then
      blob="$(git show ":$path" 2>/dev/null || cat "$path")"
    else
      # Preserve shell-variable semantics (NUL removed, final newlines stripped).
      blob="$(LC_ALL=C tr -d '\000' < "$path")" || _fail "工作树文件读取失败" "$path"
    fi
    [[ -z "$blob" ]] && continue
    if [[ "$MODE" == "--tree" ]]; then
      # -i also for case-sensitive rules can only add candidates. Only a
      # definite no-match can skip the expensive per-rule diagnosis.
      rc=0
      LC_ALL=C grep -qiE "${tree_patterns[@]}" <<<"$blob" || rc=$?
      if [[ "$rc" -eq 1 ]]; then continue; fi
      if [[ "$rc" -ne 0 ]]; then _fail "全树内容预检失败 ($rc)" "$path"; fi
    fi
    if ! LC_ALL=C grep -qI . <<<"$blob"; then
      continue  # 二进制
    fi
    for pat in "${BLOCK_CONTENT_PATTERNS[@]}"; do
      if LC_ALL=C grep -qiE "$pat" <<<"$blob"; then
        _fail "敏感内容匹配 [$pat]" "$path"
      fi
    done
    for pat in "${BLOCK_ABS_PATH_PATTERNS[@]}"; do
      _abs_path_only_allowed "$path" && break  # 仅此规则豁免知识档案目录；secret/大文件/禁路径不豁免
      if LC_ALL=C grep -qE "$pat" <<<"$blob"; then
        # 系统公共目录例外（与规则5 同一判定）：/Users/Shared/ 等不是家目录用户名。
        if [[ "$pat" == *'/Users/'* ]] && _home_hits_only_safe "$blob"; then
          continue
        fi
        _fail "本地绝对路径匹配 [$pat]" "$path"
      fi
    done
    # 规则 5: 内网/身份隐私——不继承 _abs_path_only/_path_only 粒度豁免（知识档案入库前必须脱敏）
    _privacy_only_allowed "$path" || for pat in "${BLOCK_PRIVACY_PATTERNS[@]}"; do
      if LC_ALL=C grep -qE "$pat" <<<"$blob"; then
        # 系统公共目录例外：/Users/Shared/ 等不是家目录用户名 → 该命中不算身份暴露。
        # （独立审查 2026-10-30 P2-2）命中用户名若全在安全名单内，则本模式不构成暴露。
        if [[ "$pat" == '/Users/'* ]] && _home_hits_only_safe "$blob"; then
          continue
        fi
        echo "❌ [git_security_scan] 隐私规则拦截 [$pat]（源提交 ${src:-worktree}）" >&2
        _fail "内网/身份隐私匹配（脱敏后重试；RULE-AI-28 push 闸）" "$path"
      fi
    done
  done
  echo "✅ [git_security_scan] 通过（${#files[@]} 个文件无敏感/错误内容）"
  exit 0
}

main "$@"
