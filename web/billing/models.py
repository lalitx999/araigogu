from django.conf import settings
from django.db import models

from .plans import PERIOD_DAYS, PLANS

PLAN_CHOICES = [(p.code, p.name) for p in PLANS.values()]
PERIOD_CHOICES = [(k, k) for k in PERIOD_DAYS]


class Payment(models.Model):
    """One uploaded transfer slip and what the check found. Only verified payments keep trans_ref, so a
    slip rejected for the wrong plan (e.g. paid 99 but picked Pro) can still be used for the right one."""

    VERIFIED, REJECTED = "verified", "rejected"
    STATUS_CHOICES = [(VERIFIED, "ผ่าน"), (REJECTED, "ไม่ผ่าน")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="payments")
    plan = models.CharField(max_length=10, choices=PLAN_CHOICES)
    period = models.CharField(max_length=10, choices=PERIOD_CHOICES)
    amount = models.DecimalField(max_digits=10, decimal_places=2)  # price at the time
    paid_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    reason = models.CharField(max_length=40, blank=True)  # why it was rejected
    trans_ref = models.CharField(max_length=64, null=True, blank=True, unique=True)
    slip_date = models.DateTimeField(null=True, blank=True)
    sender_name = models.CharField(max_length=200, blank=True)
    raw = models.JSONField(default=dict, blank=True)  # EasySlip's answer, for disputes
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user} {self.plan}/{self.period} {self.amount} {self.status}"


class Subscription(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="subscriptions")
    plan = models.CharField(max_length=10, choices=PLAN_CHOICES)
    period = models.CharField(max_length=10, choices=PERIOD_CHOICES)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    payment = models.OneToOneField(Payment, null=True, blank=True, on_delete=models.SET_NULL)  # null = added by admin
    reminded_at = models.DateTimeField(null=True, blank=True)  # "running out soon" sent (remind_renewals)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-ends_at"]
        indexes = [models.Index(fields=["user", "ends_at"], name="sub_user_ends")]

    def __str__(self):
        return f"{self.user} {self.plan} {self.starts_at:%Y-%m-%d} -> {self.ends_at:%Y-%m-%d}"

    @property
    def plan_obj(self):
        return PLANS[self.plan]
