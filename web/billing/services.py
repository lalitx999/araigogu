"""Subscriptions and paying by bank transfer + slip.

A slip is accepted only if EasySlip can read it AND it was paid to our account, for at least the
plan's price, recently, and has never been used before. Then the plan starts (or is extended).
"""
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from community.models import Notification
from community.notifications import notify

from . import easyslip, emails
from .models import Payment, Subscription
from .plans import PERIOD_DAYS, PLANS, Plan

log = logging.getLogger(__name__)

MAX_SLIP_BYTES = 4 * 1024 * 1024  # EasySlip's limit
SLIP_FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}

MESSAGES = {
    "bad_image": "อ่านไฟล์ไม่ได้ ส่งเป็นรูปสลิป JPG, PNG หรือ WEBP ขนาดไม่เกิน 4MB นะครับ",
    "no_qr": "อ่าน QR บนสลิปไม่ได้ ส่งรูปสลิปที่ชัดและไม่ถูกครอปส่วน QR ออกนะครับ",
    "pending": "ธนาคารยังยืนยันรายการนี้ไม่เสร็จ (ธนาคารกรุงเทพใช้เวลาราว 5 นาทีหลังโอน) รอสักครู่แล้วส่งสลิปอีกครั้งนะครับ",
    "wrong_account": "สลิปนี้ไม่ได้โอนเข้าบัญชีของเรา ตรวจเลขบัญชีอีกครั้งนะครับ",
    "amount_low": "ยอดในสลิป {paid} บาท น้อยกว่าราคาแพ็กเกจ {price} บาท",
    "too_old": "สลิปนี้เก่าเกิน {hours} ชั่วโมง ถ้าโอนไว้นานแล้วติดต่อเราที่ {email} พร้อมสลิปนะครับ",
    "used": "สลิปนี้ถูกใช้ไปแล้ว ถ้าคิดว่าผิดพลาดติดต่อเราที่ {email} นะครับ",
    "unavailable": "ระบบตรวจสลิปขัดข้องชั่วคราว เงินของคุณไม่หาย ลองส่งสลิปอีกครั้งในอีกสักครู่ หรือติดต่อเราที่ {email} ครับ",
    "bad_plan": "ไม่พบแพ็กเกจนี้",
}
_NO_QR = {"SLIP_NOT_FOUND", "INVALID_IMAGE_FORMAT", "IMAGE_SIZE_TOO_LARGE", "VALIDATION_ERROR", "NOT_FOUND"}


@dataclass
class Result:
    ok: bool
    message: str = ""
    subscription: Subscription | None = None


# --- which plan applies ---------------------------------------------------------------------------

def active_subscription(user, now=None) -> Subscription | None:
    """The highest plan running right now (a cheaper plan bought during a Pro period waits its turn)."""
    if not getattr(user, "is_authenticated", False):
        return None
    now = now or timezone.now()
    running = [s for s in user.subscriptions.filter(starts_at__lte=now, ends_at__gt=now) if s.plan in PLANS]
    return max(running, key=lambda s: (PLANS[s.plan].rank, s.ends_at), default=None)


def active_plan(user) -> Plan | None:
    sub = active_subscription(user)
    return PLANS[sub.plan] if sub else None


def grant(user, plan: Plan, period: str, payment: Payment | None = None) -> Subscription:
    """Start the plan now, or right after the time already paid for on this plan or a higher one."""
    now = timezone.now()
    higher_or_same = [code for code, p in PLANS.items() if p.rank >= plan.rank]
    queued_until = user.subscriptions.filter(plan__in=higher_or_same, ends_at__gt=now) \
        .aggregate(m=Max("ends_at"))["m"]
    starts = max(now, queued_until) if queued_until else now
    return Subscription.objects.create(user=user, plan=plan.code, period=period, starts_at=starts,
                                       ends_at=starts + timedelta(days=PERIOD_DAYS[period]), payment=payment)


# --- checking a slip ------------------------------------------------------------------------------

def _digits(s: str) -> str:
    return re.sub(r"[^0-9xX]", "", s or "").lower()


def account_matches(masked: str, account: str) -> bool:
    """'xxx-x-x6623-x' against '639-7-16623-9': every digit the bank shows must match, and it must show
    at least 3 of them (a fully masked number proves nothing)."""
    m, a = _digits(masked), _digits(account)
    if not m or len(m) != len(a):
        return False
    shown = [(x, y) for x, y in zip(m, a, strict=True) if x != "x"]
    return len(shown) >= 3 and all(x == y for x, y in shown)


def paid_to_us(data: dict) -> bool:
    ours = settings.PAYMENT_ACCOUNT_NUMBER
    matched = data.get("matchedAccount") or {}
    if matched.get("bankNumber") and _digits(matched["bankNumber"]) == _digits(ours):
        return True
    receiver = (data.get("rawSlip") or {}).get("receiver") or {}
    bank_id = str((receiver.get("bank") or {}).get("id") or "")
    if bank_id and settings.PAYMENT_BANK_ID and bank_id != settings.PAYMENT_BANK_ID:
        return False
    account = ((receiver.get("account") or {}).get("bank") or {}).get("account") or ""
    return account_matches(account, ours)


def _read_image(upload) -> tuple[bytes, str] | None:
    if upload is None or upload.size > MAX_SLIP_BYTES:
        return None
    data = upload.read()
    try:
        with Image.open(BytesIO(data)) as img:
            fmt = img.format
            img.verify()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    return (data, SLIP_FORMATS[fmt]) if fmt in SLIP_FORMATS else None


def _fmt(key: str, **kw) -> str:
    return MESSAGES[key].format(email=settings.CONTACT_EMAIL, hours=settings.SLIP_MAX_AGE_HOURS, **kw)


def _reject(user, plan, period, reason, *, message, data=None, paid=None, slip_date=None) -> Result:
    Payment.objects.create(user=user, plan=plan.code, period=period, amount=plan.price(period), paid_amount=paid,
                           status=Payment.REJECTED, reason=reason, slip_date=slip_date, raw=data or {})
    log.info("slip rejected user=%s plan=%s/%s reason=%s", user.pk, plan.code, period, reason)
    return Result(False, message)


def submit_slip(user, plan_code: str, period: str, upload) -> Result:
    plan = PLANS.get(plan_code)
    if plan is None or period not in PERIOD_DAYS:
        return Result(False, _fmt("bad_plan"))
    image = _read_image(upload)
    if image is None:
        return Result(False, _fmt("bad_image"))
    price = plan.price(period)

    try:
        data = easyslip.verify(image[0], getattr(upload, "name", ""), image[1], amount=price,
                               remark=f"user {user.pk} {plan.code}/{period}")
    except easyslip.EasySlipError as e:
        if e.code in _NO_QR:
            return Result(False, _fmt("no_qr"))
        if e.code == "SLIP_PENDING":
            return Result(False, _fmt("pending"))
        log.error("EasySlip unavailable code=%s status=%s", e.code, e.status)  # quota, key, network: our problem
        return Result(False, _fmt("unavailable"))

    raw = data.get("rawSlip") or {}
    trans_ref = str(raw.get("transRef") or "")[:64]
    try:
        paid = Decimal(str((raw.get("amount") or {}).get("amount")))
    except (InvalidOperation, TypeError):
        paid = None
    try:
        slip_date = datetime.fromisoformat(str(raw.get("date")))
        if timezone.is_naive(slip_date):
            slip_date = timezone.make_aware(slip_date)
    except (TypeError, ValueError):
        slip_date = None
    sender = (((raw.get("sender") or {}).get("account") or {}).get("name") or {})
    sender_name = str(sender.get("th") or sender.get("en") or "")[:200]
    reject = dict(data=data, paid=paid, slip_date=slip_date)

    if not trans_ref or paid is None or slip_date is None:
        log.error("EasySlip answer without transRef/amount/date: keys=%s", sorted(raw))
        return Result(False, _fmt("unavailable"))
    if not paid_to_us(data):
        return _reject(user, plan, period, "wrong_account", message=_fmt("wrong_account"), **reject)
    if paid < price:
        return _reject(user, plan, period, "amount_low", message=_fmt("amount_low", paid=f"{paid:,.2f}",
                                                                       price=f"{price:,}"), **reject)
    now = timezone.now()
    if slip_date < now - timedelta(hours=settings.SLIP_MAX_AGE_HOURS) or slip_date > now + timedelta(minutes=10):
        return _reject(user, plan, period, "too_old", message=_fmt("too_old"), **reject)
    if Payment.objects.filter(trans_ref=trans_ref).exists():
        return _reject(user, plan, period, "used", message=_fmt("used"), **reject)

    try:
        with transaction.atomic():
            payment = Payment.objects.create(
                user=user, plan=plan.code, period=period, amount=price, paid_amount=paid, status=Payment.VERIFIED,
                trans_ref=trans_ref, slip_date=slip_date, sender_name=sender_name, raw=data,
            )
            sub = grant(user, plan, period, payment)
    except IntegrityError:  # the same slip sent twice at the same moment
        return _reject(user, plan, period, "used", message=_fmt("used"), **reject)
    log.info("slip verified user=%s plan=%s/%s amount=%s", user.pk, plan.code, period, paid)
    _tell(user, Notification.PAID)
    emails.send_receipt(payment, sub)
    return Result(True, subscription=sub)


def _tell(user, verb: str) -> None:
    notify(user, verb)  # actor None: shown as from P'Ryu


# --- reminders ------------------------------------------------------------------------------------

REMIND_DAYS = 3


def remind_renewals(now=None) -> int:
    """Warn people whose paid time runs out within REMIND_DAYS and who haven't already paid for what comes
    after. Once per subscription. Run daily (manage.py remind_renewals)."""
    now = now or timezone.now()
    due = Subscription.objects.filter(ends_at__gt=now, ends_at__lte=now + timedelta(days=REMIND_DAYS),
                                      reminded_at__isnull=True).select_related("user")
    sent = 0
    for sub in due:
        continues = Subscription.objects.filter(user=sub.user, starts_at__lte=sub.ends_at, ends_at__gt=sub.ends_at)
        if not continues.exists():
            _tell(sub.user, Notification.EXPIRING)
            emails.send_expiry_reminder(sub)
            sent += 1
        sub.reminded_at = now  # also marks "covered by a later plan", so it isn't checked again
        sub.save(update_fields=["reminded_at"])
    return sent
