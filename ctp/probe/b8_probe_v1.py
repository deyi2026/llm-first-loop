# v1 变体（由 ctp/probe/b8_probe.py 逐字复制 + 最小补丁）：v1 ctp_reader(1025a87ad) + sigma_px_rectified=0.6（声明值）+ reader-v1-probe + --min-window。判定逻辑/窗口收缩/记录 schema 与原版一致。
#!/usr/bin/env python3
"""B8 端到端探针：探针板(已知) -> 真实照片 -> reader 读取 -> logical_id 解析三态 -> 报告。

三态口径（SPEC C-5 字段表：code=码内即全局 ID / resolved=经注册表解析 / unresolved=离线且无快照）：
- resolved: resolver 经 index_to_target_id + R-5 验签返回 target_id（真实注册表链路）；
- unresolved: 板上未注册 index（10/15）-> resolver 返回 None（真实未命中，非降级）；
- code: 36h11 板内索引不等于全局 ID（SPEC C-1d），v0 reader 结构上不产 code 态——
  按 SPEC 定义在契约层验证（valid 正例 + logical_id 为 null 的应拦负例），报告如实声明。

用法:
  .venv/bin/python ctp/probe/b8_probe.py --selfcheck          # 不依赖照片：验签链 + code 契约验证
  .venv/bin/python ctp/probe/b8_probe.py --photos <dir> [--out <dir>]  # 正式探针
"""
import argparse
import dataclasses
import datetime
import hashlib
import json
import os
import sys

sys.path.insert(0, "<WORKSPACE>/.tmp-l3v1/ctp_src_v1/ctp/src")

import numpy as np
from PIL import Image

from ctp_calib.pixel import PinholeCamera
from ctp_contract import collect_errors, load_observation
from ctp_registry import RegistryRecord, verify_signature
from ctp_reader.config import ThresholdConfig
from ctp_reader.errors import ReaderError
from ctp_reader.gate import ReadGate
from ctp_reader.reader import Reader

ROOT = "<WORKSPACE>"
BOARD_DIR = os.path.join(ROOT, "ctp/probe/board")
REG_DIR = os.path.join(ROOT, "ctp/probe/registry")
FIX_VALID = os.path.join(ROOT, "ctp/tests/fixtures/valid/v01_minimal_code.json")
FIX_INVALID = os.path.join(ROOT, "ctp/tests/fixtures/invalid/i06_logical_null_with_code.json")
MIN_WINDOW = 900  # 窗口下限（像素）：沿用 B3 实测参数
SHRINK = 0.12

EXPECTED_RESOLVED = {
    "0": "ORG-CTPP:00000001",
    "3": "ORG-CTPP:00000002",
    "8": "ORG-CTPP:00000003",
    "9": "ORG-CTPP:00000004",
}


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_resolver():
    """registry -> resolver(target_index) -> target_id | None。R-5：绑定前必验签，验签失败抛错（fail-closed）。"""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    pub_hex = open(os.path.join(REG_DIR, "authority_public_key.hex")).read().strip()
    pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))
    id_map = json.loads(open(os.path.join(REG_DIR, "index_to_target_id.json")).read())
    records = {}
    with open(os.path.join(REG_DIR, "registry.jsonl")) as fh:
        for line in fh:
            if line.strip():
                rec = RegistryRecord.from_json_line(line)
                records[rec.target_id] = rec

    def resolver(target_index):
        target_id = id_map.get(str(target_index))
        if target_id is None:
            return None  # 未注册：真实未命中 -> unresolved
        verify_signature(records[target_id], pub)
        return target_id

    return resolver


def check_code_contract():
    """code 态契约层验证：正例可解析且 resolution=code；负例（code+logical_id=null）被拒。"""
    obs = load_observation(FIX_VALID)
    assert obs.resolution.value == "code", f"正例 resolution={obs.resolution!r}"
    with open(FIX_INVALID, encoding="utf-8") as fh:
        bad = json.load(fh)
    errors = collect_errors(bad)
    assert errors, "负例未被拒：i06_logical_null_with_code 应产生校验错误"
    return {
        "valid_fixture": FIX_VALID,
        "valid_parse": "pass",
        "invalid_fixture": FIX_INVALID,
        "invalid_rejected": True,
        "invalid_error_count": len(errors),
    }


def selfcheck():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from ctp_registry import RegistryError

    resolver = load_resolver()
    assert resolver(0) == "ORG-CTPP:00000001", "resolved 链路失败"
    assert resolver(3) == "ORG-CTPP:00000002"
    assert resolver(10) is None, "未注册 index 应返回 None"
    assert resolver(15) is None
    wrong_pub = Ed25519PrivateKey.generate().public_key()
    try:
        resolver(0)
        pub_hex = open(os.path.join(REG_DIR, "authority_public_key.hex")).read().strip()
        rec = RegistryRecord.from_json_line(
            [l for l in open(os.path.join(REG_DIR, "registry.jsonl")) if l.strip()][0])
        verify_signature(rec, wrong_pub)
        raise AssertionError("错误公钥未触发验签失败")
    except RegistryError as exc:
        assert exc.code == "signature_invalid", f"期望 signature_invalid，得 {exc.code}"
    code_result = check_code_contract()
    print(json.dumps({
        "resolver_resolved": True,
        "resolver_unregistered_none": True,
        "verify_signature_negative": "signature_invalid",
        "code_contract": code_result,
    }, ensure_ascii=False, indent=2))
    print("SELFCHECK PASS")


def make_reader(width, height):
    camera = PinholeCamera(fx=3000.0, fy=3000.0, cx=width / 2.0, cy=height / 2.0)
    return Reader(
        gate=ReadGate(ThresholdConfig(min_visible_corners=4, min_visible_data_ratio=1.0)),
        camera=camera,
        tag_size_m=0.05,
        sigma_px=0.3,
        sigma_px_rectified=0.6,  # 声明值：2×v0，覆盖 quad 角点拟合系统项；无实测标定，evidence 如实记录为假设
        coverage_factor_k=2.0,
        reader_id="reader-v1-probe",
        reader_version="1.0.0",
        frame_ref="frame:ctp-probe/photo",
    )


def read_with_framing(gray, reader, timestamp, resolver):
    """中心收紧窗口 + fail-closed 解码（B3 实测同款预处理，如实报告窗口）。"""
    height, width = gray.shape
    fx0, fy0, fx1, fy1 = 0, 0, width, height
    attempts, last_err = [], None
    while True:
        window = gray[fy0:fy1, fx0:fx1]
        if window.shape[0] < MIN_WINDOW or window.shape[1] < MIN_WINDOW:
            break
        try:
            obs = reader.read(window, timestamp=timestamp, resolver=resolver, degradation="none")
            attempts.append({"win": [fx0, fy0, fx1, fy1], "result": "decoded"})
            return obs, attempts, None
        except ReaderError as exc:
            attempts.append({"win": [fx0, fy0, fx1, fy1], "code": exc.code})
            last_err = f"{exc.code}: {exc}"
            dx = int((fx1 - fx0) * SHRINK)
            dy = int((fy1 - fy0) * SHRINK)
            fx0, fx1 = fx0 + dx, fx1 - dx
            fy0, fy1 = fy0 + dy, fy1 - dy
    return None, attempts, last_err


def probe(photos_dir: str, out_dir: str):
    os.makedirs(out_dir, exist_ok=True)
    resolver = load_resolver()
    files = sorted(f for f in os.listdir(photos_dir)
                   if f.lower().endswith((".jpg", ".jpeg", ".png")))
    if not files:
        raise SystemExit(f"no photos in {photos_dir}")
    rows, raw_records = [], []
    decoded = resolved_n = unresolved_n = rejected_n = 0
    for name in files:
        path = os.path.join(photos_dir, name)
        gray = np.asarray(Image.open(path).convert("L"), dtype=np.uint8)
        ts = datetime.datetime.fromtimestamp(os.path.getmtime(path)).astimezone().isoformat(timespec="seconds")
        reader = make_reader(gray.shape[1], gray.shape[0])
        obs, attempts, last_err = read_with_framing(gray, reader, ts, resolver)
        record = {"file": name, "sha256": sha256_file(path), "attempts": attempts}
        if obs is None:
            rejected_n += 1
            record.update({"ok": False, "code": "ALL_WINDOWS_FAILED", "detail": last_err})
        else:
            decoded += 1
            unc = dataclasses.asdict(obs.uncertainty) if obs.uncertainty else None
            res = str(obs.resolution).split(".")[-1].lower()
            if res == "resolved":
                resolved_n += 1
            elif res == "unresolved":
                unresolved_n += 1
            record.update({
                "ok": True,
                "target_index": obs.target_index,
                "resolution": res,
                "logical_id": obs.logical_id,
                "q_xyzw": [round(v, 6) for v in (obs.pose.quaternion.x, obs.pose.quaternion.y,
                                                 obs.pose.quaternion.z, obs.pose.quaternion.w)],
                "position_m_xyz": [round(v, 5) for v in (obs.pose.position_m.x, obs.pose.position_m.y,
                                                         obs.pose.position_m.z)],
                "uncertainty": unc,
                "observation_json": dataclasses.asdict(obs, dict_factory=lambda kv: {k: str(v) for k, v in kv}),
            })
        raw_records.append(record)
    evidence = {
        "board": {f: sha256_file(os.path.join(BOARD_DIR, f))
                  for f in sorted(os.listdir(BOARD_DIR))},
        "registry": {f: sha256_file(os.path.join(REG_DIR, f))
                     for f in sorted(os.listdir(REG_DIR))},
        "photos_dir": photos_dir,
        "photos": {r["file"]: r["sha256"] for r in raw_records},
        "code_contract": check_code_contract(),
        "counts": {"decoded": decoded, "resolved": resolved_n,
                   "unresolved": unresolved_n, "rejected": rejected_n, "total": len(files)},
    }
    with open(os.path.join(out_dir, "probe-results.json"), "w", encoding="utf-8") as fh:
        json.dump({"records": raw_records, "evidence": evidence}, fh, ensure_ascii=False, indent=2)
    pass_probe = decoded >= 1 and resolved_n >= 1 and unresolved_n >= 1
    print(json.dumps(evidence["counts"], ensure_ascii=False))
    print("PROBE", "PASS" if pass_probe else "FAIL",
          f"(need decoded>=1, resolved>=1, unresolved>=1; rejected={rejected_n})")
    print(f"results: {os.path.join(out_dir, 'probe-results.json')}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selfcheck", action="store_true")
    ap.add_argument("--photos")
    ap.add_argument("--out", default=os.path.join(ROOT, "ctp/probe/runs/latest"))
    ap.add_argument("--min-window", type=int, default=900)
    args = ap.parse_args()
    global MIN_WINDOW
    MIN_WINDOW = args.min_window
    if args.selfcheck:
        selfcheck()
    elif args.photos:
        probe(args.photos, args.out)
    else:
        ap.error("需要 --selfcheck 或 --photos <dir>")


if __name__ == "__main__":
    main()
