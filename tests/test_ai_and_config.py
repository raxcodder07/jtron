"""Tests for config, secret redaction, Ollama API client, NVIDIA NIM provider, and router."""

from __future__ import annotations

import asyncio
from pathlib import Path

from jarvis.ai.base import ChatMessage, TaskKind
from jarvis.ai.nvidia import NvidiaNIMProvider
from jarvis.ai.ollama import OllamaProvider
from jarvis.ai.router import ModelRouter, classify_task
from jarvis.config import Settings, load_settings, reset_settings, save_settings
from jarvis.logging_setup import redact_secrets


def test_settings_roundtrip_and_strips_secrets(tmp_path: Path) -> None:
    cfg = tmp_path / "config.json"
    s = Settings(routing_mode="cloud", coding_model="qwen/qwen4-35b-a3b")
    save_settings(s, cfg)
    loaded = load_settings(cfg)
    assert loaded.routing_mode == "cloud"
    assert loaded.coding_model == "qwen/qwen4-35b-a3b"

    # Inject forbidden secret key and ensure it's stripped on load
    cfg.write_text('{"nvidia_api_key": "nvapi-should-strip", "routing_mode": "hybrid"}', encoding="utf-8")
    loaded2 = load_settings(cfg)
    assert not hasattr(loaded2, "nvidia_api_key")
    assert loaded2.routing_mode == "hybrid"

    reset_settings(cfg)
    assert load_settings(cfg).routing_mode == "hybrid"


def test_secret_redaction() -> None:
    sample = "Authorization: Bearer abcdef1234567890 api_key=nvapi-1234567890abcdef"
    redacted = redact_secrets(sample)
    assert "abcdef1234567890" not in redacted
    assert "nvapi-1234567890abcdef" not in redacted
    assert "[REDACTED]" in redacted


def test_task_classifier() -> None:
    assert classify_task("Write a Python pytest suite and fix bug") == TaskKind.CODING
    assert classify_task("Design and analyze a microservices strategy") == TaskKind.REASONING
    assert classify_task("hi") == TaskKind.LIGHTWEIGHT
    assert classify_task("Tell me a calm story about space exploration and stars tonight") == TaskKind.CHAT


def test_router_candidates_modes() -> None:
    s = Settings(routing_mode="hybrid")
    router = ModelRouter(s)
    coding_chain = router.candidates_for(TaskKind.CODING)
    assert coding_chain[0] == ("nvidia", s.coding_model)

    s.routing_mode = "local"
    assert router.candidates_for(TaskKind.CHAT) == [("ollama", s.ollama_model)]

    s.routing_mode = "hybrid"
    s.active_model_override = "ollama:qwen3.5:0.8b"
    assert router.candidates_for(TaskKind.CODING)[0] == ("ollama", "qwen3.5:0.8b")


def test_ollama_unreachable_health_graceful() -> None:
    provider = OllamaProvider(base_url="http://127.0.0.1:19999")
    health = asyncio.run(provider.health())
    assert health.available is False
    assert health.provider == "ollama"


def test_nvidia_live_catalog_and_stream() -> None:
    provider = NvidiaNIMProvider()
    health = asyncio.run(provider.health())
    assert health.available is True, f"NVIDIA health failed: {health.error}"
    assert health.model_count > 0

    reply = asyncio.run(
        provider.chat(
            [ChatMessage(role="user", content="Reply with the single word READY")],
            "poolside/laguna-xs-2.1",
            max_tokens=16,
            temperature=0.0,
        )
    )
    assert "READY" in reply.upper()
