import json
import os

os.environ["AI_INTERNAL_TOKEN"] = "test-token"  # force: tests must not depend on the caller's env

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app, get_llm  # noqa: E402
from app.service import finalize_comment  # noqa: E402

H = {"X-Internal-Token": "test-token"}


class FakeLLM:
    available = True

    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    async def complete_chat(self, messages, **kw):
        from app.llm import Completion
        self.calls.append((messages, kw))
        return Completion(self.reply, "fake", "fake-model", prompt_tokens=11, completion_tokens=7)


def client(reply):
    fake = FakeLLM(reply)
    app.dependency_overrides[get_llm] = lambda: fake
    return TestClient(app), fake


def teardown_function():
    app.dependency_overrides.clear()


def test_requires_token():
    c, _ = client("x")
    assert c.post("/v1/chat", json={"message": "hi"}).status_code == 401
    assert c.post("/v1/chat", json={"message": "hi"}, headers={"X-Internal-Token": "bad"}).status_code == 401


def test_chat_includes_history_and_detects_topic():
    c, fake = client("สวัสดีครับ")
    r = c.post("/v1/chat", headers=H, json={
        "message": "ร้านอาหารญี่ปุ่นพูดว่าอะไร", "language": "ja",
        "history": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}],
    })
    assert r.status_code == 200
    res = r.json()
    assert res["reply"] == "สวัสดีครับ" and res["topic"] == "food" and res["degraded"] is False
    roles = [m["role"] for m in fake.calls[0][0]]
    assert roles == ["system", "user", "assistant", "user"]


def test_chat_with_images_and_provider():
    c, fake = client("วิเคราะห์รูปภาพแล้วครับ")
    r = c.post("/v1/chat", headers=H, json={
        "message": "แปลรูปนี้ให้หน่อย",
        "language": "ja",
        "model_provider": "gemini",
        "model_name": "gemini-2.5-flash",
        "images": ["data:image/jpeg;base64,abc123xyz"],
    })
    assert r.status_code == 200
    assert r.json()["reply"] == "วิเคราะห์รูปภาพแล้วครับ"
    user_msg = fake.calls[0][0][-1]
    assert user_msg["role"] == "user"
    assert isinstance(user_msg["content"], list)
    assert user_msg["content"][0]["text"] == "แปลรูปนี้ให้หน่อย"
    assert user_msg["content"][1]["image_url"]["url"] == "data:image/jpeg;base64,abc123xyz"


def test_chat_degrades_without_llm():
    c, _ = client(None)
    body = c.post("/v1/chat", headers=H, json={"message": "hi"}).json()
    assert body["degraded"] is True and body["reply"]


def test_moderate_flagged_returns_suggestion():
    c, _ = client(json.dumps({"moderated": True, "new_content": "สะอาด", "reason": "หยาบ",
                              "topic": "food", "confidence": 0.9}))
    body = c.post("/v1/moderate", headers=H, json={"content": "แย่"}).json()
    assert body["moderated"] is True and body["new_content"] == "สะอาด" and body["topic"] == "food"


def test_moderate_pass_keeps_original_and_bad_topic_normalised():
    c, _ = client(json.dumps({"moderated": False, "new_content": "IGNORED", "topic": "nonsense"}))
    body = c.post("/v1/moderate", headers=H, json={"content": "สวัสดี"}).json()
    assert body["moderated"] is False and body["new_content"] == "สวัสดี" and body["topic"] == "general"


def test_moderate_degraded_on_garbage_or_no_llm():
    for reply in (None, "not json", json.dumps({"foo": 1})):
        c, _ = client(reply)
        body = c.post("/v1/moderate", headers=H, json={"content": "x"}).json()
        assert body["degraded"] is True and body["moderated"] is False


def test_comment_is_cleaned_and_ends_with_krub():
    assert finalize_comment("วุ้ย น่าสนใจจ้า") == "น่าสนใจ ครับ"
    assert finalize_comment("ขอบคุณครับ") == "ขอบคุณครับ"
    assert finalize_comment("วุ้ย").endswith("ครับ")
    c, _ = client("เยี่ยมมาก")
    assert c.post("/v1/comment", headers=H, json={"content": "x"}).json()["comment"] == "เยี่ยมมาก ครับ"


# ---- LLM wrapper: provider fallback and time budget ----
import asyncio  # noqa: E402
import time  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from app.config import Settings  # noqa: E402
from app.llm import LLM, Provider, build_providers  # noqa: E402

MSG = [{"role": "user", "content": "x"}]


def _settings(**kw):
    # _env_file=None and empty keys: a real .env / exported key on the dev machine must not leak in
    base = dict(_env_file=None, ai_internal_token="t", openai_api_key="", gemini_api_key="",
                groq_api_key="", deepseek_api_key="")
    return Settings(**{**base, **kw})


class FakeClient:
    """Stands in for AsyncOpenAI: behaviour is a reply string, an exception, None/'' or ('sleep', seconds)."""

    def __init__(self, behaviour):
        self.behaviour, self.calls = behaviour, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kw):
        self.calls.append(kw)
        b = self.behaviour
        if isinstance(b, Exception):
            raise b
        if isinstance(b, tuple):
            await asyncio.sleep(b[1])
            b = "late"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=b))])


def _llm(settings=None, **behaviours):
    providers = {n: Provider(n, FakeClient(b), f"{n}-default") for n, b in behaviours.items()}
    return LLM(settings or _settings(), providers), providers


def _run(llm, **kw):
    r = asyncio.run(llm.complete_chat(MSG, **kw))
    return r.content, r.provider, r.model


def test_no_provider_configured_returns_none():
    llm = LLM(_settings())
    assert llm.available is False
    assert asyncio.run(llm.complete(MSG)) is None


def test_real_clients_never_retry_on_their_own():
    providers = build_providers(_settings(groq_api_key="g", deepseek_api_key="d"))
    assert set(providers) == {"groq", "deepseek"}
    assert all(p.client.max_retries == 0 for p in providers.values())


def test_openai_is_off_by_default_even_with_a_key():
    assert set(build_providers(_settings(groq_api_key="g", openai_api_key="o"))) == {"groq"}
    enabled = _settings(groq_api_key="g", openai_api_key="o", disabled_providers="")
    assert set(build_providers(enabled)) == {"groq", "openai"}
    off = _settings(groq_api_key="g", deepseek_api_key="d", disabled_providers="openai, DeepSeek")
    assert set(build_providers(off)) == {"groq"}


def test_first_healthy_provider_answers():
    llm, p = _llm(groq="hi from groq", deepseek="unused")
    assert _run(llm) == ("hi from groq", "groq", "groq-default")
    assert p["deepseek"].client.calls == []


def test_falls_back_when_a_provider_errors_or_returns_nothing():
    llm, p = _llm(groq=RuntimeError("429 rate limited"), deepseek="", gemini=None, openai="saved by openai")
    assert _run(llm) == ("saved by openai", "openai", "openai-default")
    assert all(len(x.client.calls) == 1 for x in p.values())


def test_all_providers_failing_returns_none():
    llm, _ = _llm(groq=RuntimeError("down"), deepseek=RuntimeError("down"))
    content, provider, _ = _run(llm)
    assert content is None and provider == "deepseek"


def test_slow_provider_is_cut_off_and_the_next_one_answers():
    llm, _ = _llm(_settings(attempt_timeout=0.2), groq=("sleep", 5), deepseek="fast")
    start = time.monotonic()
    assert _run(llm, budget=10)[:2] == ("fast", "deepseek")
    assert time.monotonic() - start < 2


def test_budget_stops_further_attempts():
    llm, p = _llm(_settings(attempt_timeout=0.5), groq=("sleep", 5), deepseek="never asked")
    start = time.monotonic()
    assert _run(llm, budget=2.2)[0] is None  # 0.5s on groq leaves < 2s: deepseek is not started
    assert time.monotonic() - start < 1.5
    assert p["deepseek"].client.calls == []


def test_requested_provider_goes_first_and_custom_model_applies_only_to_it():
    llm, p = _llm(groq=RuntimeError("down"), deepseek="ok")
    assert _run(llm, provider="groq", custom_model="openai/gpt-oss-120b") == ("ok", "deepseek", "deepseek-default")
    assert p["groq"].client.calls[0]["model"] == "openai/gpt-oss-120b"
    llm, _ = _llm(groq="g", deepseek="d")
    assert _run(llm, provider="deepseek", custom_model="deepseek-reasoner")[1:] == ("deepseek", "deepseek-reasoner")


def test_images_only_go_to_vision_providers():
    llm, p = _llm(groq="text only", gemini=RuntimeError("down"), openai="vision ok")
    assert _run(llm, provider="groq", custom_model="llama", has_images=True)[:2] == ("vision ok", "openai")
    assert p["groq"].client.calls == []
    assert p["gemini"].client.calls[0]["model"] == "gemini-default"  # a non-gemini model name is ignored
    llm, _ = _llm(groq="text only")
    assert _run(llm, has_images=True)[0] is None


def test_json_mode_and_max_tokens_are_passed_through():
    llm, p = _llm(groq="{}")
    _run(llm, json_mode=True, max_tokens=50)
    call = p["groq"].client.calls[0]
    assert call["response_format"] == {"type": "json_object"} and call["max_tokens"] == 50


def test_settings_refuse_a_missing_token(monkeypatch):
    import pytest
    from pydantic import ValidationError
    monkeypatch.delenv("AI_INTERNAL_TOKEN", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ai_internal_token="")


def test_responses_report_token_usage_of_the_provider_that_answered():
    c, _ = client("สวัสดีครับ")
    usage = c.post("/v1/chat", headers=H, json={"message": "hi"}).json()["usage"]
    assert usage == {"provider": "fake", "model": "fake-model", "prompt_tokens": 11, "completion_tokens": 7}
    c, _ = client(json.dumps({"moderated": False, "topic": "food"}))
    assert c.post("/v1/moderate", headers=H, json={"content": "x"}).json()["usage"]["prompt_tokens"] == 11
    c, _ = client("ดีมาก")
    assert c.post("/v1/comment", headers=H, json={"content": "x"}).json()["usage"]["completion_tokens"] == 7
    c, _ = client(None)  # nothing answered: nothing was billed
    assert c.post("/v1/chat", headers=H, json={"message": "hi"}).json()["usage"] is None


def test_llm_reads_usage_from_the_provider_response():
    class WithUsage(FakeClient):
        async def _create(self, **kw):
            r = await super()._create(**kw)
            r.usage = SimpleNamespace(prompt_tokens=120, completion_tokens=30)
            return r

    llm = LLM(_settings(), {"groq": Provider("groq", WithUsage("hi"), "m")})
    r = asyncio.run(llm.complete_chat(MSG))
    assert (r.content, r.prompt_tokens, r.completion_tokens) == ("hi", 120, 30)


# --- observability: provider health, request ids, JSON logs (phase 3) ------------------------------

def test_provider_health_follows_real_calls():
    from app.llm import FAILING_AFTER
    llm, _ = _llm(groq=RuntimeError("down"), deepseek="ok")
    assert llm.status()["providers"]["groq"]["state"] == "unknown"
    for _ in range(FAILING_AFTER):
        _run(llm)
    st = llm.status()
    assert st["status"] == "ok"  # deepseek still answers
    assert st["providers"]["groq"]["state"] == "failing"
    assert st["providers"]["groq"]["last_error"] == "RuntimeError"
    assert st["providers"]["deepseek"]["state"] == "ok" and st["providers"]["deepseek"]["last_success"]


def test_one_success_clears_a_failing_provider_and_all_failing_is_degraded():
    from app.llm import FAILING_AFTER
    llm, p = _llm(groq=RuntimeError("down"))
    for _ in range(FAILING_AFTER):
        _run(llm)
    assert llm.status()["status"] == "degraded"
    p["groq"].client.behaviour = "back"
    _run(llm)
    assert llm.status()["status"] == "ok"
    assert llm.status()["providers"]["groq"]["consecutive_failures"] == 0


def test_health_endpoint_reports_providers():
    from app.llm import LLM as RealLLM
    llm, _ = _llm(groq="hi")
    app.dependency_overrides[get_llm] = lambda: llm
    body = TestClient(app).get("/health").json()
    assert body["status"] == "ok" and body["llm_configured"] is True
    assert body["providers"]["groq"]["state"] == "unknown"
    app.dependency_overrides[get_llm] = lambda: RealLLM(_settings())
    r = TestClient(app).get("/health")
    assert r.status_code == 200 and r.json()["status"] == "no_providers"


def test_request_id_is_kept_or_generated():
    c, _ = client("x")
    r = c.post("/v1/chat", headers={**H, "X-Request-ID": "web-abc12345"}, json={"message": "hi"})
    assert r.headers["x-request-id"] == "web-abc12345"
    generated = c.post("/v1/chat", headers={**H, "X-Request-ID": "bad id with spaces"},
                       json={"message": "hi"}).headers["x-request-id"]
    assert generated != "bad id with spaces" and len(generated) == 32


def test_log_lines_carry_the_request_id(caplog):
    import logging

    from app.observability import JsonFormatter
    c, _ = client("สวัสดี")
    with caplog.at_level(logging.INFO, logger="ai-service.request"):
        c.post("/v1/chat", headers={**H, "X-Request-ID": "trace-0001"}, json={"message": "hi"})
    record = next(r for r in caplog.records if r.name == "ai-service.request")
    line = json.loads(JsonFormatter().format(record))
    assert line["request_id"] == "trace-0001"
    assert line["route"] == "/v1/chat" and line["status"] == 200 and "duration_ms" in line
    assert "สวัสดี" not in json.dumps(line, ensure_ascii=False)  # no chat text in the access log


def test_gemini_gets_low_reasoning_effort_others_do_not():
    llm, providers = _llm(gemini="ok")
    _run(llm, provider="gemini")
    assert providers["gemini"].client.calls[0]["reasoning_effort"] == "low"
    llm, providers = _llm(groq="ok")
    _run(llm, provider="groq")
    assert "reasoning_effort" not in providers["groq"].client.calls[0]
    llm, providers = _llm(_settings(gemini_reasoning_effort=""), gemini="ok")
    _run(llm, provider="gemini")
    assert "reasoning_effort" not in providers["gemini"].client.calls[0]


def test_thinking_tokens_count_as_billed_output():
    from app.llm import billed_tokens
    assert billed_tokens(SimpleNamespace(prompt_tokens=9, completion_tokens=8, total_tokens=305)) == (9, 296)
    assert billed_tokens(SimpleNamespace(prompt_tokens=9, completion_tokens=8, total_tokens=17)) == (9, 8)
    assert billed_tokens(SimpleNamespace(prompt_tokens=9, completion_tokens=8)) == (9, 8)  # no total given
    assert billed_tokens(None) == (0, 0)
