"""Paid plans. Prices are in baht; quotas are per calendar month.

The free plan is not listed here: its limits are daily and live in settings
(AI_DAILY_CHAT_LIMIT, FREE_DAILY_IMAGE_LIMIT) next to the guest trial's.
"""
from dataclasses import dataclass

PERIOD_DAYS = {"month": 30, "year": 365}
PERIOD_LABELS = {"month": "รายเดือน", "year": "รายปี"}


@dataclass(frozen=True)
class Plan:
    code: str
    name: str
    rank: int  # higher = more; decides which of two overlapping subscriptions applies
    month_price: int
    year_price: int  # 10 months' price: two months free
    monthly_messages: int
    monthly_images: int
    deep_mode: bool = True

    def price(self, period: str) -> int:
        return self.year_price if period == "year" else self.month_price


PLANS = {
    "lite": Plan("lite", "Lite", 1, month_price=99, year_price=990, monthly_messages=500, monthly_images=10,
                 deep_mode=False),
    "plus": Plan("plus", "Plus", 2, month_price=149, year_price=1490, monthly_messages=1000, monthly_images=60),
    "pro": Plan("pro", "Pro", 3, month_price=349, year_price=3490, monthly_messages=3000, monthly_images=200),
}
