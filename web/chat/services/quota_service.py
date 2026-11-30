"""Message quotas: daily for guests (free trial) and the free plan, monthly for paid plans.

A slot is *reserved* before the AI is called and *released* if the call fails, so:
  - concurrent requests can't overshoot the limit (reserving is a single conditional UPDATE);
  - a failed AI call never costs the user a message.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from ..models import UsageCounter


@dataclass(frozen=True)
class Quota:
    used: int
    limit: int  # 0 = unlimited
    period: str = "day"  # "day" or "month": when it starts over

    @property
    def remaining(self) -> int | None:
        return None if not self.limit else max(0, self.limit - self.used)

    @property
    def exhausted(self) -> bool:
        return bool(self.limit) and self.used >= self.limit

    def as_dict(self) -> dict:
        return {"used": self.used, "limit": self.limit, "remaining": self.remaining, "period": self.period}


@dataclass
class Reservation:
    slots: list[tuple[str, str, date]] = field(default_factory=list)

    def release(self) -> None:
        """Give the slots back (AI failed). Safe to call more than once."""
        for scope, key, day in self.slots:
            UsageCounter.objects.filter(scope=scope, key=key, day=day, count__gt=0).update(count=F("count") - 1)
        self.slots = []


def _today() -> date:
    return timezone.localdate()


def _used(scope: str, key: str, day: date | None = None) -> int:
    row = UsageCounter.objects.filter(scope=scope, key=str(key), day=day or _today()).values_list("count", flat=True)
    return row[0] if row else 0


def _take(scope: str, key: str, limit: int, day: date) -> bool:
    """Atomically count one use if the counter is below `limit` (0 = no limit)."""
    key = str(key)
    try:
        with transaction.atomic():
            UsageCounter.objects.get_or_create(scope=scope, key=key, day=day)
    except IntegrityError:  # another request created the row first
        pass
    rows = UsageCounter.objects.filter(scope=scope, key=key, day=day)
    if limit:
        rows = rows.filter(count__lt=limit)
    return rows.update(count=F("count") + 1) == 1


def _month() -> date:
    return _today().replace(day=1)


def _reserve(*slots: tuple) -> Reservation | None:
    """Take every (scope, key, limit[, day]) slot or none of them. Day defaults to today."""
    taken = Reservation()
    for scope, key, limit, *rest in slots:
        day = rest[0] if rest else _today()
        if not _take(scope, key, limit, day):
            taken.release()
            return None
        taken.slots.append((scope, str(key), day))
    return taken


# --- guests -------------------------------------------------------------------------------------

def guest_quota(ip: str, session_key: str) -> Quota:
    """Usage shown to the guest is per browser session; the IP cap only blocks cookie-clearing."""
    limit = settings.GUEST_DAILY_CHAT_LIMIT
    used = _used("guest_sid", session_key)
    if _used("guest_ip", ip) >= settings.GUEST_DAILY_IP_LIMIT:
        used = limit  # this network used up its share for today
    return Quota(used=min(used, limit), limit=limit)


def reserve_guest(ip: str, session_key: str) -> Reservation | None:
    return _reserve(("guest_sid", session_key, settings.GUEST_DAILY_CHAT_LIMIT),
                    ("guest_ip", ip, settings.GUEST_DAILY_IP_LIMIT))


# --- signed-in users ----------------------------------------------------------------------------

@dataclass(frozen=True)
class Limits:
    plan: str  # "free" or a billing plan code
    messages: int
    images: int  # images can't be "unlimited": 0 means none
    monthly: bool
    deep_mode: bool


def user_limits(user) -> Limits:
    """Paid plan -> its monthly quota. Free -> daily; unverified accounts get the guest quota and no images."""
    from billing.services import active_plan  # billing builds on chat, not the other way round

    plan = active_plan(user)
    if plan:
        return Limits(plan.code, plan.monthly_messages, plan.monthly_images, monthly=True, deep_mode=plan.deep_mode)
    if user.email_verified:
        return Limits("free", settings.AI_DAILY_CHAT_LIMIT, settings.FREE_DAILY_IMAGE_LIMIT, False, False)
    return Limits("free", settings.GUEST_DAILY_CHAT_LIMIT, 0, False, False)


def _scopes(limits: Limits) -> tuple[str, str, date, str]:
    if limits.monthly:
        return "user_month", "user_img_month", _month(), "month"
    return "user", "user_img", _today(), "day"


def user_limit(user) -> int:
    return user_limits(user).messages


def user_quota(user, limits: Limits | None = None) -> Quota:
    limits = limits or user_limits(user)
    scope, _, day, period = _scopes(limits)
    return Quota(used=_used(scope, user.pk, day), limit=limits.messages, period=period)


def image_quota(user, limits: Limits | None = None) -> Quota:
    limits = limits or user_limits(user)
    _, scope, day, period = _scopes(limits)
    return Quota(used=_used(scope, user.pk, day), limit=limits.images, period=period)


def reserve_user(user, ip: str = "", *, image: bool = False, limits: Limits | None = None) -> Reservation | None:
    limits = limits or user_limits(user)
    scope, img_scope, day, _ = _scopes(limits)
    if image and limits.images <= 0:
        return None
    slots = [(scope, user.pk, limits.messages, day)]
    if image:
        slots.append((img_scope, user.pk, limits.images, day))
    if not user.email_verified and ip:
        # unverified accounts also share the guests' per-IP cap, so ten throwaway sign-ups from one
        # network get no more than the guests on that network
        slots.append(("guest_ip", ip, settings.GUEST_DAILY_IP_LIMIT))
    return _reserve(*slots)


def prune(keep_days: int = 7) -> int:
    """Delete daily counters older than `keep_days` and monthly ones from before last month
    (run daily, see the prune_usage command). The current month's row is dated the 1st, so it must stay."""
    cutoff = _today() - timedelta(days=keep_days)
    daily, _ = UsageCounter.objects.filter(day__lt=cutoff).exclude(scope__endswith="_month").delete()
    last_month = (_month() - timedelta(days=1)).replace(day=1)
    monthly, _ = UsageCounter.objects.filter(scope__endswith="_month", day__lt=last_month).delete()
    return daily + monthly
