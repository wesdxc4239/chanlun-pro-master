"""v9 引用面静态守卫（A5 §7.2/§7.3 裁定，2026-12-30）。

口径：
- 扫描范围 = `<root>/src/**/*.py` 的**文件系统全树遍历**（`Path.rglob`），
  自动覆盖 `src/chanstruct`、`src/chanbei` 与未来新增目录（含无 `__init__.py` 的目录）；
  不手工列包名，也不用 `pkgutil` 之类依赖包枚举的机制。
- AST 只查 `Import` / `ImportFrom` 与对 `build_centers` / `build_trends` 的调用/引用节点；
  **排除定义自身**：`FunctionDef`/`ClassDef` 名不进节点集，`.legacy_only` 属性赋值
  （`build_centers.legacy_only = True`）不算引用。
- 定义文件 `divergence_v9.py` 自身跳过（它是被引用的对象，不是引用方）。
- 白名单不落在本模块：扫描范围只有 `src/`，因此不允许用白名单掩盖 `src/` 内的引用；
  `tools/system_audit.py` 的 audit-only 导入与 `tests/` 引用天然不在扫描范围内。

返回结构（`scan_v9_refs`）：
    {"root", "files", "files_by_dir", "hits": [{"file","line","kind","name"}], "hit_count"}

`main_chain_ok(root)` 是 CHK-006 与 G25 共用的判定：全树 0 命中**且**确实扫到了文件
（文件数为 0 视为 False，防「空树假绿」）。
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Dict, List, Union

BANNED_MODULE = "divergence_v9"
BANNED_FUNCS = ("build_centers", "build_trends")

PathLike = Union[str, Path]


def iter_src_files(root: PathLike) -> List[Path]:
    """`<root>/src` 下全部 `.py` 文件（按路径排序；无 src 时返回空表）。"""
    src = Path(root) / "src"
    if not src.is_dir():
        return []
    return sorted(p for p in src.rglob("*.py") if p.is_file())


def _ignored_ids(tree: ast.AST) -> set:
    """定义自身：`.legacy_only` 属性赋值目标子树的节点 id（不视为引用）。"""
    ignore = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Attribute) and t.attr == "legacy_only":
                    for sub in ast.walk(t):
                        ignore.add(id(sub))
    return ignore


def _scan_file(path: Path, root: Path) -> List[Dict[str, object]]:
    rel = str(path.relative_to(root))
    tree = ast.parse(path.read_text(encoding="utf-8"))
    ignore = _ignored_ids(tree)
    hits: List[Dict[str, object]] = []
    for n in ast.walk(tree):
        if id(n) in ignore:
            continue
        if isinstance(n, ast.Import):
            for a in n.names:
                if BANNED_MODULE in (a.name or "").split("."):
                    hits.append({"file": rel, "line": n.lineno, "kind": "import",
                                 "name": a.name})
        elif isinstance(n, ast.ImportFrom):
            if BANNED_MODULE in (n.module or "").split("."):
                hits.append({"file": rel, "line": n.lineno, "kind": "from-module",
                             "name": n.module})
            for a in n.names:
                if a.name in BANNED_FUNCS:
                    hits.append({"file": rel, "line": n.lineno, "kind": "from-func",
                                 "name": a.name})
                elif a.name == BANNED_MODULE:
                    hits.append({"file": rel, "line": n.lineno, "kind": "from-name",
                                 "name": a.name})
        elif isinstance(n, ast.Call):
            fn = n.func
            name = (fn.id if isinstance(fn, ast.Name)
                    else fn.attr if isinstance(fn, ast.Attribute) else None)
            if name in BANNED_FUNCS:
                hits.append({"file": rel, "line": n.lineno, "kind": "call",
                             "name": name})
        elif isinstance(n, ast.Name) and n.id in BANNED_FUNCS:
            hits.append({"file": rel, "line": n.lineno, "kind": "name", "name": n.id})
        elif isinstance(n, ast.Attribute) and n.attr in BANNED_FUNCS:
            hits.append({"file": rel, "line": n.lineno, "kind": "attribute",
                         "name": n.attr})
    return hits


def scan_v9_refs(root: PathLike) -> Dict[str, object]:
    """全 `src/` 树扫描 v9 引用；`root` 为仓库根（测试可注入 `tmp_path`）。"""
    base = Path(root)
    files = iter_src_files(base)
    by_dir: Dict[str, int] = {}
    hits: List[Dict[str, object]] = []
    for f in files:
        try:
            top = f.relative_to(base / "src").parts[0]
        except ValueError:          # pragma: no cover - rglob 保证在 src 内
            top = "."
        by_dir[top] = by_dir.get(top, 0) + 1
        if f.name == "divergence_v9.py":
            continue
        hits.extend(_scan_file(f, base))
    return {"root": str(base), "files": len(files), "files_by_dir": by_dir,
            "hits": hits, "hit_count": len(hits)}


def main_chain_ok(root: PathLike) -> bool:
    """CHK-006 / G25 共用判据：全树 0 引用，且确实扫到文件（防空树假绿）。"""
    res = scan_v9_refs(root)
    return int(res["files"]) > 0 and int(res["hit_count"]) == 0
