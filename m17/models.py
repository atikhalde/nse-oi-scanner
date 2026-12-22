from dataclasses import asdict, dataclass
from datetime import datetime


@dataclass(frozen=True)
class Signal:
    symbol: str
    timeframe: str
    timestamp: datetime
    close: float
    volume: float
    relative_volume: float
    breakout_line: float
    vwap: float
    atr: float | None
    track: str = "core_confirm_high"
    open: float | None = None
    high: float | None = None
    low: float | None = None
    entry_price: float | None = None
    stop_price: float | None = None
    tp1_price: float | None = None
    be_price: float | None = None
    trail_arm_price: float | None = None
    momentum_target_price: float | None = None
    risk_pct: float | None = None
    structural_stop_price: float | None = None
    structural_risk_pct: float | None = None
    hybrid_sl_risk_pct: float | None = None
    sl_cap_applied: bool = False
    turnover_cr: float | None = None
    body_pct: float | None = None
    body_to_range: float | None = None
    atr_mult: float | None = None
    vwap_ext_pct: float | None = None
    dry_ratio: float | None = None
    bar_vol_pct_of_5d_daily: float | None = None
    prev_day_range_pct: float | None = None
    prior_10d_return_pct: float | None = None
    ema9: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)
