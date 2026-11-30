"""Site-wide daily token budget. Guests are cut off first (at a share of the budget), members at 100%."""
import logging

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from . import usage

log = logging.getLogger(__name__)


def allows(share: float = 1.0) -> bool:
    """False once today's tokens reach `share` of AI_DAILY_TOKEN_BUDGET (0 = no budget)."""
    budget = settings.AI_DAILY_TOKEN_BUDGET
    if not budget:
        return True
    used = usage.tokens_today()
    if used < budget * share:
        return True
    # log each threshold once a day, not on every blocked request
    if cache.add(f"budget-alert:{timezone.localdate()}:{share}", 1, 86400):
        log.error("AI daily token budget reached: %s of %s tokens used (cut-off at %.0f%%)", used, budget, share * 100)
    return False


def allows_guests() -> bool:
    return allows(settings.AI_GUEST_BUDGET_SHARE)
