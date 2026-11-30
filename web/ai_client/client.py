"""HTTP client for the FastAPI ai-service. Every call degrades instead of raising."""
import logging
from dataclasses import dataclass

import httpx
from django.conf import settings

from config.observability import REQUEST_ID_HEADER, get_request_id

from . import budget, usage

log = logging.getLogger(__name__)


@dataclass
class ModerationResult:
    moderated: bool
    new_content: str
    reason: str
    topic: str = "general"
    degraded: bool = False


KINDS = {"/v1/chat": "chat", "/v1/moderate": "moderate", "/v1/comment": "comment"}


def _headers() -> dict:
    headers = {"X-Internal-Token": settings.AI_INTERNAL_TOKEN}
    if rid := get_request_id():  # lets ai-service's log lines be matched to the web request behind them
        headers[REQUEST_ID_HEADER] = rid
    return headers


def _post(path: str, payload: dict, timeout: float) -> dict | None:
    try:
        resp = httpx.post(
            f"{settings.AI_SERVICE_URL}{path}",
            json=payload,
            headers=_headers(),
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        log.exception("ai-service call %s failed", path)
        return None
    if isinstance(data, dict):
        usage.record(KINDS.get(path, path), data.get("usage"))
    return data


def health(timeout: float = 3.0) -> dict | None:
    """ai-service's /health body, or None when it can't be reached. Never logs: it is polled."""
    try:
        resp = httpx.get(f"{settings.AI_SERVICE_URL}/health", timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def chat(message: str, language: str, difficulty: str, history: list[dict],
         language_name: str = "", learning_goal: str = "",
         model_provider: str = "gemini", model_name: str = "",
         images: list[str] | None = None) -> dict:
    data = _post(
        "/v1/chat",
        {
            "message": message,
            "language": language,
            "difficulty": difficulty,
            "history": history,
            "language_name": language_name,
            "learning_goal": learning_goal,
            "model_provider": model_provider,
            "model_name": model_name,
            "images": images or [],
        },
        settings.AI_TIMEOUT_CHAT,
    )
    if data is None or not isinstance(data.get("reply"), str):
        return {"reply": "ขออภัยครับ ระบบ AI ยังไม่พร้อมใช้งาน ลองใหม่อีกครั้งนะครับ", "topic": "general", "degraded": True}
    return data


def moderate(content: str) -> ModerationResult:
    if not budget.allows():  # out of budget: publish as needs_review, like when the AI is down
        return ModerationResult(False, content, "ระบบตรวจสอบอัตโนมัติพักชั่วคราว", degraded=True)
    data = _post("/v1/moderate", {"content": content}, settings.AI_TIMEOUT_SHORT)
    if data is None:
        return ModerationResult(False, content, "ระบบตรวจสอบอัตโนมัติยังใช้งานไม่ได้", degraded=True)
    try:
        return ModerationResult(
            moderated=bool(data["moderated"]), new_content=str(data["new_content"]), reason=str(data["reason"]),
            topic=str(data.get("topic", "general")), degraded=bool(data.get("degraded", False)),
        )
    except (KeyError, TypeError):
        log.error("ai-service /v1/moderate returned an unexpected payload: %r", data)
        return ModerationResult(False, content, "ระบบตรวจสอบอัตโนมัติยังใช้งานไม่ได้", degraded=True)


def ryu_comment(content: str, topic: str | None) -> str | None:
    """Returns None when the AI is unavailable (no canned comments from a dead service)."""
    if not budget.allows():
        return None
    data = _post("/v1/comment", {"content": content, "topic": topic}, settings.AI_TIMEOUT_SHORT)
    if not data or data.get("degraded") or not isinstance(data.get("comment"), str):
        return None
    return data["comment"]
