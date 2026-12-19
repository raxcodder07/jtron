"""Ollama HTTP API async provider (local AI via /api/tags & /api/chat)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator

import httpx

from jarvis.ai.base import ChatMessage, ModelInfo, ProviderHealth, StreamChunk

logger = logging.getLogger("jarvis.ai.ollama")


class OllamaError(RuntimeError):
    """Raised when Ollama local API is unreachable or returns an error."""


class OllamaProvider:
    name = "ollama"
    is_local = True

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        timeout_s: float = 90.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self._models_cache: list[ModelInfo] = []

    async def list_models(self, refresh: bool = False) -> list[ModelInfo]:
        if self._models_cache and not refresh:
            return list(self._models_cache)
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{self.base_url}/api/tags")
            resp.raise_for_status()
            payload = resp.json()
        models = [
            ModelInfo(
                id=m["name"],
                provider=self.name,
                local=True,
                size_bytes=m.get("size"),
                recommended_role="local offline",
            )
            for m in payload.get("models", [])
            if m.get("name")
        ]
        self._models_cache = models
        return list(models)

    async def health(self) -> ProviderHealth:
        t0 = time.monotonic()
        try:
            models = await self.list_models(refresh=True)
            latency = (time.monotonic() - t0) * 1000.0
            return ProviderHealth(
                provider=self.name,
                available=True,
                latency_ms=round(latency, 1),
                model_count=len(models),
                details={"endpoint": self.base_url},
            )
        except Exception as exc:
            return ProviderHealth(
                provider=self.name,
                available=False,
                error=f"{type(exc).__name__}",
                details={"endpoint": self.base_url},
            )

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        temperature: float = 0.4,
        max_tokens: int = 512,
    ) -> AsyncIterator[StreamChunk]:
        body = {
            "model": model,
            "messages": [m.to_dict() for m in messages],
            "stream": True,
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
            },
        }
        timeout = httpx.Timeout(connect=3.0, read=self.timeout_s, write=10.0, pool=3.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream("POST", f"{self.base_url}/api/chat", json=body) as resp:
                    if resp.status_code >= 400:
                        raw = (await resp.aread()).decode("utf-8", errors="ignore")[:200]
                        raise OllamaError(f"Ollama HTTP {resp.status_code} ({model}): {raw}")
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            event = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        msg = event.get("message") or {}
                        content = msg.get("content") or ""
                        thinking = msg.get("thinking") or ""
                        if content or thinking:
                            yield StreamChunk(
                                text=content,
                                reasoning=thinking,
                                model=model,
                                provider=self.name,
                            )
                        if event.get("done"):
                            yield StreamChunk(model=model, provider=self.name, done=True)
                            return
        except asyncio.CancelledError:
            raise
        except OllamaError:
            raise
        except Exception as exc:
            raise OllamaError(f"Ollama unreachable at {self.base_url}: {exc}") from exc

    async def chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        temperature: float = 0.4,
        max_tokens: int = 512,
    ) -> str:
        parts: list[str] = []
        async for chunk in self.stream_chat(
            messages, model, temperature=temperature, max_tokens=max_tokens
        ):
            if chunk.text:
                parts.append(chunk.text)
        return "".join(parts).strip()

    async def pull_model(self, model: str) -> AsyncIterator[dict]:
        """Pull an Ollama model via HTTP API, yielding progress events."""
        timeout = httpx.Timeout(connect=5.0, read=300.0, write=10.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream(
                "POST", f"{self.base_url}/api/pull", json={"name": model, "stream": True}
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        continue
