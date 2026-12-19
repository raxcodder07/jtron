"""NVIDIA NIM OpenAI-compatible async provider with streaming and retries."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator

import httpx

from jarvis.ai.base import ChatMessage, ModelInfo, ProviderHealth, StreamChunk
from jarvis.config import load_nvidia_api_key

logger = logging.getLogger("jarvis.ai.nvidia")

_ROLE_HINTS = {
    "nvidia/nemotron-3-ultra-550b-a55b": "primary reasoning / planning",
    "nvidia/nemotron-3.5-lightning-30b-a3b": "fast reasoning / routing",
    "qwen/qwen4-35b-a3b": "primary coding / agentic",
    "poolside/laguna-xs-2.1": "ultra-fast lightweight / code",
    "bigcode/starcoder2-15b": "code completion",
    "nvidia/nemotron-3.5-super-vl-120b-a12b": "vision-language",
    "nvidia/nemotron-3.5-bolt-e4b": "lightweight fast",
    "nvidia/nemotron-3.5-decision-8b": "classification / decision",
}


class NvidiaNIMError(RuntimeError):
    """Raised when NVIDIA NIM fails after bounded retries."""


class NvidiaNIMProvider:
    name = "nvidia"
    is_local = False

    def __init__(
        self,
        base_url: str = "https://integrate.api.nvidia.com/v1",
        api_key: str | None = None,
        timeout_s: float = 60.0,
        max_retries: int = 2,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._explicit_key = api_key
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self._models_cache: list[ModelInfo] = []
        self._cache_time: float = 0.0

    def _get_key(self) -> str | None:
        return self._explicit_key if self._explicit_key is not None else load_nvidia_api_key()

    def _headers(self) -> dict[str, str]:
        key = self._get_key()
        if not key:
            raise NvidiaNIMError(
                "NVIDIA_API_KEY not found. Export NVIDIA_API_KEY or add it to ~/.env."
            )
        return {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def list_models(self, refresh: bool = False) -> list[ModelInfo]:
        if self._models_cache and not refresh and (time.monotonic() - self._cache_time < 300):
            return list(self._models_cache)
        headers = self._headers()
        async with httpx.AsyncClient(timeout=min(15.0, self.timeout_s)) as client:
            resp = await client.get(f"{self.base_url}/models", headers=headers)
            resp.raise_for_status()
            payload = resp.json()
        models = [
            ModelInfo(
                id=item["id"],
                provider=self.name,
                local=False,
                recommended_role=_ROLE_HINTS.get(item["id"], ""),
            )
            for item in payload.get("data", [])
            if item.get("id")
        ]
        models.sort(key=lambda m: (0 if m.recommended_role else 1, m.id))
        self._models_cache = models
        self._cache_time = time.monotonic()
        return list(models)

    async def health(self) -> ProviderHealth:
        if not self._get_key():
            return ProviderHealth(
                provider=self.name,
                available=False,
                error="NVIDIA_API_KEY not set",
            )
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
        except httpx.HTTPStatusError as exc:
            return ProviderHealth(
                provider=self.name,
                available=False,
                error=f"HTTP {exc.response.status_code}",
            )
        except Exception as exc:
            return ProviderHealth(
                provider=self.name,
                available=False,
                error=f"{type(exc).__name__}: {exc}",
            )

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        temperature: float = 0.4,
        max_tokens: int = 1024,
    ) -> AsyncIterator[StreamChunk]:
        headers = self._headers()
        headers["Accept"] = "text/event-stream"
        body = {
            "model": model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        timeout = httpx.Timeout(connect=10.0, read=self.timeout_s, write=15.0, pool=10.0)
        last_err: Exception | None = None

        for attempt in range(self.max_retries + 1):
            emitted_any = False
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    async with client.stream(
                        "POST", f"{self.base_url}/chat/completions", headers=headers, json=body
                    ) as resp:
                        if resp.status_code in (429, 502, 503, 504) and attempt < self.max_retries:
                            await asyncio.sleep(0.8 * (attempt + 1))
                            continue
                        if resp.status_code >= 400:
                            raw = (await resp.aread()).decode("utf-8", errors="ignore")[:200]
                            raise NvidiaNIMError(f"NVIDIA NIM HTTP {resp.status_code} ({model}): {raw}")
                        async for line in resp.aiter_lines():
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                yield StreamChunk(model=model, provider=self.name, done=True)
                                return
                            try:
                                event = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            choices = event.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta") or {}
                            content = delta.get("content") or ""
                            reasoning = delta.get("reasoning_content") or ""
                            if content or reasoning:
                                emitted_any = True
                                yield StreamChunk(
                                    text=content,
                                    reasoning=reasoning,
                                    model=model,
                                    provider=self.name,
                                )
                        yield StreamChunk(model=model, provider=self.name, done=True)
                        return
            except asyncio.CancelledError:
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_err = exc
                logger.warning("NVIDIA NIM attempt %d failed for %s: %s", attempt + 1, model, exc)
                if emitted_any or attempt >= self.max_retries:
                    break
                await asyncio.sleep(0.8 * (attempt + 1))
            except NvidiaNIMError:
                raise

        raise NvidiaNIMError(f"NVIDIA NIM request failed for {model}: {last_err}")

    async def chat(
        self,
        messages: list[ChatMessage],
        model: str,
        *,
        temperature: float = 0.4,
        max_tokens: int = 1024,
    ) -> str:
        parts: list[str] = []
        reasoning_parts: list[str] = []
        async for chunk in self.stream_chat(
            messages, model, temperature=temperature, max_tokens=max_tokens
        ):
            if chunk.text:
                parts.append(chunk.text)
            if chunk.reasoning:
                reasoning_parts.append(chunk.reasoning)
        text = "".join(parts).strip()
        if text:
            return text
        return "".join(reasoning_parts).strip()
