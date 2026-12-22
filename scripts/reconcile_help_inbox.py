#!/usr/bin/env python3
"""协助收件箱收口对账 CLI（默认 dry-run，--apply 才写）。

终态 Goal（complete/archived）或终态 Lane（merged/closed/abandoned）关联的
pending 协助请求自动 state=closed；其余超过 TTL（默认 7 天）未应答的自动
state=expired。原字段全部保留并移入 done/（不删除任何记录）。

用法:
  python scripts/reconcile_help_inbox.py            # dry-run 统计
  python scripts/reconcile_help_inbox.py --apply    # 执行（pending -> done）
  python scripts/reconcile_help_inbox.py --ttl-days 7 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from llm_loop.introspection.help_reconcile import (  # noqa: E402
    HELP_PENDING_TTL_S,
    reconcile_help_inbox,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="协助收件箱收口对账（终态 Goal/Lane + TTL）")
    parser.add_argument(
        "--data-dir", default=str(ROOT / "data"),
        help="LFL data 目录（含 audit/ 与 interop/）",
    )
    parser.add_argument("--audit-dir", default="", help="audit 目录（缺省 <data-dir>/audit）")
    parser.add_argument(
        "--ttl-days", type=float, default=HELP_PENDING_TTL_S / 86400.0,
        help="pending 未应答 TTL（天）",
    )
    parser.add_argument("--apply", action="store_true", help="执行写入（缺省只 dry-run）")
    parser.add_argument("--json", action="store_true", help="JSON 输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    audit_dir = Path(args.audit_dir) if args.audit_dir else Path(args.data_dir) / "audit"
    result = reconcile_help_inbox(
        audit_dir,
        max_age_s=max(0.0, float(args.ttl_days) * 86400.0),
        dry_run=not args.apply,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif not result.get("pending_dir_exists", True):
        print(
            "[help reconcile] pending 目录不存在："
            f"{Path(args.data_dir) / 'interop' / 'session' / 'pending'}"
            "（检查 --data-dir / --audit-dir；这不是「没有 pending」）"
        )
    else:
        print(
            f"[help reconcile {result['mode']}] scanned={result['scanned']} "
            f"matched={result['matched']} settled={result['settled']} "
            f"closed={result['closed']} expired={result['expired']} "
            f"skipped={result['skipped']} corrupted={result['corrupted']}"
        )
        for reason, count in sorted(result["by_reason"].items()):
            print(f"  - {reason}: {count}")
        for action in result["actions"][:20]:
            print(
                f"  {action['id']} {action['need']} -> {action['state']} "
                f"({action['reason_code']})"
            )
        if result["actions_truncated"]:
            print("  ... (actions 已截断，详见 --json)")
        for item in result["degraded"]:
            print(f"  degraded: {item}")
    if not result.get("pending_dir_exists", True):
        if args.json:
            print(
                "pending 目录不存在：检查 --data-dir / --audit-dir",
                file=sys.stderr,
            )
        return 3  # F9-1: 缺目录 ≠ 没有 pending —— 非零退出码提示
    return 0 if not result["degraded"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
