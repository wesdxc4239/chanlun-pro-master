"""测试型背驰监控模块（divmon_test）。

定位：在**不修改** chanstruct 原系统的前提下，只读消费 ChanEngine 快照，按
M0–M8 规则做背驰监测与买卖点标注。所有产物落在 out/divmon_test/。

级别映射（数据契约 type → level）：
  BI          -> L0（笔）
  SEG         -> L1（线段）
  SEG_CENTER  -> L1（线段中枢）
  TREND_SEG   -> L2（第 1 级走势段）
  TREND_CENTER-> L2（走势段中枢，本模块按与线段中枢同一规则从走势段派生）

依赖：仅标准库 + chanstruct（只读导入）。
"""
__version__ = "0.2.0-test"
__all__ = ["contract", "force", "detect", "replay", "beacon"]
