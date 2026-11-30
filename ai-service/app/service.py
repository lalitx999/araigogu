import json
import random
import re

from .config import get_settings
from .llm import LLM, Completion
from .prompts import (
    BANNED_COMMENT_WORDS,
    CHAT_FALLBACK,
    CHAT_TOPIC_KEYWORDS,
    COMMENT_SYSTEM,
    FALLBACK_COMMENTS,
    LANGUAGE_NAMES,
    MODERATION_SYSTEM,
    TOPICS,
    chat_system_prompt,
)
from .schemas import ChatRequest, ChatResponse, CommentRequest, CommentResponse, ModerateRequest, ModerateResponse, Usage


def usage_of(result: Completion) -> Usage | None:
    if not result.content:
        return None
    return Usage(provider=result.provider, model=result.model,
                 prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens)

# Pictographs, flags, dingbats, keycaps and the joiners/selectors that glue emoji sequences together.
# Thai, CJK, Latin and ordinary punctuation are outside these ranges.
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0E\uFE0F\u200D\u20E3\U000E0020-\U000E007F]+"
)


def strip_emoji(text: str) -> str:
    """The product uses icons only; the prompt asks for no emoji and this enforces it."""
    cleaned = _EMOJI.sub("", text)
    return re.sub(r"[ \t]+\n", "\n", cleaned).strip()  # keep inner spacing: code blocks rely on it


def detect_chat_topic(message: str) -> str:
    text = message.lower()
    for topic, words in CHAT_TOPIC_KEYWORDS.items():
        if any(w in text for w in words):
            return topic
    return "general"


async def chat(llm: LLM, req: ChatRequest) -> ChatResponse:
    topic = detect_chat_topic(req.message)
    language = req.language_name or LANGUAGE_NAMES.get(req.language, "ภาษาต่างประเทศ")
    messages = [{"role": "system", "content": chat_system_prompt(language, req.difficulty, req.learning_goal)}]
    messages += [{"role": m.role, "content": m.content} for m in req.history]

    has_images = bool(req.images)
    if has_images:
        user_content: list[dict] = []
        prompt_text = req.message.strip() or "ช่วยดูภาพนี้ ถอดความและช่วยอธิบาย/สอนเนื้อหาให้หน่อยครับ"
        user_content.append({"type": "text", "text": prompt_text})
        for img in req.images:
            user_content.append({"type": "image_url", "image_url": {"url": img}})
        messages.append({"role": "user", "content": user_content})
    else:
        messages.append({"role": "user", "content": req.message})

    result = await llm.complete_chat(
        messages,
        provider=req.model_provider,
        custom_model=req.model_name,
        has_images=has_images,
        temperature=0.7,
        max_tokens=1500,
    )
    reply, provider_used, model_used = result.content, result.provider, result.model

    if not reply:
        return ChatResponse(
            reply=CHAT_FALLBACK,
            topic=topic,
            degraded=True,
            model_used=model_used or "",
            provider_used=provider_used or "",
        )

    return ChatResponse(
        reply=strip_emoji(reply),
        topic=topic,
        degraded=False,
        model_used=model_used or "",
        provider_used=provider_used or "",
        usage=usage_of(result),
    )


async def moderate(llm: LLM, req: ModerateRequest) -> ModerateResponse:
    degraded = ModerateResponse(
        moderated=False, new_content=req.content, topic="general", confidence=0.0, degraded=True,
        reason="ระบบตรวจสอบอัตโนมัติยังใช้งานไม่ได้ โพสต์นี้จะถูกส่งให้ผู้ดูแลตรวจภายหลัง",
    )
    result = await llm.complete_chat(
        [
            {"role": "system", "content": MODERATION_SYSTEM},
            {"role": "user", "content": f"<post>{req.content}</post>"},
        ],
        temperature=0.2,
        json_mode=True,
        budget=get_settings().short_budget,
    )
    raw = result.content
    if not raw:
        return degraded
    degraded.usage = usage_of(result)  # tokens were spent even if the answer turns out unusable
    try:
        data = json.loads(raw)
        moderated = bool(data["moderated"])
        new_content = str(data.get("new_content") or "").strip() or req.content
    except (ValueError, KeyError, TypeError):
        return degraded
    topic = data.get("topic") if data.get("topic") in TOPICS else "general"
    try:
        confidence = min(1.0, max(0.0, float(data.get("confidence", 0.8))))
    except (TypeError, ValueError):
        confidence = 0.8
    return ModerateResponse(
        moderated=moderated,
        new_content=new_content if moderated else req.content,
        reason=str(data.get("reason") or "")[:500]
        or ("เนื้อหาบางส่วนอาจไม่เหมาะสมกับชุมชน" if moderated else "เนื้อหาผ่านเกณฑ์ของชุมชน"),
        topic=topic,
        confidence=confidence,
        usage=usage_of(result),
    )


def finalize_comment(text: str) -> str:
    for word in BANNED_COMMENT_WORDS:
        text = text.replace(word, "")
    text = " ".join(strip_emoji(text).split()).strip()
    if not text:
        return random.choice(FALLBACK_COMMENTS)
    if not text.endswith("ครับ"):
        text = text.rstrip(".!?") + " ครับ"
    return text


async def comment(llm: LLM, req: CommentRequest) -> CommentResponse:
    topic_line = f"หัวข้อโพสต์: {req.topic}\n" if req.topic else ""
    result = await llm.complete_chat(
        [
            {"role": "system", "content": COMMENT_SYSTEM},
            {"role": "user", "content": f"{topic_line}<post>{req.content}</post>\n\nเขียนคอมเมนต์ 1 ประโยค"},
        ],
        temperature=0.2,
        max_tokens=120,
        budget=get_settings().short_budget,
    )
    if not result.content:
        return CommentResponse(comment=random.choice(FALLBACK_COMMENTS), degraded=True)
    return CommentResponse(comment=finalize_comment(result.content), usage=usage_of(result))
