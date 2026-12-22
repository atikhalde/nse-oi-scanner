"""M17: isolated PDF/F19 dual-track entry-alert research model.

The signal engine in this package is pinned to atikhalde/Massive-volume-
commit aff64e06e2647b9c556c300d3c1be7ed660f87b6.  It is a paper-research
variant, not a validated trading strategy.  No order-placement code lives here.
"""
from dataclasses import replace

from .config import StrategyConfig

ENGINE_REPOSITORY = "https://github.com/atikhalde/Massive-volume-"
ENGINE_COMMIT = "aff64e06e2647b9c556c300d3c1be7ed660f87b6"
ATTACHMENT_SHA256 = "829e72d7c0812c55812811f56a1a9992e0e8ff51aaefabecb293a408889ca9da"
F19_NAME = "F19_full_b2r50_prevAll3_ret10_00_patr20"
LIVE_HYBRID_SL_RISK_PCT = 0.025


def pdf_f19_config() -> StrategyConfig:
    """Return the exact F19 parameter overlay used by the attached report.

    The underlying StrategyConfig defaults and build_early_escalation_config()
    are the analyzed aff64e0 versions.  In particular this enables both the
    seven early-close and seven core confirm-high research trades; it does not
    import the target repository's 214-symbol fallback universe.
    """

    return replace(
        StrategyConfig(),
        min_body_to_range=0.50,
        require_prev_above_all3=True,
        min_prior_10d_return_pct=0.00,
        min_prior_atr_pct=0.0020,
    )


def live_f19_config() -> StrategyConfig:
    """Return the live F19 overlay with the approved 2.5% hybrid SL active.

    ``pdf_f19_config()`` remains the uncapped baseline for paired research.
    Early's overlay inherits this field, so both live tracks share the rule.
    """

    return replace(pdf_f19_config(), hybrid_sl_risk_pct=LIVE_HYBRID_SL_RISK_PCT)


__all__ = [
    "ATTACHMENT_SHA256",
    "ENGINE_COMMIT",
    "ENGINE_REPOSITORY",
    "F19_NAME",
    "LIVE_HYBRID_SL_RISK_PCT",
    "StrategyConfig",
    "pdf_f19_config",
    "live_f19_config",
]
