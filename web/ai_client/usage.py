"""Record what each AI call cost, and estimate it in USD when prices are configured."""
import logging

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.utils import timezone

from .models import AIUsage

log = logging.getLogger(__name__)


def record(kind: str, usage: dict | None) -> None:
    """Add one call's tokens to today's row. Never raises: tracking must not break a chat."""
    if not isinstance(usage, dict) or not usage.get("provider"):
        return
    try:
        prompt = max(0, int(usage.get("prompt_tokens") or 0))
        completion = max(0, int(usage.get("completion_tokens") or 0))
    except (TypeError, ValueError):
        log.error("ai-service sent unusable token counts: %r", usage)
        return
    try:
        key = {"day": timezone.localdate(), "kind": kind,
               "provider": str(usage["provider"])[:30], "model": str(usage.get("model", ""))[:80]}
        try:
            with transaction.atomic():
                AIUsage.objects.get_or_create(**key)
        except IntegrityError:  # created by a concurrent request
            pass
        AIUsage.objects.filter(**key).update(
            requests=F("requests") + 1,
            prompt_tokens=F("prompt_tokens") + prompt,
            completion_tokens=F("completion_tokens") + completion,
        )
    except Exception:
        log.exception("could not record AI usage %r", usage)


def tokens_today() -> int:
    totals = AIUsage.objects.filter(day=timezone.localdate()).aggregate(p=Sum("prompt_tokens"), c=Sum("completion_tokens"))
    return (totals["p"] or 0) + (totals["c"] or 0)


def estimated_cost(row: AIUsage) -> float | None:
    """USD, from settings.AI_PRICES {"provider:model": [input $/1M, output $/1M]}; None if no price is set."""
    price = settings.AI_PRICES.get(f"{row.provider}:{row.model}")
    if not price:
        return None
    return (row.prompt_tokens * price[0] + row.completion_tokens * price[1]) / 1_000_000
