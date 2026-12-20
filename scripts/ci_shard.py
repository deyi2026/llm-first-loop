"""Explicit GitHub-only partition of the ordinary pytest selection.

The default local and release gates do not load this plugin. Use the test
function rather than parameter representations, which can vary across VMs.
"""

import hashlib

import pytest

SHARDS = 3


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--ci-shard", type=int, choices=range(SHARDS), required=True)


def shard_index(nodeid: str) -> int:
    key = nodeid.partition("[")[0].encode("utf-8")
    return int.from_bytes(hashlib.sha256(key).digest()[:4], "big") % SHARDS


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    index = config.getoption("ci_shard")
    kept, other = [], []
    for item in items:
        (kept if shard_index(item.nodeid) == index else other).append(item)
    config.hook.pytest_deselected(items=other)
    items[:] = kept
