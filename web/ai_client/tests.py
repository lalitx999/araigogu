from unittest import mock

import httpx
from django.test import SimpleTestCase, override_settings

from . import client


def resp(status=200, payload=None):
    r = mock.Mock()
    r.json.return_value = payload
    if status >= 400:
        r.raise_for_status.side_effect = httpx.HTTPStatusError("x", request=mock.Mock(), response=mock.Mock())
    return r


@override_settings(AI_SERVICE_URL="http://ai:8001", AI_INTERNAL_TOKEN="tok")
class ClientTests(SimpleTestCase):
    @mock.patch("ai_client.client.httpx.post")
    def test_sends_token_and_url(self, post):
        post.return_value = resp(payload={"reply": "hi", "topic": "general", "degraded": False})
        self.assertEqual(client.chat("a", "ja", "beginner", [])["reply"], "hi")
        self.assertEqual(post.call_args.args[0], "http://ai:8001/v1/chat")
        self.assertEqual(post.call_args.kwargs["headers"], {"X-Internal-Token": "tok"})

    @mock.patch("ai_client.client.httpx.post", side_effect=httpx.ConnectTimeout("slow"))
    def test_timeout_degrades_everywhere(self, _):
        self.assertTrue(client.chat("a", "ja", "beginner", [])["degraded"])
        m = client.moderate("hello")
        self.assertTrue(m.degraded and not m.moderated and m.new_content == "hello")
        self.assertIsNone(client.ryu_comment("x", None))

    @mock.patch("ai_client.client.httpx.post", return_value=resp(500))
    def test_http_500_degrades(self, _):
        self.assertTrue(client.chat("a", "ja", "beginner", [])["degraded"])
        self.assertTrue(client.moderate("x").degraded)

    @mock.patch("ai_client.client.httpx.post", return_value=resp(401))
    def test_wrong_token_degrades(self, _):
        self.assertTrue(client.moderate("x").degraded)

    @mock.patch("ai_client.client.httpx.post")
    def test_malformed_payloads_degrade(self, post):
        post.return_value = resp(payload={"unexpected": 1})
        self.assertTrue(client.moderate("x").degraded)
        self.assertTrue(client.chat("a", "ja", "beginner", [])["degraded"])
        self.assertIsNone(client.ryu_comment("x", None))
        post.return_value = resp(payload=None)
        self.assertTrue(client.moderate("x").degraded)

    @mock.patch("ai_client.client.httpx.post")
    def test_ryu_comment_skips_degraded_canned_text(self, post):
        post.return_value = resp(payload={"comment": "ขอบคุณครับ", "degraded": True})
        self.assertIsNone(client.ryu_comment("x", None))
        post.return_value = resp(payload={"comment": "ขอบคุณครับ", "degraded": False})
        self.assertEqual(client.ryu_comment("x", "food"), "ขอบคุณครับ")


from django.test import TestCase  # noqa: E402
from django.urls import reverse  # noqa: E402
from django.utils import timezone  # noqa: E402

from .models import AIUsage  # noqa: E402

USAGE = {"provider": "groq", "model": "gpt-oss", "prompt_tokens": 100, "completion_tokens": 40}


@override_settings(AI_SERVICE_URL="http://ai:8001", AI_INTERNAL_TOKEN="tok")
class UsageTrackingTests(TestCase):
    @mock.patch("ai_client.client.httpx.post")
    def test_tokens_are_added_up_per_day_kind_and_model(self, post):
        post.return_value = resp(payload={"reply": "hi", "topic": "general", "degraded": False, "usage": USAGE})
        client.chat("a", "ja", "beginner", [])
        client.chat("b", "ja", "beginner", [])
        post.return_value = resp(payload={"comment": "ดี ครับ", "degraded": False, "usage": USAGE})
        client.ryu_comment("x", None)
        chat = AIUsage.objects.get(kind="chat")
        self.assertEqual((chat.requests, chat.prompt_tokens, chat.completion_tokens), (2, 200, 80))
        self.assertEqual(chat.day, timezone.localdate())
        self.assertEqual(AIUsage.objects.get(kind="comment").requests, 1)

    def test_bad_usage_payloads_are_ignored_not_raised(self):
        from . import usage
        for bad in (None, "x", {}, {"provider": ""}, {"provider": "groq", "prompt_tokens": "lots"}):
            usage.record("chat", bad)
        self.assertEqual(AIUsage.objects.count(), 0)

    @override_settings(AI_PRICES={"groq:gpt-oss": [0.15, 0.60]})
    def test_cost_estimate_uses_configured_prices(self):
        from .usage import estimated_cost
        row = AIUsage(provider="groq", model="gpt-oss", prompt_tokens=1_000_000, completion_tokens=500_000)
        self.assertAlmostEqual(estimated_cost(row), 0.45)
        self.assertIsNone(estimated_cost(AIUsage(provider="x", model="y")))

    def test_admin_page_shows_todays_totals(self):
        from accounts.models import User
        AIUsage.objects.create(day=timezone.localdate(), kind="chat", provider="groq", model="m",
                               requests=3, prompt_tokens=1000, completion_tokens=234)
        admin_user = User.objects.create_superuser("admin@b.com", "pw-pw-pw-12", full_name="Admin")
        self.client.force_login(admin_user)
        with override_settings(AI_DAILY_TOKEN_BUDGET=10_000):
            html = self.client.get(reverse("admin:ai_client_aiusage_changelist")).content.decode()
        self.assertIn("1,234 tokens", html)
        self.assertIn("(12%)", html)


@override_settings(AI_SERVICE_URL="http://ai:8001", AI_INTERNAL_TOKEN="tok", AI_DAILY_TOKEN_BUDGET=1000,
                   AI_GUEST_BUDGET_SHARE=0.5)
class DailyBudgetTests(TestCase):
    def use(self, tokens):
        AIUsage.objects.create(day=timezone.localdate(), kind="chat", provider="groq", model="m",
                               requests=1, prompt_tokens=tokens, completion_tokens=0)

    def setUp(self):
        from accounts.models import User
        self.u = User.objects.create_user("a@b.com", "pw-pw-pw-12", full_name="A")

    def test_yesterday_does_not_count(self):
        from datetime import timedelta

        from . import budget
        AIUsage.objects.create(day=timezone.localdate() - timedelta(days=1), kind="chat", provider="g", model="m",
                               prompt_tokens=10_000)
        self.assertTrue(budget.allows())

    @mock.patch("ai_client.client.httpx.post")
    def test_guests_are_cut_off_first_then_members(self, post):
        post.return_value = resp(payload={"reply": "hi", "topic": "general", "degraded": False})
        self.use(600)  # past the guests' 50%, below 100%
        r = self.client.post(reverse("chat:send_new"), {"message": "hi"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual((r.status_code, r.json()["error"]), (503, "guest_paused"))
        self.client.force_login(self.u)
        r = self.client.post(reverse("chat:send_new"), {"message": "hi"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(post.call_count, 1)

    @mock.patch("ai_client.client.httpx.post")
    def test_over_budget_nothing_calls_the_ai_and_no_quota_is_used(self, post):
        from chat.services import quota_service
        self.use(1000)
        self.client.force_login(self.u)
        r = self.client.post(reverse("chat:send_new"), {"message": "hi"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual((r.status_code, r.json()["error"]), (503, "site_busy"))
        self.assertIn("พรุ่งนี้", r.json()["message"])
        self.assertEqual(quota_service.user_quota(self.u).used, 0)
        m = client.moderate("โพสต์")
        self.assertTrue(m.degraded and not m.moderated)  # posts go to admin review instead
        self.assertIsNone(client.ryu_comment("x", None))
        post.assert_not_called()
