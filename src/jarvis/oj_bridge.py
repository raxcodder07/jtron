"""Thin integration bridge connecting JARVIS's custom HUD to official OpenJarvis Core."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from jarvis.ai.base import ChatMessage, ModelInfo, ProviderHealth, StreamChunk
from jarvis.config import DATA_DIR, ensure_dirs, load_nvidia_api_key

logger = logging.getLogger("jarvis.oj_bridge")

_OJ_MEMORY_PATH = DATA_DIR / "openjarvis_facts.json"
_OJ_APPROVAL_PATH = DATA_DIR / "openjarvis_approvals.sqlite3"

_ROLE_HINTS = {
    "nvidia/nemotron-3-ultra-550b-a55b": "primary reasoning / planning",
    "nvidia/nemotron-3.5-lightning-30b-a3b": "fast reasoning / helper",
    "qwen/qwen4-35b-a3b": "primary coding / agentic",
    "poolside/laguna-xs-2.1": "ultra-fast lightweight / chat",
    "bigcode/starcoder2-15b": "code completion",
    "nvidia/nemotron-3.5-super-vl-120b-a12b": "vision-language",
    "nvidia/nemotron-3.5-bolt-e4b": "lightweight fast",
    "nvidia/nemotron-3.5-decision-8b": "classification / decision",
}


def sync_nim_env() -> bool:
    """Bridge NVIDIA_API_KEY -> NIM_API_KEY strictly in-memory for OpenJarvis NIMEngine."""
    key = load_nvidia_api_key()
    if key and not os.environ.get("NIM_API_KEY"):
        os.environ["NIM_API_KEY"] = key
    return bool(os.environ.get("NIM_API_KEY"))


def get_openjarvis_version() -> str:
    try:
        import openjarvis

        return str(getattr(openjarvis, "__version__", "installed"))
    except Exception:
        return "unavailable"


def get_event_bus() -> Any:
    from openjarvis.core.events import get_event_bus as _oj_get_event_bus

    return _oj_get_event_bus()


def publish_event(event_name: str, data: dict[str, Any] | None = None) -> None:
    """Publish a typed event onto OpenJarvis's EventBus safely."""
    try:
        from openjarvis.core.events import EventType

        et = getattr(EventType, event_name, None)
        if et is not None:
            get_event_bus().publish(et, data or {})
    except Exception as exc:
        logger.debug("EventBus publish skipped (%s): %s", event_name, exc)


def strip_credentials_oj(text: str) -> str:
    """Use OpenJarvis CredentialStripper to redact secrets from text."""
    try:
        from openjarvis.security.credential_stripper import CredentialStripper

        cleaned = CredentialStripper().strip(text)
        return cleaned[0] if isinstance(cleaned, tuple) else str(cleaned)
    except Exception:
        return text


def scan_prompt_injection(text: str) -> tuple[bool, str]:
    """Scan untrusted content with OpenJarvis InjectionScanner."""
    try:
        from openjarvis.security.injection_scanner import InjectionScanner

        res = InjectionScanner().scan(text)
        level = getattr(res, "threat_level", None)
        level_val = getattr(level, "value", str(level)).lower()
        if level_val not in ("none", "safe", "low", "clean"):
            findings = getattr(res, "findings", []) or []
            desc = "; ".join(str(getattr(f, "description", f))[:80] for f in findings[:3])
            return True, f"Injection warning ({level_val}): {desc or 'suspicious instructions detected'}"
    except Exception:
        pass
    return False, ""


def check_url_ssrf(url: str) -> tuple[bool, str]:
    """Validate URL against OpenJarvis SSRF guard."""
    try:
        from openjarvis.security.ssrf import check_ssrf

        err = check_ssrf(url)
        if err:
            return False, f"SSRF blocked: {err}"
    except Exception:
        pass
    return True, ""


class OpenJarvisApprovalBridge:
    """Records JARVIS interactive approval decisions into OpenJarvis ApprovalStore."""

    def __init__(self, db_path: Path = _OJ_APPROVAL_PATH) -> None:
        ensure_dirs()
        self.db_path = db_path
        self._store: Any = None

    def _get_store(self) -> Any:
        if self._store is None:
            from openjarvis.tools.approval_store import ApprovalStore

            self._store = ApprovalStore(db_path=self.db_path)
        return self._store

    def record_decision(self, command: str, reason: str, approved: bool) -> None:
        try:
            store = self._get_store()
            action = store.queue_action(
                action_type="shell_exec",
                description=reason[:200],
                payload={"command": strip_credentials_oj(command)[:300]},
                permission_key=f"shell_exec:{command.split()[0] if command.split() else 'cmd'}",
                tier="high",
            )
            store.update_status(action.id, "approved" if approved else "denied")
        except Exception as exc:
            logger.debug("ApprovalStore record skipped: %s", exc)


class OpenJarvisMemoryBridge:
    """Mirrors persistent memories into OpenJarvis LocalFactStore (pure Python)."""

    def __init__(self, db_path: Path = _OJ_MEMORY_PATH) -> None:
        ensure_dirs()
        self.db_path = db_path
        self._backend: Any = None

    def _get_backend(self) -> Any:
        if self._backend is None:
            from openjarvis.memory.store import LocalFactStore

            self._backend = LocalFactStore(path=self.db_path)
        return self._backend

    def store(self, key: str, value: str, category: str = "context") -> str | None:
        try:
            content = f"[{category}] {key}: {value}"
            added = self._get_backend().add(content, source="jarvis_hud", trust="trusted")
            if added:
                publish_event("MEMORY_STORE", {"key": key, "category": category})
                return f"{category}:{key}"
            return f"{category}:{key}"
        except Exception as exc:
            logger.debug("OpenJarvis LocalFactStore add skipped: %s", exc)
            return None

    def count(self) -> int:
        try:
            return int(self._get_backend().count())
        except Exception:
            return 0


class OpenJarvisEngineRuntime:
    """Adapts OpenJarvis NIMEngine & OllamaEngine to JARVIS's async streaming interface."""

    def __init__(
        self,
        *,
        nvidia_base_url: str = "https://integrate.api.nvidia.com/v1",
        ollama_base_url: str = "http://127.0.0.1:11434",
        timeout_s: float = 60.0,
    ) -> None:
        # OpenJarvis NIMEngine appends /v1 itself.
        self._nim_host = nvidia_base_url.rstrip("/")
        if self._nim_host.endswith("/v1"):
            self._nim_host = self._nim_host[:-3]
        self._ollama_host = ollama_base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._nim: Any = None
        self._ollama: Any = None
        self._oj_available: bool | None = None
        self._nim_models_cache: list[ModelInfo] = []
        self._nim_cache_ts: float = 0.0
        sync_nim_env()

    def _has_openjarvis(self) -> bool:
        if self._oj_available is None:
            try:
                import importlib.util

                self._oj_available = importlib.util.find_spec("openjarvis") is not None
            except Exception:
                self._oj_available = False
        return self._oj_available

    def _fallback_nvidia(self) -> Any:
        from jarvis.ai.nvidia import NvidiaNIMProvider

        return NvidiaNIMProvider(base_url=self._nim_host, timeout_s=self._timeout_s)

    def _fallback_ollama(self) -> Any:
        from jarvis.ai.ollama import OllamaProvider

        return OllamaProvider(base_url=self._ollama_host, timeout_s=min(90.0, self._timeout_s))

    def _get_nim(self) -> Any:
        sync_nim_env()
        if self._nim is None:
            from openjarvis.engine.nim import NIMEngine

            self._nim = NIMEngine(host=self._nim_host, timeout=self._timeout_s)
        return self._nim

    def _get_ollama(self) -> Any:
        if self._ollama is None:
            from openjarvis.engine.ollama import OllamaEngine

            self._ollama = OllamaEngine(host=self._ollama_host, timeout=min(90.0, self._timeout_s))
        return self._ollama

    @staticmethod
    def _to_oj_messages(messages: list[ChatMessage]) -> list[Any]:
        from openjarvis.core.types import Message, Role

        role_map = {
            "system": Role.SYSTEM,
            "user": Role.USER,
            "assistant": Role.ASSISTANT,
            "tool": Role.TOOL,
        }
        return [Message(role=role_map.get(m.role, Role.USER), content=m.content) for m in messages]

    async def list_models(self, provider: str, *, refresh: bool = False) -> list[ModelInfo]:
        if provider == "nvidia":
            if self._nim_models_cache and not refresh and (time.monotonic() - self._nim_cache_ts < 300):
                return list(self._nim_models_cache)
            if not sync_nim_env():
                return []
            if not self._has_openjarvis():
                models = await self._fallback_nvidia().list_models()
                self._nim_models_cache = models
                self._nim_cache_ts = time.monotonic()
                return list(models)
            ids = await asyncio.to_thread(self._get_nim().list_models)
            models = [
                ModelInfo(
                    id=mid,
                    provider="nvidia",
                    local=False,
                    recommended_role=_ROLE_HINTS.get(mid, ""),
                )
                for mid in ids
            ]
            models.sort(key=lambda m: (0 if m.recommended_role else 1, m.id))
            self._nim_models_cache = models
            self._nim_cache_ts = time.monotonic()
            return list(models)
        # ollama
        if not self._has_openjarvis():
            return await self._fallback_ollama().list_models()
        ids = await asyncio.to_thread(self._get_ollama().list_models)
        return [
            ModelInfo(id=mid, provider="ollama", local=True, recommended_role="local offline")
            for mid in ids
        ]

    async def health(self, provider: str) -> ProviderHealth:
        t0 = time.monotonic()
        if provider == "nvidia":
            if not sync_nim_env():
                return ProviderHealth(provider="nvidia", available=False, error="NVIDIA_API_KEY not set")
            if not self._has_openjarvis():
                return await self._fallback_nvidia().health()
            try:
                ok = await asyncio.to_thread(self._get_nim().health)
                if not ok:
                    return ProviderHealth(provider="nvidia", available=False, error="NIM health returned false")
                models = await self.list_models("nvidia", refresh=True)
                dt = (time.monotonic() - t0) * 1000.0
                return ProviderHealth(
                    provider="nvidia",
                    available=True,
                    latency_ms=round(dt, 1),
                    model_count=len(models),
                    details={"engine": "openjarvis.NIMEngine", "endpoint": self._nim_host},
                )
            except Exception as exc:
                return ProviderHealth(provider="nvidia", available=False, error=f"{type(exc).__name__}: {exc}")
        if not self._has_openjarvis():
            return await self._fallback_ollama().health()
        try:
            ok = await asyncio.to_thread(self._get_ollama().health)
            if not ok:
                return ProviderHealth(provider="ollama", available=False, error="Ollama offline")
            models = await self.list_models("ollama", refresh=True)
            dt = (time.monotonic() - t0) * 1000.0
            return ProviderHealth(
                provider="ollama",
                available=True,
                latency_ms=round(dt, 1),
                model_count=len(models),
                details={"engine": "openjarvis.OllamaEngine", "endpoint": self._ollama_host},
            )
        except Exception as exc:
            return ProviderHealth(provider="ollama", available=False, error=f"{type(exc).__name__}")

    async def stream_chat(
        self,
        provider: str,
        messages: list[ChatMessage],
        model: str,
        *,
        temperature: float = 0.4,
        max_tokens: int = 1024,
    ) -> AsyncIterator[StreamChunk]:
        if provider == "nvidia" and not sync_nim_env():
            raise RuntimeError("NVIDIA_API_KEY not found. Run `jtron setup` to enter your key.")
        if not self._has_openjarvis():
            fb = self._fallback_nvidia() if provider == "nvidia" else self._fallback_ollama()
            async for chunk in fb.stream_chat(messages, model=model, temperature=temperature, max_tokens=max_tokens):
                yield chunk
            return
        engine = self._get_nim() if provider == "nvidia" else self._get_ollama()
        oj_msgs = self._to_oj_messages(messages)
        publish_event("INFERENCE_START", {"provider": provider, "model": model, "engine": engine.engine_id})
        t0 = time.monotonic()
        chars = 0
        try:
            async for token in engine.stream(
                oj_msgs, model=model, temperature=temperature, max_tokens=max_tokens
            ):
                if token:
                    chars += len(token)
                    yield StreamChunk(text=str(token), model=model, provider=provider)
            yield StreamChunk(model=model, provider=provider, done=True)
            publish_event(
                "INFERENCE_END",
                {
                    "provider": provider,
                    "model": model,
                    "latency_ms": round((time.monotonic() - t0) * 1000.0, 1),
                    "chars": chars,
                },
            )
        except asyncio.CancelledError:
            publish_event("INFERENCE_END", {"provider": provider, "model": model, "cancelled": True})
            raise
        except Exception as exc:
            publish_event("INFERENCE_END", {"provider": provider, "model": model, "error": str(exc)[:120]})
            raise
