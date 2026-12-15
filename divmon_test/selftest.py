"""v6.0 力度内核自检（不依赖真实行情，可独立运行）。

  .venv\\Scripts\\python.exe -m divmon_test.selftest

覆盖 §6.5 算例 A/B/C、权重归一化、边界(分母 0)、MACD 参数档、数据不足。
"""
from __future__ import annotations

from datetime import datetime

from .contract import Center, Element, Params
from .force import classify_force_state, compute_force

DT = datetime(2025, 9, 1, 9, 31)


def _el(direction, p0, p1, b0, b1, hi, lo, idx=0) -> Element:
    return Element(idx=idx, type="SEG", level="L1", direction=direction,
                   start_price=p0, end_price=p1, start_bar=b0, end_bar=b1,
                   start_dt=DT, end_dt=DT, high=hi, low=lo,
                   completed=True, tentative=False)


def _ctr(zg, zd, gg=None, dd=None, idx=0) -> Center:
    return Center(idx=idx, level="L1", direction="up", zg=zg, zd=zd,
                  gg=zg if gg is None else gg, dd=zd if dd is None else dd,
                  start_idx=0, end_idx=1, enter_idx=None, leave_idx=None,
                  third_point=None, closed=True, confirmed_bar=1)


def main() -> int:
    p = Params()

    # ---- 算例A（§6.5）：B中枢 ZG=3500,ZD=3450；b(3400→3600,T=120)；c(3480→3620,T=180,H=3640)
    b = _el("up", 3400, 3600, 0, 119, 3600, 3400, 1)
    c = _el("up", 3480, 3620, 200, 379, 3640, 3480, 2)
    ctr = _ctr(3500, 3450)
    f = compute_force(c, b, ctr, None, p, "L1")
    assert abs(f.r_amp - 0.700) < 1e-3, f.to_dict()
    assert abs(f.r_slope - 0.4667) < 1e-3, f.to_dict()
    assert abs(f.r_time - 0.6667) < 1e-3, f.to_dict()
    assert abs(f.r_ctr - 1.2667) < 1e-3, f.to_dict()
    assert abs(f.R - 0.759) < 1e-3, f.to_dict()
    assert f.force_state == "WEAKENING" and f.weak(p.EPS), f.to_dict()
    # 归一化：原始加权和 0.835 ≠ R(0.759)
    raw = (p.W_AMP * f.r_amp + p.W_SLOPE * f.r_slope + p.W_TIME * f.r_time + p.W_CTR * f.r_ctr)
    assert abs(raw - 0.835) < 1e-3 and abs(raw - f.R) > 0.05, (raw, f.R)

    # ---- 算例B/C：中性带与证伪（直接测判定表 §6.2）
    assert classify_force_state(0.968, p.EPS) == "NEUTRAL"
    assert classify_force_state(1.109, p.EPS) == "STRENGTHENING"
    assert classify_force_state(0.949, p.EPS) == "WEAKENING"

    # ---- 边界：前段幅度为 0 → r_amp/r_slope 记 1，且带 ZERO_DENOM
    a0 = _el("up", 100, 100, 0, 39, 101, 99, 3)
    c0 = _el("up", 100, 120, 40, 79, 121, 99, 4)
    f0 = compute_force(c0, a0, _ctr(110, 95), None, p, "L1")
    assert abs(f0.r_amp - 1.0) < 1e-9 and any("ZERO_DENOM" in n for n in f0.notes), f0.to_dict()

    # ---- 数据不足：T < min_bars_for_force → INSUFFICIENT
    a1 = _el("up", 100, 110, 0, 1, 111, 99, 5)
    c1 = _el("up", 100, 120, 2, 3, 121, 99, 6)
    f1 = compute_force(c1, a1, _ctr(110, 95), None, p, "L1")
    assert f1.force_state == "INSUFFICIENT" and f1.R is None, f1.to_dict()

    # ---- MACD 参数档（§6.4.1）
    assert p.macd_params("L1") == (12, 26, 9)
    assert p.macd_params("L2") == (60, 130, 45)
    assert p.macd_params("L3") == (300, 650, 225)
    # 权重和 1.10
    assert abs(p.weight_sum - 1.10) < 1e-9

    print("SELFTEST_OK: v6.0 算例A(0.759) + 中性带 + 归一化 + 边界 + 数据不足 + MACD 参数档")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
