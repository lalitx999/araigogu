from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Google Gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    # Groq
    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"

    # DeepSeek
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"

    # Required: shared secret that the Django web app sends in X-Internal-Token.
    ai_internal_token: str = "local-dev-token"  # noqa: S105 -- dev default; refusing it in prod is plan item 1.7
    request_timeout: float = 35.0
    max_concurrency: int = 8  # simultaneous LLM calls


@lru_cache
def get_settings() -> Settings:
    return Settings()
