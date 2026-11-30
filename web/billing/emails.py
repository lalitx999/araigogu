"""E-mails about payments. Sending never breaks the flow: a failure is logged and the in-app notice stays."""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse

from .plans import PERIOD_LABELS

log = logging.getLogger(__name__)


def _send(user, template: str, context: dict) -> bool:
    context = {"user": user, "site_name": settings.SITE_NAME, "contact": settings.CONTACT_EMAIL,
               "plans_url": f"{settings.SITE_URL}{reverse('billing:pricing')}", **context}
    try:
        send_mail(render_to_string(f"billing/{template}_subject.txt", context).strip(),
                  render_to_string(f"billing/{template}.txt", context), None, [user.email])
    except Exception:
        log.exception("could not send the %s e-mail to user %s", template, user.pk)
        return False
    return True


def send_receipt(payment, subscription) -> bool:
    return _send(payment.user, "receipt", {
        "payment": payment, "sub": subscription, "plan": subscription.plan_obj,
        "period_label": PERIOD_LABELS[subscription.period],
        "ref_tail": (payment.trans_ref or "")[-6:],
    })


def send_expiry_reminder(subscription) -> bool:
    return _send(subscription.user, "expiring", {"sub": subscription, "plan": subscription.plan_obj})
