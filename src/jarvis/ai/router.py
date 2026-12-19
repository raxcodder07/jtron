"""Hybrid AI router supporting NVIDIA NIM cloud + Ollama local API."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator

from jarvis.ai.base import ChatMessage, ModelInfo, ProviderHealth, StreamChunk, TaskKind
from jarvis.ai.openrouter import DEFAULT_FREE_MODEL, load_openrouter_api_key, stream_openrouter
from jarvis.config import Settings
from jarvis.oj_bridge import OpenJarvisEngineRuntime

logger = logging.getLogger("jarvis.ai.router")

_CODING_RE = re.compile(
    r"\b(code|python|javascript|typescript|rust|bash|script|debug|refactor|bug|error|traceback|"
    r"function|class|api|test|pytest|git|repo|build|compile|docker|sql|html|css|react|nextjs|"
    r"portfolio|website|app|server|endpoint|fix)\b",
    re.IGNORECASE,
)
_REASONING_RE = re.compile(
    r"\b(plan|architect|design|compare|analyze|strategy|step[- ]by[- ]step|explain why|"
    r"research|evaluate|trade-?off|investigate)\b",
    re.IGNORECASE,
)


def classify_task(text: str) -> TaskKind:
    """Fast heuristic task classifier (zero latency, zero RAM)."""
    stripped = text.strip()
    if _CODING_RE.search(stripped):
        return TaskKind.CODING
    if _REASONING_RE.search(stripped):
        return TaskKind.REASONING
    if len(stripped) <= 40:
        return TaskKind.LIGHTWEIGHT
    return TaskKind.CHAT


class ModelRouter:
    """Routes requests between NVIDIA NIM and Ollama with bounded fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.runtime = OpenJarvisEngineRuntime(
            nvidia_base_url=settings.nvidia_base_url,
            ollama_base_url=settings.ollama_base_url,
            timeout_s=settings.request_timeout_s,
        )
        self.last_provider: str = "nvidia"
        self.last_model: str = settings.reasoning_model
        self.cloud_health = ProviderHealth(provider="nvidia", available=False, error="not checked")
        self.local_health = ProviderHealth(provider="ollama", available=False, error="not checked")

    async def refresh_health(self) -> tuple[ProviderHealth, ProviderHealth]:
        self.cloud_health, self.local_health = await asyncio.gather(
            self.runtime.health("nvidia"),
            self.runtime.health("ollama"),
        )
        return self.cloud_health, self.local_health

    async def list_all_models(self, refresh: bool = False) -> list[ModelInfo]:
        models: list[ModelInfo] = []
        try:
            models.extend(await self.runtime.list_models("nvidia", refresh=refresh))
        except Exception as exc:
            logger.debug("Cloud model list failed: %s", exc)
        try:
            models.extend(await self.runtime.list_models("ollama", refresh=refresh))
        except Exception as exc:
            logger.debug("Ollama model list failed: %s", exc)
        return models

    def candidates_for(self, task_kind: TaskKind) -> list[tuple[str, str]]:
        """Return ordered (provider_name, model_id) fallback chain."""
        s = self.settings
        if s.active_model_override:
            override = s.active_model_override
            if override.startswith("ollama:"):
                return [("ollama", override.split(":", 1)[1])]
            if override.startswith("nvidia:"):
                return [("nvidia", override.split(":", 1)[1])]
            # Detect local-style tag (contains ':' and no '/')
            if ":" in override and "/" not in override:
                return [("ollama", override), ("nvidia", s.reasoning_model)]
            return [("nvidia", override), ("ollama", s.ollama_model)]

        cloud_primary = {
            TaskKind.CODING: s.coding_model,
            TaskKind.REASONING: s.reasoning_model,
            TaskKind.PLANNING: s.reasoning_model,
            TaskKind.RESEARCH: s.reasoning_model,
            TaskKind.CHAT: s.reasoning_model,
            TaskKind.LIGHTWEIGHT: s.fast_model,
        }[task_kind]

        chain: list[tuple[str, str]] = []
        if s.routing_mode == "local":
            chain.append(("ollama", s.ollama_model))
            return chain
        if s.routing_mode == "cloud":
            chain.append(("nvidia", cloud_primary))
            if s.helper_model != cloud_primary:
                chain.append(("nvidia", s.helper_model))
            return chain

        # Hybrid routing (optimized for low-end 2-core CPU):
        # 1) Fast cloud model (poolside/laguna-xs-2.1, ~0.55s) when online so 2C CPU stays free
        # 2) Cloud primary for coding/reasoning/planning
        # 3) Local Ollama (qwen3.5:0.8b) as instant offline/local fallback (or when cloud is down)
        if task_kind == TaskKind.LIGHTWEIGHT and not self.cloud_health.available and self.local_health.available:
            chain.append(("ollama", s.ollama_model))
        chain.append(("nvidia", cloud_primary))
        if s.fast_model not in (cloud_primary,):
            chain.append(("nvidia", s.fast_model))
        if s.helper_model not in (cloud_primary, s.fast_model):
            chain.append(("nvidia", s.helper_model))
        if self.local_health.available and ("ollama", s.ollama_model) not in chain:
            chain.append(("ollama", s.ollama_model))
        if load_openrouter_api_key():
            chain.append(("openrouter", DEFAULT_FREE_MODEL))
        return chain

    def active_display(self) -> tuple[str, str]:
        if self.settings.active_model_override:
            raw = self.settings.active_model_override
            if raw.startswith("ollama:"):
                return ("ollama", raw.split(":", 1)[1])
            if raw.startswith("nvidia:"):
                return ("nvidia", raw.split(":", 1)[1])
            return ("ollama" if (":" in raw and "/" not in raw) else "nvidia", raw)
        return (self.last_provider, self.last_model)

    async def stream_chat(
        self,
        messages: list[ChatMessage],
        *,
        task_kind: TaskKind | None = None,
        temperature: float = 0.4,
        max_tokens: int = 1024,
    ) -> AsyncIterator[StreamChunk]:
        if task_kind is None:
            last_user = next((m.content for m in reversed(messages) if m.role == "user"), "")
            task_kind = classify_task(last_user)

        chain = self.candidates_for(task_kind)
        errors: list[str] = []

        for provider_name, model_id in chain:
            emitted = False
            try:
                self.last_provider = provider_name
                self.last_model = model_id
                if provider_name == "openrouter":
                    async for chunk in stream_openrouter(
                        messages,
                        model_id,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    ):
                        emitted = True
                        yield chunk
                    return
                async for chunk in self.runtime.stream_chat(
                    provider_name,
                    messages,
                    model_id,
                    temperature=temperature,
                    max_tokens=max_tokens,
                ):
                    emitted = True
                    yield chunk
                if provider_name == "nvidia":
                    self.cloud_health.available = True
                else:
                    self.local_health.available = True
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                errors.append(f"{provider_name}/{model_id}: {exc}")
                logger.warning("Fallback after %s/%s failure: %s", provider_name, model_id, exc)
                if provider_name == "nvidia":
                    self.cloud_health.available = False
                    self.cloud_health.error = str(exc)[:80]
                else:
                    self.local_health.available = False
                if emitted:
                    # Don't stitch a different model mid-sentence
                    raise RuntimeError(f"Stream interrupted on {provider_name}/{model_id}: {exc}") from exc

        raise RuntimeError(
            "All AI providers failed:\n" + "\n".join(f"  - {e}" for e in errors)
        )

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        task_kind: TaskKind | None = None,
        temperature: float = 0.4,
        max_tokens: int = 1024,
    ) -> str:
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        async for chunk in self.stream_chat(
            messages,
            task_kind=task_kind,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            if chunk.text:
                text_parts.append(chunk.text)
            if chunk.reasoning:
                reasoning_parts.append(chunk.reasoning)
        return ("".join(text_parts) or "".join(reasoning_parts)).strip()
