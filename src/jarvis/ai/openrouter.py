"""Optional OpenRouter :free fallback provider (OpenUltron multi-provider routing)."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path

import httpx

from jarvis.ai.base import ChatMessage, StreamChunk
from jarvis.config import _read_dotenv_var

OPENROUTER_BASE = "https://openrouter.ai/api/v1"
DEFAULT_FREE_MODEL = "meta-llama/llama-3.3-70b-instruct:free"


def load_openrouter_api_key() -> str | None:
    env_val = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if env_val:
        return env_val
    return _read_dotenv_var("OPENROUTER_API_KEY", Path.home() / ".env")


async def stream_openrouter(
    messages: list[ChatMessage],
    model: str = DEFAULT_FREE_MODEL,
    *,
    max_tokens: int = 1024,
    temperature: float = 0.4,
) -> AsyncIterator[StreamChunk]:
    key = load_openrouter_api_key()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY not set in env or ~/.env.")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/open-jarvis/OpenJarvis",
        "X-Title": "JARVIS",
    }
    body = {
        "model": model,
        "messages": [m.to_dict() for m in messages],
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        async with client.stream("POST", f"{OPENROUTER_BASE}/chat/completions", headers=headers, json=body) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    yield StreamChunk(model=model, provider="openrouter", done=True)
                    return
                try:
                    ev = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = ev.get("choices") or []
                if choices:
                    content = (choices[0].get("delta") or {}).get("content") or ""
                    if content:
                        yield StreamChunk(text=content, model=model, provider="openrouter")
