"""Weighted scoring. Tier 1 needs corroborating signals, tier 2 is one solid signal."""
from datetime import datetime, timezone

WEIGHTS = {"retail_partnership": 55, "edi_hiring": 50, "retail_expansion": 35}
MULTI_SIGNAL_BONUS = 15
TIER1_MIN = 75
TIER2_MIN = 40


def recency_factor(signal_date, now):
    if signal_date is None:
        return 0.6
    if signal_date.tzinfo is None:
        signal_date = signal_date.replace(tzinfo=timezone.utc)
    days = (now - signal_date).days
    if days <= 14:
        return 1.0
    if days <= 45:
        return 0.85
    if days <= 90:
        return 0.7
    return 0.5


def score_company(signals, now=None):
    """signals: list of dicts with signal_type, confidence, signal_date. Returns (score, tier)."""
    now = now or datetime.now(timezone.utc)
    best = {}
    for s in signals:
        weight = WEIGHTS.get(s["signal_type"], 0)
        value = weight * float(s["confidence"]) * recency_factor(s.get("signal_date"), now)
        if value > best.get(s["signal_type"], 0):
            best[s["signal_type"]] = value
    total = sum(best.values())
    if len(best) >= 2:
        total += MULTI_SIGNAL_BONUS
    total = min(100.0, round(total, 1))
    tier = 1 if total >= TIER1_MIN else 2 if total >= TIER2_MIN else 3
    return total, tier
