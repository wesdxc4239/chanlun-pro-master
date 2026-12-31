# -*- coding: utf-8 -*-
"""A5-b 独立校验：两份 system_audit 输出逐条对照（只读）。

用法：
    python tests/verify/a5b_audit_diff.py BASE_AUDIT.txt AFTER_AUDIT.txt

判定：
  1) 两份都是 64 项；
  2) AFTER 的 FAIL 集合 == BASE 的 FAIL 集合 - {CHK-006}；
  3) 除 CHK-006 外，同一条 CHK 的 expected|actual|detail 文本一致；
     仅允许 CHK-052 的 load=0.xx s 计时差异（环境噪声，非判据）。
退出码 0 表示三条全成立。
"""
from __future__ import annotations

import re
import sys

LINE = re.compile(r"\[(PASS|FAIL)\] (CHK-\d+)  (.*)")
TIMING = re.compile(r"load=\d+\.\d+s")


def load(path: str):
    rows = {}
    for ln in open(path, encoding="utf-8"):
        m = LINE.match(ln.rstrip("\n"))
        if m:
            rows[m.group(2)] = (m.group(1), m.group(3))
    return rows


def main() -> int:
    base, after = load(sys.argv[1]), load(sys.argv[2])
    print(f"base checks={len(base)} after checks={len(after)}")
    fb = sorted(k for k, v in base.items() if v[0] == "FAIL")
    fa = sorted(k for k, v in after.items() if v[0] == "FAIL")
    print(f"base  FAIL {len(fb)}: {' '.join(fb)}")
    print(f"after FAIL {len(fa)}: {' '.join(fa)}")
    ok = True
    ok &= len(base) == len(after) == 64
    if sorted(set(fb) - {"CHK-006"}) != fa:
        ok = False
        print("FAIL: after FAIL 集合 != base FAIL - CHK-006")
    diffs = []
    for k in sorted(set(base) & set(after)):
        if k == "CHK-006":
            continue
        b = TIMING.sub("load=<t>s", base[k][1])
        a = TIMING.sub("load=<t>s", after[k][1])
        if base[k][0] != after[k][0] or b != a:
            diffs.append(k)
    if diffs:
        ok = False
        print("FAIL: 其余判据文本不一致:", diffs)
    else:
        print("OK: 其余 63 项状态与文本逐条一致（CHK-052 仅计时归一）")
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
