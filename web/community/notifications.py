"""Creating and clearing in-app notifications. Nobody is notified about their own actions."""
from datetime import timedelta

from django.utils import timezone

from .models import Notification

KEEP_DAYS = 90  # read notifications older than this are deleted by prune_notifications


def notify(recipient, verb: str, *, actor=None, post=None, comment=None) -> Notification | None:
    if actor is not None and actor.pk == recipient.pk:
        return None
    if verb in (Notification.LIKE, Notification.REPOST, Notification.FOLLOW):
        # like -> unlike -> like (or follow/unfollow) must not ping the recipient again and again
        existing = Notification.objects.filter(recipient=recipient, actor=actor, verb=verb, post=post).first()
        if existing:
            return existing
    return Notification.objects.create(recipient=recipient, actor=actor, verb=verb, post=post, comment=comment)


def withdraw(recipient, verb: str, *, actor, post=None) -> None:
    """Undo (unlike/unfollow): remove the notification if it hasn't been seen yet."""
    Notification.objects.filter(recipient=recipient, actor=actor, verb=verb, post=post, read_at__isnull=True).delete()


def unread_count(user) -> int:
    return Notification.objects.filter(recipient=user, read_at__isnull=True).count()


def mark_all_read(user) -> int:
    return Notification.objects.filter(recipient=user, read_at__isnull=True).update(read_at=timezone.now())


def prune(keep_days: int = KEEP_DAYS) -> int:
    cutoff = timezone.now() - timedelta(days=keep_days)
    deleted, _ = Notification.objects.filter(read_at__isnull=False, created_at__lt=cutoff).delete()
    return deleted
