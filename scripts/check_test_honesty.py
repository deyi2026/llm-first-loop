#!/usr/bin/env python3
"""Gen498 Fix1b（GOAL-20261210-e45cd68b）：测试面诚实性扫描——恒真断言机械检测。

独审材料投影测试面（host_verify_issuer._batch_plan test-surface projection）后，
本扫描提供机械层兜底：恒真断言让"必失败测试"伪装成"通过"，运行门（R9）无法
区分。三层兜底 = R9 全量真实运行 + 本机械扫描 + test-surface 诚实性审查。

用法：
  python3 scripts/check_test_honesty.py               # 扫描 tests/ 与 webui/src 下的测试文件
  python3 scripts/check_test_honesty.py --paths A B   # 只扫指定文件（绝对或相对仓库根）

退出码：0=干净；1=发现恒真断言（打印 文件:行: 内容）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 恒真断言模式（v1 最小集；扩展新模式时必须附应拦输入实测，RULE-AI-35）。
_PY_PATTERNS = [
    # 字面量恒真：assert True / assert 1（允许行尾或 ", msg"；不误伤 assert 1 <= x 下界）
    (re.compile(r"^\s*assert\s+(True|1)\s*(,|$)"), "assert True / assert 1（字面量恒真）"),
    # 同变量自反：assert x == x（排除属性访问如 m == m.group(...)）
    (re.compile(r"^\s*assert\s+(\w+)\s*==\s*\1(?![.\w])"), "assert x == x（同变量自反）"),
]
_TS_PATTERNS = [
    (re.compile(r"expect\((true|false)\)\.toBe\(\1\)"), "expect(literal).toBe(same literal)"),
    (re.compile(r"expect\((true|false)\)\.toEqual\(\1\)"), "expect(literal).toEqual(same literal)"),
]


def _candidate_files() -> list[Path]:
    files: list[Path] = []
    for base in (ROOT / "tests", ROOT / "webui" / "src"):
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            n = p.name
            if n.startswith("test_") or n.endswith(("_test.py", ".test.ts", ".test.tsx")):
                files.append(p)
    return files


def main(argv: list[str]) -> int:
    paths_arg: list[str] | None = None
    if "--paths" in argv:
        i = argv.index("--paths")
        paths_arg = argv[i + 1:]
    files = [ROOT / p for p in paths_arg] if paths_arg else _candidate_files()
    findings: list[str] = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        is_ts = f.name.endswith((".test.ts", ".test.tsx"))
        patterns = _TS_PATTERNS if is_ts else _PY_PATTERNS
        for lineno, line in enumerate(text.splitlines(), 1):
            for rx, label in patterns:
                if rx.search(line):
                    try:
                        rel = f.relative_to(ROOT)
                    except ValueError:
                        rel = f  # --paths 指向仓库根之外的文件：显示绝对路径
                    findings.append(f"{rel}:{lineno}: [{label}] {line.strip()[:120]}")
    if findings:
        print("test-honesty: 恒真断言（必失败测试伪装为通过）", file=sys.stderr)
        for item in findings:
            print(f"  {item}", file=sys.stderr)
        return 1
    print(f"[test-honesty] clean ({len(files)} test files scanned)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
