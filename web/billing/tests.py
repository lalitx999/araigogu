from datetime import timedelta
from io import BytesIO
from unittest import mock

import httpx
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from accounts.models import User
from chat.models import UsageCounter
from chat.services import chat_service, quota_service

from . import easyslip, services
from .models import Payment, Subscription
from .plans import PLANS

ACCOUNT = "639-7-16623-9"
SLIP = {"EASYSLIP_API_KEY": "k", "PAYMENT_ACCOUNT_NUMBER": ACCOUNT, "PAYMENT_BANK_ID": "002", "SLIP_MAX_AGE_HOURS": 24}


def png(name="slip.png"):
    buf = BytesIO()
    Image.new("RGB", (20, 20), "white").save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


def slip_data(amount=149.0, ref="T1", account="xxx-x-x6623-x", bank_id="002", minutes_ago=10, matched=None):
    date = (timezone.now() - timedelta(minutes=minutes_ago)).isoformat()
    return {
        "isDuplicate": False, "matchedAccount": matched,
        "rawSlip": {
            "transRef": ref, "date": date, "amount": {"amount": amount, "local": {"amount": amount, "currency": "THB"}},
            "sender": {"bank": {"id": "004", "short": "KBANK"}, "account": {"name": {"th": "นาย ทดสอบ"}}},
            "receiver": {"bank": {"id": bank_id, "short": "BBL"},
                         "account": {"name": {"th": "บจ. ออนไลน์"}, "bank": {"type": "BANKAC", "account": account}}},
        },
    }


@override_settings(**SLIP)
class SlipTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user("p@b.com", "pw-pw-pw-12", full_name="P", email_verified=True)

    def submit(self, data=None, plan="plus", period="month", error=None, upload=None):
        side = easyslip.EasySlipError(error) if error else None
        with mock.patch("billing.easyslip.verify", return_value=data or slip_data(), side_effect=side) as v:
            return services.submit_slip(self.u, plan, period, upload or png()), v

    def test_account_mask_must_agree_with_our_number(self):
        self.assertTrue(services.account_matches("xxx-x-x6623-x", ACCOUNT))
        self.assertTrue(services.account_matches("639-7-16623-9", ACCOUNT))
        self.assertFalse(services.account_matches("xxx-x-x6624-x", ACCOUNT))
        self.assertFalse(services.account_matches("xxx-x-xxxxx-x", ACCOUNT))  # shows nothing: proves nothing
        self.assertFalse(services.account_matches("xxx-x-x662-x", ACCOUNT))  # different length
        self.assertFalse(services.account_matches("", ACCOUNT))

    def test_good_slip_starts_the_plan_for_30_days(self):
        r, v = self.submit()
        self.assertTrue(r.ok)
        self.assertEqual(v.call_args.kwargs["amount"], 149)
        sub = services.active_subscription(self.u)
        self.assertEqual(sub.plan, "plus")
        self.assertAlmostEqual((sub.ends_at - sub.starts_at).days, 30)
        p = Payment.objects.get()
        self.assertEqual((p.status, p.trans_ref, p.sender_name), (Payment.VERIFIED, "T1", "นาย ทดสอบ"))

    def test_yearly_costs_ten_months_and_lasts_a_year(self):
        r, v = self.submit(slip_data(amount=1490), period="year")
        self.assertTrue(r.ok)
        self.assertEqual(v.call_args.kwargs["amount"], 1490)
        self.assertEqual((r.subscription.ends_at - r.subscription.starts_at).days, 365)

    def test_a_slip_works_only_once(self):
        self.assertTrue(self.submit()[0].ok)
        r, _ = self.submit()
        self.assertFalse(r.ok)
        self.assertIn("ถูกใช้ไปแล้ว", r.message)
        self.assertEqual(Subscription.objects.count(), 1)

    def test_rejections_do_not_grant_anything(self):
        cases = {
            "wrong_account": slip_data(account="xxx-x-x1234-x"),
            "wrong_bank": slip_data(bank_id="004"),
            "amount_low": slip_data(amount=148.99),
            "too_old": slip_data(minutes_ago=25 * 60),
            "future": slip_data(minutes_ago=-60),
        }
        for name, data in cases.items():
            with self.subTest(name):
                r, _ = self.submit(data)
                self.assertFalse(r.ok)
        self.assertFalse(Subscription.objects.exists())
        self.assertEqual(Payment.objects.filter(status=Payment.REJECTED).count(), 5)
        self.assertFalse(Payment.objects.exclude(trans_ref=None).exists())  # a rejected slip can be reused

    def test_slip_for_pro_paid_at_plus_price_can_be_used_for_plus(self):
        self.assertFalse(self.submit(plan="pro")[0].ok)
        self.assertTrue(self.submit(plan="plus")[0].ok)

    def test_lite_costs_99_and_has_no_deep_mode(self):
        r, v = self.submit(slip_data(amount=99), plan="lite")
        self.assertTrue(r.ok)
        self.assertEqual(v.call_args.kwargs["amount"], 99)
        limits = quota_service.user_limits(self.u)
        self.assertEqual((limits.plan, limits.messages, limits.images, limits.deep_mode), ("lite", 500, 10, False))

    def test_matched_account_from_easyslip_is_enough(self):
        data = slip_data(account="", matched={"bankNumber": ACCOUNT})
        self.assertTrue(self.submit(data)[0].ok)

    def test_easyslip_errors(self):
        r, _ = self.submit(error="SLIP_NOT_FOUND")
        self.assertIn("QR", r.message)
        r, _ = self.submit(error="SLIP_PENDING")
        self.assertIn("5 นาที", r.message)
        with self.assertLogs("billing.services", "ERROR"):
            r, _ = self.submit(error="QUOTA_EXCEEDED")
        self.assertIn("ขัดข้อง", r.message)
        self.assertFalse(Payment.objects.exists())

    def test_non_image_is_refused_before_calling_easyslip(self):
        r, v = self.submit(upload=SimpleUploadedFile("a.png", b"not an image", content_type="image/png"))
        self.assertFalse(r.ok)
        v.assert_not_called()

    def test_same_plan_extends_upgrade_starts_now_downgrade_waits(self):
        plus, pro = PLANS["plus"], PLANS["pro"]
        first = services.grant(self.u, plus, "month")
        second = services.grant(self.u, plus, "month")
        self.assertEqual(second.starts_at, first.ends_at)
        upgrade = services.grant(self.u, pro, "month")
        self.assertLess(upgrade.starts_at - timezone.now(), timedelta(seconds=5))
        self.assertEqual(services.active_subscription(self.u).plan, "pro")
        later = services.grant(self.u, plus, "month")
        self.assertEqual(later.starts_at, second.ends_at)  # after the last time paid for at plus or higher
        lite = services.grant(self.u, PLANS["lite"], "month")
        self.assertEqual(lite.starts_at, later.ends_at)
        self.assertEqual(services.active_subscription(self.u).plan, "pro")


@override_settings(**SLIP, RATE_LIMIT_DISABLED=True)
class PageTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user("v@b.com", "pw-pw-pw-12", full_name="V", email_verified=True)

    def test_pricing_is_public_and_shows_plans(self):
        r = self.client.get(reverse("billing:pricing"))
        self.assertContains(r, "Plus")
        self.assertContains(r, "Lite")
        self.assertContains(r, "349")

    def test_pay_page_needs_login_and_shows_the_account(self):
        url = reverse("billing:pay", args=["plus", "month"])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.u)
        r = self.client.get(url)
        self.assertContains(r, ACCOUNT)
        self.assertContains(r, 'name="slip"')
        self.assertEqual(self.client.get(reverse("billing:pay", args=["gold", "month"])).status_code, 404)

    @override_settings(EASYSLIP_API_KEY="")
    def test_pay_page_says_closed_without_a_key(self):
        self.client.force_login(self.u)
        r = self.client.get(reverse("billing:pay", args=["plus", "month"]))
        self.assertNotContains(r, 'name="slip"')
        self.assertContains(r, "อย่าเพิ่งโอน")

    def test_posting_a_good_slip_redirects_to_the_plan(self):
        self.client.force_login(self.u)
        with mock.patch("billing.easyslip.verify", return_value=slip_data()):
            r = self.client.post(reverse("billing:pay", args=["plus", "month"]), {"slip": png()})
        self.assertRedirects(r, reverse("billing:pricing") + "?paid=1")
        self.assertContains(self.client.get(r.url), "ตรวจสลิปผ่านแล้ว")

    def test_posting_a_bad_slip_shows_why(self):
        self.client.force_login(self.u)
        with mock.patch("billing.easyslip.verify", return_value=slip_data(amount=10)):
            r = self.client.post(reverse("billing:pay", args=["plus", "month"]), {"slip": png()})
        self.assertContains(r, "น้อยกว่าราคาแพ็กเกจ", status_code=400)


@override_settings(AI_DAILY_CHAT_LIMIT=2, FREE_DAILY_IMAGE_LIMIT=1)
class PlanQuotaTests(TestCase):
    def setUp(self):
        self.u = User.objects.create_user("q@b.com", "pw-pw-pw-12", full_name="Q", email_verified=True)

    def test_free_plan_is_daily(self):
        limits = quota_service.user_limits(self.u)
        self.assertEqual((limits.plan, limits.messages, limits.monthly, limits.deep_mode), ("free", 2, False, False))
        self.assertIsNotNone(quota_service.reserve_user(self.u))
        self.assertIsNotNone(quota_service.reserve_user(self.u))
        self.assertIsNone(quota_service.reserve_user(self.u))

    def test_free_plan_images_per_day(self):
        self.assertIsNotNone(quota_service.reserve_user(self.u, image=True))
        self.assertIsNone(quota_service.reserve_user(self.u, image=True))
        self.assertIsNotNone(quota_service.reserve_user(self.u))  # text still fine

    def test_paid_plan_is_monthly(self):
        services.grant(self.u, PLANS["plus"], "month")
        limits = quota_service.user_limits(self.u)
        self.assertEqual((limits.plan, limits.messages, limits.monthly), ("plus", 1000, True))
        for _ in range(3):
            self.assertIsNotNone(quota_service.reserve_user(self.u))
        q = quota_service.user_quota(self.u)
        self.assertEqual((q.used, q.limit, q.period), (3, 1000, "month"))
        self.assertEqual(UsageCounter.objects.get(scope="user_month").day, timezone.localdate().replace(day=1))

    def test_prune_keeps_this_months_counter(self):
        services.grant(self.u, PLANS["plus"], "month")
        quota_service.reserve_user(self.u)
        old = timezone.localdate() - timedelta(days=100)
        UsageCounter.objects.create(scope="user_month", key="x", day=old.replace(day=1), count=5)
        UsageCounter.objects.create(scope="user", key="x", day=old, count=5)
        with mock.patch("chat.services.quota_service._today", return_value=timezone.localdate().replace(day=28)):
            quota_service.prune()
        self.assertEqual(list(UsageCounter.objects.values_list("key", flat=True)), [str(self.u.pk)])

    @mock.patch("ai_client.budget.allows", return_value=True)
    @mock.patch("ai_client.client.chat", return_value={"reply": "hi", "degraded": False})
    def test_deep_mode_is_for_paid_plans(self, chat, _):
        chat_service.send_user_message(self.u, None, "hello", provider="deepseek")
        self.assertEqual(chat.call_args.kwargs["model_provider"], "groq")
        services.grant(self.u, PLANS["plus"], "month")
        chat_service.send_user_message(self.u, None, "hello", provider="deepseek")
        self.assertEqual(chat.call_args.kwargs["model_provider"], "deepseek")

    @mock.patch("ai_client.budget.allows", return_value=True)
    @mock.patch("ai_client.client.chat", return_value={"reply": "hi", "degraded": False})
    def test_limit_message_offers_an_upgrade(self, chat, _):
        for _ in range(2):
            chat_service.send_user_message(self.u, None, "hello")
        payload, status = chat_service.send_user_message(self.u, None, "hello")
        self.assertEqual((status, payload["error"], payload["upgrade"]), (429, "daily_limit", True))
        self.assertIn("Plus", payload["message"])


@override_settings(EASYSLIP_API_KEY="k", EASYSLIP_URL="https://api.easyslip.test/v2")
class EasySlipClientTests(TestCase):
    def call(self, response=None, exc=None):
        with mock.patch("billing.easyslip.httpx.post", return_value=response, side_effect=exc) as post:
            return easyslip.verify(b"img", "s.png", "image/png", amount=99, remark="r"), post

    def test_success_returns_data_and_sends_options(self):
        data, post = self.call(httpx.Response(200, json={"success": True, "data": {"rawSlip": {}}}))
        self.assertEqual(data, {"rawSlip": {}})
        self.assertEqual(post.call_args.args[0], "https://api.easyslip.test/v2/verify/bank")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer k")
        self.assertEqual(post.call_args.kwargs["data"]["matchAmount"], "99")

    def test_errors_carry_the_api_code(self):
        resp = httpx.Response(404, json={"success": False, "error": {"code": "SLIP_NOT_FOUND", "message": "x"}})
        with self.assertRaises(easyslip.EasySlipError) as e:
            self.call(resp)
        self.assertEqual((e.exception.code, e.exception.status), ("SLIP_NOT_FOUND", 404))
        for bad, code in ((httpx.Response(502, text="<html>"), "BAD_RESPONSE"),):
            with self.assertRaises(easyslip.EasySlipError) as e:
                self.call(bad)
            self.assertEqual(e.exception.code, code)
        with self.assertRaises(easyslip.EasySlipError) as e:
            self.call(exc=httpx.ConnectTimeout("t"))
        self.assertEqual(e.exception.code, "NETWORK")

    @override_settings(EASYSLIP_API_KEY="")
    def test_no_key_no_call(self):
        with self.assertRaises(easyslip.EasySlipError) as e:
            self.call()
        self.assertEqual(e.exception.code, "NOT_CONFIGURED")


@override_settings(**SLIP, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", SITE_URL="https://x.test")
class ReceiptAndReminderTests(TestCase):
    def setUp(self):
        from django.core import mail
        self.mail = mail
        self.u = User.objects.create_user("r@b.com", "pw-pw-pw-12", full_name="R", email_verified=True)

    def test_verified_slip_sends_receipt_and_notification(self):
        from community.models import Notification
        with mock.patch("billing.easyslip.verify", return_value=slip_data(ref="ABCDEF123456")):
            self.assertTrue(services.submit_slip(self.u, "plus", "month", png()).ok)
        self.assertEqual(len(self.mail.outbox), 1)
        body = self.mail.outbox[0].body
        self.assertIn("Plus", self.mail.outbox[0].subject)
        self.assertIn("149.00 บาท", body)
        self.assertIn("...123456", body)  # only the tail of the reference
        self.assertIn("https://x.test/billing/", body)
        n = Notification.objects.get(recipient=self.u)
        self.assertEqual((n.verb, n.url, n.actor_name), ("paid", "/billing/", "พี่ริว"))

    def test_rejected_slip_sends_nothing(self):
        with mock.patch("billing.easyslip.verify", return_value=slip_data(amount=1)):
            self.assertFalse(services.submit_slip(self.u, "plus", "month", png()).ok)
        self.assertEqual(self.mail.outbox, [])

    def test_mail_failure_does_not_undo_the_payment(self):
        with mock.patch("billing.emails.send_mail", side_effect=OSError("smtp down")), \
                mock.patch("billing.easyslip.verify", return_value=slip_data()), \
                self.assertLogs("billing.emails", "ERROR"):
            self.assertTrue(services.submit_slip(self.u, "plus", "month", png()).ok)
        self.assertIsNotNone(services.active_subscription(self.u))

    def test_reminds_once_three_days_before_the_end(self):
        from community.models import Notification
        sub = services.grant(self.u, PLANS["plus"], "month")
        self.assertEqual(services.remind_renewals(), 0)  # 30 days left
        later = sub.ends_at - timedelta(days=2)
        self.assertEqual(services.remind_renewals(now=later), 1)
        self.assertEqual(services.remind_renewals(now=later + timedelta(hours=1)), 0)  # only once
        self.assertEqual(len(self.mail.outbox), 1)
        self.assertIn("หมดอายุ", self.mail.outbox[0].subject)
        self.assertTrue(Notification.objects.filter(recipient=self.u, verb="expiring").exists())

    def test_no_reminder_when_already_renewed(self):
        sub = services.grant(self.u, PLANS["plus"], "month")
        services.grant(self.u, PLANS["plus"], "month")  # queued right after
        self.assertEqual(services.remind_renewals(now=sub.ends_at - timedelta(days=1)), 0)
        self.assertEqual(self.mail.outbox, [])

    def test_command_runs(self):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        call_command("remind_renewals", stdout=out)
        self.assertIn("sent 0", out.getvalue())
