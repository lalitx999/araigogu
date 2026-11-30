"""E-mail verification: a signed, expiring link (same machinery as Django's password reset)."""
import logging

from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

log = logging.getLogger(__name__)


class EmailVerificationTokenGenerator(PasswordResetTokenGenerator):
    key_salt = "accounts.verification.EmailVerificationTokenGenerator"

    def _make_hash_value(self, user, timestamp):
        # the link stops working once used, or if the address changes
        return f"{user.pk}{timestamp}{user.email}{user.email_verified}"


token_generator = EmailVerificationTokenGenerator()


def verification_url(request, user) -> str:
    path = reverse("accounts:verify_email", args=[urlsafe_base64_encode(force_bytes(user.pk)),
                                                  token_generator.make_token(user)])
    return request.build_absolute_uri(path)


def send_verification(request, user) -> bool:
    """Returns False if sending failed (logged); sign-up still succeeds and the user can resend."""
    context = {"user": user, "url": verification_url(request, user), "site_name": settings.SITE_NAME}
    try:
        send_mail(
            render_to_string("accounts/verify_email_subject.txt", context).strip(),
            render_to_string("accounts/verify_email.txt", context),
            None,
            [user.email],
        )
    except Exception:
        log.exception("could not send the verification e-mail to user %s", user.pk)
        return False
    return True
