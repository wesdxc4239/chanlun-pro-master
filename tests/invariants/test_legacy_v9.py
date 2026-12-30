"""G25（A5 裁定方案① + §7.2/§7.3 补口子）：divergence_v9 原地保留为 LEGACY_ONLY。

裁定要点：
- 扫描范围 = `<root>/src/**/*.py` 全树动态遍历（`chanstruct.v9_guard.iter_src_files` /
  `scan_v9_refs`），自动覆盖 `src/chanbei` 与未来新增目录（含无 `__init__.py` 的目录），
  不做包名枚举；
- 只查 AST 的 `Import`/`ImportFrom` 与 `build_centers`/`build_trends` 的调用/引用节点，
  `.legacy_only` 属性赋值与定义自身不算引用；
- 白名单维持窄口径：`tools/system_audit.py` 的 audit-only 导入与 `tests/` 引用天然不在
  扫描范围内，不允许用白名单掩盖 `src/` 内引用；
- 变异测试全部在 `tmp_path` 上注入（扫描函数接收根目录），**不往真实 `src/` 写文件**。

两条变异反例必须让 CHK-006（`v9_guard.main_chain_ok`）与 G25（`scan_v9_refs.hit_count`）
同时转红。
"""
from __future__ import annotations

from pathlib import Path

from chanstruct import v9_guard

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def test_v9_marked_legacy_only():
    """v9 原地保留并打标：模块 LEGACY_ONLY、两个构建器 legacy_only。"""
    from chanstruct import divergence_v9 as v9

    assert (SRC / "chanstruct" / "divergence_v9.py").exists()
    assert v9.LEGACY_ONLY is True
    assert v9.build_centers.legacy_only is True
    assert v9.build_trends.legacy_only is True


def test_src_tree_zero_reference():
    """全 src/ 树 0 引用，且确实覆盖 chanbei 与 chanstruct（非空树）。"""
    res = v9_guard.scan_v9_refs(ROOT)
    assert res["files"] > 0
    assert res["files_by_dir"].get("chanbei", 0) > 0      # chanbei 确有文件被扫
    assert res["files_by_dir"].get("chanstruct", 0) > 0
    assert res["hit_count"] == 0, res["hits"][:5]
    assert v9_guard.main_chain_ok(ROOT) is True

    # 审计行保留且带 audit-only 注释；该行不在扫描范围内（扫描只覆盖 src/）
    audit = (ROOT / "tools" / "system_audit.py").read_text(encoding="utf-8")
    line = next(ln for ln in audit.splitlines() if "divergence_v9 as v9" in ln)
    assert "audit-only" in line


def test_mutation_chanbei_builders_turn_both_red(tmp_path):
    """反例①：模拟 chanbei/structure.py 注入两个构建器调用 → CHK-006 与 G25 双红。

    目录不带 `__init__.py`，证明扫描不依赖包结构。
    """
    probe_dir = tmp_path / "src" / "chanbei"
    probe_dir.mkdir(parents=True)
    (probe_dir / "structure.py").write_text(
        "from chanstruct.divergence_v9 import build_centers, build_trends\n"
        "def rebuild(parts, centers):\n"
        "    c = build_centers(parts)\n"
        "    t = build_trends(centers, parts)\n"
        "    return c, t\n", encoding="utf-8")

    res = v9_guard.scan_v9_refs(tmp_path)
    assert res["files_by_dir"].get("chanbei", 0) == 1
    assert res["hit_count"] > 0
    assert {h["name"] for h in res["hits"]} >= {"build_centers", "build_trends"}
    assert res["hits"][0]["file"] == "src/chanbei/structure.py"
    # G25：hit_count > 0；CHK-006：main_chain_ok 为 False —— 两条同时 FAIL
    assert v9_guard.main_chain_ok(tmp_path) is False


def test_mutation_unlisted_new_dir_turns_both_red(tmp_path):
    """反例②：从未枚举过的新目录 `_mut_probe/sub/x.py` 注入 v9 引用 → 两条双红。"""
    probe_dir = tmp_path / "src" / "_mut_probe" / "sub"
    probe_dir.mkdir(parents=True)
    (probe_dir / "x.py").write_text(
        "from chanstruct import divergence_v9 as v9\n"
        "def run(parts):\n"
        "    return v9.build_centers(parts)\n", encoding="utf-8")

    res = v9_guard.scan_v9_refs(tmp_path)
    assert res["files_by_dir"].get("_mut_probe", 0) == 1
    files = {h["file"] for h in res["hits"]}
    assert files == {"src/_mut_probe/sub/x.py"}, files
    assert v9_guard.main_chain_ok(tmp_path) is False
