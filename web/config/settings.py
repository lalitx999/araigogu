import json
import os
import sys
from pathlib import Path

from config.observability import init_sentry, logging_config

BASE_DIR = Path(__file__).resolve().parent.parent
TESTING = "test" in sys.argv


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return os.environ.get(name, "1" if default else "0") == "1"


SECRET_KEY = env("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY is not set")
DEBUG = env_bool("DJANGO_DEBUG")
ALLOWED_HOSTS = [h.strip() for h in env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in env("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "accounts",
    "chat",
    "community",
    "public",
    "ai_client",
    "billing",
]

MIDDLEWARE = [
    "config.observability.RequestIdMiddleware",  # first, so every later log line carries the request id
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "config.middleware.CSPMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "chat.context_processors.app_shell",
        "community.context_processors.notifications",
        "public.context_processors.seo",
    ]},
}]

if env("DB_ENGINE") == "sqlite":  # local checks only (no MySQL / no docker)
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": env("DB_NAME", "araigogu"),
        "USER": env("DB_USER", "araigogu"),
        "PASSWORD": env("DB_PASSWORD", ""),
        "HOST": env("DB_HOST", "db"),
        "PORT": env("DB_PORT", "3306"),
        "OPTIONS": {"charset": "utf8mb4"},
        "CONN_MAX_AGE": 60,
    }}

# Shared across gunicorn workers without adding Redis. Run `manage.py createcachetable` once.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "django_cache"}}

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",  # default: every new or re-saved password
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
    "accounts.hashers.PHPBcryptHasher",  # users imported from the old PHP site; upgraded on first login
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "home"  # the chat is the landing page
LOGOUT_REDIRECT_URL = "home"

LANGUAGE_CODE = "th"
TIME_ZONE = "Asia/Bangkok"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if (DEBUG or TESTING)
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}
WHITENOISE_AUTOREFRESH = DEBUG
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- security / deployment ---
SECURE_COOKIES = env_bool("DJANGO_SECURE_COOKIES", not DEBUG)  # set 0 to run DEBUG=0 over plain http
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SECURE_COOKIES
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
if env_bool("DJANGO_BEHIND_PROXY"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
if env_bool("DJANGO_SSL_REDIRECT"):
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 31536000
TRUST_X_FORWARDED_FOR = env_bool("DJANGO_BEHIND_PROXY")  # only behind ONE trusted proxy (Caddy)

# --- email (password reset) ---
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Arai Go Gu <noreply@localhost>")

# --- AI service (FastAPI) ---
AI_SERVICE_URL = env("AI_SERVICE_URL", "http://ai-service:8001")
AI_INTERNAL_TOKEN = env("AI_INTERNAL_TOKEN", "")
# Must stay above ai-service's budgets (ai-service/app/config.py: chat_budget=25, short_budget=9),
# which already include falling back to other providers, so web never gives up on a call still being paid for.
AI_TIMEOUT_CHAT = 30.0
AI_TIMEOUT_SHORT = 12.0
AI_CHAT_HISTORY_LIMIT = 10
AI_DAILY_CHAT_LIMIT = int(env("AI_DAILY_CHAT_LIMIT", "10"))  # free plan, per user per day; 0 = unlimited
FREE_DAILY_IMAGE_LIMIT = int(env("FREE_DAILY_IMAGE_LIMIT", "1"))  # free plan; paid plans: billing/plans.py
# Site-wide ceiling on tokens per day (all users, all calls). 0 = none. Guests are cut off first, at
# AI_GUEST_BUDGET_SHARE of it; members keep chatting until 100%. Usage is listed in the admin (AI usage).
AI_DAILY_TOKEN_BUDGET = int(env("AI_DAILY_TOKEN_BUDGET", "0"))
AI_GUEST_BUDGET_SHARE = float(env("AI_GUEST_BUDGET_SHARE", "0.5"))
# Optional USD prices for the admin's cost estimate: {"provider:model": [input $ per 1M tokens, output $ per 1M]}
AI_PRICES = json.loads(env("AI_PRICES_JSON", "") or "{}")

# Production must not boot with placeholder or missing secrets (the examples ship "change-me").
# An empty AI_INTERNAL_TOKEN would let anything on the docker network call ai-service and spend AI credit.
PLACEHOLDER_SECRETS = {"change-me", "local-dev-only-secret", "local-dev-token", "test"}
if not DEBUG and not TESTING:
    if SECRET_KEY in PLACEHOLDER_SECRETS or len(SECRET_KEY) < 32:
        raise RuntimeError("DJANGO_SECRET_KEY is a placeholder or shorter than 32 characters")
    if AI_INTERNAL_TOKEN in PLACEHOLDER_SECRETS or len(AI_INTERNAL_TOKEN) < 16:
        raise RuntimeError("AI_INTERNAL_TOKEN is missing, a placeholder or shorter than 16 characters")

# --- public site: canonical URLs for SEO, sitemap, llms.txt, Open Graph ---
# e.g. https://araigogu.online ; falls back to https://$DOMAIN, then to the request's own host.
SITE_URL = (env("SITE_URL", "") or (f"https://{env('DOMAIN')}" if env("DOMAIN") else "")).rstrip("/")
SITE_NAME = "ARAI GO GU"
CONTACT_EMAIL = env("CONTACT_EMAIL", "contact@araigogu.online")

# --- guest trial (chat without an account) ---
# Counted per browser session AND per IP; the IP cap is higher because a school or office
# shares one IP, it only stops someone clearing cookies to get unlimited messages.
GUEST_DAILY_CHAT_LIMIT = int(env("GUEST_DAILY_CHAT_LIMIT", "10"))
GUEST_DAILY_IP_LIMIT = int(env("GUEST_DAILY_IP_LIMIT", "40"))
GUEST_HISTORY_LIMIT = 20  # messages kept in the guest's session (imported into the account on sign-up)

# --- rate limits: scope -> (max hits, window seconds) ---
RATE_LIMIT_DISABLED = env_bool("RATE_LIMIT_DISABLED")
RATE_LIMITS = {
    "post": (10, 3600),
    "comment": (30, 3600),
    "ryu": (20, 3600),
    "register": (5, 3600),
    "login_fail": (10, 900),
    "password_reset": (5, 3600),
    "verify_resend": (3, 3600),
    "follow": (60, 3600),
    "slip": (10, 3600),  # each slip check costs EasySlip quota
}

# --- paid plans: bank transfer + slip checked by EasySlip (billing app) ---
EASYSLIP_API_KEY = env("EASYSLIP_API_KEY", "")  # without it the payment page shows plans but takes no slips
EASYSLIP_URL = env("EASYSLIP_URL", "https://api.easyslip.com/v2").rstrip("/")
EASYSLIP_TIMEOUT = 20.0
SLIP_MAX_AGE_HOURS = int(env("SLIP_MAX_AGE_HOURS", "24"))  # older slips need a person to look at them
PAYMENT_BANK_NAME = env("PAYMENT_BANK_NAME", "ธนาคารกรุงเทพ")
PAYMENT_BANK_ID = env("PAYMENT_BANK_ID", "002")  # bank code on the slip; "" skips the bank check
PAYMENT_ACCOUNT_NAME = env("PAYMENT_ACCOUNT_NAME", "บจ. ออนไลน์ ซะโลน (ประเทศไทย)")
PAYMENT_ACCOUNT_NUMBER = env("PAYMENT_ACCOUNT_NUMBER", "639-7-16623-9")

# One JSON object per line in production (searchable, carries request_id); readable text in dev.
LOG_FORMAT = env("LOG_FORMAT", "text" if DEBUG else "json")
LOGGING = logging_config(LOG_FORMAT, env("LOG_LEVEL", "INFO"))

# Error tracking: Sentry, or self-hosted GlitchTip with the same DSN format. Off without a DSN.
SENTRY_DSN = env("SENTRY_DSN", "")
init_sentry(SENTRY_DSN, environment=env("SENTRY_ENVIRONMENT", "development" if DEBUG else "production"),
            release=env("SENTRY_RELEASE", ""), traces_sample_rate=float(env("SENTRY_TRACES_SAMPLE_RATE", "0")))
