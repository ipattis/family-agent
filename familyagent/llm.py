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
    def __init__(self, settings: LLMSettings, transport: httpx.BaseTransport | None = None):
        self.s = settings
        headers = {}
        key = get_secret("llm_api_key")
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
        except httpx.HTTPError as e:
            raise LLMError(f"Cannot reach model server at {self.s.base_url}: {e}") from e
        if r.status_code == 400 and "response_format" in body:
            # Older servers reject json_schema; retry unconstrained, we parse defensively.
            log.info("server rejected response_format; retrying without it")
            body.pop("response_format")
            r = self._http.post("/chat/completions", json=body)
        if r.status_code >= 400:
            raise LLMError(f"Model server error {r.status_code}: {r.text[:500]}")
        data = r.json()
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError) as e:
            raise LLMError(f"Unexpected response: {data}") from e
        return msg.get("content") or ""

    def chat_json(self, messages: list[dict[str, str]], schema: dict, max_tokens: int | None = None) -> Any:
        return extract_json(self.chat(messages, json_schema=schema, max_tokens=max_tokens))

    def list_models(self) -> list[str]:
        r = self._http.get("/models")
        r.raise_for_status()
        return [m["id"] for m in r.json().get("data", [])]

    def close(self) -> None:
        self._http.close()
