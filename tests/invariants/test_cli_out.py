"""CHK-057：`chanstruct run --out` 诚实化——只写 JSON，`.html` 显式报错并指向 demo。

反例：`--out x.html` 必须 `SystemExit` 且不得落文件（旧行为是写一个后缀 .html 的 JSON）。
"""
from __future__ import annotations

import json

import pytest

from chanstruct.cli import main
from chanstruct.demo import build_demo_bars


@pytest.fixture()
def csv_path(tmp_path):
    """由内置规格实例生成小 CSV（几十根，跑 CLI 秒级完成）。"""
    p = tmp_path / "mini.csv"
    lines = ["dt,open,high,low,close,volume"]
    for b in build_demo_bars():
        lines.append(f"{b.dt:%Y-%m-%d %H:%M:%S},{b.open},{b.high},{b.low},{b.close},{b.volume}")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_run_out_json_writes_json(csv_path, tmp_path):
    out = tmp_path / "snap.json"
    assert main(["run", "--csv", str(csv_path), "--out", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert {"bis", "segments", "pivots", "signals"} <= set(data)
    assert data["bar_count"] == len(build_demo_bars())


def test_run_out_html_is_rejected(csv_path, tmp_path):
    out = tmp_path / "page.html"
    with pytest.raises(SystemExit) as ei:
        main(["run", "--csv", str(csv_path), "--out", str(out)])
    msg = str(ei.value.code)
    assert "build_demo.py" in msg and ".html" in msg
    assert not out.exists()          # 反例：不得写出「其实是 JSON 的 .html」


def test_help_does_not_claim_html(capsys):
    with pytest.raises(SystemExit) as ei:
        main(["run", "--help"])
    assert ei.value.code == 0
    text = capsys.readouterr().out
    assert "不生成 HTML" in text and "或 .html" not in text
