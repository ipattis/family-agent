"""Minimal client for an OpenAI-compatible chat endpoint (oMLX, llama-server, mlx_lm.server...)."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .config import LLMSettings
from .secrets import get_secret

log = logging.getLogger(__name__)

_THINK_RE = re.compile(r"<think>.*?</think>", re.S)

MODEL_ACCESS_ERROR = (
    "The model server denied access. Check the API key in Settings → Local model, "
    "test the connection, then save and choose Scan Mail."
)


class LLMError(RuntimeError):
    pass


def extract_json(text: str) -> Any:
    """Parse JSON from a model reply that may contain thinking or ``` fences."""
    text = _THINK_RE.sub("", text).strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # fall back to the outermost {...}
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass
    raise LLMError(f"Model did not return valid JSON: {text[:300]!r}")


class LLMClient:
    def __init__(self, settings: LLMSettings, transport: httpx.BaseTransport | None = None,
                 *, api_key: str | None = None):
        self.s = settings
        headers = {}
        # Only an explicit test can override the saved key, including with
        # an empty string when trying a different server without a key.
        key = get_secret("llm_api_key") if api_key is None else api_key
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self._http = httpx.Client(
            base_url=settings.base_url.rstrip("/"),
            timeout=settings.timeout_seconds,
            headers=headers,
            transport=transport,
        )

    def chat(
        self,
        messages: list[dict[str, str]],
        json_schema: dict | None = None,
        max_tokens: int | None = None,
    ) -> str:
        body: dict[str, Any] = {
            "model": self.s.model,
            "messages": messages,
            "temperature": self.s.temperature,
            "max_tokens": max_tokens or self.s.max_tokens,
            # Qwen4 reads this from the chat template; servers that don't know it ignore it.
            "chat_template_kwargs": {"reasoning_effort": self.s.reasoning_effort},
        }
        if json_schema is not None and self.s.use_json_schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "result", "strict": True, "schema": json_schema},
            }
        try:
            r = self._http.post("/chat/completions", json=body)
            if r.status_code == 400 and "response_format" in body:
                # Older servers reject json_schema. Network failures on the
                # second request must leave the email queued for another scan.
                log.info("server rejected response_format; retrying without it")
                body.pop("response_format")
                r = self._http.post("/chat/completions", json=body)
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach model server at {self.s.base_url}: {e}") from e
        if r.status_code in (401, 403):
            # The provider's raw error can contain credentials. This is also
            # separate from a Google authorization failure in the same scan.
            raise LLMError(MODEL_ACCESS_ERROR)
        if r.status_code >= 400:
            raise LLMError(f"Model server error {r.status_code}: {r.text[:500]}")
        try:
            content = r.json()["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError
            return content
        except (ValueError, TypeError, KeyError, IndexError):
            raise LLMError("The model server returned an unreadable response. Test the connection in Settings.") from None

    def chat_json(self, messages: list[dict[str, str]], schema: dict, max_tokens: int | None = None) -> Any:
        return extract_json(self.chat(messages, json_schema=schema, max_tokens=max_tokens))

    def list_models(self) -> list[str]:
        r = self._http.get("/models")
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]

    def close(self) -> None:
        self._http.close()
