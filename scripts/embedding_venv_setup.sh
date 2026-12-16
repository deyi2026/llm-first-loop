#!/usr/bin/env bash
# 幂等重建本地 embedding 边车(127.0.0.1:8765)专用 venv。
#
# 背景（2026-12-16）: 边车原先从共享 .venv 起，而 plain `uv sync` 会剪掉
# torch/sentence-transformers（`uv sync --dry-run` 实测），launchd KeepAlive=true
# 下该服务累计崩溃 186597 次（ModuleNotFoundError，见
# data/embedding_server.stderr.pre-isolation-20261216.log.gz）。
# 迁到独立 venv 后，venv 被清理工具删除时用本脚本一条命令重建（uv 缓存命中约 1-2 分钟）。
#
# 用法: bash scripts/embedding_venv_setup.sh
# 产物解释器路径即 launchd plist ProgramArguments[0] 应指向的路径。

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="${LFL_EMBEDDING_VENV:-$HOME/.cache/lfl/embedding-venv}"
REQ="${LFL_EMBEDDING_REQ:-$SCRIPT_DIR/embedding-server-requirements.txt}"

if [[ ! -f "$REQ" ]]; then
  echo "[emb-venv] FAIL: requirements 缺失: $REQ" >&2
  exit 2
fi

if [[ ! -x "$VENV/bin/python" ]]; then
  echo "[emb-venv] creating venv: $VENV"
  uv venv "$VENV" --python 3.13
else
  echo "[emb-venv] venv exists: $VENV"
fi

echo "[emb-venv] installing pinned requirements (idempotent)"
uv pip install --python "$VENV/bin/python" -r "$REQ"

echo "[emb-venv] self-check (no model load)"
"$VENV/bin/python" - <<'PY'
import importlib.metadata as md
import sys

REQUIRED = [
    "torch", "sentence-transformers", "transformers", "onnxruntime",
    "tokenizers", "numpy", "scikit-learn", "scipy", "safetensors",
    "huggingface-hub", "fastapi", "uvicorn", "pydantic", "httpx",
]
missing = []
for pkg in REQUIRED:
    try:
        print(f"  {pkg}=={md.version(pkg)}")
    except Exception:
        missing.append(pkg)
        print(f"  {pkg}=MISSING")
if missing:
    print(f"[emb-venv] FAIL: missing {missing}", file=sys.stderr)
    sys.exit(3)

import uvicorn  # noqa: F401
import fastapi  # noqa: F401
import pydantic  # noqa: F401
from sentence_transformers import SentenceTransformer  # noqa: F401
import torch

print(f"[emb-venv] imports OK; torch {torch.__version__} mps={torch.backends.mps.is_available()}")
PY

echo "[emb-venv] READY: $VENV/bin/python"
