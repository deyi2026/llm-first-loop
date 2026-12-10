"""Gen498-F1b 回归：check_test_honesty 恒真断言扫描器（R9 P1 修复——扫描器
自身必须有持久化守卫测试，模式改动不得静默破坏拦截能力）。应拦输入实测
（RULE-AI-35）：恒真 fixture 必须抓到（exit 1），下界断言不得误伤（exit 0）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from check_test_honesty import main  # noqa: E402  # scripts/ 不在包内，显式注入路径


def test_honesty_scanner_catches_literal_tautologies(tmp_path: Path, capsys):
    probe = tmp_path / "test_probe_catch.py"
    probe.write_text(
        "def test_x():\n"
        "    assert True\n"
        "    assert 1\n"
        "    x = 5\n"
        "    assert x == x\n",
        encoding="utf-8",
    )
    rc = main(["--paths", str(probe)])
    assert rc == 1
    out = capsys.readouterr().err
    assert "assert True" in out
    assert "assert 1" in out
    assert "同变量自反" in out


def test_honesty_scanner_spares_lower_bound_asserts(tmp_path: Path):
    probe = tmp_path / "test_probe_clean.py"
    probe.write_text(
        "def test_ok():\n"
        "    x = 5\n"
        "    assert 1 <= x <= 9\n"
        "    assert x == 5\n"
        "    assert x != 0\n",
        encoding="utf-8",
    )
    assert main(["--paths", str(probe)]) == 0


def test_honesty_scanner_spares_property_access_self_compare(tmp_path: Path):
    probe = tmp_path / "test_probe_attr.py"
    probe.write_text(
        "class R:\n"
        "    def group(self, n):\n"
        "        return n\n"
        "def test_attr(r):\n"
        "    assert r == r.group(1)\n",
        encoding="utf-8",
    )
    assert main(["--paths", str(probe)]) == 0


def test_honesty_scanner_ts_literal_tautologies(tmp_path: Path, capsys):
    probe = tmp_path / "test_probe_ts.test.ts"
    probe.write_text(
        "it('x', () => {\n"
        "  expect(true).toBe(true);\n"
        "  expect(false).toEqual(false);\n"
        "});\n",
        encoding="utf-8",
    )
    assert main(["--paths", str(probe)]) == 1
    assert "expect(literal)" in capsys.readouterr().err
