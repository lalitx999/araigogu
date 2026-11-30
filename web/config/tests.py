import re
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from chat.models import ChatSession


class NoCdnTests(TestCase):
    # tipme.in.th is the donation page the original linked to (a hyperlink + QR payload, never a loaded asset)
    URL = re.compile(r"""(?:https?:)?//(?!localhost|127\.0\.0\.1|tipme\.in\.th)[\w.-]+\.[a-z]{2,}""", re.I)

    def test_no_external_urls_in_templates_or_own_static(self):
        base = Path(settings.BASE_DIR)
        files = [*base.glob("templates/**/*.html"), *base.glob("templates/**/*.txt"),
                 *base.glob("static/css/**/*.css"), *base.glob("static/js/**/*.js")]
        self.assertTrue(files)
        offenders = []
        for f in files:
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if self.URL.search(line):
                    offenders.append(f"{f.relative_to(base)}:{n}: {line.strip()[:80]}")
        self.assertEqual(offenders, [])

    def test_bootstrap_is_served_locally(self):
        html = self.client.get(reverse("home")).content.decode()
        self.assertIn("/static/vendor/bootstrap/css/bootstrap.min.css", html)
        self.assertIn("/static/vendor/bootstrap/js/bootstrap.bundle.min.js", html)
        self.assertTrue((Path(settings.BASE_DIR) / "static/vendor/bootstrap/js/bootstrap.bundle.min.js").exists())

    def test_csp_header_blocks_third_parties(self):
        csp = self.client.get(reverse("home"))["Content-Security-Policy"]
        for directive in ("default-src 'self'", "script-src 'self' 'unsafe-inline'", "style-src 'self' 'unsafe-inline'", "font-src 'self'",
                          "connect-src 'self'", "object-src 'none'"):
            self.assertIn(directive, csp)
        self.assertNotIn("http", csp)
        self.assertNotIn("Content-Security-Policy", self.client.get("/admin/login/"))


class HealthTests(TestCase):
    def test_healthz(self):
        self.assertEqual(self.client.get("/healthz").json(), {"status": "ok"})

    def test_healthz_does_not_ask_ai_service(self):
        with patch("ai_client.client.health") as ai:
            self.client.get("/healthz")
        ai.assert_not_called()

    def test_full_health_ok_when_db_and_ai_answer(self):
        with patch("ai_client.client.health", return_value={"status": "ok", "providers": {"groq": {}}}):
            r = self.client.get("/healthz/full")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"status": "ok", "db": "ok", "ai": "ok", "budget": "ok"})
        self.assertEqual(r["Cache-Control"], "no-store")

    def test_full_health_is_503_when_ai_is_down_or_degraded(self):
        for ai_body, expected in ((None, "down"), ({"status": "degraded"}, "degraded"),
                                  ({"status": "no_providers"}, "no_providers")):
            with patch("ai_client.client.health", return_value=ai_body):
                r = self.client.get("/healthz/full")
            self.assertEqual((r.status_code, r.json()["ai"], r.json()["status"]), (503, expected, "degraded"))

    def test_full_health_never_shows_provider_details(self):
        detail = {"status": "ok", "providers": {"groq": {"last_error": "AuthenticationError"}}}
        with patch("ai_client.client.health", return_value=detail):
            body = self.client.get("/healthz/full").content.decode()
        self.assertNotIn("groq", body)
        self.assertNotIn("AuthenticationError", body)

    @override_settings(AI_DAILY_TOKEN_BUDGET=100, AI_GUEST_BUDGET_SHARE=0.5)
    def test_budget_pause_is_reported_but_not_an_outage(self):
        from ai_client import usage
        usage.record("chat", {"provider": "groq", "model": "m", "prompt_tokens": 60, "completion_tokens": 0})
        with patch("ai_client.client.health", return_value={"status": "ok"}):
            r = self.client.get("/healthz/full")
        self.assertEqual((r.status_code, r.json()["budget"]), (200, "guests_paused"))


class RequestIdTests(TestCase):
    def test_every_response_gets_a_request_id(self):
        rid = self.client.get(reverse("home"))["X-Request-ID"]
        self.assertRegex(rid, r"^[0-9a-f]{32}$")
        self.assertNotEqual(rid, self.client.get(reverse("home"))["X-Request-ID"])

    def test_the_proxy_id_is_kept_and_junk_is_replaced(self):
        r = self.client.get(reverse("home"), HTTP_X_REQUEST_ID="0b7e6c2a-caddy-uuid")
        self.assertEqual(r["X-Request-ID"], "0b7e6c2a-caddy-uuid")
        r = self.client.get(reverse("home"), HTTP_X_REQUEST_ID="evil\nheader injection")
        self.assertRegex(r["X-Request-ID"], r"^[0-9a-f]{32}$")

    def test_the_id_is_forwarded_to_ai_service(self):
        from ai_client import client
        seen = {}

        def fake_post(url, json, headers, timeout):
            seen.update(headers)
            raise client.httpx.ConnectError("down")

        user = User.objects.create_user("rid@b.com", "pw-pw-pw-12", full_name="R", email_verified=True)
        self.client.force_login(user)
        session = ChatSession.objects.create(user=user, title="t", language="ja", difficulty="n5")
        with patch("ai_client.client.httpx.post", side_effect=fake_post):
            r = self.client.post(reverse("chat:send", args=[session.pk]), {"message": "hi"},
                                 HTTP_X_REQUEST_ID="trace-12345678", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r["X-Request-ID"], "trace-12345678")
        self.assertEqual(seen.get("X-Request-ID"), "trace-12345678")

    def test_access_log_uses_the_route_not_the_raw_path(self):
        """Verification and password-reset links carry secrets in the path; logs must not."""
        with self.assertLogs("web.request", "INFO") as logs:
            self.client.get("/accounts/verify/MQ/secret-token-value/", HTTP_X_REQUEST_ID="trace-abcdefgh")
        record = logs.records[-1]
        self.assertNotIn("secret-token-value", record.getMessage())
        self.assertEqual(record.route, "/accounts/verify/<uidb64>/<token>/")

    def test_json_formatter_writes_one_parseable_line(self):
        import json
        import logging

        from config.observability import JsonFormatter, RequestIdFilter
        record = logging.LogRecord("web.request", logging.INFO, __file__, 1, "GET %s %s", ("/x", 200), None)
        record.status = 200
        RequestIdFilter().filter(record)
        line = JsonFormatter().format(record)
        self.assertNotIn("\n", line)
        data = json.loads(line)
        self.assertEqual((data["msg"], data["status"], data["level"], data["request_id"]),
                         ("GET /x 200", 200, "INFO", "-"))


class LocalAssetsTests(TestCase):
    """Every /static/ file a rendered page points at must exist (nothing falls back to a CDN)."""

    def test_all_referenced_static_files_exist_on_every_page(self):
        from django.contrib.staticfiles import finders

        from accounts.models import User
        from chat.models import ChatSession
        from community.models import Post

        user = User.objects.create_user("a@b.com", "pw-pw-pw-12", full_name="A", archetype="B")
        session = ChatSession.objects.create(user=user, title="t", language="ja", difficulty="n5")
        post = Post.objects.create(author=user, content="hello")
        public = ["home", "about", "accounts:login", "accounts:register", "accounts:password_reset"]
        private = [reverse("dashboard"), reverse("chat:index"), reverse("chat:detail", args=[session.pk]),
                   reverse("community:feed"), reverse("community:detail", args=[post.pk]),
                   reverse("community:profile", args=[user.pk]), reverse("community:search") + "?q=a", reverse("community:notifications"),
                   reverse("billing:pricing"), reverse("billing:pay", args=["plus", "month"]),
                   reverse("accounts:edit_profile")]
        pages = [reverse(n) for n in public]
        checked = 0
        for authed, urls in ((False, pages), (True, private)):
            self.client.logout()
            if authed:
                self.client.force_login(user)
            for url in urls:
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200, url)
                for ref in set(re.findall(r"""(?:src|href)=["'](/static/[^"'?#]+)""", r.content.decode())):
                    self.assertIsNotNone(finders.find(ref[len("/static/"):]), f"{url} -> missing {ref}")
                    checked += 1
        self.assertGreater(checked, 40)


class ProductionSecretsTests(SimpleTestCase):
    """settings.py refuses to load outside DEBUG with placeholder secrets (checked in a fresh interpreter)."""

    GOOD_KEY = "k" * 50
    GOOD_TOKEN = "t" * 32

    def boot(self, **env):
        import os
        import subprocess
        import sys
        from pathlib import Path
        base = {k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "AI_"))}
        base.update({"DJANGO_SETTINGS_MODULE": "config.settings", "DB_ENGINE": "sqlite", "DJANGO_DEBUG": "0",
                     "DJANGO_SECRET_KEY": self.GOOD_KEY, "AI_INTERNAL_TOKEN": self.GOOD_TOKEN, **env})
        return subprocess.run([sys.executable, "-c", "import django; django.setup()"], env=base,
                              cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True)

    def test_good_secrets_boot(self):
        r = self.boot()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_placeholder_or_short_secrets_are_refused(self):
        for env, needle in (({"AI_INTERNAL_TOKEN": ""}, "AI_INTERNAL_TOKEN"),
                            ({"AI_INTERNAL_TOKEN": "change-me"}, "AI_INTERNAL_TOKEN"),
                            ({"AI_INTERNAL_TOKEN": "local-dev-token"}, "AI_INTERNAL_TOKEN"),
                            ({"DJANGO_SECRET_KEY": "change-me"}, "DJANGO_SECRET_KEY"),
                            ({"DJANGO_SECRET_KEY": "short-key"}, "DJANGO_SECRET_KEY")):
            with self.subTest(env=env):
                r = self.boot(**env)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(needle, r.stderr)

    def test_debug_mode_allows_dev_defaults(self):
        r = self.boot(DJANGO_DEBUG="1", DJANGO_SECRET_KEY="local-dev-only-secret", AI_INTERNAL_TOKEN="local-dev-token")
        self.assertEqual(r.returncode, 0, r.stderr)


class ErrorTrackingTests(SimpleTestCase):
    def test_nothing_is_sent_without_a_dsn(self):
        from config.observability import init_sentry
        with patch("sentry_sdk.init") as init:
            init_sentry("", "production", "", 0.0)
        init.assert_not_called()

    def test_reports_never_carry_user_content(self):
        from config.observability import init_sentry
        with patch("sentry_sdk.init") as init:
            init_sentry("https://key@errors.example.com/1", "production", "abc123", 0.0)
        kw = init.call_args.kwargs
        self.assertEqual((kw["send_default_pii"], kw["max_request_body_size"], kw["include_local_variables"]),
                         (False, "never", False))
        self.assertEqual((kw["environment"], kw["release"]), ("production", "abc123"))

    def test_plain_error_responses_are_not_logged_as_errors(self):
        import logging

        from config.observability import OnlyExceptions
        plain = logging.LogRecord("django.request", logging.ERROR, __file__, 1, "Service Unavailable", (), None)
        try:
            raise RuntimeError("bug")
        except RuntimeError:
            import sys
            crash = logging.LogRecord("django.request", logging.ERROR, __file__, 1, "Internal", (), sys.exc_info())
        self.assertEqual((OnlyExceptions().filter(plain), OnlyExceptions().filter(crash)), (False, True))
