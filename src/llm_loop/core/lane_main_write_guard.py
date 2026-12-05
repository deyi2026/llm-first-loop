"""main 直写机械门（2026-11-06，并行处理完善建议② / RULE-AI-34 补充）。

背景（两次真实事故）：多会话并行时，某会话在他人 lane 走合并闸期间直写
``main``——①git commit 落在共享 worktree 的他人分支上（被重建成剔除）；
②cherry-pick 直写 main（再次与他人合并闸竞争）。纪律：可合并改动先
``lane_open`` 登记，在分支提交；``main`` 直写仅在无他人 active lane 时允许。

判定（返回 None=放行；返回 dict=拒绝事实）：
- 命令是 ``git commit`` / ``git push``（heredoc 数据区正文不计入判定）；
- 目标分支 main/master：commit → workdir 当前分支；push → 显式 refspec 或当前分支；
- 账本存在他人 live lane（status ∈ {open, active, verifying, merging} 且
  ``owner_session_id`` != 当前会话）。

2026-11-09（EVO-20261109-0e5fdde5，人工批准）扩展两条：
- **判据拆分**：commit 被全部 live lane 挡（共享 worktree 直写会落错分支）；
  push 只被 live ``verifying``/``merging`` 挡（对方即将改写 main），并额外做
  ``ls-remote`` 快进校验（明确非快进才拒绝；读不到远端按无法判定放行）。
  ``--all``/``--mirror`` 会推他人分支，保持宽判据（任意 live lane 挡）。
- **失效回收**：他人 lane 的 ``last_activity`` 超过 TTL（模块常量
  ``STALE_AFTER_S``，默认 4h，<=0 关闭）且（head 已并入 main 或其
  worktree 无未提交改动）时，不再计入 blocker；拒绝回执在 ``stale_lanes``
  标注依据与闲置时长。只读投影，不改写账本——睡眠会话的未合并分支不被作废。
- **目标仓库跟随**：``git -C <path>`` 会被解析（相对路径按命令 workdir），
  判定用的是写入实际落到的仓库分支，避免从 feature worktree 借 ``-C`` 改道。

2026-11-09 P2 残留处置（本文件）：
- **删除型 refspec**（``:main`` / ``--delete main``）：删除无法用快进证明安全，
  不再走快进校验静默放行；删除目标含 main 时按宽判据（任意 live lane 挡）。
- **非快进校验用被推 src**：``git push origin feat:main`` 用 ``feat`` 的 sha
  判定，不再误用本地 ``main``（旧实现只会误拒，但仍应修正）。
- **naive 时间戳**：时区不可判定 → 不参与闲置回收（按 live 挡），不再按本地
  时区猜（写入侧当前为 aware 本地时间；naive 只在旧数据/外部写入出现）。
- **--git-dir/--work-tree**：目标仓库不明 → 保守当 main（fail-closed），
  不再静默按 workdir 当前分支放行。

2026-11-19（EVO-20261119-0fa86cab，人工批准）：
- **shell 层 ``cd`` 链跟随**：段首 ``cd <literal>``（命令首或 ``&&``/``;`` 之后；
  ``~`` 经 expanduser；``$var``/反引号等不可解析 → 未知）更新判定 cwd，其后
  无重定向的 git 动词按实际落点判分支——修复「``cd <worktree> && git commit``
  无 workdir 参数被误判 main 直写」的假阳性；``|``/``&``/``||`` 子壳语义 →
  未知（fail-closed）。
- **token 化收紧**：``shlex.split`` 启用 ``punctuation_chars``，``;``/``&&``/``|``
  独立成 token——``cd wt&&git commit`` 粘写使 ``git`` 动词整体逃过判定的
  既有旁路同批闭合。
- **括号子壳精确建模（审查 subagent_a645e424028c P0-2 修复）**：``(``/``)`` 以栈
  建模——子壳继承父壳视图、内部 ``cd`` 正常跟踪、``)`` 弹栈还原；不配对 ``)``
  弹空栈置未知（保守）。闭合 ``(cd wt && git commit)`` 内层 ``cd`` 逃过判定的
  fail-open 旁路；``$( )`` 命令替换中的命令同被跟踪。
- **commenters ``#``**（fe01ff8da0cd P2-2 / ecc9877d2e93 P2-1 / 61bbdabfee9d
  P2-2 三轮复核；本机 shlex 3.13 探针实证：``cd wt#note`` → ``[cd, wt]``
  词中即截断、``cd 'wt#note'`` → 全名保留）：未加引号词中 ``#`` 在 lexer 层
  截断，截断路径与 bash 字面路径分歧时两方向都可能误解析 → **引号形式含
  ``#`` 的目标一律保守 ""**；未加引号形态属 shlex 边界，截断结果若通过
  ``is_dir`` 则按其判定（残留已知风险，罕见路径名）。
- **``cd`` 存在性校验**（审查 ecc9877d2e93 P1-1）：``cd`` 目标经 ``is_dir``
  校验，不存在/非目录 → ""（bash cd 失败时 shell 停留原处，字面落点不可
  信）；相对 ``cd`` 的基准目录同样校验。代价：对失效目录名的合法命令
  过拦（安全方向）。未知 cd 链后的相对 ``git -C`` 不回落 workdir 解析
  （P2-2）；词法失败（引号不配对）→ 保守哨兵而非盲放行（P2-3）。
- **``cd`` 多操作数 = 失败**（审查 4289cf3401e0 P1-1）：bash 对
  ``cd wt extra`` 报 "too many arguments" 且 cwd 不变——按成功跟踪是
  fail-open，现按失败处理（cwd 保持）。
- **cd 任意选项形 / here-string（审查 subagent_02c9e0493bb0 P1-1/2 修复）**：
  ``cd -e/-@/-Pe <main>`` 等任意选项形 token 一律跳过、真实落点跟踪其后
  （无效选项 bash 报错不改 cwd → 跳过并跟踪属保守过拦方向）；
  ``<<<``（here-string）并入操作数边界集与 fd 重定向正则（``[<>]{1,2}``
  匹配不了三个 ``<``）。环境边界（审查 P2-4 建议记录）：相对 ``cd`` 的
  ``CDPATH`` 语义未建模——``CDPATH`` 首组件非空/非 ``.`` 时 bash 可能落
  CDPATH 目录，静态解析无法感知该环境变量，属声明边界（外层执行闸兜底）。
  词中 ``#`` 截断残留经实测复核（shlex 3.13 punctuation_chars 模式下
  ``wt#note``→``wt`` 截断成立、bash 保持整词），docstring 记录准确。
- **已知边界（既有，非本批引入，4289cf3401e0 P2-1；2026-11-20 修订，审查
  subagent_3eab63eb5e61 P2-1/P2-2）**：反引号替换与 ``$( … )`` 内的 git 命令
  按上文"引号内命令替换 = 保守哨兵"拦截（任一 token 含 ``$(`` 或反引号即
  哨兵）；旧版"反引号内放行"的说法与哨兵行为矛盾，已更正。整串单 token
  的带引号 ``eval "cd wt && git commit"``（不含 ``$(``/反引号）自 r11 起也
  走命令位不透明词哨兵（见下）。``bash -c``/``sh -c`` 嵌套解释器载荷仍是
  文档声明的表达力边界：子进程内落点不在父 shell cwd 模型内，依赖外层
  执行闸（execute_command 沙箱/宿主策略）。
- **cd 后重定向不是操作数**（审查 61bbdabfee9d P1-1）：``<``/``>``/``>>`` 不
  计入多操作数判定——``cd wt > log && git push`` 的 cd 在 bash 中成功，
  误判失败会放行真实落点。
- **数字 fd 重定向与判定顺序**（审查 18c9ecb809a5 P1-1/P1-2）：``2>``/``2>&1``
  等 fd 前缀重定向经裸数字拆分（``2``+``>``），先合并为单 token 再判定；
  ``cd`` 的"无参数/边界/多操作数"按序判定，避免把 ``cd && git commit`` 的
  下一命令词误当第二操作数。
- **引号内命令替换 = 保守哨兵**（审查 18c9ecb809a5 P1-3）：``"$( … git … )"``
  或反引号整串单 token 内的 git 动词不可见，而 bash 会真实执行 → 任一
  token 含 ``$(`` 或 `` ` `` 即返回保守哨兵（当 main 上的 commit 判定）。
  代价：``git commit -m "$(date)"`` 类合法形态被过拦（安全方向）。
- **已知边界补充（既有，18c9ecb809a5 P2-1）**：``pushd``/``popd`` 与命令位
  前缀 ``command cd``/``time cd`` 暂不进入 cd 链跟踪，属文档声明的解析
  表达力边界。（2026-11-20 起由下批修复收敛，见下。）
- **逻辑行拆分与命令位前缀（审查 subagent_cde453f77b91 P1-1/P1-2 修复）**：
  shlex 把 ``\n`` 当空白、段边界只剩 ``&&``/``;``——``cd a\ncd b && git
  commit`` 的第二个 ``cd`` 逃过段首判定（还被读成第一个 ``cd`` 的第二操作
  数 → 误判 cd 失败 → cwd 停留 workdir → 放行真实落点）。现在按引号感知
  拆逻辑行（引号内换行是数据不是分隔符；``\\<newline>`` 按 bash 续行拼接），
  行间补 ``;`` 边界；顺带把 ``#`` 注释收敛到行尾（bash 语义，旧实现会把
  后续行全部吞进注释）。命令位前缀建模：赋值词（``X=1 cd wt``）、
  ``builtin``/``command``/``time``/``!`` 与花括号组标记（``{``/``}``）不改
  变 cd 语义 → 透明跳过、命令位保持；``eval``/``pushd``/``popd``/``source``
  /``.`` 可能改 cwd 且参数不可静态解析 → 置未知（""，fail-closed，收敛
  18c9ecb809a5 P2-1 遗留）。
- **bash ``&>``/``&>>`` 重定向识别（审查 subagent_cde453f77b91 P1-3）**：
  归入 fd 重定向算子集——``cd wt &>log && git commit`` 不再把 ``&>`` 误当
  cd 第二操作数（旧解析误判 cd 失败 → cwd 停留 workdir → 放行真实落点）。
  ``2>&1`` 的 shlex 拆分残留（``2>&`` + ``1``）合并回单 token；git 动词参数
  切片遇重定向算子时跳过算子及其目标词继续收集——``git commit 2>log --
  docs/x`` 的 pathspec 不再被误丢（P2-2：审计保真 + 回执窄通道不因前置
  重定向失效；``2>&1`` 无独立目标词，不吞后续 token）。
- **P2-5 核验**：``re``/``Path`` 等导入均在模块顶部 import 区，审查器 diff
  视野不可见项，此处显式确认存在。
- **shell 复合关键字透明化（审查 subagent_3eab63eb5e61 P1-1 修复）**：
  ``if``/``then``/``else``/``elif``/``fi``/``while``/``until``/``for``/
  ``do``/``done``/``case``/``esac``/``select`` 是普通词，旧解析在命令位遇
  到它们会终结 seg_start——``if cd <main>; then git commit; fi`` 的 cd
  失踪 → fail-open。现并入透明前缀集（命令位保持）。注：``if cd`` 失败
  分支的 cwd 条件性不建模——把落点记到 cd 目标属保守方向（失败时实际
  不执行 then 体，无 fail-open）；条件分支精确建模不在射程。
- **命令位不透明词哨兵（审查 subagent_3eab63eb5e61 P2-2）**：命令位上含
  空白/``&&``/``;``/``|`` 的单 token（引号折叠产物，如
  ``eval "cd wt && git commit"``）可能携带隐藏 git 动词 → 保守哨兵（当
  main commit 判定）。bash 命令名不可能含未引号空白，此类 token 均属
  引号/展开不可静态解析形态；代价：命令位带引号含空格的怪形态被过拦
  （安全方向，罕见）。
- **双引号内反斜杠转义（审查 subagent_3eab63eb5e61 P2-3 修复）**：
  ``_split_logical_lines`` 在双引号内按 bash 消费 ``\\<char>``（``\\"``/
  ``\\\\``/``\\$``/续行），修复引号状态失步导致的伪段界或误触未配对
  引号哨兵；单引号内反斜杠保持字面（bash 语义）。实测偏差本就偏保守，
  此为保真度补齐。
- **透明前缀旗标 / cd 选项 / clobber 重定向（审查 subagent_f8b3178c6f57
  P1-1/2/3 修复）**：``time -p cd``/``command -p cd`` 的旗标词不再终结
  命令位；``cd -P/-L/--`` 的真实落点在选项之后（``--`` 后按字面）；
  ``>|``/``2>|``（clobber 重定向）并入 fd 重定向集。三者旧解析均会把
  真实落点误判为"第二操作数/普通词"→ cwd 不变 → fail-open，已关闭。
- **条件体内 cd 降级（审查 subagent_cd3f526623bf P1-1 修复）**：``then``/
  ``do`` 分支体、``case`` 分支、函数体（``f() { … }`` / ``function f { … }``）
  内的 ``cd`` 可能永不执行（分支未选中/case 只跑一支/函数仅定义）——按
  词法位置归属落点是 fail-open（``if false; then cd <wt>; fi && git commit``
  原本按 workdir 拦截，会被放行）。现命中条件体即置未知哨兵（当 main
  判定）；条件位置的 ``cd``（``if cd wt; then …``，bash 先执行条件）仍正常
  跟踪。代价：分支确实执行时的合法落点被过拦（安全方向）。声明边界：
  ``;;``/``esac`` 仅命令位识别（数据词 ``echo ";;"`` 不参与状态机），单行
  case 的 esac 漏识别只会延续降级（过拦方向）。

2026-11-25（EVO-20261125-dd29a9e1，人工批准 2026-11-25 15:47；本机探针实测，
修前/修后对照见 ``tests/unit/test_lane_main_write_guard.py`` 的 EVO-dd29a9e1 分组）：
- **wrapper 载荷扫描豁免 fd 重定向算子**：命令位 wrapper 类词（``timeout``/
  ``env``/``nohup``…，``_CMD_POS_CWD_UNKNOWABLE``）之后用 ``[\\s&;|]`` 扫描引号
  折叠的不透明载荷，但 fd 重定向算子 ``2>&1``（及 ``2>&2``、``&>``、
  「算子+目标词」粘合形 ``&>log``）经 shlex 标点合并后是含 ``&`` 的单 token，
  同样命中——``timeout 20 git rev-parse HEAD 2>&1``、``timeout 25 gh pr view
  123 … 2>&1`` 这类只读命令被判成保守哨兵（回执误报「命令含 git commit
  目标 main」）；``nohup git push origin main 2>&1`` 这类 push 也被报成 commit
  哨兵。现扫描跳过「重定向算子前缀 + 不含段界标点/空白的目标词」token（算子
  不可能携带 git 动词）：其后真实出现的 ``git`` 仍由主循环识别、cwd 未知按
  main 判——拦截面不变，判定回到与不带前缀/重定向时一致；含空白的不透明载荷
  （``sh -c 'cd x && git commit'``）与命令替换仍是哨兵。已知残留（保守方向，
  本批未改）：fd 重定向算子落在**命令位**（``a; 2>&1 git commit``）仍按命令位
  不透明词哨兵处理。
- **拒绝回执三档如实表述**：``check_git_main_write`` 的 commit 拒绝明细区分
  「确定命中写动词（目标已解析为 main）」/「动词已解析但目标仓库不可解析
  （保守按 main）」/「未解析出动词的保守哨兵」；哨兵档给出原因码与触发片段，
  回执另附 ``judgment``/``sentinel_code``/``trigger`` 字段。``reason``/
  ``reason_code``/``operation`` 保持不变（既有消费方与断言零改动）。

无法判定（无 audit_dir / 无法解析分支 / 读账本失败 / 无法证明闲置可回收）→
放行或按 live 计，不把"无法判定"伪造成"无冲突"（fail-open，与命令闸的错误处理
一致：拒绝必须基于已证事实）。

2026-11-25（用户确认的同步规矩）新增第二条规则，**不以他人 live lane 为条件**：
``git update-ref`` 把 main/master 挪到远端跟踪分支上已有的提交，而该分支正被某个
工作树检出 → 拒绝（update-ref 只移指针，被检出的工作树会停在旧树）。解析器把
update-ref 也收进动词，但它不计入 commit/push 命中。见
:func:`check_update_ref_main_move`。
"""
from __future__ import annotations

import json
import logging
import os
import posixpath
import re
import shlex
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, TypedDict

_MAIN_BRANCHES = frozenset({"main", "master"})
_LANE_ACTIVE = frozenset({"open", "active", "verifying", "merging"})
# push 只被"正在收口"的 lane 挡：对方 verifying/merging = 即将改写 main。
_PUSH_CLOSING = frozenset({"verifying", "merging"})
# 失效回收阈值：owner 超过该时长无活动，且可证明无风险（已合并/工作树干净）。
# 这里用模块常量而不是新增 env 读取：直接 os.environ 会打破 runtime env 访问的
# 单向棘轮（tests/unit/test_runtime_env_access_gate.py）；需要运行时可调时由
# config/Settings 统一引入，而不是在 core 里开新口子。
STALE_AFTER_S = 4 * 3600.0
# push 收口截止（EVO-20261109-b1dad92e，人工批准 2026-11-09 21:01）：
# verifying/merging 超过该时长仍未终态 → 不再阻断 push。只豁免 push；commit
# 仍被任意 live lane 挡（共享 worktree 直写会落错分支）。0 或负数=关闭豁免。
CLOSING_BLOCK_MAX_S = 30 * 60.0
# 数字 fd 重定向算子（bash）：`2>` / `2>>` / `2>&1` / `>&2` 等——shlex
# punctuation_chars 会把 `2>/dev/null` 拆成裸数字 `2` + `>` + 路径，
# 需先合并为单 token 再参与段边界判定（review 18c9ecb809a5 P1-1）。
# `&>`/`&>>`（bash 双流重定向）同属此集：不识别会把 `cd wt &>log` 的
# `&>` 误当 cd 第二操作数 → 误判 cd 失败 → 放行真实落点
# （review subagent_cde453f77b91 P1-3）。`>|`/`2>|`（clobber 重定向）
# 同理（review subagent_f8b3178c6f57 P1-3）。
_FD_REDIRECT_RE = re.compile(r"^(?:[0-9]*[<>]{1,2}&?[0-9]*|&(?:>>|>)|[0-9]*>[|]|<{3})$")
# fd 重定向「算子前缀」（EVO-20261125-dd29a9e1）：算子集与 _FD_REDIRECT_RE
# 同形但不锚定结尾——识别「算子 + 目标词」粘合 token（shlex 把 `&>log` 读成
# 单 token）。算子及其目标词是重定向数据（文件名/fd 号），不可能是命令；目标词
# 含段界标点/空白的（引号折叠或转义产物）不在此列，见 _is_fd_redirect_token。
_FD_REDIRECT_PREFIX_RE = re.compile(
    r"^(?:[0-9]*[<>]{1,2}&?[0-9]*|&(?:>>|>)|[0-9]*>[|]|<{3})"
)
# 操作数边界 token 集：cd 落点判定与 git refs 切片共用（含 here-string
# `<<<`，review subagent_02c9e0493bb0 P1-2——`[<>]{1,2}` 匹配不了三个 `<`）；
# `;;` 为 case 分支结束符（cd3f526623bf 轮补充：refs 不再吞 `;;`/`esac`，
# `cd wt;;` 不再被误判为多操作数 cd 失败）。
_TOK_OPERAND_BOUNDARY = ("(", ")", "<", ">", ">>", "<<<", ";;")
# 回执/证据窄通道（审查残余①，2026-11-09 收紧）：`git commit ... -- <paths>`
# 显式列出且全部落在这些前缀下时，不受他人 live lane 阻挡（只追加证据，改不到
# 代码）。原 `docs/` 整树过宽——`docs/ai_rules.md` 这类行为性文档也能借道；
# 现只豁免交付证据路径，其余任何形态按宽判据处理（fail-closed）。
_EVIDENCE_COMMIT_PREFIXES = (
    "docs/governance/receipts/",
    "docs/governance/review-receipts/",
    "docs/verification/",
)

logger = logging.getLogger(__name__)
# git 全局选项里带值、且会影响目标仓库的选项：
# - ``-C`` 会被链式解析成实际目标仓库（见 _chained_cwd）；无法解析按 main 保守处理；
# - ``--git-dir``/``--work-tree`` 会重定向仓库且不做路径语义跟随 → 标记目标仓库
#   不明，调用方按 fail-closed 保守当 main（2026-11-09 P2：由"静默放行"改为保守判定）；
# - ``-c``/``--namespace`` 与目标仓库无关，仅跳过其取值以免误判。
_GIT_VALUE_OPTS = frozenset({"-c", "-C", "--git-dir", "--work-tree", "--namespace"})
# push 的"分离式带值"flag：其值是数据（push option / 路径），不是 remote 或 refspec。
_PUSH_FLAGS_WITH_VALUE = frozenset(
    {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
)


class _Sentinel(NamedTuple):
    """保守哨兵的可观测说明（EVO-20261125-dd29a9e1）。

    ``code``：原因码（文案见 ``_SENTINEL_REASONS``）；``fragment``：触发片段
    （原文限长截断，仅用于拒绝回执——命令文本是调用方自己提交的，回显到
    回执不引入新信息）。
    """

    code: str
    fragment: str


class _Parsed(NamedTuple):
    """``_parse_git_verbs`` 结果：动词列表 + 保守哨兵说明（无哨兵为 None）。"""

    verbs: list[tuple[str, list[str], str | None]]
    sentinel: _Sentinel | None = None  # 无哨兵时可省略（正常解析 ``_Parsed(out)``）


def _sentinel(
    code: str, fragment: str, evidence: list[_Sentinel] | None
) -> list[tuple[str, list[str], str | None]]:
    """保守哨兵：动词形与「目标仓库不明的真实 commit」同形（调用方按 main 判）。"""
    if evidence is not None:
        evidence.append(_Sentinel(code, fragment))
    return [("commit", [], "")]


# 触发片段窗口（回执可读性；不参与判定）。
_SENTINEL_FRAGMENT_MAX = 80
_SENTINEL_FRAGMENT_LEAD = 24


def _sentinel_fragment(text: str, around: str | None = None) -> str:
    """触发片段：折叠空白、限长；给 ``around`` 时以其首次出现处为中心取窗口
    （命令替换跨 token，单报首个 token 会截在空白处）。窗口非自起首时前缀 ``…``。"""
    start = 0
    if around:
        hit = text.find(around)
        if hit > 0:
            start = max(0, hit - _SENTINEL_FRAGMENT_LEAD)
    flat = " ".join(text[start:].split())
    lead = "…" if start > 0 else ""
    room = _SENTINEL_FRAGMENT_MAX - len(lead)
    if len(flat) > room:
        return lead + flat[: room - 1] + "…"
    return lead + flat


# --- R4（2026-12-04 设计 v1.2 §3.4）：拦截面补洞 + 收窄误拦 ---------------------
# R4.2d：shell 解释器——`-c` 载荷无展开标记时递归解析。
_INTERPRETER_C = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash"})
# R4.2e：非 shell 解释器——`-c`/`-e` 载荷只作保守文本信号（不含 git 子串 ≠ 已证明安全，
# 属 §1.3 威胁模型下的声明边界；外层正式执行/Host 权限仍是权威）。
_INTERPRETER_E = frozenset({"python", "python2", "python3", "perl", "ruby", "node"})
# R4.3b：命令词会把参数重新解释为命令的 wrapper/解释器——其参数位上的命令替换
# 不能按"普通参数"放行（`eval "$(printf 'git commit')"` 真会执行结果）。
_REEXEC_CMD_WORDS = _INTERPRETER_C | _INTERPRETER_E | frozenset({
    "eval", "exec", "command", "builtin", "time", "env", "nohup", "nice",
    "timeout", "setsid", "sudo", "doas", "stdbuf", "strace", "xargs",
    "find", "make", "npm", "npx", "yarn", "pnpm", "source", ".",
})
# R4.3c：递归深度 / 总解析预算 / 单个内部文本上限（全部有界；超限 → 哨兵）。
_SUBST_MAX_DEPTH = 3
_SUBST_MAX_BUDGET = 8
_SUBST_MAX_INNER = 4096
# R4.3b（安全收口）：放行替换的**白名单**判据。替换输出要能证明「在本命令串内
# 不会被重新解释为命令」，必须知道**本段命令词与其后全部段的命令词**都是纯数据
# 命令（参数只当数据、无执行子程序的选项）。黑名单式「已知 wrapper 集」证明不了
# 这一点——未列出的 wrapper（watch/parallel/script/tmux/busybox/ssh/docker…）、
# 下游管道消费者（`echo "$(printf 'git commit')" | sh`）、赋值后重新执行
# （`x="$(printf 'git commit')"; eval "$x"`）都会执行替换输出 → 一律哨兵。
# 故意排除：sort(--compress-program)、rg(--pre)、sed(e 旗标)、awk(system)、
# jq、find(-exec)、xargs、env/time/timeout/nice/nohup/sudo、全部解释器、make/npm。
# 跨命令状态（写入文件后再执行）属 §1.3 声明边界，由外层执行闸与受管入口覆盖。
_DATA_ONLY_CMD_WORDS = frozenset({
    "echo", "printf", "cat", "wc", "date", "ls", "head", "tail", "uniq",
    "grep", "cut", "tr", "nl", "basename", "dirname", "realpath", "readlink",
    "stat", "du", "df", "file", "md5", "shasum", "sha256sum", "seq", "sleep",
    "true", "false", "test", "[", "tee", "column", "paste", "expand", "fold",
    "rev", "strings", "diff", "cmp", "comm", "join",
})


def _basename_word(tok: str) -> str:
    """词的 basename（无 ``/`` 时即自身）。"""
    return tok.rsplit("/", 1)[-1] if "/" in tok else tok


def _is_git_command_word(tok: str) -> bool:
    """R4.2a：git 命令词按 basename 识别。

    ``git``/``/usr/bin/git``/``./git``/``../bin/git`` 等价；basename 非 ``git``
    的词（``git-lfs``/``mygit``/``/opt/git-lfs``）不得误命中。
    """
    return _basename_word(tok) == "git"


def _is_unresolvable_command_word(tok: str) -> bool:
    """R4.2b：命令位展开词——真实命令名不可静态解析 → 保守哨兵。

    引号已在 shlex 层剥离，"原引号形态"不可见 → 保守按"含标记即哨兵"。
    """
    return tok.startswith(("$", "`")) or any(m in tok for m in _SUBST_MARKS)


def _extract_subst(text: str, start: int, marker: str) -> tuple[str, int] | None:
    """从 ``start`` 提取替换内部文本与结束偏移；无法配对返回 None。"""
    if marker == "`":
        end = text.find("`", start + 1)
        if end < 0:
            return None
        return text[start + 1 : end], end + 1
    depth = 0
    quote: str | None = None
    n = len(text)
    i = start + len(marker) - 1  # 指向开括号
    while i < n:
        ch = text[i]
        if quote is None and ch == "\\" and i + 1 < n:
            i += 2
            continue
        if quote is None and ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if quote is not None and ch == quote:
            quote = None
            i += 1
            continue
        if quote is None:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return text[start + len(marker) : i], i + 1
        i += 1
    return None


class _SubstOccurrence(TypedDict):
    """R4.3a 替换出现记录：字段与 :func:`_scan_substitutions` 构造的字面量一一对应。

    C14（Pyright ``reportArgumentType``）：消费侧 ``int(occ["start"])`` /
    ``int(occ["seg"])`` 在原 ``dict[str, object]`` 标注下被判为 object→int 不可赋值。
    本类型只**如实**描述生产侧已构造的字段类型（``start``/``end``/``seg`` 为扫描
    偏移 int，``marker``/``inner`` 为 str，``balanced``/``at_cmd_pos``/``in_reexec``
    为 bool），不改变任何运行时结构、判定顺序或失败方向——无法配对仍
    ``balanced=False`` → 哨兵 fail-closed。
    """

    marker: str
    start: int
    end: int
    inner: str
    balanced: bool
    at_cmd_pos: bool
    in_reexec: bool
    seg: int


def _scan_substitutions(
    text: str,
) -> tuple[list[_SubstOccurrence], list[dict[str, object]]]:
    """R4.3a：文本级扫描替换出现位置及其语法上下文。

    返回 ``(替换出现列表, 段列表)``。每项出现含 ``marker``/``start``/``end``/
    ``inner``/``balanced``/``at_cmd_pos``（所在词起于命令位且非赋值词）/
    ``in_reexec``（本段命令词会把参数重新解释为命令）/``seg``（所在段序号）。
    段列表每项含 ``cmd_word``（本段命令位上首个非赋值、非透明前缀词；纯赋值段
    为 None）与 ``unsafe``（本段命令位出现 wrapper/解释器词）。引号内（含单引号）
    一律按"会执行"保守处理；无法配对 → ``balanced=False``（调用方按哨兵处理，
    fail-closed）。
    """
    occ: list[_SubstOccurrence] = []
    segments: list[dict[str, object]] = [{"cmd_word": None, "unsafe": False}]
    n = len(text)
    i = 0
    quote: str | None = None
    cmd_pos = True
    seg_reexec = False
    redirect_next = False
    in_comment = False
    in_word = False
    word_at_cmd_pos = False
    word_prefix = ""

    def _flush_word() -> None:
        nonlocal cmd_pos, seg_reexec, redirect_next, in_word, word_prefix
        in_word = False
        if redirect_next:
            redirect_next = False  # 重定向数据词：不改变命令位/段状态
            word_prefix = ""
            return
        if word_at_cmd_pos:
            seg = segments[-1]
            if _ASSIGN_WORD_RE.match(word_prefix):
                pass  # 命令位赋值词透明：命令位保持
            elif _basename_word(word_prefix) in _REEXEC_CMD_WORDS:
                seg_reexec = True  # wrapper/解释器：后续参数可能被重新解释为命令
                seg["unsafe"] = True
            elif word_prefix in _CMD_POS_TRANSPARENT:
                if word_prefix in ("for", "select"):
                    # 循环头：其后是变量名与数据词列表（`for f in $(git ls-files)`），
                    # 本身不执行替换输出；循环体在下游段，另受同一判据约束。
                    seg["loop_header"] = True
            else:
                if seg["cmd_word"] is None:
                    seg["cmd_word"] = word_prefix
                cmd_pos = False
        word_prefix = ""

    while i < n:
        ch = text[i]
        if in_comment:
            if ch == "\n":
                in_comment = False
                cmd_pos, seg_reexec, redirect_next = True, False, False
                segments.append({"cmd_word": None, "unsafe": False})
            i += 1
            continue
        if quote != "'" and ch == "\\" and i + 1 < n:
            if not in_word:
                in_word, word_at_cmd_pos, word_prefix = True, (cmd_pos and not redirect_next), ""
            word_prefix += text[i : i + 2]
            i += 2
            continue
        if quote is None and ch in ("'", '"'):
            if not in_word:
                in_word, word_at_cmd_pos, word_prefix = True, (cmd_pos and not redirect_next), ""
            quote = ch
            i += 1
            continue
        if quote is not None and ch == quote:
            quote = None
            i += 1
            continue
        marker = next((m for m in _SUBST_MARKS if text.startswith(m, i)), None)
        if marker is not None:
            if not in_word:
                in_word, word_at_cmd_pos, word_prefix = True, (cmd_pos and not redirect_next), ""
            extracted = _extract_subst(text, i, marker)
            if extracted is None:
                occ.append({
                    "marker": marker, "start": i, "end": n, "inner": "",
                    "balanced": False,
                    "at_cmd_pos": word_at_cmd_pos and not _ASSIGN_WORD_RE.match(word_prefix),
                    "in_reexec": seg_reexec,
                    "seg": len(segments) - 1,
                })
                break  # 无法配对：其后文本不可解析
            inner, end = extracted
            occ.append({
                "marker": marker, "start": i, "end": end, "inner": inner,
                "balanced": True,
                "at_cmd_pos": word_at_cmd_pos and not _ASSIGN_WORD_RE.match(word_prefix),
                "in_reexec": seg_reexec,
                "seg": len(segments) - 1,
            })
            word_prefix += text[i:end]
            i = end
            continue
        if quote is None:
            if ch == "#" and not in_word:
                in_comment = True
                i += 1
                continue
            if ch in " \t\n":
                if in_word:
                    _flush_word()
                if ch == "\n":
                    cmd_pos, seg_reexec, redirect_next = True, False, False
                    segments.append({"cmd_word": None, "unsafe": False})
                i += 1
                continue
            if ch in ";&|()<>{}":
                if in_word:
                    _flush_word()
                three, two = text[i : i + 3], text[i : i + 2]
                if three == "<<<":
                    i += 3
                    redirect_next = True
                    continue
                if two in ("&&", "||", "|&", ";;"):
                    i += 2
                    cmd_pos, seg_reexec, redirect_next = True, False, False
                    segments.append({"cmd_word": None, "unsafe": False})
                    continue
                if two in (">>", "&>", "&>>", ">&", "<&", "<>"):
                    i += 2
                    redirect_next = True
                    continue
                if ch in "<>":
                    i += 1
                    redirect_next = True
                    continue
                i += 1
                cmd_pos, seg_reexec, redirect_next = True, False, False
                segments.append({"cmd_word": None, "unsafe": False})
                continue
        if not in_word:
            in_word, word_at_cmd_pos, word_prefix = True, (cmd_pos and not redirect_next), ""
        word_prefix += ch
        i += 1
    if in_word:
        # 末尾词必须落账：否则末段命令词（如 `… | sh` 的 sh）被漏记成"无命令词"，
        # 等价于按纯数据段放行 → fail-open。实测负例 t4-pipe-sh 即此缺陷。
        _flush_word()
    return occ, segments


def _segment_is_data_only(seg: dict[str, object]) -> bool:
    """段是否「纯数据」：命令位无 wrapper/解释器词，且命令词在白名单内。

    纯赋值段（无命令词）视为数据：其值要被执行必须由后续段重新解释，而后续段
    同样受本判据约束（下游段命令词也必须是纯数据命令）。
    """
    if seg.get("unsafe"):
        return False
    if seg.get("loop_header"):
        return True
    cmd_word = seg.get("cmd_word")
    return cmd_word is None or _basename_word(str(cmd_word)) in _DATA_ONLY_CMD_WORDS


def _analyze_substitutions(
    text: str,
    sentinel_out: list[_Sentinel] | None,
    *,
    depth: int,
    budget: list[int],
) -> tuple[str, list[tuple[str, list[str], str | None]]]:
    """R4.3b/c/d：逐个替换出现判定放行 / 递归 / 哨兵。

    返回 ``(verdict, verbs)``，verdict ∈ ``{"clean","verbs","sentinel"}``；
    ``sentinel`` 时原因已写入 ``sentinel_out``（调用方直接返回哨兵动词形）。
    放行判据（全部满足才不产生哨兵）：非命令位、非重新解释段、配对完整、
    **本段与其后全部段的命令词都是纯数据命令**（替换输出不可能在本命令串内被
    重新解释为命令）、内部文本按同一解析器完整判定为无受保护写操作且无未知
    动态命令/不可解析结构。
    """
    if depth > _SUBST_MAX_DEPTH:
        return "sentinel", _sentinel(
            "subst_recursion_budget_exceeded", _sentinel_fragment(text), sentinel_out
        )
    verbs: list[tuple[str, list[str], str | None]] = []
    occurrences, segments = _scan_substitutions(text)
    for occ in occurrences:
        marker = str(occ["marker"])
        around = text[int(occ["start"]) : int(occ["start"]) + len(marker)]
        if not occ["balanced"]:
            return "sentinel", _sentinel(
                "unparsable_substitution", _sentinel_fragment(text, around=around), sentinel_out
            )
        if occ["at_cmd_pos"]:
            # R4.2b/c：命令位置或可能重新解释为命令名的粘合替换 → 哨兵
            return "sentinel", _sentinel(
                "dynamic_command_word", _sentinel_fragment(text, around=around), sentinel_out
            )
        if occ["in_reexec"]:
            # R4.3b：wrapper/解释器段内参数位替换可能被重新当作命令执行
            return "sentinel", _sentinel(
                "subst_in_reexec_wrapper", _sentinel_fragment(text, around=around), sentinel_out
            )
        if marker in ("<(", ">("):
            # 进程替换保持保守哨兵（既有回归钉住；fd/子壳语义不在本批收窄范围）
            return "sentinel", _sentinel(
                "command_substitution", _sentinel_fragment(text, around=around), sentinel_out
            )
        seg_index = int(occ["seg"])
        if not all(_segment_is_data_only(s) for s in segments[seg_index:]):
            # R4.3b（安全收口）：本段或下游段命令词不是纯数据命令 → 替换输出可能
            # 在本命令串内被重新解释为命令（未列出的 wrapper、`… | sh`、
            # `x=$(…)` 之后的 `eval $x`）→ 保守哨兵，不靠黑名单证明安全。
            return "sentinel", _sentinel(
                "subst_output_may_be_reexecuted",
                _sentinel_fragment(text, around=around),
                sentinel_out,
            )
        inner = str(occ["inner"])
        if len(inner) > _SUBST_MAX_INNER or budget[0] <= 0:
            return "sentinel", _sentinel(
                "subst_recursion_budget_exceeded", _sentinel_fragment(text, around=around), sentinel_out
            )
        budget[0] -= 1
        try:
            sub_evidence: list[_Sentinel] = []
            sub_verbs = _git_verbs(
                inner,
                "",
                _sentinel_out=sub_evidence,
                _subst_depth=depth + 1,
                _subst_budget=budget,
            )
        except Exception:  # noqa: BLE001 — 递归异常一律哨兵，不得吞掉后放行
            return "sentinel", _sentinel(
                "subst_recursion_error", _sentinel_fragment(text, around=around), sentinel_out
            )
        if sub_evidence:
            if sentinel_out is not None:
                sentinel_out.extend(sub_evidence)
            return "sentinel", [("commit", [], "")]
        verbs.extend(sub_verbs)
    return ("verbs" if verbs else "clean"), verbs


def _interpreter_payload(
    tokens: list[str], start: int, base: str
) -> tuple[int, str] | None:
    """R4.2d/e：解释器词之后取 ``-c``/``-e`` 载荷。

    返回 ``(载荷 token 索引, 载荷文本)``；非 ``-c``/``-e`` 形态返回 None
    （``bash script.sh``/``sh < script``/``bash -s`` 属声明边界，不拦）。
    """
    shell = base in _INTERPRETER_C
    j = start
    while j < len(tokens):
        tok = tokens[j]
        if tok in _SEG_PERSIST or tok in _SEG_SUBSHELL or tok in ("(", ")"):
            return None
        if _FD_REDIRECT_RE.match(tok):
            return None
        if tok.startswith("--"):
            j += 1
            continue
        if tok.startswith("-") and len(tok) > 1:
            letters = tok[1:]
            hit = ("c" in letters) if shell else ("c" in letters or "e" in letters)
            if hit:
                return (j + 1, tokens[j + 1]) if j + 1 < len(tokens) else None
            j += 1
            continue
        return None  # 非旗标词：不是 -c/-e 载荷形态
    return None


def _parse_git_verbs(command: str, workdir: str | None = None) -> _Parsed:
    """Collect diagnostic evidence without changing the legacy verb projection."""
    evidence: list[_Sentinel] = []
    verbs = _git_verbs(command, workdir, _sentinel_out=evidence)
    return _Parsed(verbs, evidence[0] if evidence else None)


def _git_verbs(
    command: str,
    workdir: str | None = None,
    *,
    _sentinel_out: list[_Sentinel] | None = None,
    _subst_depth: int = 0,
    _subst_budget: list[int] | None = None,
) -> list[tuple[str, list[str], str | None]]:
    """Extract commit/push/update-ref verbs; opaque input remains a conservative sentinel.

    Optional per-call diagnostic sink is used only by _parse_git_verbs; the legacy
    list result and all existing callers remain unchanged. Cwd resolution is conservative.
    """
    try:
        from llm_loop.core.command_scope_guard import _strip_heredocs

        stripped, _reason = _strip_heredocs(_strip_here_strings(command))
        if not stripped.strip():
            # 剥离后为空（如引号未闭合被判"跨行延续到命令末尾"）：命令的真实
            # 执行形态不可解析（bash 对未闭合引号是语法错误、不执行任何命令）
            # → 保守哨兵，不盲放行（ecc9877d2e93 P2-3 真实机制）。
            return _sentinel("unparsable_command", _sentinel_fragment(command), _sentinel_out)
        text = stripped
    except Exception:  # noqa: BLE001 — 剥离失败不阻断（按原串保守解析）
        text = command
    try:
        # 逻辑行拆分（review subagent_cde453f77b91 P1-1）：shlex 把 \n 当空白，
        # 段边界只剩 &&/;——`cd a\ncd b && git commit` 的第二个 cd 逃过段首判定
        # （还被读成第一个 cd 的第二操作数→误判 cd 失败→放行真实落点）。
        # 按引号感知拆逻辑行（引号内换行是数据；`\<newline>` 是 bash 续行），
        # 行间补 ";" 段边界；每行独立 lex 同时让 # 注释止于行尾（bash 语义，
        # 旧实现单次 lex 会把后续行整体吞进注释）。
        tokens: list[str] = []
        _adjacent: set[int] = set()  # 与后一 token 在原文紧邻的索引（review a37f665fb944 P1-2）
        for _li, _line in enumerate(_split_logical_lines(text)):
            if _has_unquoted_midword_hash(_line):
                # 词中未加引号 #（review subagent_89ba9fb91a5f P2-1 实测升级）：
                # shlex 截断整行余部致 git 动词对判定不可见（fail-open）→
                # 保守哨兵，与词法失败同级。
                return _sentinel("midword_hash", _sentinel_fragment(_line), _sentinel_out)
            if _li and tokens:
                tokens.append(";")
            _tok_start = len(tokens)
            _lex = shlex.shlex(_line, posix=True, punctuation_chars=True)
            _lex.commenters = "#"  # 词首 # 起注释（行内）；词中 # 截断为已知偏差（见 _resolve_shell_cd）
            _lex.whitespace_split = True
            tokens.extend(_lex)
            # 邻接感知对齐（P1-2）：shlex 丢弃空白邻接信息，而 bash 里 ``2 >f``
            # 的 ``2`` 是参数、``2>f`` 才是 fd 重定向 → 逐 token 贪心 find 对齐
            # 行内原文（token 序与原文一致，find 只会提前命中、错判方向均保守），
            # span 相接才算紧邻合并候选。
            _spans: list[int] = []
            _p = 0
            for _t in tokens[_tok_start:]:
                if _t:
                    _j = _line.find(_t, _p)
                    if _j >= 0:
                        _spans.append(_j)
                        _p = _j + len(_t)
                        continue
                _spans.append(-1)
            for _k in range(len(_spans) - 1):
                if (
                    _spans[_k] >= 0
                    and _spans[_k + 1] == _spans[_k] + len(tokens[_tok_start + _k])
                ):
                    _adjacent.add(_tok_start + _k)
    except ValueError:
        # 词法失败（引号不配对等，bash 语法错误本就不执行任何命令）→ 保守哨兵：
        # 按 "" 目标上的 commit 判定（调用方当 main），不盲放行（ecc9877d2e93 P2-3）。
        return _sentinel("lexer_error", _sentinel_fragment(command), _sentinel_out)
    # 数字 fd 重定向合并（18c9ecb809a5 P1-1）：`2>/dev/null` → ["2", ">", "/dev/null"]
    # → ["2>", "/dev/null"]，段边界判定不再把裸数字误当操作数。
    merged: list[str] = []
    _mk = 0
    while _mk < len(tokens):
        _tok = tokens[_mk]
        if (
            _tok.isdigit()
            and _mk + 1 < len(tokens)
            and _FD_REDIRECT_RE.match(tokens[_mk + 1] or "")
            and _mk in _adjacent  # ``2 >f``（有空格）里 2 是参数，不合并（P1-2）
        ):
            _merged_tok = _tok + tokens[_mk + 1]
            _after = tokens[_mk + 2] if _mk + 2 < len(tokens) else ""
            if _merged_tok.endswith("&") and _after.isdigit():
                # `2>&` + `1`：shlex 把 `2>&1` 拆成三段，裸数字 `1` 若漏成游离
                # token 会干扰段内判定/审计切片 → 并回单 token（P2-2）。
                merged.append(_merged_tok + _after)
                _mk += 3
            else:
                merged.append(_merged_tok)
                _mk += 2
            continue
        if (
            _tok
            and _FD_REDIRECT_RE.match(_tok)
            and _tok.endswith("&")
            and _mk + 1 < len(tokens)
            and tokens[_mk + 1].isdigit()
            and _mk in _adjacent  # ``>& 2``（有空格）里 2 是命令参数，不合并（P1-2）
        ):
            # `>&` + `2` 等未带前置数字的 fd 复制形 → 同样并回单 token。
            merged.append(_tok + tokens[_mk + 1])
            _mk += 2
            continue
        merged.append(_tok)
        _mk += 1
    tokens = merged
    # 括号-标点合并拆分（review subagent_8d393977e0ec P0-1 复检发现）：
    # punctuation_chars 把 `)` 与相邻标点并成 `');'`（同 `2>&1` 合并机制），
    # 裸 `)` 子壳分支失配 → 栈不弹 → 后续 git 误归属子壳内 cwd（fail-open，
    # `( cd feat; : ); git commit` 实证）。首括号纯标点 token 拆出 `(`/`)`
    # 保留栈语义，其余复合（`;;`/`&&` 等）原样保留不破坏既有分支。
    # 排除仅 `()` 本身（数据词引号折叠的空括号对不是子壳边界）与单字符
    # `(`/`)`（len==1 拆分会产生空 token 前缀，吃掉段首 seg_start——六测
    # 回归实证）；其余首括号纯标点合并（`');'` 等多字符形）照拆。
    if any(_tok and _tok[0] in "()" and len(_tok) > 1 and _tok != "()" and all(_c in "(){};&|<>" for _c in _tok) for _tok in tokens):
        _expanded: list[str] = []
        for _tok in tokens:
            if _tok and _tok[0] in "()" and len(_tok) > 1 and _tok != "()" and all(_c in "(){};&|<>" for _c in _tok):
                _expanded.append(_tok[0])
                _expanded.append(_tok[1:])
            else:
                _expanded.append(_tok)
        tokens = _expanded
    # 引号内命令替换（18c9ecb809a5 P1-3）：`"$( … git … )"` / 反引号整串单
    # token，内部 git 动词不可见而 bash 会真实执行 → 保守哨兵（当 main 判定）。
    # 进程替换（review subagent_c50061b2c402 P0-1）：`<(`/`>(`（含 `2>(` fd 形）
    # 的子 shell 会真实执行且内部 cd/git 对判定不可见 → 同入哨兵（保守当 main）。
    # R4.3（2026-12-04 设计 v1.2）：替换检测改为**文本级** + 位置/执行能力判据 +
    # 有界递归。原实现逐 token 找标记（N1 形态依赖）：引号内的只读 `$(` 被误拦
    # （`echo "lines=$(wc -l < file)"`），跨 token 的替换又可能漏检。
    _budget = _subst_budget if _subst_budget is not None else [_SUBST_MAX_BUDGET]
    _verdict, _extra_verbs = _analyze_substitutions(
        text, _sentinel_out, depth=_subst_depth, budget=_budget
    )
    if _verdict == "sentinel":
        return [("commit", [], "")]
    out: list[tuple[str, list[str], str | None]] = list(_extra_verbs)
    # EVO-20261119-0fa86cab：shell 层 ``cd`` 链跟踪。None=未见 cd（沿用 workdir
    # 参数判定，行为与历史一致）；""=不可解析/子壳语义（调用方保守当 main）。
    shell_cwd: str | None = workdir
    # 括号子壳栈（review subagent_a645e424028c P0-2 修复）：``(`` 继承父壳视图
    # 入栈、子壳内 ``cd`` 正常跟踪（精确建模，不再逃过判定）、``)`` 弹栈还原；
    # 不配对 ``)`` → 弹空栈置未知（保守）。``$( )`` 命令替换中的命令同被跟踪。
    stack: list[str | None] = []
    # 条件体跟踪（review subagent_cd3f526623bf P1-1）：cd 位于 then/do 分支体、
    # case 分支或函数体内时可能永不执行（分支未选中/case 只跑一支/函数仅定义），
    # 按词法位置归属 cd 落点是 fail-open → 命中即置未知哨兵（""，当 main 判定）。
    _cond_body_depth = 0
    _case_depth = 0
    _case_subject_pending = False
    _func_pending = False
    _func_body_depth = 0
    seg_start = True
    i = 0
    while i < len(tokens):
        _prev_tok = tokens[i - 1] if i else ""
        # R4.2b 豁免：`case <主体> in` 的主体词是数据不是命令名（`case $x in …`
        # 不得因主体以 `$` 开头而落哨兵）。只豁免紧跟 `case` 的这一个词。
        _skip_dyn_cmd = _case_subject_pending
        _case_subject_pending = False
        if tokens[i] in _SEG_PERSIST:
            seg_start = True
            i += 1
            continue
        if tokens[i] in _SEG_SUBSHELL:
            # | & || ：子壳/异步/左臂成败不定，cd 语义不可靠 → 置未知（fail-closed）。
            seg_start = True
            shell_cwd = ""
            i += 1
            continue
        if tokens[i] == "(":
            if _case_depth > 0:
                # case 模式可选 `(`（`case $x in (a) …` 合法 bash，review
                # subagent_8d393977e0ec P0-1）：非子壳开口——push 会造成栈失衡
                # （pattern `)` 被 case 门控不弹 → 真子壳闭合 `)` 弹到过期条目
                # 恢复 stale cwd）。case 体内 cd 已被条件体哨兵降级，不 push
                # 与 `)` 的 case 门控自洽保守。
                seg_start = True
                i += 1
                continue
            stack.append(shell_cwd)
            _func_pending = False  # `f() ( … )` 子壳体形态：后续 `{` 不再是函数体开口
            seg_start = True
            i += 1
            continue
        if tokens[i] == ")":
            if _case_depth > 0:
                # case 模式分隔符 `a)`（review subagent_a37f665fb944 P1-1）：
                # 非子壳闭合——无条件弹栈会把开放子壳内的 cwd 恢复成过期父值
                # （连 sticky unknown 一并被覆写）→ 只作段分隔，栈/cwd 原样保持。
                seg_start = True
                i += 1
                continue
            shell_cwd = stack.pop() if stack else ""
            if _prev_tok == "(":
                # `name()` 空参数括号 = 函数定义声明（bash 语法中空 () 仅此一用；
                # 非空 () 在上面分支已消费）——其后 `{` 开函数体
                # （review subagent_cd3f526623bf P1-1）。
                _func_pending = True
            seg_start = True
            i += 1
            continue
        if tokens[i] == ";;":
            # case 分支结束符：其后 esac/下一分支模式词按命令位继续。与其余
            # 保留字一致仅在命令位识别（数据词 `echo ";;"` 不参与状态机——
            # 误识别会把后续词提为命令位，属 fail-open 方向）。
            seg_start = True
            i += 1
            continue
        if seg_start and tokens[i] in _COND_KEYWORDS:
            # 条件体状态机（review subagent_cd3f526623bf P1-1）：then/do 进入
            # 分支体；elif/fi/done 关闭；case/esac 成对计数（case 内任意位置
            # 的 cd 一律降级——哪支会执行静态不可知）；function 声明（配合
            # `name()` 括号检测）后 `{` 开函数体。
            if tokens[i] in ("then", "do"):
                _cond_body_depth += 1
            elif tokens[i] in ("elif", "fi", "done"):
                _cond_body_depth = max(0, _cond_body_depth - 1)
            elif tokens[i] == "case":
                _case_depth += 1
                _case_subject_pending = True  # 紧跟的词是 case 主体（数据），非命令名
            elif tokens[i] == "esac":
                _case_depth = max(0, _case_depth - 1)
            else:  # function
                _func_pending = True
            seg_start = True
            i += 1
            continue
        if seg_start and tokens[i] == "()":
            # `name()` 粘写形（punctuation_chars 把 () 并为单 token）：bash 中
            # 空参数括号仅函数定义一用 → 其后 `{` 开函数体
            # （review subagent_cd3f526623bf P1-1）。间隔写法 `f ()` 由上面
            # `)` 分支的 prev_tok 检测覆盖。seg_start 门控（review
            # subagent_89ba9fb91a5f P2-2）：数据词 `echo '()'` 不得 arm
            # 函数体模式误降级后续顶层花括号组。
            _func_pending = True
            seg_start = True
            i += 1
            continue
        if tokens[i] == "{" and (
            _func_pending or (seg_start and _func_body_depth > 0)
        ):
            # 函数体开口不受 seg_start 门控（`function f {` 的 `{` 前是函数名
            # 数据词）；体内嵌套花括号仍要求命令位。非函数语境的 `{` 落回
            # 透明分支——那里还承担前缀旗标校验（`{ -x …` → 保守），绕过会
            # 丢簿记（review subagent_6c60321fd479 P1-1 回归）。
            if _func_pending:
                _func_pending = False
                _func_body_depth = 1
            else:
                _func_body_depth += 1
            seg_start = True
            i += 1
            continue
        if seg_start and tokens[i] == "}" and _func_body_depth > 0:
            _func_body_depth -= 1
            seg_start = True
            i += 1
            continue
        if seg_start and tokens[i] in _CMD_POS_TRANSPARENT:
            # 命令位透明前缀（builtin/command/time/!/{/} + shell 复合关键字）：
            # bash 仍执行后续命令且 cd 语义不变（`! cd wt`/`time cd wt` 照常改
            # cwd，必须跟踪；`{ cd wt; }` 花括号组在当前 shell 执行、cwd 持续
            # 生效）→ 跳过、命令位保持（review subagent_cde453f77b91 P1-2、
            # subagent_3eab63eb5e61 P1-1）。
            _prefix = tokens[i]
            i += 1
            _conservative = False
            while (
                i < len(tokens)
                and tokens[i].startswith("-")
                and len(tokens[i]) > 1
            ):
                if tokens[i] in _TRANSPARENT_PREFIX_FLAGS.get(_prefix, set()):
                    # 前缀接受的旗标（time -p / command -p）：透明跳过
                    # （review subagent_f8b3178c6f57 P1-1）。
                    i += 1
                else:
                    # 未被接受的旗标形 token（review subagent_6c60321fd479
                    # P1-1）：bash 中前缀调用失败或该词是命令名——cd 链
                    # 不可信 → 保守置未知（fail-closed），命令位终结。
                    shell_cwd = ""
                    seg_start = False
                    _conservative = True
                    break
            if _conservative:
                continue
            continue
        if seg_start and tokens[i] in _CMD_POS_CWD_UNKNOWABLE:
            # eval/pushd/popd/source/.：可能改 cwd 且参数不可静态解析 → 置未知
            # （P2-1 fail-closed；其后词不再是命令位，避免把参数误当命令）。
            # 若其载荷（同段内后续 token）含不透明词（引号折叠的空白/段界
            # 标点，如 eval "cd wt && git commit"），可能携带隐藏 git 动词 →
            # 升级为保守哨兵（审查 subagent_3eab63eb5e61 P2-2）。
            # fd 重定向算子的豁免与不透明载荷判定见 _wrapper_opaque
            # （EVO-20261125-dd29a9e1）；触发片段带上 wrapper 词，便于回执定位。
            _opaque = _wrapper_opaque(tokens, i + 1)
            if _opaque is not None:
                return _sentinel(
                    "opaque_word_after_wrapper",
                    _sentinel_fragment(f"{tokens[i]} … {_opaque}"),
                    _sentinel_out,
                )
            seg_start = False
            shell_cwd = ""
            i += 1
            continue
        if seg_start and _ASSIGN_WORD_RE.match(tokens[i]):
            # 命令位赋值词 `X=1 cd wt`：bash/dash 都执行后续命令、cd 语义不变
            # → 透明跳过、命令位保持（review subagent_cde453f77b91 P1-2；
            # `1=2` 这类非法赋值名不匹配正则，按普通词处理）。
            i += 1
            continue
        if seg_start and not _skip_dyn_cmd and _is_unresolvable_command_word(tokens[i]):
            # R4.2b（2026-12-04 设计 v1.2）：命令位展开词（`$GIT`/`${GIT}`/
            # `$(printf g)it`）——真实命令名不可静态解析 → 保守哨兵（当 main 上的
            # commit 判定）。必须排在赋值词分支之后：`x=$(…)` 是赋值不是命令名。
            return _sentinel(
                "dynamic_command_word", _sentinel_fragment(tokens[i]), _sentinel_out
            )
        if seg_start and _OPAQUE_CMDPOS_RE.search(tokens[i]):
            # 命令位不透明词（审查 subagent_3eab63eb5e61 P2-2）：含空白/段界
            # 标点的单 token（引号折叠产物，如 eval "cd wt && git commit"）
            # 可能携带隐藏 git 动词 → 保守哨兵（当 main 上的 commit 判定）。
            return _sentinel("opaque_command_word", _sentinel_fragment(tokens[i]), _sentinel_out)
        if (
            _basename_word(tokens[i]) in _INTERPRETER_C
            or _basename_word(tokens[i]) in _INTERPRETER_E
        ):
            # R4.2d/e（2026-12-04 设计 v1.2）：解释器 `-c`/`-e` 载荷。**位置无关**：
            # `busybox sh -c …` / `env sh -c …` / `xargs sh -c …` 等前缀形态下解释器
            # 词不在命令位，仅命令位检测会被前缀绕过；数据位置出现 `sh -c <载荷>`
            # 属极少见误拦，方向为保守拒绝。
            _ibase = _basename_word(tokens[i])
            if _ibase in _INTERPRETER_C or _ibase in _INTERPRETER_E:
                _hit = _interpreter_payload(tokens, i + 1, _ibase)
                if _hit is not None:
                    _pidx, _payload = _hit
                    _frag = tokens[i] + " … " + _payload
                    if "$" in _payload or any(m in _payload for m in _SUBST_MARKS):
                        # 载荷含展开标记 → 不可静态解析 → 哨兵
                        return _sentinel(
                            "interpreter_payload_unresolvable", _sentinel_fragment(_frag), _sentinel_out
                        )
                    if _ibase in _INTERPRETER_C:
                        # shell 载荷无展开 → 递归解析（cwd 未知按保守 main，深度/预算有界）
                        _sub_ev: list[_Sentinel] = []
                        try:
                            _sub_verbs = _git_verbs(
                                _payload,
                                "",
                                _sentinel_out=_sub_ev,
                                _subst_depth=_subst_depth + 1,
                                _subst_budget=_budget,
                            )
                        except Exception:  # noqa: BLE001 — 递归异常一律哨兵
                            return _sentinel(
                                "subst_recursion_error", _sentinel_fragment(_frag), _sentinel_out
                            )
                        if _sub_ev:
                            if _sentinel_out is not None:
                                _sentinel_out.extend(_sub_ev)
                            return [("commit", [], "")]
                        out.extend(_sub_verbs)
                    else:
                        # 非 shell 解释器：只作保守拦截信号，不把"无 git 子串"当安全证明
                        _bare = _payload.translate({ord(_c): None for _c in "'\"\\`"})
                        if "git" in _bare:
                            return _sentinel(
                                "interpreter_payload_mentions_git",
                                _sentinel_fragment(_frag),
                                _sentinel_out,
                            )
                    seg_start = False
                    i = _pidx + 1
                    continue
        if seg_start and tokens[i] == "cd":
            # bash cd 选项处理（review subagent_f8b3178c6f57 P1-2、
            # subagent_02c9e0493bb0 P1-1、subagent_36174c1824ec P1-1）：
            # 有效性白名单只含跨 bash 版本确定的 `-P`/`-L`（3.2+ 与 5.x 一致，
            # 本机 3.2 实证 [-L|-P]）；
            # 其余选项形（-e/-@/-q/-Pe 组合…）有效性随 bash 版本变化——
            # 5.x 执行、3.2 报错，静态无法裁决，且两种现实下任何单一静态
            # 落点都单向 fail-open（跟踪→workdir=main 场景；不跟踪→
            # workdir=lane 场景）→ 唯一一致安全解是哨兵（当 main 判定）。
            # `--` 之后第一个词是字面目标（目录名可以叫 `-P`）。
            _opt = i + 1
            while _opt < len(tokens) and tokens[_opt] in ("-P", "-L"):
                _opt += 1
            if _opt < len(tokens) and tokens[_opt] == "--":
                _opt += 1
                nxt = tokens[_opt] if _opt < len(tokens) else ""
                extra = tokens[_opt + 1] if _opt + 1 < len(tokens) else ""
                seg_start = False
            elif (
                _opt < len(tokens)
                and tokens[_opt].startswith("-")
                and len(tokens[_opt]) > 1
            ):
                # 有效性不明的选项形：cd 语义不可静态裁决 → 保守哨兵
                return _sentinel("unknown_cd_option", _sentinel_fragment(tokens[_opt]), _sentinel_out)
            else:
                nxt = tokens[_opt] if _opt < len(tokens) else ""
                extra = tokens[_opt + 1] if _opt + 1 < len(tokens) else ""
                seg_start = False
            if (
                not nxt
                or nxt in _SEG_PERSIST
                or nxt in _SEG_SUBSHELL
                or nxt in _TOK_OPERAND_BOUNDARY
                or _FD_REDIRECT_RE.match(nxt)
            ):
                # cd 无参数（bash: cd → HOME，cwd 未知）或后随边界/重定向 → 保守
                # （review 18c9ecb809a5 P1-2：先判无参/边界，再判多操作数）。
                shell_cwd = ""
                i = _opt
                continue
            if (
                extra
                and extra not in _SEG_PERSIST
                and extra not in _SEG_SUBSHELL
                and extra not in _TOK_OPERAND_BOUNDARY
                and not _FD_REDIRECT_RE.match(extra)
            ):
                # bash: cd 多操作数 → "too many arguments"，cwd 不变
                # （review subagent_4289cf3401e0 P1-1：按成功 cd 跟踪是 fail-open）。
                i = _opt + 1
                continue
            if _cond_body_depth > 0 or _case_depth > 0 or _func_body_depth > 0:
                # cd 位于条件分支体/case 分支/函数体（review
                # subagent_cd3f526623bf P1-1）：可能不执行（分支未选中、
                # case 只跑一支、函数仅定义）——按词法归属落点是 fail-open
                # （`if false; then cd wt; fi && git commit` 原本按 workdir
                # 拦截，会被放行）→ 唯一一致安全解是未知哨兵（当 main 判定）。
                # 代价：分支确实执行时的合法落点被过拦（安全方向）。
                shell_cwd = ""
                i = _opt + 1
                continue
            shell_cwd = _resolve_shell_cd(shell_cwd, nxt, workdir)
            i = _opt + 1
            continue
        seg_start = False
        if not _is_git_command_word(tokens[i]):
            # R4.2a（2026-12-04 设计 v1.2）：git 命令词按 basename 识别
            # （`/usr/bin/git`/`./git`/`../bin/git` 与裸 `git` 等价；`git-lfs`/
            # `mygit` 不误命中）。**不改位置无关扫描**：`seg_start = False` 先于
            # git 判定是 N2 偶然安全的来源，本批只加结构性回归钉住。
            i += 1
            continue
        j = i + 1
        target: str | None = None
        # 环境变量 GIT_DIR/GIT_WORK_TREE 同样会重定向 git 仓库；只看紧邻 git 前的
        # 赋值链（`env GIT_DIR=... git ...` 也覆盖），与 --git-dir 同一处置：
        # 目标不明 → 保守当 main（fail-closed）。
        k = i - 1
        while k >= 0 and "=" in tokens[k] and not tokens[k].startswith("-"):
            if tokens[k].startswith(("GIT_DIR=", "GIT_WORK_TREE=")):
                target = ""
                break
            k -= 1
        # -C 相对段基于 shell 层 cd 链落点（无 cd 时为 workdir 参数）；cd 链
        # 处于未知（""）时相对 -C 不得回落 workdir 解析 → 直接未知
        # （ecc9877d2e93 P2-2：Path("")/seg 相对误解析方向）。
        cd_base = shell_cwd if shell_cwd is not None else workdir
        cd_unknown = shell_cwd == ""
        while j < len(tokens) and tokens[j].startswith("-"):
            tok = tokens[j]
            if tok in _GIT_VALUE_OPTS:
                if tok == "-C" and j + 1 < len(tokens):
                    target = "" if cd_unknown else _chained_cwd(
                        target, tokens[j + 1], cd_base
                    )
                elif tok in ("--git-dir", "--work-tree"):
                    # 仓库被选项重定向，且不做后续路径语义跟随（--git-dir 可指
                    # .git 目录或 bare 仓库）→ 标记"目标仓库不明"，调用方按
                    # fail-closed 保守当 main（与 -C 链不可解析同一处置）。
                    target = ""
                j += 2
            elif tok.startswith(("--git-dir=", "--work-tree=")):
                target = ""
                j += 1
            else:
                j += 1
        if j < len(tokens) and tokens[j] in ("commit", "push", "update-ref"):
            if target is None:
                # 无任何重定向 → 以 shell 层 cd 链落点为判定 cwd；无 cd 段时即
                # workdir 参数（None 保持 None，历史行为不变）。
                target = shell_cwd
            # 参数/refspec 只吃到本段边界（&& ; | & || |& ( ) < > >>），不吞后续段
            # 与重定向——旧无界切片会把 `git commit -m x > log` 的重定向目标
            # 误收进 refspec（review subagent_4289cf3401e0 P2-2）。
            k2 = j + 1
            refs: list[str] = []
            while k2 < len(tokens):
                tok = tokens[k2]
                if (
                    tok in _SEG_PERSIST
                    or tok in _SEG_SUBSHELL
                    or tok in _TOK_OPERAND_BOUNDARY
                    or _FD_REDIRECT_RE.match(tok)
                ):
                    if not _FD_REDIRECT_RE.match(tok):
                        break
                    # 重定向算子（含 &>/&>>、2>）：跳过算子与其目标词后继续
                    # 收集——`git commit 2>log -- docs/x` 的 pathspec 不再被
                    # 误丢（P2-2：审计保真 + 回执窄通道不因前置重定向失效）。
                    # 注意用显式列表收集：连续切片 tokens[j+1:k2] 无法把被跳
                    # 过的算子/目标从 args 中剔除。fd 复制形（2>&1 / >&2，
                    # token 以 & 或数字收尾）没有独立目标词，不吞后续 token。
                    _after = tokens[k2 + 1] if k2 + 1 < len(tokens) else ""
                    if (
                        _after
                        and tok.endswith(("<", ">", "|"))
                        and not _FD_REDIRECT_RE.match(_after)
                        and _after not in _SEG_PERSIST
                        and _after not in _SEG_SUBSHELL
                        and _after not in _TOK_OPERAND_BOUNDARY
                        and not _after.startswith("-")
                    ):
                        k2 += 2
                    else:
                        k2 += 1
                    continue
                refs.append(tok)
                k2 += 1
            out.append((tokens[j], refs, target))
            seg_start = False  # 动词后的参数词不是命令位（`git commit cd wt` 的 cd 是 pathspec）
            i = j + 1
        else:
            i = j
    return out


# EVO-20261119-0fa86cab：shell 段分隔符分类。顺序段（&& ;）cd 语义延续；
# 子壳/异步/左臂成败不定（| & ||）cd 语义不可靠 → 其后按未知 fail-closed。
_SEG_PERSIST = frozenset({"&&", ";"})
_SEG_SUBSHELL = frozenset({"|", "||", "&", "|&"})  # |& = bash 双流管道（punctuation_chars 单 token）
# 命令位前缀建模（review subagent_cde453f77b91 P1-2 / P2-1，2026-11-20）：
# ①命令位赋值词 `X=1 cmd`——bash/dash 均执行后续命令且 cd 语义不变；
# ②透明前缀——builtin/command/time/! 与花括号组标记 { } 都不改变 cd 语义
#   （`! cd wt`、`time cd wt` 照常改 cwd，必须跟踪；`{ cd wt; }` 花括号组在
#   当前 shell 执行、cwd 持续生效）；
# ③cwd 不可静态判定——eval/pushd/popd/source/. 可能改 cwd 且参数无法解析 →
#   置未知（""，fail-closed；18c9ecb809a5 P2-1 的文档边界就此收敛）。
_ASSIGN_WORD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# 命令位不透明词（审查 subagent_3eab63eb5e61 P2-2）：含空白/段界标点的
# 单 token 是引号折叠产物（eval "cd wt && git commit"），可能携带隐藏
# git 动词 → 命令位出现即保守哨兵。bash 命令名不可能含未引号空白。
_OPAQUE_CMDPOS_RE = re.compile(r"[\s&;|]")


def _is_fd_redirect_token(tok: str) -> bool:
    """纯 fd 重定向算子，或「算子 + 不含段界标点/空白的目标词」粘合 token。

    EVO-20261125-dd29a9e1：``2>&1``/``2>&2``/``&>`` 等算子与 ``&>log`` 这类粘合
    形含 ``&``，会被 ``_OPAQUE_CMDPOS_RE`` 当成引号折叠的不透明词；算子不可能
    携带 git 动词，目标词是重定向数据（文件名/fd 号）。目标词含空白/段界标点
    的（引号折叠或转义产物，如 ``>"a b"``）不在此列——仍按不透明处理。
    """
    _m = _FD_REDIRECT_PREFIX_RE.match(tok)
    return _m is not None and not _OPAQUE_CMDPOS_RE.search(tok[_m.end() :])


# 命令替换/进程替换标记（与 _parse_git_verbs 的哨兵条件同一集合）。
_SUBST_MARKS = ("$(", "`", "<(", ">(")


def _subst_fragment(text: str, tokens: list[str]) -> str:
    """命令替换/进程替换的触发片段。

    命令替换跨 token（未加引号时 ``$(git rev-parse HEAD)`` 被拆成多个 token），
    单报首个 token 会截在空白处——以首个触发标记的首次出现处为中心取窗口。
    """
    _mark = next(m for m in _SUBST_MARKS if any(m in _tok for _tok in tokens))
    return _sentinel_fragment(text, around=_mark)


def _wrapper_opaque(tokens: list[str], start: int) -> str | None:
    """wrapper 之后本段载荷里的首个不透明词；无则 None。

    EVO-20261125-dd29a9e1：``2>&1``/``&>log`` 等含 ``&`` 的 fd 重定向算子
    token 不是不透明载荷（算子不可能携带 git 动词），跳过——修前这类 token 被
    ``_OPAQUE_CMDPOS_RE`` 命中，``timeout 20 git rev-parse HEAD 2>&1`` 落保守
    哨兵。wrapper 之后真实出现的 ``git`` 仍由主循环的动词分支识别（cwd 未知
    按 main 判），拦截面不变。遇段界/子壳/括号即止。
    """
    for _tok in tokens[start:]:
        if _tok in _SEG_PERSIST or _tok in _SEG_SUBSHELL or _tok in ("(", ")"):
            return None
        if _is_fd_redirect_token(_tok):
            continue
        if _OPAQUE_CMDPOS_RE.search(_tok):
            return _tok
    return None


_CMD_POS_TRANSPARENT = frozenset({
    "builtin",
    "command",
    "time",
    "!",
    "{",
    "}",
    # shell 复合关键字（审查 subagent_3eab63eb5e61 P1-1）：普通词形态会
    # 终结命令位——`if cd wt; then git commit; fi` 的 cd 旧解析直接丢失
    # （fail-open）。它们后面的词仍是命令位，必须透明跳过。
    "if",
    "then",
    "else",
    "elif",
    "fi",
    "while",
    "until",
    "for",
    "do",
    "done",
    "case",
    "esac",
    "select",
})
# 透明前缀接受的旗标白名单（审查 subagent_6c60321fd479 P1-1）：无效旗标
# 使前缀调用失败、cd 不执行（`command -x cd wt; git commit` 真实落点是
# 未变的 cwd）——旗标跳过不能无验证放行。`command -v/-V` 只查找不执行，
# 也不在白名单；`builtin`/`!` 无旗标；`{`/`}` 与复合关键字后旗标形词是
# 命令名，一律保守。
_TRANSPARENT_PREFIX_FLAGS = {
    "time": {"-p"},
    "command": {"-p"},
    "builtin": set(),
    "!": set(),
}
_CMD_POS_CWD_UNKNOWABLE = frozenset({
    "eval", "pushd", "popd", "source", ".", "env",
    # wrapper 类（review subagent_89ba9fb91a5f P1-1）：执行后续命令且参数词法
    # 未建模——`nohup env -C <main> git commit`/`exec env ...` 等 wrapper 前缀
    # 会打断 seg_start 使 env 哨兵失配（fail-open）→ wrapper 词整体置未知
    # （保守当 main 判定），与 eval/env 同级。
    "exec", "nohup", "nice", "timeout", "setsid", "sudo", "stdbuf", "strace",
})
# env 含其中（review subagent_8d393977e0ec P1-1）：GNU coreutils `env -C <dir>`
# （--chdir）会真实改变子进程 cwd——`env -C <main> git commit` 在 workdir=feat
# 场景旧解析归属 feat（fail-open）。env 整体置未知（保守），与 eval 同级。
# 条件体状态机词集（review subagent_cd3f526623bf P1-1）：仅命令位生效——
# `echo then` 的 then 是数据词，命令位判定防止把数据词误当状态迁移。
# then/do 进入分支体；elif/fi/done 关闭；case/esac 成对计数（case 内任意
# 位置的 cd 一律降级——哪支会执行静态不可知）；function 声明（配合
# `name()` 空括号检测）进入函数体。声明边界：``;;``/``esac`` 仅命令位识别，
# 单行 case 的 esac 漏识别只会延续降级（过拦方向，不会 fail-open）。
_COND_KEYWORDS = frozenset({
    "then", "do", "elif", "fi", "done", "case", "esac", "function",
})


def _strip_here_strings(text: str) -> str:
    """移除 bash here-string（``<<< word``）的算子与数据词（审查
    subagent_02c9e0493bb0 P1-2）。

    ``_strip_heredocs`` 把 ``<<<`` 判"暂不支持"整体失败 → 本模块收到空串
    触发哨兵（过拦）。here-string 的数据词是 stdin 数据不是命令，纯数据词
    移除不影响 git 动词判定。引号内的 ``<<<`` 是数据不动；数据词含 ``$(``
    /反引号/进程替换/算术展开时**保留原串**（bash 会对数据词做展开，其中
    可藏 ``$(cd /main && git commit)`` 类执行向量 → 上游哨兵兜底，fail-closed）；
    未闭合引号同样保守保留原串。
    """
    out: list[str] = []
    i, n = 0, len(text)
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote is None and ch == "\\" and i + 1 < n:
            out.append(ch)
            out.append(text[i + 1])
            i += 2
            continue
        if quote == '"' and ch == "\\" and i + 1 < n:
            # bash 双引号内 `\<char>`：`\"` 不结束字符串（与 _split_logical_lines
            # 同语义，review subagent_8d393977e0ec P2-3）——统一消费两字符，
            # 防止 `\"` 提前翻转引号状态导致 here-string 边界误判。
            out.append(ch)
            out.append(text[i + 1])
            i += 2
            continue
        if quote is None and ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if quote == ch:
            quote = None
            out.append(ch)
            i += 1
            continue
        if quote is None and text.startswith("<<<", i):
            j = i + 3
            while j < n and text[j] in " \t":
                j += 1
            if j >= n:
                i = j  # 句尾裸 <<<：bash 语法错误不执行，移除无妨
                continue
            if text[j] in ("'", '"'):
                q = text[j]
                k = j + 1
                while k < n:
                    if text[k] == "\\" and k + 1 < n:
                        k += 2
                        continue
                    if text[k] == q:
                        break
                    k += 1
                if k >= n:
                    return text  # 未闭合：保守原样（上游哨兵兜底）
                word = text[j : k + 1]
                _end = k + 1  # 含闭引号整体消费（P2-1：残留闭引号会被当开引号
                # 重新扫描 → 引号奇偶错位 → 伪 ValueError → 误触哨兵）
            else:
                k = j
                while k < n and text[k] not in " \t\n;|&<>()":
                    if text[k] == "\\" and k + 1 < n:
                        k += 2
                        continue
                    k += 1
                word = text[j:k]
                _end = k
            if any(m in word for m in ("$(", "`", "<(", ">(", "$[")):
                return text  # 数据词含执行向量：bash 会展开执行 → 保守原样
            i = _end
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_logical_lines(text: str) -> list[str]:
    """按 bash 逻辑行拆命令文本（review subagent_cde453f77b91 P1-1）。

    shlex 把 ``\\n`` 当普通空白——``cd a\\ncd b && git commit`` 的第二个 cd
    既不在段首、还会被读成第一个 cd 的第二操作数（→ 误判 cd 失败 → cwd
    停留 workdir → 放行真实落点）。规则：引号内的换行是数据不是分隔符；
    引号外的 ``\\<newline>`` 是 bash 续行，两字符一并丢弃（等价 bash 行拼
    接）。每行单独 lex 还能让 ``#`` 注释止于行尾（bash 语义），不再把后续
    行整体吞进注释。引号不配对 → 保持单行交给 lex 报错 → 既有哨兵兜底。
    """
    lines: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and (quote is None or quote == '"'):
            # bash 转义/续行（引号外与双引号内同义；审查 subagent_3eab63eb5e61
            # P2-3）：\<newline> 连行符一并丢弃，其余成对消费保持引号状态；
            # 单引号内反斜杠保持字面（bash 语义，不走此分支）。
            if text[i + 1] == "\n":
                i += 2
                continue
            buf.append(ch)
            buf.append(text[i + 1])
            i += 2
            continue
        if quote is None and ch in ("'", '"'):
            quote = ch
        elif quote == ch:
            quote = None
        elif quote is None and ch == "\n":
            lines.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    lines.append("".join(buf))
    return lines


def _has_unquoted_midword_hash(line: str) -> bool:
    """引号感知检测词中未加引号 ``#``（review subagent_89ba9fb91a5f P2-1 实测升级）。

    bash：词中未加引号 ``#`` 是字面字符（``cd wt#note`` 目标名含 #）；shlex
    （commenters='#'）却从 ``#`` 起把整行余部截成注释 → ``&& git commit`` 对
    判定完全不可见（verbs 缺失，`( cd …) ` 场景实证 fail-open）→ 命中即保守
    哨兵（当 main 判定）。行首/空白后 ``#`` 两边语义一致（真注释）不触发；
    引号内 ``#`` shlex 不截断（探针实证全名保留）不触发；``\\#`` 转义对两边
    均为字面 # 不触发。
    """
    quote: str | None = None
    prev: str = ""
    i, n = 0, len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n and (quote is None or quote == '"'):
            i += 2
            prev = "x"  # 转义对整体消费（含被转义的 #），等价一个词字符
            continue
        if quote is None and ch in ("'", '"'):
            quote = ch
        elif quote == ch:
            quote = None
        elif quote is None and ch == "#" and prev and not prev.isspace():
            return True
        prev = ch
        i += 1
    return False


def _resolve_shell_cd(cur: str | None, seg: str, workdir: str | None) -> str:
    """解析段首 ``cd <literal>``：返回新 cwd；不可解析返回 ""（保守当 main）。

    bash 语义对齐（review ecc9877d2e93 P1-1）：``cd`` 可能失败（目标不存在/
    不是目录），失败时 shell 停留原 cwd——解析结果必须过 ``is_dir`` 校验，
    不存在/非目录 → ""（未知，调用方保守当 main），绝不把字面路径当必然
    成功的落点。含 ``#`` 的目标（review P2-1）：shlex 词中截断 vs bash 词首
    注释语义分歧，两个方向都可能误解析 → 一律保守 ""。
    """
    if cur == "":
        return ""
    if not seg or seg.startswith(("-", "$", "`")) or "#" in seg:
        return ""  # 选项/命令替换/含 #（shlex 截断与 bash 注释语义分歧）
    try:
        path = Path(seg).expanduser()
    except (RuntimeError, OSError):
        return ""  # expanduser 失败（无 HOME / 未知用户）→ 未知
    if str(path).startswith("~"):
        return ""  # expanduser 未解析 → 未知
    if path.is_absolute():
        resolved = path
    else:
        base = cur if cur is not None else workdir
        if not base or not Path(base).is_dir():
            return ""  # 基准不存在 → cd 必失败 → 未知
        resolved = Path(base) / path
    if not resolved.is_dir():
        return ""  # cd 目标不存在/非目录 → bash cd 失败、shell 停留原处 → 未知
    return str(resolved)


def _chained_cwd(current: str | None, seg: str, workdir: str | None) -> str:
    """按 ``git -C`` 语义把一段 -C 叠加到当前目标路径上；不可解析返回 ""。"""
    if current == "":  # 前段已不可解析
        return ""
    path = Path(seg)
    if path.is_absolute():
        return str(path)
    base = current if current is not None else workdir
    if not base:
        return ""
    return str(Path(base) / path)


def _current_branch(workdir: str | None) -> str | None:
    """workdir 的当前分支；detached/失败返回 None。"""
    cwd = workdir or "."
    try:
        proc = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    branch = proc.stdout.strip()
    return branch or None


def _normalize_ref_name(name: str) -> str:
    """refspec 目标归一：``+main`` 去 force 前缀，``refs/heads/x`` 取短名。"""
    name = name.strip().lstrip("+")
    prefix = "refs/heads/"
    if name.startswith(prefix):
        name = name[len(prefix) :]
    return name


def _push_has_repo_option(verb_refspecs: list[str]) -> bool:
    """是否出现 ``--repo``/``--repo=`` 选项（值感知：``-o --repo`` 里的是值，不算）。

    护栏**不建模** ``--repo``：远端取自选项值、位置参数里没有 remote 位，
    "args[0] 是 remote" 的通则不再成立；且选项值不可信，不能原样喂给
    ``git ls-remote``（形如 ``--upload-pack=...`` 会被 git 当选项执行）。
    因此调用方按 fail-closed 拒绝该形式，而不是猜它的语义。
    """
    i = 0
    while i < len(verb_refspecs):
        tok = verb_refspecs[i]
        if tok == "--repo" or tok.startswith("--repo="):
            return True
        if tok in _PUSH_FLAGS_WITH_VALUE:
            # 该 token 是别的带值 flag 的值（如 ``-o --repo``），不是 --repo 选项。
            i += 2
            continue
        i += 1
    return False


def _push_positional(verb_refspecs: list[str]) -> tuple[list[str], list[str]]:
    """分离 push 的位置参数与 flag；分离式带值 flag 连同其值一起丢弃。

    返回 ``(args, flags)``。args[0] 是 remote（若有），其后是 refspec；
    ``--repo`` 形式不在这里建模（见 ``_push_has_repo_option``，调用方 fail-closed）。
    """
    args: list[str] = []
    flags: list[str] = []
    i = 0
    while i < len(verb_refspecs):
        tok = verb_refspecs[i]
        if tok in _PUSH_FLAGS_WITH_VALUE:  # 值不是 remote/refspec，整对跳过
            i += 2
            continue
        if tok.startswith("-"):
            flags.append(tok)
        else:
            args.append(tok)
        i += 1
    return args, flags


def _push_targets(
    verb_refspecs: list[str], workdir: str | None = None
) -> list[str]:
    """push 参数中的分支目标（首 token 是 remote，其余为 refspec）。

    - ``--all``/``--mirror`` → ``["__ALL__"]``（推全部分支，含 main）；
    - 仅 remote 无 refspec（``git push origin``）→ ``[]``（由调用方按当前分支判定）；
    - 其余：remote 之后每个 token 取 ``src:dst`` 的 dst，并归一 ``+``/``refs/heads/``
      前缀（``git push origin +main``、``HEAD:main``、``refs/heads/main`` 都必须被识别）；
    - ``-o ci.skip`` 这类分离式带值 flag 的值不是 remote/refspec，整对跳过；
    - src-only ``HEAD``/``@`` 视为当前分支（``git push origin HEAD`` 就是在推它）；
    - 通配 dst（``*`` 或 ``*/x``）可能写到 main → 按 ``__ALL__`` 宽判据；
    - ``--repo`` 形式不建模：``_main_write_targets`` 先判 ``_push_has_repo_option``
      并整体 fail-closed（远端由选项给出时位置参数没有 remote 位）。
    """
    args, flags = _push_positional(verb_refspecs)
    if any(f in ("--all", "--mirror") for f in flags):
        return ["__ALL__"]
    refspecs = args[1:]
    if not refspecs:
        return []
    targets: list[str] = []
    for tok in refspecs:
        name = _normalize_ref_name(tok.split(":", 1)[1] if ":" in tok else tok)
        if name in ("HEAD", "@"):  # src-only HEAD/@ = 当前分支
            name = _current_branch(workdir) or ""
        if not name:
            continue
        if name == "*" or name.endswith("/*"):  # 通配目标可能写到 main
            return ["__ALL__"]
        targets.append(name)
    return targets


def _push_src_name(
    refspecs: list[str], dst: str, workdir: str | None = None
) -> str | None:
    """与 ``dst`` 配对的 refspec 左端（src）名；无法唯一对应返回 None。

    ``""`` 表示删除型 refspec（``:main`` / ``--delete main``，src 为空）。
    """
    args, flags = _push_positional(refspecs)
    if any(flag in ("--delete", "-d") for flag in flags):
        return ""
    for tok in args[1:]:
        if ":" in tok:
            src, raw_dst = tok.split(":", 1)
        else:
            src = raw_dst = tok
        name = _normalize_ref_name(raw_dst)
        if name in ("HEAD", "@"):
            name = _current_branch(workdir) or ""
        if name != dst:
            continue
        src = _normalize_ref_name(src)
        if src in ("HEAD", "@"):
            src = _current_branch(workdir) or ""
        return src
    return None


def _push_is_delete(refspecs: list[str]) -> bool:
    """删除型 push：``--delete``/``-d`` flag 或 ``:<dst>`` 空 src refspec。

    删除远端 ref 没有"快进"可证，不能走快进校验；是否拦由调用方按
    "删除的是否 main"决定（见 ``check_git_main_write``）。
    """
    args, flags = _push_positional(refspecs)
    if any(flag in ("--delete", "-d") for flag in flags):
        return bool(args[1:])
    return any(tok.startswith(":") and tok.strip() != ":" for tok in args[1:])


def _git_out(args: list[str], cwd: str | None, timeout: float = 5.0) -> str | None:
    """只读 git 命令的 stdout；失败/超时/无 cwd 返回 None（按无法判定处理）。"""
    if not cwd:
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", cwd, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _main_write_targets(
    verb: str, refspecs: list[str], workdir: str | None
) -> tuple[list[str], bool]:
    """命令触碰的 main/master 分支名，以及是否 ``--all``/``--mirror``。"""
    if verb == "update-ref":
        # 不是 commit/push：挪 main 指针由 check_update_ref_main_move 单独判定。
        return [], False
    if verb == "commit":
        branch = _current_branch(workdir)
        return ([branch] if branch in _MAIN_BRANCHES else []), False
    if _push_has_repo_option(refspecs):
        # 远端由 --repo 给出：位置参数没有 remote 位，且选项值不可信（不喂 git）；
        # 不猜语义，返回标记让调用方在他人 live lane 期间整体拒绝。
        return ["__REPO_OPTION__"], False
    targets = _push_targets(refspecs, workdir)
    if targets == ["__ALL__"]:
        return sorted(_MAIN_BRANCHES), True
    if not targets:  # git push 无 refspec → 当前分支
        branch = _current_branch(workdir)
        return ([branch] if branch in _MAIN_BRANCHES else []), False
    hits: list[str] = []
    for name in targets:
        if name in _MAIN_BRANCHES and name not in hits:
            hits.append(name)
    return hits, False


def _active_other_lanes(audit_dir: str, session_id: str) -> list[dict[str, Any]]:
    """账本中他人 active lane 行；读失败返回空（调用方不据此拒绝）。"""
    path = Path(audit_dir) / "lanes.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    lanes: dict[str, dict[str, Any]] = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("lane_id"):
            lanes[str(row["lane_id"])] = row  # 末条快照
    out: list[dict[str, Any]] = []
    for row in lanes.values():
        if str(row.get("status") or "") not in _LANE_ACTIVE:
            continue
        owner = str(row.get("owner_session_id") or "")
        if owner and owner == session_id:
            continue
        out.append(row)
    return out


def _idle_seconds(row: dict[str, Any], now: datetime) -> float | None:
    """距最后一次活动（last_activity，缺失回退 created_at）的秒数。

    无法解析或时区不可判定 → None（调用方按 live 处理，永不已此回收）。
    """
    raw = str(row.get("last_activity") or row.get("created_at") or "").strip()
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if ts.tzinfo is None:
        # naive 时间戳的时区不可判定：既可能是 naive UTC，也可能是 naive 本地
        # 时间，两者差一个时区偏移；据此算 idle 会放大或缩小闲置时长，反向
        # 影响回收。按 fail-closed 视为不可判定，该 lane 仍按 live 挡。
        return None
    return (now - ts).total_seconds()


def _closing_seconds(row: dict[str, Any], now: datetime) -> float | None:
    """进入 verifying/merging 后的秒数（closing_since；旧行回退 last_activity）。

    与 :func:`_idle_seconds` 同一时区口径：naive/不可解析 → None（调用方按
    live 处理，不因坏时间戳放行）。旧账本行没有 closing_since 时用
    last_activity/created_at 作锚，避免升级瞬间把既有收口 lane 全部豁免。
    """
    raw = str(row.get("closing_since") or "").strip()
    if not raw:
        # 旧账本行没有 closing_since：用 last_activity/created_at 作锚，
        # 避免升级瞬间把既有 verifying/merging 全部豁免（保守：仍按 live 挡）。
        raw = str(row.get("last_activity") or row.get("created_at") or "").strip()
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if ts.tzinfo is None:
        return None
    return (now - ts).total_seconds()


def _repo_root(workdir: str | None) -> str | None:
    if not workdir:
        return None
    return _git_out(["rev-parse", "--show-toplevel"], workdir)


def _main_ref_sha(workdir: str | None) -> str | None:
    """本地 main/master 的 sha（refs 在 worktree 间共享，不依赖当前分支）。"""
    for ref in ("refs/heads/main", "refs/heads/master"):
        sha = _git_out(["rev-parse", "--verify", "--quiet", ref], workdir)
        if sha:
            return sha
    return None


def _is_ancestor(ancestor: str, descendant: str, workdir: str | None) -> bool | None:
    """ancestor 是否为 descendant 祖先；无法判定返回 None。"""
    if not ancestor or not descendant or not workdir:
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", workdir, "merge-base", "--is-ancestor", ancestor, descendant],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    return None


def _main_repo_root(workdir: str | None) -> str | None:
    """主仓库根：worktree 共享 common dir 的父目录（lane 相对路径以此为准）。"""
    if not workdir:
        return None
    common = _git_out(
        ["rev-parse", "--path-format=absolute", "--git-common-dir"], workdir
    )
    if common:
        path = Path(common)
        if path.name == ".git":
            return str(path.parent)
        return str(path)
    return _repo_root(workdir)


def _lane_worktree_path(worktree: str, workdir: str | None) -> Path | None:
    if not worktree:
        return None
    try:
        path = Path(worktree).expanduser()
        if not path.is_absolute():
            base = _main_repo_root(workdir) or workdir
            if not base:
                return None
            path = Path(base) / path
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _worktree_clean(worktree: str, workdir: str | None) -> bool | None:
    """Only an exact worktree root can prove cleanliness; include all untracked files."""
    path = _lane_worktree_path(worktree, workdir)
    if path is None or not path.is_dir():
        return None
    root = _repo_root(str(path))
    try:
        if not root or Path(root).resolve() != path:
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    out = _git_out(["--no-optional-locks", "status", "--porcelain", "--untracked-files=all"], str(path), timeout=10)
    return None if out is None else out == ""


def _reclaim_basis(
    row: dict[str, Any], workdir: str | None, main_sha: str | None
) -> str:
    """Reclaim only guard occupancy, never delete or close a Lane here."""
    worktree = str(row.get("worktree") or "")
    clean = _worktree_clean(worktree, workdir)
    if clean is False:
        return ""  # a recorded merged HEAD does not cover new local changes
    path = _lane_worktree_path(worktree, workdir)
    # Preserve legacy merged-history exemption for an actually absent path;
    # an existing but unreadable or mismatched root is not evidence of absence.
    if clean is None:
        if path is None:
            return ""
        try:
            path.stat()
        except FileNotFoundError:
            pass
        except OSError:
            return ""
        else:
            return ""
    head = str(row.get("head_sha") or "").strip()
    if clean is True and _git_out(["rev-parse", "HEAD"], str(path)) != head:
        return "clean_worktree"  # do not describe a different actual HEAD as merged
    if head and main_sha and _is_ancestor(head, main_sha, workdir) is True:
        return "merged"
    return "clean_worktree" if clean is True else ""


def _split_stale_lanes(
    rows: list[dict[str, Any]], *, workdir: str | None, now: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把他人 active lane 分成 (live, stale)；不可判定的旧 lane 一律按 live。"""
    if STALE_AFTER_S <= 0:  # 关闭回收（测试/特殊部署可用）
        return rows, []
    main_sha = _main_ref_sha(workdir)
    live: list[dict[str, Any]] = []
    stale: list[dict[str, Any]] = []
    for row in rows:
        idle = _idle_seconds(row, now)
        if idle is None or idle <= STALE_AFTER_S:
            live.append(row)
            continue
        basis = _reclaim_basis(row, workdir, main_sha)
        if not basis:
            live.append(row)
            continue
        stale.append(
            {**row, "_reclaim_basis": basis, "_idle_hours": round(idle / 3600.0, 1)}
        )
    return live, stale


def _split_closing(
    live: list[dict[str, Any]], now: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把 live 中的收口 lane 分成 (仍阻断, 已过收口截止)。

    只对 ``verifying``/``merging`` 生效；``open``/``active`` 本来就不挡 push，
    这里直接跳过。截止时长 ``CLOSING_BLOCK_MAX_S`` <=0 时关闭豁免。无法判定
    closing_since（缺失/naive/坏格式）的行按仍阻断处理（fail-closed）。
    """
    if CLOSING_BLOCK_MAX_S <= 0:
        return [r for r in live if str(r.get("status") or "") in _PUSH_CLOSING], []
    blockers: list[dict[str, Any]] = []
    expired: list[dict[str, Any]] = []
    for row in live:
        if str(row.get("status") or "") not in _PUSH_CLOSING:
            continue
        elapsed = _closing_seconds(row, now)
        if elapsed is None or elapsed <= CLOSING_BLOCK_MAX_S:
            blockers.append(row)
            continue
        expired.append(
            {
                **row,
                "_reclaim_basis": "closing_deadline",
                "_closing_minutes": int(elapsed // 60),
            }
        )
    return blockers, expired


def _push_remote(refspecs: list[str]) -> str:
    """push 的 remote：第一个位置参数；缺省 origin（``--repo`` 形式不建模）。"""
    args, _flags = _push_positional(refspecs)
    return args[0] if args else "origin"


def _commit_known(sha: str, workdir: str | None) -> bool | None:
    """本地是否有该提交对象；无法判定 None。"""
    if not sha or not workdir:
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", workdir, "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0:
        return True
    if proc.returncode == 128:
        return False
    return None


def _is_shallow(workdir: str | None) -> bool | None:
    """仓库是否浅克隆；无法判定 None。"""
    out = _git_out(["rev-parse", "--is-shallow-repository"], workdir)
    if out == "true":
        return True
    if out == "false":
        return False
    return None


_SAFE_REV_RE = re.compile(r"^(?!--)[A-Za-z0-9._/@^~-]+$")


def _rev_sha(rev: str, workdir: str | None) -> str | None:
    """分支名/HEAD/sha → 本地 commit sha；不可安全解析返回 None（无法判定）。

    只接受不以 ``-`` 开头、无选项/通配元字符的 token，绝不把任意命令文本
    喂给 git（防 ``--upload-pack=`` 一类选项注入）。
    """
    if not rev or not _SAFE_REV_RE.match(rev):
        return None
    if rev in ("HEAD", "@"):
        return _git_out(["rev-parse", "--verify", "--quiet", "HEAD"], workdir)
    return _git_out(
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{rev}"], workdir
    ) or _git_out(["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], workdir)


def _push_is_non_ff(
    branch: str, remote: str, workdir: str | None, local_ref: str | None = None
) -> bool:
    """远端 main 有本地未包含的提交 → True；读不到远端/本地按无法判定放行。

    ``local_ref`` 是被推 refspec 的 **src**（``git push origin feat:main`` 的
    ``feat``）；只用 dst 名解析会把本地 ``main`` 误当被推对象。``None``（无
    显式 refspec / 无法唯一对应）退回 dst 名。
    """
    if not workdir:
        return False
    if not remote or remote.startswith("-"):
        # 远端名不能安全作为 git 参数（形如 ``--upload-pack=...`` 会被当选项执行）
        # → 不喂给 ls-remote，按"非快进"保守拒绝（fail-closed）。
        return True
    out = _git_out(
        ["ls-remote", "--heads", remote, f"refs/heads/{branch}"], workdir, timeout=10
    )
    if not out:
        return False
    parts = out.splitlines()[0].split()
    remote_sha = parts[0] if parts else ""
    if not remote_sha:
        return False
    local_sha = _rev_sha(local_ref if local_ref is not None else branch, workdir)
    if not local_sha or local_sha == remote_sha:
        return False
    # 快进要求远端 sha 是本地祖先；对象在本地不存在即证明不是祖先。
    known = _commit_known(remote_sha, workdir)
    if known is False:
        # 浅克隆下远端对象常不在本地，缺失不能证明非快进 → 无法判定放行。
        return _is_shallow(workdir) is False
    if known is None:
        return False
    return _is_ancestor(remote_sha, local_sha, workdir) is False


def _lanes_note(rows: list[dict[str, Any]]) -> str:
    return "、".join(
        f"{row.get('lane_id')}({row.get('branch')} goal={row.get('goal_id')})"
        for row in rows[:3]
    )


def _stale_age_note(row: dict[str, Any]) -> str:
    if row.get("_closing_minutes") is not None:
        return f"收口 {row.get('_closing_minutes')}min"
    return f"闲置 {row.get('_idle_hours')}h"


def _stale_note(stale: list[dict[str, Any]]) -> str:
    if not stale:
        return ""
    items = "、".join(
        f"{row.get('lane_id')}({_stale_age_note(row)}, "
        f"依据 {row.get('_reclaim_basis')})"
        for row in stale[:3]
    )
    return f"已按失效回收忽略：{items}。"


def _stale_payload(stale: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "lane_id": row.get("lane_id"),
            "branch": row.get("branch"),
            "status": row.get("status"),
            "idle_hours": row.get("_idle_hours"),
            "closing_minutes": row.get("_closing_minutes"),
            "reclaim_basis": row.get("_reclaim_basis"),
        }
        for row in stale[:5]
    ]


def _deny(
    code: str,
    operation: str,
    blockers: list[dict[str, Any]],
    stale: list[dict[str, Any]],
    detail: str,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "reason": "lane_main_write_conflict",
        "reason_code": code,
        "operation": operation,
        "detail": detail + _stale_note(stale),
        "lanes": blockers[:5],
        "stale_lanes": _stale_payload(stale),
        **(extra or {}),
    }


_COMMIT_SAFE_FLAGS = frozenset({"-q", "--quiet", "--no-verify"})
_COMMIT_SAFE_VALUE_FLAGS = frozenset({"-m", "--message"})


def _commit_pathspecs(refs: list[str]) -> list[str] | None:
    """从 ``git commit`` 参数取显式 pathspec；不满足窄通道形态返回 None（宽判据）。

    窄通道只认严格形态：``-m/--message <msg>``（可叠加 -q/--quiet/--no-verify）
    + ``--`` + 至少一个路径。任何其他选项（``-a/--all/--amend``、
    ``--pathspec-from-file``、未知 flag）一律 None：宁可多挡，不可少挡。
    路径本身做静态校验：相对、无 ``..``、无通配/反斜杠、非空。
    """
    if "--" not in refs:
        return None
    idx = refs.index("--")
    i = 0
    while i < idx:
        tok = refs[i]
        if tok in _COMMIT_SAFE_VALUE_FLAGS:
            if i + 1 >= idx:
                return None
            i += 2
            continue
        if tok.startswith("--message=") or tok.startswith("-m="):
            i += 1
            continue
        if tok in _COMMIT_SAFE_FLAGS:
            i += 1
            continue
        return None
    paths = [p for p in refs[idx + 1 :] if p]
    if not paths:
        return None
    out: list[str] = []
    for raw in paths:
        path = raw.rstrip("/")
        if not path or path.startswith("-") or path.startswith("/"):
            return None
        if "\\" in path or any(ch in path for ch in "*?["):
            return None
        parts = path.split("/")
        if any(part in ("", ".", "..") for part in parts):
            return None
        out.append(path)
    return out


def _is_evidence_commit_path(rel: str) -> bool:
    """repo-root 相对路径是否落在回执/证据前缀下（窄通道白名单）。"""
    return any(
        rel == pre.rstrip("/") or rel.startswith(pre) for pre in _EVIDENCE_COMMIT_PREFIXES
    )


def _resolve_commit_paths(
    paths: list[str], git_cwd: str | None, repo_root: str | None
) -> list[str] | None:
    """把 pathspec 按 git 语义（相对 git 命令 cwd）归一成 repo-root 相对路径。

    审查残余⑤：字面前缀判定与 git 实际落点不一致——从 ``docs/`` 子目录发起的
    ``commit governance/receipts/x.md`` 实际落点是回执路径，而仓库根下发起的
    同名字符串则不是。先归一再判前缀，判定才与提交内容一致。cwd/仓库顶层
    解析不出、cwd 在仓库外或归一后越出仓库 → None（按宽判据处理，fail-closed，
    宁可多挡）。
    """
    if not git_cwd or not repo_root:
        return None
    try:
        rel_cwd = os.path.relpath(Path(git_cwd).resolve(), Path(repo_root).resolve())
    except (ValueError, OSError):
        return None
    if rel_cwd in (os.curdir, "."):
        rel_cwd = ""
    elif rel_cwd.startswith(".."):
        return None  # cwd 在仓库外：无法归一
    base = rel_cwd.replace(os.sep, "/")
    out: list[str] = []
    for p in paths:
        joined = (
            posixpath.normpath(posixpath.join(base, p)) if base else posixpath.normpath(p)
        )
        if not joined or joined == "." or joined == ".." or joined.startswith("../"):
            return None
        out.append(joined)
    return out


def _collect_main_write_hits(
    verbs: list[tuple[str, list[str], str | None]], workdir: str | None
) -> tuple[
    list[tuple[list[str] | None, str | None]],
    list[tuple[str, str | None, str | None, str]],
    bool,
    bool,
    str | None,
]:
    """扫描已解析的 git 段，收集「直写 main」命中。

    返回 ``(commit_hits, pushes, push_all, push_delete_main, basis_workdir)``：
    ``commit_hits`` 每项是 ``(该次 commit 的显式 pathspec 列表, git 命令 cwd)``；
    pathspec ``None`` = 宽判据（无 ``--``、含 -a/--amend 等）。``pushes`` 每项为
    ``(目标分支, 被推 src, 目标仓库, remote)``，src="" 表示删除型 refspec；
    ``basis_workdir`` 为首个可解析的目标仓库（供闲置判定）。
    """
    commit_hits: list[tuple[list[str] | None, str | None]] = []
    # (目标分支, 被推 src, 目标仓库, remote)；src="" 表示删除型 refspec
    pushes: list[tuple[str, str | None, str | None, str]] = []
    push_all = False
    push_delete_main = False
    basis_workdir: str | None = None
    for verb, refs, cwd_override in verbs:
        # 判定基于实际目标仓库：`git -C <path>` 会改变写入落到哪个分支。
        target_workdir = cwd_override if cwd_override is not None else workdir
        unresolved_cwd = target_workdir == ""  # -C 链不可解析
        if unresolved_cwd:
            target_workdir = workdir
        if basis_workdir is None and target_workdir:
            basis_workdir = target_workdir
        if verb == "update-ref":
            continue  # 指针移动不是 commit/push 命中（见 check_update_ref_main_move）
        branches, is_all = _main_write_targets(verb, refs, target_workdir)
        if unresolved_cwd and not branches:  # 目标仓库不明 → 保守当 main
            branches = ["main"]
            is_all = verb == "push" and _push_targets(refs) == ["__ALL__"]
        if not branches:
            continue
        if verb == "commit":
            # pathspec 按 git 语义相对命令 cwd 解析（残余⑤），归一在窄通道判定处做
            commit_hits.append((_commit_pathspecs(refs), target_workdir))
            continue
        push_all = push_all or is_all
        if _push_is_delete(refs) and any(name in _MAIN_BRANCHES for name in branches):
            push_delete_main = True
        remote = _push_remote(refs)
        for name in branches:
            entry = (
                name,
                _push_src_name(refs, name, target_workdir),
                target_workdir,
                remote,
            )
            if entry not in pushes:
                pushes.append(entry)
    return commit_hits, pushes, push_all, push_delete_main, basis_workdir


def _push_lane_denial(
    pushes: list[tuple[str, str | None, str | None, str]],
    push_all: bool,
    push_delete_main: bool,
    live: list[dict[str, Any]],
    stale: list[dict[str, Any]],
    now: datetime,
) -> dict[str, Any] | None:
    """push 的 lane 阻断判定（命令闸与 review 预检共用）。

    不含 ``ls-remote`` 快进校验（那是命令闸的补充层，需要网络）。收口截止
    豁免（P1）只在这里生效：``verifying``/``merging`` 超过
    ``CLOSING_BLOCK_MAX_S`` 不再阻断 push，明细追加进 stale_lanes 并写审计
    日志；账本本身不改写。
    """
    if any(entry[0] == "__REPO_OPTION__" for entry in pushes):
        if live:
            return _deny(
                "main_push_repo_option_unmodeled",
                "push",
                live,
                stale,
                "命令用 --repo 指定远端：本闸不建模该形式（远端不在位置参数里，"
                f"选项值也不可信），存在他人 live lane 时按 fail-closed 拒绝："
                f"{_lanes_note(live)}。改写为 `git push <remote> <refspec>` 后重试。",
            )
        pushes = [p for p in pushes if p[0] != "__REPO_OPTION__"]
    if push_delete_main:
        blockers = live
        code = "main_push_delete_other_lane"
        why = (
            "命令删除远端 main（删除型 refspec 无法用快进证明安全），"
            "且存在他人 live lane"
        )
    elif push_all:
        blockers = live
        code = "main_push_all_other_lane"
        why = (
            "命令含 git push --all/--mirror（会推他人分支），"
            "且存在他人 live lane"
        )
    else:
        blockers, expired = _split_closing(live, now)
        if expired:
            logger.warning(
                "lane 收口截止豁免（只放行 push，账本未改写）：%s",
                _lanes_note(expired),
            )
            stale = [*stale, *expired]
        code = "main_push_closing_lane"
        why = (
            "命令含 git push 目标 main，且存在他人 live 收口 lane"
            "（verifying/merging，即将改写 main）"
        )
    if not blockers:
        return None
    return _deny(
        code,
        "push",
        blockers,
        stale,
        f"{why}：{_lanes_note(blockers)}。先等对方落定再推。",
    )


# 保守哨兵原因码 → 回执文案（EVO-20261125-dd29a9e1）。
_SENTINEL_REASONS = {
    "unparsable_command": "引号未闭合、剥离后无命令（该形态 bash 不执行）",
    "lexer_error": "词法错误、引号不配对（该形态 bash 不执行）",
    "midword_hash": "词中未加引号的 #（shlex 在词中截断，其后动词不可见）",
    "command_substitution": "进程替换 <(…)、>(…)（fd/子壳语义不在收窄范围，保守当 main）",
    "opaque_word_after_wrapper": "wrapper 词（timeout/env/eval…）后存在引号折叠的不透明载荷",
    "opaque_command_word": "命令位存在引号折叠的不透明词",
    "unknown_cd_option": "cd 的选项形有效性随 bash 版本变化",
    # R4（2026-12-04 设计 v1.2）新增原因码——统一走既有 _Sentinel 三档，不另立通道
    "dynamic_command_word": "命令位展开词/命令位置替换（真实命令名不可静态解析）",
    "subst_in_reexec_wrapper": "wrapper/解释器段内参数位替换可能被重新解释为命令",
    "unparsable_substitution": "命令替换/反引号/进程替换括号不配对（内部文本不可解析）",
    "subst_recursion_budget_exceeded": "替换递归超深度/预算/内部文本上限",
    "subst_recursion_error": "替换内部递归解析异常（fail-closed）",
    "interpreter_payload_unresolvable": "解释器 -c/-e 载荷含展开标记，不可静态解析",
    "interpreter_payload_mentions_git": "非 shell 解释器 -c/-e 载荷含 git 子串（保守拦截信号）",
    "subst_output_may_be_reexecuted": "替换所在段或其下游段命令词非纯数据命令（输出可能被重新解释为命令）",
}


def _commit_denial(
    parsed: _Parsed, live: list[dict[str, Any]], stale: list[dict[str, Any]]
) -> dict[str, Any]:
    """commit 拒绝回执，三档如实表述（EVO-20261125-dd29a9e1）。

    确定命中：写动词已解析且目标为 main。目标不可解析：动词已解析但目标仓库
    无法静态判定（-C 链/cd 落点不可判定、wrapper 置未知），保守按 main 判。
    保守哨兵：未解析出 commit/push 动词、命令形态无法判定，仍按 main 上的
    commit 拒绝，并给出原因码与触发片段。三档的 reason/reason_code/operation
    一致，另附 judgment（哨兵档带 sentinel_code/trigger）。
    """
    if parsed.sentinel is not None:
        # 未解析出动词的保守哨兵（EVO-20261125-dd29a9e1）：回执如实说明
        # 「形态无法判定」，不再写成「命令含 git commit 目标 main」；给
        # 原因码与触发片段。判定不变（仍按 main 上的 commit 拒绝）。
        _why = _SENTINEL_REASONS.get(parsed.sentinel.code, parsed.sentinel.code)
        return _deny(
            "main_commit_other_lane",
            "commit",
            live,
            stale,
            "命令形态无法静态判定，保守按「main 上的 git commit」处理"
            "（未解析出 commit/push 动词；"
            f"触发原因：{_why}；"
            f"触发片段：`{parsed.sentinel.fragment}`），"
            f"且存在他人 live lane：{_lanes_note(live)}。"
            "保守哨兵只表示命令形态无法判定，不代表命令含提交。"
            "建议: 命令若确不含 commit/push，去掉上述触发形态后重试"
            "（如命令替换先单独求值再代入、引号折叠载荷拆成独立命令）；"
            "确需提交则先 lane_open 登记并在分支提交，或等对方 lane "
            "合并后再动 main；合并建议可用 lane_merge_advice。",
            extra={
                "judgment": "sentinel",
                "sentinel_code": parsed.sentinel.code,
                "trigger": parsed.sentinel.fragment,
            },
        )
    if all(cwd == "" for _verb, _refs, cwd in parsed.verbs):
        # 动词已解析但目标仓库不可解析（-C 链/cd 落点不可判定、wrapper
        # 置未知）：命令确实含 git commit，只是目标按 main 保守判定。
        return _deny(
            "main_commit_other_lane",
            "commit",
            live,
            stale,
            "命令含 git commit，目标仓库无法静态解析、保守按 main 判定，"
            f"且存在他人 live lane：{_lanes_note(live)}。"
            "并行会话期间 main 直写会与他人合并闸竞争（2026-11-05/06 两次事故）。"
            "建议: 先 lane_open 登记并在分支提交，或等对方 lane 合并后再动 main；"
            "合并建议可用 lane_merge_advice。"
            "（仅 `git commit -m <msg> -- docs/governance/receipts/...` 这类显式"
            "回执/证据路径提交可豁免：receipts/、review-receipts/、verification/；"
            "路径按 git 命令 cwd 归一后判定。）",
            extra={"judgment": "conservative_target"},
        )
    return _deny(
        "main_commit_other_lane",
        "commit",
        live,
        stale,
        "命令含 git commit 目标 main，且存在他人 live lane："
        f"{_lanes_note(live)}。"
        "并行会话期间 main 直写会与他人合并闸竞争（2026-11-05/06 两次事故）。"
        "建议: 先 lane_open 登记并在分支提交，或等对方 lane 合并后再动 main；"
        "合并建议可用 lane_merge_advice。"
        "（仅 `git commit -m <msg> -- docs/governance/receipts/...` 这类显式"
        "回执/证据路径提交可豁免：receipts/、review-receipts/、verification/；"
        "路径按 git 命令 cwd 归一后判定。）",
        extra={"judgment": "verb_resolved"},
    )


def check_git_main_write(
    command: str,
    *,
    audit_dir: str,
    session_id: str,
    workdir: str | None,
) -> dict[str, Any] | None:
    """判定命令是否构成「他人 live lane 存在时直写 main」。

    返回 None=放行；返回 dict={reason, reason_code, operation, detail, lanes,
    stale_lanes} 表示拒绝事实。commit 拒绝另附 ``judgment``（``verb_resolved``
    确定命中 / ``conservative_target`` 目标仓库不可解析、保守按 main /
    ``sentinel`` 未解析出动词的保守哨兵，后者带 ``sentinel_code`` 与
    ``trigger``）；三档的 ``reason``/``reason_code``/``operation`` 一致
    （EVO-20261125-dd29a9e1）。
    """
    if not command or not audit_dir:
        return None
    parsed = _parse_git_verbs(command, workdir)
    verbs = parsed.verbs
    if not verbs:
        return None
    commit_hits, pushes, push_all, push_delete_main, basis_workdir = (
        _collect_main_write_hits(verbs, workdir)
    )
    if not commit_hits and not pushes:
        return None
    others = _active_other_lanes(audit_dir, session_id)
    if not others:
        return None
    # 宿主本地时区墙钟（RULE-AI-26 时间标注口径；仅用于计算闲置时长）。
    now = datetime.now().astimezone()
    live, stale = _split_stale_lanes(others, workdir=basis_workdir, now=now)
    if commit_hits and live:
        # 回执/证据窄通道（P3 + 审查残余①⑤）：每次 commit 都显式 ``-- <paths>``
        # 且归一后全部落在回执/证据前缀下 → 只追加证据，改不到代码，不占他人
        # 合并窗口。pathspec 按 git 命令 cwd 归一到 repo-root 相对路径再判前缀
        # （与提交实际落点一致）；解析不出按宽判据处理（fail-closed，宁可多挡）。
        repo_root = _repo_root(basis_workdir or workdir)
        narrow = all(
            paths is not None
            and (resolved := _resolve_commit_paths(paths, git_cwd, repo_root)) is not None
            and all(_is_evidence_commit_path(rp) for rp in resolved)
            for paths, git_cwd in commit_hits
        )
        if narrow:
            logger.info(
                "回执/证据窄 commit 放行（存在他人 live lane，pathspec 归一后全在"
                "回执/证据前缀下）：%s",
                _lanes_note(live),
            )
        else:
            return _commit_denial(parsed, live, stale)
    if pushes:
        denial = _push_lane_denial(
            pushes, push_all, push_delete_main, live, stale, now
        )
        if denial is not None:
            return denial
        pushes = [p for p in pushes if p[0] != "__REPO_OPTION__"]
        for branch, local_ref, target_workdir, remote in pushes:
            if local_ref == "":  # 删除型 refspec：无"快进"语义（前面已按删除判定）
                continue
            if _push_is_non_ff(branch, remote, target_workdir, local_ref=local_ref):
                return {
                    "reason": "lane_main_write_conflict",
                    "reason_code": "main_push_not_fast_forward",
                    "operation": "push",
                    "detail": (
                        f"git push {branch} 非快进：远端 {remote}/{branch} "
                        "有本地未包含的提交。先 git fetch 并 rebase/merge 后再推"
                        "（本闸只做只读校验，不会自动改远端）。"
                    ),
                    "lanes": [],
                    "stale_lanes": [],
                }
    return None


def check_push_lane_block(
    command: str,
    *,
    audit_dir: str,
    session_id: str,
    workdir: str | None,
) -> dict[str, Any] | None:
    """review 资格消费前的只读 lane 预检（EVO-20261109-b1dad92e P2）。

    与 :func:`check_git_main_write` 的 lane 判定同源，但**不做 ls-remote**：
    预检只回答「现在 push 会不会被 lane 门挡」，把一次性资格留给真正可能成功
    的窗口。读不到账本/无 audit_dir 返回 None（下游命令闸仍会兜底）。
    """
    if not command or not audit_dir:
        return None
    # R4.5（2026-12-04 设计 v1.2）：与另两条规则对称，解析时收集哨兵原因。
    _ev: list[_Sentinel] = []
    verbs = _git_verbs(command, workdir, _sentinel_out=_ev)
    if not verbs:
        return None
    _commit_hits, pushes, push_all, push_delete_main, basis_workdir = (
        _collect_main_write_hits(verbs, workdir)
    )
    if not pushes:
        return None
    others = _active_other_lanes(audit_dir, session_id)
    if not others:
        return None
    now = datetime.now().astimezone()
    live, stale = _split_stale_lanes(others, workdir=basis_workdir, now=now)
    denial = _push_lane_denial(pushes, push_all, push_delete_main, live, stale, now)
    if denial is not None and _ev:
        denial = {**denial, "sentinel_code": _ev[0].code, "trigger": _ev[0].fragment}
    return denial


# --- update-ref 挪 main 指针（2026-11-25 用户确认的同步规矩） ------------------------
# 会话在 GitHub 合并 PR 后用 `git update-ref refs/heads/main <sha>` 把本地 main
# 拨到 origin/main。update-ref 只移指针，不更新正被检出 main 的那个工作树的
# 暂存区和工作树：旧树显示成反向“已暂存”（几十个文件），运行期工作树停在旧代码；
# 事后补 ff-merge 回“Already up to date”，修不回来。2026-11-25 一天七次（06:37 到 21:22）。
# 同一目的由 `git -C <主检出> merge --ff-only origin/main` 安全完成：这是 git 自己的
# 行为——做得到就一并更新暂存区和工作树，做不到就整体拒绝、什么都不动。
# 不在本规则内（已知、未覆盖）：`git branch -f main` / `fetch origin main:main`
# （main 被检出时 git 自己拒绝）、`reset --soft/--mixed <commit>` 挪 main（同一类
# 后果，未收）、`update-ref -d` 删 main 引用、`--stdin -z` 脚本。

# `git update-ref --stdin`（非 -z）脚本里的 update 行：update SP <ref> SP <new> [SP <old>]
_UPDATE_REF_STDIN_UPDATE_RE = re.compile(
    r"^[ \t]*update[ \t]+(\S+)(?:[ \t]+(\S+))?(?:[ \t]+(\S+))?[ \t]*$", re.MULTILINE
)


def _update_ref_positional(refs: list[str]) -> tuple[list[str], list[str]]:
    """拆 update-ref 的位置参数与 flag（`-m <reason>` 连同取值一起跳过）。"""
    args: list[str] = []
    flags: list[str] = []
    i = 0
    while i < len(refs):
        token = refs[i]
        if token == "-m":
            i += 2
            continue
        if token.startswith("-"):
            flags.append(token)
        else:
            args.append(token)
        i += 1
    return args, flags


def _update_ref_branch(ref: str, flags: list[str], workdir: str | None) -> str | None:
    """update-ref 的目标 ref 归一到 main/master 短名；不是（或读不出）返回 None。

    `HEAD` / `@` 按 symbolic-ref 跟随：在 main 检出里挪 HEAD 就是挪 main。
    `--no-deref` 下写 HEAD 只是把 HEAD 自身改成游离，不算。
    """
    name = ref.strip().lstrip("+")
    for prefix in ("refs/heads/", "heads/"):
        if name.startswith(prefix):
            name = name[len(prefix) :]
    if name in _MAIN_BRANCHES:
        return name
    if name in ("HEAD", "@") and "--no-deref" not in flags:
        head = _git_out(["symbolic-ref", "--quiet", "HEAD"], workdir)
        for branch in _MAIN_BRANCHES:
            if head == "refs/heads/" + branch:
                return branch
    return None


def _main_checkout_worktree(workdir: str | None, branch: str) -> str | None:
    """`branch` 正被哪个工作树检出 → 该工作树路径；没检出 / 读不出返回 None。

    只有正被检出的分支，指针被挪时才会有“暂存区和工作树停在旧树”的后果。
    """
    if not workdir:
        return None
    out = _git_out(["worktree", "list", "--porcelain"], workdir)
    if out is None:
        return None
    current = ""
    for line in out.splitlines():
        key, _, value = line.partition(" ")
        if key == "worktree":
            current = value
        elif key == "branch" and value == "refs/heads/" + branch and current:
            return current
    return None


def _update_ref_main_moves(
    verbs: list[tuple[str, list[str], str | None]], command: str, workdir: str | None
) -> list[tuple[str, str, str | None]]:
    """收集 update-ref 挪 main/master 的 ``(分支, 新值 token, 目标仓库)``。

    新值 token 为 ``""`` = 看得出在挪 main 但命令文本里读不出新值。`-C` 链不可
    解析时以命令 workdir 为目标仓库（与 lane 规则“目标仓库不明 → 保守处理”同向）。
    """
    moves: list[tuple[str, str, str | None]] = []
    for verb, refs, cwd_override in verbs:
        if verb != "update-ref":
            continue
        # `-C $VAR` 这类解析不出真实目录的，按命令 workdir 判（shell 里变量会展开）。
        if cwd_override and os.path.isdir(cwd_override):
            target: str | None = cwd_override
        else:
            target = workdir
        args, flags = _update_ref_positional(refs)
        if "-d" in flags or "--delete" in flags:
            continue  # 删除 main 引用不是“同步”
        if "--stdin" in flags:
            for match in _UPDATE_REF_STDIN_UPDATE_RE.finditer(command):
                branch = _update_ref_branch(match.group(1), [], target)
                if branch:
                    moves.append((branch, match.group(2) or "", target))
            continue
        if not args:
            continue
        branch = _update_ref_branch(args[0], flags, target)
        if branch:
            moves.append((branch, args[1] if len(args) > 1 else "", target))
    return moves


def _update_ref_remote_containing(new: str, branch: str, workdir: str | None) -> str | None:
    """新值若是“远端跟踪分支上已有的提交”，返回该 ref（如 ``origin/main``）。

    返回 None = 不是，或读不出：新值解析不了、本地没有这个分支、新值与现值相同
    （没有移动）、没有任何远端跟踪分支包含它。
    """
    new_sha = _rev_sha(new, workdir)
    if not new_sha or not workdir:
        return None
    current = _git_out(["rev-parse", "--verify", "--quiet", "refs/heads/" + branch], workdir)
    if not current or new_sha == current:
        return None
    tracking = _git_out(
        ["for-each-ref", "--format=%(refname)", f"refs/remotes/*/{branch}"], workdir
    )
    for ref in (tracking or "").split():
        if _is_ancestor(new_sha, ref, workdir) is True:
            return ref
    return None


def check_update_ref_main_move(
    command: str,
    *,
    audit_dir: str,
    session_id: str,
    workdir: str | None,
) -> dict[str, Any] | None:
    """判定命令是否用 ``git update-ref`` 把 main/master 指针挪到远端已有的提交。

    与 :func:`check_git_main_write` 不同，本规则**不以他人 live lane 为条件**：
    伤害来自“正被检出的 main 工作树停在旧树”，与有没有并行 lane 无关。拒绝必须
    同时成立：
    ① update-ref 的目标是 main/master（含被 main 检出的 ``HEAD``）；
    ② 该分支正被某个工作树检出：bare 或未被检出的仓库挪指针没有这个后果；
    ③ 新值是远端跟踪分支上已有的提交：挪过去等于“同步”，ff-merge 可替代。
       本地独有提交（已过合并闸的 plumbing 合并，见 method
       ``plumbing-merge-via-verified-tree-identity-when-others-staged-files-block``）
       不在本规则内。
    任一无法判定 → 放行（拒绝只基于已证事实）。返回 None=放行；dict 结构同
    ``check_git_main_write``，``reason=main_ref_pointer_move``、
    ``reason_code=main_update_ref_stale_worktree``。
    """
    if not command or not audit_dir:
        return None
    # R4.5（2026-12-04 设计 v1.2）：三条规则回执对称——解析时收集哨兵原因，
    # 拒绝事实带上 sentinel_code/trigger（此前本规则不传累积器，与另两条不对称）。
    _ev: list[_Sentinel] = []
    verbs = _git_verbs(command, workdir, _sentinel_out=_ev)
    if not verbs:
        return None
    proven: list[tuple[str, str, str, str, str]] = []
    for branch, new, target in _update_ref_main_moves(verbs, command, workdir):
        checkout = _main_checkout_worktree(target, branch)
        remote_ref = _update_ref_remote_containing(new, branch, target)
        if checkout and remote_ref:
            proven.append((branch, new, target or "", checkout, remote_ref))
    if not proven:
        return None
    branch, new, target, checkout, remote_ref = proven[0]
    new_sha = _rev_sha(new, target) or new
    others = _active_other_lanes(audit_dir, session_id)
    live, stale = _split_stale_lanes(others, workdir=target, now=datetime.now().astimezone())
    remote = remote_ref.removeprefix("refs/remotes/")
    detail = (
        f"命令用 git update-ref 挪 refs/heads/{branch}，而 {branch} 正检出在 {checkout}："
        "update-ref 只移指针，不更新该检出的暂存区和工作树，会把旧树显示成反向“已暂存”、"
        "运行期工作树停在旧代码。"
        f"新值 {new_sha[:12]} 已在 {remote} 上——"
        f"同步本地 {branch} 请用 `git -C {checkout} merge --ff-only {remote}`"
        "（完成则一并更新暂存区和工作树；因未提交改动、未跟踪文件同名或无法快进被拒时"
        "停下问人）。不要用 update-ref / branch -f / reset --soft 挪 main 指针。"
    )
    return {
        "reason": "main_ref_pointer_move",
        "reason_code": "main_update_ref_stale_worktree",
        "operation": f"update-ref {branch} -> {new_sha[:12]}",
        "detail": detail + _stale_note(stale),
        "lanes": live[:5],
        "stale_lanes": _stale_payload(stale),
        # R4.5：与 check_git_main_write 同三档词汇（拒绝必为已证实的指针移动）
        "judgment": "verb_resolved",
        **(
            {"sentinel_code": _ev[0].code, "trigger": _ev[0].fragment}
            if _ev
            else {}
        ),
    }
