"""Daily message quotas for guests (free trial) and signed-in users.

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

    @property
    def remaining(self) -> int | None:
        return None if not self.limit else max(0, self.limit - self.used)

    @property
    def exhausted(self) -> bool:
        return bool(self.limit) and self.used >= self.limit

    def as_dict(self) -> dict:
        return {"used": self.used, "limit": self.limit, "remaining": self.remaining}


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


def _reserve(*slots: tuple[str, str, int]) -> Reservation | None:
    """Take every (scope, key, limit) slot or none of them."""
    day, taken = _today(), Reservation()
    for scope, key, limit in slots:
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

def user_limit(user) -> int:
    """Unverified accounts get the guest quota until they open the link in the sign-up e-mail."""
    return settings.AI_DAILY_CHAT_LIMIT if user.email_verified else settings.GUEST_DAILY_CHAT_LIMIT


def user_quota(user) -> Quota:
    return Quota(used=_used("user", user.pk), limit=user_limit(user))


def reserve_user(user, ip: str = "") -> Reservation | None:
    slots = [("user", user.pk, user_limit(user))]
    if not user.email_verified and ip:
        # unverified accounts also share the guests' per-IP cap, so ten throwaway sign-ups from one
        # network get no more than the guests on that network
        slots.append(("guest_ip", ip, settings.GUEST_DAILY_IP_LIMIT))
    return _reserve(*slots)


def prune(keep_days: int = 7) -> int:
    """Delete counters older than `keep_days` (run daily, see the prune_usage command)."""
    cutoff = _today() - timedelta(days=keep_days)
    deleted, _ = UsageCounter.objects.filter(day__lt=cutoff).delete()
    return deleted
