from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Google Gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"  # gemini-2.5-flash is closed to new API users
    gemini_reasoning_effort: str = "low"  # "" = provider default (thinks a lot); none / low / medium / high

    # Groq
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"

    # DeepSeek
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-flash"

    # Providers never called, even if their key is set (comma separated). OpenAI stays off until it's agreed on.
    disabled_providers: str = "openai"

    # Required: shared secret that the Django web app sends in X-Internal-Token.
    ai_internal_token: str = Field(min_length=1)  # no default: an empty token would accept every caller
    # Time limits, in seconds. Each budget must stay below the web app's matching timeout
    # (web/config/settings.py: AI_TIMEOUT_CHAT=30, AI_TIMEOUT_SHORT=12) so web never abandons a paid call.
    attempt_timeout: float = 12.0  # one provider call
    chat_budget: float = 25.0  # all fallback attempts for /v1/chat together
    short_budget: float = 9.0  # same, for /v1/moderate and /v1/comment
    max_concurrency: int = 8  # simultaneous LLM calls

    # Logging and error tracking (Sentry or self-hosted GlitchTip; nothing is sent without a DSN)
    log_format: str = "json"  # "text" for a readable dev console
    log_level: str = "INFO"
    sentry_dsn: str = ""
    sentry_environment: str = "production"
    sentry_release: str = ""
    sentry_traces_sample_rate: float = 0.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
