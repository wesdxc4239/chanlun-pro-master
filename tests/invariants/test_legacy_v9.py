"""G25（A5 裁定方案①，2026-12-29）：divergence_v9 原地保留为 LEGACY_ONLY。

裁定：v9 不删、不移目录、不加运行期 warning；`divergence_v9.LEGACY_ONLY = True`，
`build_centers` / `build_trends` 标 `legacy_only=True`；生产链路（src/chanstruct 除自身、
demo、tools 除审计行）对 `divergence_v9` / `build_centers` / `build_trends` 的引用必须为 0。

白名单：`tools/system_audit.py` 的 audit-only 导入行（CHK-005/006/041 复现用）；
`tests/test_divergence_v9.py` 为 v9 单测（18 条）。
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "chanstruct"
BANNED = {"divergence_v9", "build_centers", "build_trends"}
AUDIT_ALLOW = {"tools/system_audit.py"}


def _refs(path: Path, names: set) -> list:
    """AST 扫描：Name/Attribute/alias/ImportFrom 末段命中 names 且非本模块自定义即算引用。

    排除同名本地定义（如 tools/candidate_v8.py 自带的 `build_centers`），
    注释与字符串不参与扫描。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    local = {n.name for n in tree.body
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    for n in tree.body:
        if isinstance(n, ast.Assign):
            local |= {t.id for t in n.targets if isinstance(t, ast.Name)}
    hits = []
    for n in ast.walk(tree):
        name = None
        if isinstance(n, ast.Name):
            name = n.id
        elif isinstance(n, ast.Attribute):
            name = n.attr
        elif isinstance(n, ast.alias):
            name = (n.name or "").split(".")[-1]
        elif isinstance(n, ast.ImportFrom):
            name = (n.module or "").split(".")[-1]
        if name in names and name not in local:
            hits.append((getattr(n, "lineno", 0), name))
    return hits


def test_v9_marked_legacy_only():
    """v9 原地保留并打标：模块 LEGACY_ONLY、两个构建器 legacy_only。"""
    from chanstruct import divergence_v9 as v9

    assert (SRC / "divergence_v9.py").exists()
    assert v9.LEGACY_ONLY is True
    assert v9.build_centers.legacy_only is True
    assert v9.build_trends.legacy_only is True


def test_no_production_reference_to_v9_builders():
    """生产代码对 v9 三名的引用 = 0（src/chanstruct 自身除外）。"""
    hits = {}
    for f in SRC.rglob("*.py"):
        if f.name == "divergence_v9.py":
            continue
        r = _refs(f, BANNED)
        if r:
            hits[str(f.relative_to(ROOT))] = r
    assert hits == {}


def test_only_audit_line_and_tests_whitelisted(tmp_path):
    """全仓只允许审计行与测试白名单；审计行必须带 audit-only 注释。"""
    unexpected = {}
    for base in ("tools", "demo"):
        for f in (ROOT / base).rglob("*.py"):
            rel = str(f.relative_to(ROOT))
            r = _refs(f, BANNED)
            if r and rel not in AUDIT_ALLOW:
                unexpected[rel] = r
    assert unexpected == {}

    audit = (ROOT / "tools" / "system_audit.py").read_text(encoding="utf-8")
    line = next(ln for ln in audit.splitlines() if "divergence_v9 as v9" in ln)
    assert "audit-only" in line
    assert _refs(ROOT / "tools" / "system_audit.py", {"divergence_v9"})

    # 反例：临时模块引用 build_centers → 扫描必须抓到，证明断言不是空跑
    probe = tmp_path / "_g25_probe.py"
    probe.write_text("from chanstruct.divergence_v9 import build_centers\n", encoding="utf-8")
    assert _refs(probe, BANNED) != []
