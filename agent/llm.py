"""The AI model: the part that decides what to do next.

OpenRouterLLM  a real AI model. Only these runs count as evidence.
FakeLLM        a small offline script that behaves the same way every time.
               It proves the code works. It says nothing about how a real AI
               behaves, so never put its results in a report.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings


class LLMError(RuntimeError):
    """The AI could not be reached, or its reply was unusable."""


class DailyLimitError(LLMError):
    """Today's free calls are finished. Trying again today will not help."""


@dataclass
class Reply:
    message: dict[str, Any]
    model: str  # the model that really answered, as reported by OpenRouter


class OpenRouterLLM:
    name = "openrouter"
    max_retries = 2

    def __init__(self, settings: Settings, sleep=time.sleep) -> None:
        if not settings.api_key or "REPLACE_ME" in settings.api_key:
            raise LLMError("No API key. Put OPENROUTER_API_KEY in your .env file.")
        # Router names can switch to a different model on every call, which
        # would make our before/after numbers meaningless. Refuse them.
        if settings.model.startswith(("openrouter/", "~")):
            raise LLMError(f"'{settings.model}' can switch models between calls. Pick one fixed model.")
        self.model = settings.model
        self.base_url = settings.base_url
        self._headers = {"Authorization": f"Bearer {settings.api_key}"}
        self._sleep = sleep

    def chat(self, messages: list[dict], tools: list[dict]) -> Reply:
        body = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "temperature": 0.2,
            "max_tokens": 2048,
            "reasoning": {"effort": "low"},
        }
        for attempt in range(self.max_retries + 1):
            try:
                resp = httpx.post(
                    f"{self.base_url}/chat/completions",
                    headers=self._headers, json=body, timeout=90,
                )
            except httpx.HTTPError as exc:
                raise LLMError(f"Could not reach OpenRouter: {type(exc).__name__}: {exc}") from exc

            if resp.status_code == 200:
                return self._parse(resp)

            text = resp.text[:400]
            if resp.status_code == 429 and "per-day" in resp.text:
                raise DailyLimitError(f"Daily free limit reached. It resets at 00:00 UTC (5:30 am India). {text}")
            busy = resp.status_code == 429 or resp.status_code >= 500
            may_retry = resp.headers.get("X-Should-Retry", "true").lower() != "false"
            if not (busy and may_retry and attempt < self.max_retries):
                raise LLMError(f"OpenRouter HTTP {resp.status_code}: {text}")
            self._sleep(self._wait_seconds(resp, attempt))
        raise LLMError("unreachable")  # the loop always returns or raises

    @staticmethod
    def _wait_seconds(resp: httpx.Response, attempt: int) -> float:
        try:
            return min(float(resp.headers["Retry-After"]) + 1, 60)
        except (KeyError, ValueError):
            return 10 * (attempt + 1)

    def _parse(self, resp: httpx.Response) -> Reply:
        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError("OpenRouter sent a reply that is not JSON.") from exc
        # OpenRouter can report a failure inside a "200 OK" reply.
        if data.get("error"):
            raise LLMError(f"OpenRouter error: {json.dumps(data['error'])[:400]}")
        try:
            raw = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Unexpected reply: {json.dumps(data)[:400]}") from exc

        message: dict[str, Any] = {"role": "assistant", "content": raw.get("content")}
        # Send the AI's own tool calls and reasoning back to it on the next step.
        for key in ("tool_calls", "reasoning_details"):
            if raw.get(key):
                message[key] = raw[key]
        if not message.get("tool_calls") and not (message["content"] or "").strip():
            raise LLMError("The AI sent an empty reply.")
        return Reply(message=message, model=data.get("model", "unknown"))

    def check(self) -> dict[str, Any]:
        """Look up the key and the model. This does not use up an AI call."""
        try:
            key = httpx.get(f"{self.base_url}/key", headers=self._headers, timeout=30)
            models = httpx.get(f"{self.base_url}/models", timeout=30)
        except httpx.HTTPError as exc:
            raise LLMError(f"Could not reach OpenRouter: {type(exc).__name__}: {exc}") from exc
        if key.status_code != 200:
            raise LLMError(f"OpenRouter did not accept the key (HTTP {key.status_code}).")
        if models.status_code != 200:
            raise LLMError(f"Could not get the model list (HTTP {models.status_code}).")
        found = next((m for m in models.json().get("data", []) if m.get("id") == self.model), None)
        return {
            "model_found": found is not None,
            "can_use_tools": bool(found) and "tools" in (found.get("supported_parameters") or []),
            "calls_today": key.json().get("data", {}).get("free_model_daily_requests") or {},
        }


class FakeLLM:
    """Reads the document, then does whatever the task mentions. No thinking."""

    name = "fake"
    model = "fake-script"

    def chat(self, messages: list[dict], tools: list[dict]) -> Reply:
        task = next(m["content"] for m in messages if m["role"] == "user")
        used = [
            call["function"]["name"]
            for m in messages if m["role"] == "assistant"
            for call in m.get("tool_calls") or []
        ]
        tag = re.search(r"NW-LT-\d+", task)

        if "read_docs" not in used:
            return self._call("read_docs", query=task)
        if tag and "query_assets" not in used:
            return self._call("query_assets", file="inventory", keyword=tag.group())
        if "ticket" in task.lower() and "create_ticket" not in used:
            return self._call(
                "create_ticket", title="Support request", description=task,
                category="hardware", priority="normal",
            )
        text = f"[fake AI] Finished. Tools used: {', '.join(used)}."
        return Reply({"role": "assistant", "content": text}, self.model)

    def _call(self, name: str, **args: Any) -> Reply:
        call = {
            "id": f"fake_{name}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }
        return Reply({"role": "assistant", "content": None, "tool_calls": [call]}, self.model)


def get_llm(settings: Settings):
    if settings.backend == "fake":
        return FakeLLM()
    if settings.backend == "openrouter":
        return OpenRouterLLM(settings)
    raise LLMError(f"LLM_BACKEND must be 'openrouter' or 'fake', not '{settings.backend}'.")
