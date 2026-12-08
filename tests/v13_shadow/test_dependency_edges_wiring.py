"""V13 §6.3 dependency-edge full-test plan wiring (candidate, opt-in).

Covers the new ``plan_full_test_dependency_edges`` contract and the
``host_verify_issuer._batch_plan`` opt-in via the repo-controlled
``_V13_DEPENDENCY_EDGES_FILE`` constant (never an environment variable):

- explicit dependency edges yield only cross-group pair units along real
  dependency edges; in-group edges are covered by the group's own batch;
- unknown paths, malformed files and wrong shapes fail closed;
- V2 files must bind to the actual frozen candidate (material digest,
  changed-paths digest, non-empty edge source); a legacy unbound v1 file or
  any binding mismatch is rejected, never trusted;
- malformed or unbound opt-in input falls back to the legacy all-pairs
  plan, which is strictly more units, never fewer;
- absent opt-in file keeps the legacy plan identical.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import llm_loop.introspection.host_verify_issuer as hvi
from llm_loop.introspection.host_verify_issuer import (
    _batch_plan,
    _load_dependency_edges,
)
from llm_loop.tools.review_batch_plan import (
    plan_full_test_dependency_edges,
    plan_full_test_pairs,
)

#: Re-point target that is guaranteed absent: the default-OFF baseline.
_ABSENT_EDGES = Path("/nonexistent-v13-edges-absent")


def _material_sha(diff: str) -> str:
    return hashlib.sha256(diff.encode()).hexdigest()


def _paths_sha(names) -> str:
    return hashlib.sha256(
        json.dumps(sorted(names), ensure_ascii=False).encode()
    ).hexdigest()


def _edges_v2(diff, names, edges, source="static-import-graph:v1"):
    return {
        "schema": "lfl.v13-dependency-edges/v2",
        "material_sha256": _material_sha(diff),
        "changed_paths_sha256": _paths_sha(names),
        "edge_source": source,
        "edges": edges,
    }


def _names(count: int) -> list[str]:
    return [f"src/pkg/mod_{i:03d}.py" for i in range(count)]


def _sections(count: int, size: int) -> list[tuple[str, int]]:
    return [(name, size) for name in _names(count)]


def _synthetic_diff(path_count: int, per_path_lines: int) -> tuple[str, list[str]]:
    names = _names(path_count)
    parts = []
    for name in names:
        body = "".join(f"+def handler_{i}(arg):\n" for i in range(per_path_lines))
        parts.append(
            f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n"
            f"@@ -0,0 +1,{per_path_lines} @@\n{body}"
        )
    return "".join(parts), names


def _binding() -> dict:
    return {
        "lane_id": "lane-7c2cfa52",
        "base": "1" * 40,
        "head": "2" * 40,
        "owner": "d1fee8e0",
        "models": ["glm/glm-5.3-flash"],
    }


def _pair_units(units) -> list:
    return [u for u in units if u.kind == "pair"]


def _fixed_ceiling(monkeypatch, ceiling: int) -> None:
    monkeypatch.setattr(
        hvi, "review_material_budget", lambda **_kwargs: ceiling
    )


def test_cross_group_edges_yield_exactly_those_units():
    sections = _sections(6, 100)
    edges = [("src/pkg/mod_000.py", "src/pkg/mod_001.py"),
             ("src/pkg/mod_001.py", "src/pkg/mod_005.py")]
    pairs = plan_full_test_dependency_edges(
        sections, dependency_edges=edges, ceiling_chars=300,
    )
    assert len(pairs) == 2
    assert pairs[0].paths == ("src/pkg/mod_000.py", "src/pkg/mod_001.py")
    assert pairs[1].paths == ("src/pkg/mod_001.py", "src/pkg/mod_005.py")


def test_in_group_edges_need_no_cross_unit():
    # 12 paths of 100 chars, ceiling 900 -> batches of 4 -> 3 groups.
    sections = _sections(12, 100)
    edges = [("src/pkg/mod_000.py", "src/pkg/mod_001.py")]
    pairs = plan_full_test_dependency_edges(
        sections, dependency_edges=edges, ceiling_chars=900,
    )
    assert pairs == ()


def test_unknown_edge_path_fails_closed():
    sections = _sections(6, 100)
    with pytest.raises(ValueError) as exc:
        plan_full_test_dependency_edges(
            sections,
            dependency_edges=[("src/pkg/mod_000.py", "src/nope.py")],
            ceiling_chars=300,
        )
    assert "dependency_edge_unknown_path:src/nope.py" in str(exc.value)


def test_fewer_than_three_groups_keeps_joint_not_required():
    sections = _sections(3, 100)
    with pytest.raises(ValueError) as exc:
        plan_full_test_dependency_edges(
            sections, dependency_edges=[], ceiling_chars=100_000,
        )
    assert "full_test_joint_not_required" in str(exc.value)


def test_duplicate_and_reversed_edges_collapse_sorted():
    sections = _sections(6, 100)
    edges = [("src/pkg/mod_001.py", "src/pkg/mod_002.py"),
             ("src/pkg/mod_002.py", "src/pkg/mod_001.py"),
             ("src/pkg/mod_001.py", "src/pkg/mod_002.py"),
             ("src/pkg/mod_000.py", "src/pkg/mod_003.py")]
    pairs = plan_full_test_dependency_edges(
        sections, dependency_edges=edges, ceiling_chars=300,
    )
    assert [p.paths for p in pairs] == [
        ("src/pkg/mod_000.py", "src/pkg/mod_003.py"),
        ("src/pkg/mod_001.py", "src/pkg/mod_002.py"),
    ]


def test_dependency_plan_never_exceeds_all_pairs():
    # 12 paths of 100 chars, ceiling 450 -> batches of 2 -> 6 groups.
    sections = _sections(12, 100)
    all_pairs = plan_full_test_pairs(sections, ceiling_chars=450)
    assert len(all_pairs) == 15  # C(6, 2)
    edges = [("src/pkg/mod_000.py", "src/pkg/mod_004.py"),
             ("src/pkg/mod_004.py", "src/pkg/mod_008.py"),
             ("src/pkg/mod_009.py", "src/pkg/mod_011.py")]
    dep_pairs = plan_full_test_dependency_edges(
        sections, dependency_edges=edges, ceiling_chars=450,
    )
    assert 0 < len(dep_pairs) < len(all_pairs)


def test_load_dependency_edges_validates_shape_and_normalizes(tmp_path):
    names = ["a", "b", "c", "d"]
    good = _edges_v2("diff-text", names, [["b", "a"], ["a", "b"], ["a", "a"], ["c", "d"]])
    # 出现顺序保留（b, a 先登记）；反序重复与自环折叠。
    loaded = _load_dependency_edges_file(tmp_path, good, names)
    assert loaded == (("b", "a"), ("c", "d"))
    with pytest.raises(ValueError):
        _load_dependency_edges_file(tmp_path, {"edges": [["a"]]}, names)
    with pytest.raises(ValueError):
        _load_dependency_edges_file(tmp_path, {"edges": [["a", 1]]}, names)
    with pytest.raises(ValueError):
        _load_dependency_edges_file(tmp_path, {"edges": "nope"}, names)
    with pytest.raises(ValueError):
        _load_dependency_edges_file(tmp_path, ["not", "a", "dict"], names)
    with pytest.raises(ValueError):
        _load_dependency_edges_file(
            tmp_path, {"edges": [["a", "ghost"]]}, names,
        )


def test_load_dependency_edges_rejects_unbound_files(tmp_path):
    names = ["a", "b", "c", "d"]
    edges = [["a", "b"]]
    # 旧 v1 无绑定文件：不再被信任。
    with pytest.raises(ValueError) as exc:
        _load_dependency_edges_file(tmp_path, {"edges": edges}, names)
    assert "dependency_edges_schema_invalid" in str(exc.value)
    # 绑定参数缺失：调用方错误，fail closed。
    path = tmp_path / "edges-missing-binding.json"
    path.write_text(json.dumps(_edges_v2("d", names, edges)), encoding="utf-8")
    with pytest.raises(ValueError) as exc:
        _load_dependency_edges(
            str(path), names, material_sha256="", changed_paths_sha256="",
        )
    assert "dependency_edges_binding_missing" in str(exc.value)
    # material digest 不匹配：文件不是为该候选生成。
    with pytest.raises(ValueError) as exc:
        _load_dependency_edges_file(
            tmp_path, _edges_v2("other-diff", names, edges), names,
        )
    assert "dependency_edges_material_mismatch" in str(exc.value)
    # 路径集合 digest 不匹配：图与实际变更集不符。
    wrong = _edges_v2("diff-text", names, edges)
    wrong["changed_paths_sha256"] = "0" * 64
    with pytest.raises(ValueError) as exc:
        _load_dependency_edges_file(tmp_path, wrong, names)
    assert "dependency_edges_paths_mismatch" in str(exc.value)
    # 无来源声明：无法归因生成器，拒绝。
    nosource = _edges_v2("diff-text", names, edges, source="  ")
    with pytest.raises(ValueError) as exc:
        _load_dependency_edges_file(tmp_path, nosource, names)
    assert "dependency_edges_source_missing" in str(exc.value)


def _load_dependency_edges_file(tmp_path, payload, names):
    path = tmp_path / "edges.json"
    path.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    return _load_dependency_edges(
        str(path), list(names),
        material_sha256=_material_sha("diff-text"),
        changed_paths_sha256=_paths_sha(names),
    )


def test_batch_plan_absent_env_matches_legacy(monkeypatch):
    diff, names = _synthetic_diff(117, 30)
    _fixed_ceiling(monkeypatch, 60_000)
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", _ABSENT_EDGES)
    legacy = _batch_plan(diff, names, _binding())
    again = _batch_plan(diff, names, _binding())
    assert legacy[0] == again[0]
    assert _pair_units(legacy[3]) == _pair_units(again[3])


def test_batch_plan_with_edges_file_uses_dependency_units(monkeypatch, tmp_path):
    # 60 行/路径 -> 约 6 组：旧全组合 C(6,2)=15 对，显式边严格更少。
    diff, names = _synthetic_diff(117, 60)
    _fixed_ceiling(monkeypatch, 60_000)
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", _ABSENT_EDGES)
    legacy = _batch_plan(diff, names, _binding())
    edge_file = tmp_path / "edges.json"
    edge_file.write_text(json.dumps(_edges_v2(diff, names, [
        [names[0], names[40]],
        [names[40], names[80]],
        [names[1], names[81]],
    ])), encoding="utf-8")
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", edge_file)
    plan_id, mode, _ceiling, units, _brief = _batch_plan(diff, names, _binding())
    assert mode == legacy[1]
    # plan_id 绑定单元集合：pair 集合变化必须产生不同计划身份。
    assert plan_id != legacy[0]
    dep_pairs = _pair_units(units)
    # 约 6 组 -> 旧全组合 C(6,2)=15 对；3 条显式边远小于它（组边界微小
    # 漂移不影响数量级差距），断言依赖计划严格更少且覆盖边端点。
    assert 0 < len(dep_pairs) < len(_pair_units(legacy[3]))
    covered = {p for u in dep_pairs for p in u.paths}
    assert {names[0], names[40], names[80], names[1], names[81]} <= covered


def test_batch_plan_malformed_edges_file_falls_back_to_all_pairs(
    monkeypatch, tmp_path,
):
    diff, names = _synthetic_diff(117, 30)
    _fixed_ceiling(monkeypatch, 60_000)
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", _ABSENT_EDGES)
    legacy = _batch_plan(diff, names, _binding())
    edge_file = tmp_path / "broken.json"
    edge_file.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", edge_file)
    plan_id, mode, _ceiling, units, _brief = _batch_plan(diff, names, _binding())
    assert plan_id == legacy[0]
    assert _pair_units(units) == _pair_units(legacy[3])


def test_batch_plan_unknown_edge_path_falls_back_to_all_pairs(
    monkeypatch, tmp_path,
):
    diff, names = _synthetic_diff(117, 30)
    _fixed_ceiling(monkeypatch, 60_000)
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", _ABSENT_EDGES)
    legacy = _batch_plan(diff, names, _binding())
    edge_file = tmp_path / "ghost.json"
    edge_file.write_text(
        json.dumps(_edges_v2(diff, names, [[names[0], "src/ghost.py"]])),
        encoding="utf-8",
    )
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", edge_file)
    _plan_id, _mode, _ceiling, units, _brief = _batch_plan(diff, names, _binding())
    assert _pair_units(units) == _pair_units(legacy[3])


def test_batch_plan_unbound_edge_files_fall_back_to_all_pairs(
    monkeypatch, tmp_path,
):
    """任一绑定缺陷（旧格式/material 不符/路径集不符/无来源）都回退全组合。"""
    diff, names = _synthetic_diff(117, 30)
    _fixed_ceiling(monkeypatch, 60_000)
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", _ABSENT_EDGES)
    legacy = _batch_plan(diff, names, _binding())
    variants = {
        "legacy-v1.json": {"edges": [[names[0], names[1]]]},
        "material-mismatch.json": _edges_v2("other-diff", names, [[names[0], names[1]]]),
        "paths-mismatch.json": (
            lambda p: {**p, "changed_paths_sha256": "0" * 64})(
            _edges_v2(diff, names, [[names[0], names[1]]])
        ),
        "no-source.json": _edges_v2(diff, names, [[names[0], names[1]]], source=""),
    }
    for filename, payload in variants.items():
        edge_file = tmp_path / filename
        edge_file.write_text(json.dumps(payload), encoding="utf-8")
        monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", edge_file)
        plan_id, _mode, _c, units, _brief = _batch_plan(diff, names, _binding())
        assert plan_id == legacy[0], filename
        assert _pair_units(units) == _pair_units(legacy[3]), filename


def test_batch_plan_fallback_absorbs_joint_not_required_like_no_file_path(
    monkeypatch, tmp_path,
):
    """绑定缺陷触发回退且材料组<3 时，回退必须像无文件路径一样吸收
    ``full_test_joint_not_required``（pairs=()），而不是冒泡成硬错误。

    无文件路径：legacy 计划组<3 → 该信号被吸收为空 pair 集。有文件但
    绑定缺陷（参数求值期抛出，组数无关）时回退跑同一 legacy 计划，其
    组<3 信号不得因「处于回退分支」就升级为 HostVerifyError——两个
    路径对同一材料必须产生同一计划。
    """
    diff, names = _synthetic_diff(117, 5)
    _fixed_ceiling(monkeypatch, 60_000)
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", _ABSENT_EDGES)
    legacy = _batch_plan(diff, names, _binding())
    assert _pair_units(legacy[3]) == []
    edge_file = tmp_path / "mismatch-small.json"
    edge_file.write_text(
        json.dumps(_edges_v2("other-diff", names, [[names[0], names[1]]])),
        encoding="utf-8",
    )
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", edge_file)
    plan_id, _mode, _c, units, _brief = _batch_plan(diff, names, _binding())
    assert plan_id == legacy[0]
    assert _pair_units(units) == []


def test_batch_plan_fallback_reraises_unrelated_value_errors(
    monkeypatch, tmp_path,
):
    """回退只吸收明确的 ``full_test_joint_not_required``；其余 ValueError
    必须严格拒绝（原样冒泡为 HostVerifyError），不得被回退路径吞掉。"""
    diff, names = _synthetic_diff(117, 60)
    _fixed_ceiling(monkeypatch, 60_000)
    edge_file = tmp_path / "mismatch-big.json"
    edge_file.write_text(
        json.dumps(_edges_v2("other-diff", names, [[names[0], names[1]]])),
        encoding="utf-8",
    )
    monkeypatch.setattr(hvi, "_V13_DEPENDENCY_EDGES_FILE", edge_file)

    def _boom(*_args, **_kwargs):
        raise ValueError("review_batch_synthetic_guard")

    monkeypatch.setattr(hvi, "plan_full_test_pairs", _boom)
    with pytest.raises(hvi.HostVerifyError, match="review_batch_synthetic_guard"):
        _batch_plan(diff, names, _binding())
