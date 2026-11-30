from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from chat.services import quota_service
from config.ratelimit import rate_limited

from . import services
from .plans import PERIOD_DAYS, PERIOD_LABELS, PLANS


def pricing(request):
    user = request.user
    ctx = {
        "plans": list(PLANS.values()),
        "free_messages": settings.AI_DAILY_CHAT_LIMIT,
        "free_images": settings.FREE_DAILY_IMAGE_LIMIT,
        "paid": request.GET.get("paid") == "1",
        "nav_section": "billing",
    }
    if user.is_authenticated:
        limits = quota_service.user_limits(user)
        ctx.update(
            subscription=services.active_subscription(user),
            upcoming=user.subscriptions.filter(starts_at__gt=timezone.now()).order_by("starts_at"),
            quota=quota_service.user_quota(user, limits),
            image_quota=quota_service.image_quota(user, limits),
            payments=user.payments.all()[:20],
        )
    return render(request, "billing/pricing.html", ctx)


@login_required
@rate_limited("slip")
def pay(request, plan, period):
    plan_obj = PLANS.get(plan)
    if plan_obj is None or period not in PERIOD_DAYS:
        raise Http404
    error = ""
    if request.method == "POST":
        result = services.submit_slip(request.user, plan, period, request.FILES.get("slip"))
        if result.ok:
            return redirect(reverse("billing:pricing") + "?paid=1")
        error = result.message
    return render(request, "billing/pay.html", {
        "plan": plan_obj, "period": period, "period_label": PERIOD_LABELS[period],
        "price": plan_obj.price(period), "days": PERIOD_DAYS[period], "error": error,
        "enabled": bool(settings.EASYSLIP_API_KEY), "nav_section": "billing",
        "bank_name": settings.PAYMENT_BANK_NAME, "account_name": settings.PAYMENT_ACCOUNT_NAME,
        "account_number": settings.PAYMENT_ACCOUNT_NUMBER, "max_age_hours": settings.SLIP_MAX_AGE_HOURS,
    }, status=400 if error else 200)
