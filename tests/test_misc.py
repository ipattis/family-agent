import httpx
import pytest

from familyagent.config import LLMSettings
from familyagent.digest import render
from familyagent.llm import MODEL_ACCESS_ERROR, LLMClient, LLMError
from familyagent.scheduler import cadence_to_cron, cron_to_cadence, next_runs
from familyagent.whatsapp.base import chunk_text


@pytest.mark.parametrize("args,cron", [
    (("daily", "07:30"), "30 7 * * *"),
    (("weekdays", "06:45"), "45 6 * * mon-fri"),
    (("weekly", "18:00", "sun"), "0 18 * * sun"),
    (("twice_daily", "07:00", "sun", "17:00"), "0 7,17 * * *"),
])
def test_cadence_roundtrip(args, cron):
    assert cadence_to_cron(*args) == cron
    back = cron_to_cadence(cron)
    assert back["preset"] == args[0] and back["time"] == args[1]


def test_custom_cron_validation():
    assert cadence_to_cron("custom", custom="0 8 1 * *") == "0 8 1 * *"
    with pytest.raises(ValueError):
        cadence_to_cron("custom", custom="every day")
    assert len(next_runs("0 7 * * *", "America/New_York", 3)) == 3


def test_chunk_text():
    text = "\n\n".join(["x" * 1000] * 10)
    chunks = chunk_text(text, 3500)
    assert all(len(c) <= 3500 for c in chunks) and "".join(chunks).count("x") == 10000


def test_llm_falls_back_when_json_schema_rejected():
    calls = []

    def handler(req):
        import json
        body = json.loads(req.content)
        calls.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "unsupported"})
        assert body["chat_template_kwargs"] == {"reasoning_effort": "low"}
        return httpx.Response(200, json={"choices": [{"message": {"content": '<think>...</think>{"ok": true}'}}]})

    c = LLMClient(LLMSettings(), transport=httpx.MockTransport(handler))
    assert c.chat_json([{"role": "user", "content": "hi"}], {"type": "object"}) == {"ok": True}
    assert len(calls) == 2


@pytest.mark.parametrize("problem", ["timeout", "html", "missing", "forbidden"])
def test_model_fallback_failures_remain_retryable(problem):
    def handler(request):
        if b"response_format" in request.content:
            return httpx.Response(400)
        if problem == "timeout":
            raise httpx.ReadTimeout("offline")
        if problem == "html":
            return httpx.Response(200, text="<html>private details</html>")
        if problem == "forbidden":
            return httpx.Response(403, json={"message": "private details"})
        return httpx.Response(200, json={"choices": [None]})

    client = LLMClient(LLMSettings(), transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(LLMError) as error:
            client.chat_json([{"role": "user", "content": "hi"}], {"type": "object"})
        assert "private details" not in str(error.value)
        if problem == "forbidden":
            assert str(error.value) == MODEL_ACCESS_ERROR
    finally:
        client.close()


def test_whatsapp_bridge_sender():
    from familyagent.config import WhatsAppSettings
    from familyagent.whatsapp import make_sender

    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, req.headers.get("authorization")))
        return httpx.Response(200, json={"ok": True})

    from familyagent.secrets import set_secret
    set_secret("whatsapp_bridge_token", "tok-1234567890abcdef")
    s = make_sender(WhatsAppSettings(), transport=httpx.MockTransport(handler))
    s.send("123@g.us", "hello")
    assert seen == [("POST", "/send", "Bearer tok-1234567890abcdef")]


def test_cloud_api_sender():
    import json

    from familyagent.config import WhatsAppSettings
    from familyagent.whatsapp import make_sender

    bodies = []

    def handler(req):
        bodies.append((req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"messages": [{"id": "x"}]})

    s = make_sender(WhatsAppSettings(provider="cloud_api", cloud_phone_number_id="999"), transport=httpx.MockTransport(handler))
    s.send("+1 (555) 123-4567", "hi")
    assert bodies[0][0] == "/v21.0/999/messages" and bodies[0][1]["to"] == "15551234567"


def test_render_empty():
    from datetime import date

    from familyagent.config import Settings

    text = render({"items": [], "cancelled": [], "pending_review": 2, "horizon": None}, Settings(), date(2026, 12, 9))
    assert "Nothing scheduled" in text and "2 item(s)" in text
