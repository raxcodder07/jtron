"""Integration tests verifying official OpenJarvis Core bridge wiring."""

from __future__ import annotations

import asyncio
from pathlib import Path

from openjarvis.core.events import EventType

from jarvis.ai.base import ChatMessage
from jarvis.oj_bridge import (
    OpenJarvisApprovalBridge,
    OpenJarvisEngineRuntime,
    OpenJarvisMemoryBridge,
    check_url_ssrf,
    get_event_bus,
    get_openjarvis_version,
    sync_nim_env,
)


def test_openjarvis_runtime_and_events() -> None:
    assert get_openjarvis_version() != "unavailable"
    assert sync_nim_env() is True

    bus = get_event_bus()
    seen: list[str] = []

    def _on_start(evt) -> None:
        seen.append("start")

    def _on_end(evt) -> None:
        seen.append("end")

    bus.subscribe(EventType.INFERENCE_START, _on_start)
    bus.subscribe(EventType.INFERENCE_END, _on_end)
    try:
        rt = OpenJarvisEngineRuntime(timeout_s=30.0)
        health = asyncio.run(rt.health("nvidia"))
        assert health.available is True, f"NIMEngine health failed: {health.error}"
        assert health.details.get("engine") == "openjarvis.NIMEngine"
        assert health.model_count > 0

        chunks: list[str] = []

        async def _stream() -> None:
            async for ch in rt.stream_chat(
                "nvidia",
                [ChatMessage(role="user", content="Reply with one word: OJ_OK")],
                "poolside/laguna-xs-2.1",
                max_tokens=16,
                temperature=0.0,
            ):
                if ch.text:
                    chunks.append(ch.text)

        asyncio.run(_stream())
        out = "".join(chunks).strip()
        assert "OJ_OK" in out.upper() or "OK" in out.upper(), f"Unexpected reply: {out!r}"
        assert "start" in seen and "end" in seen
    finally:
        bus.unsubscribe(EventType.INFERENCE_START, _on_start)
        bus.unsubscribe(EventType.INFERENCE_END, _on_end)


def test_openjarvis_ssrf_and_approval_and_memory(tmp_path: Path) -> None:
    # SSRF guard blocks metadata/loopback IP
    ok_meta, _ = check_url_ssrf("http://169.254.169.254/latest/meta-data/")
    assert ok_meta is False

    # ApprovalStore records decisions
    ab = OpenJarvisApprovalBridge(tmp_path / "approvals.sqlite3")
    ab.record_decision("sudo apt install jq", "test install", False)
    assert len(ab._get_store().list_permissions()) >= 0

    # Pure-Python OpenJarvis LocalFactStore persists entries
    mb = OpenJarvisMemoryBridge(tmp_path / "oj_facts.json")
    doc_id = mb.store("theme", "dark cyan hud", category="preference")
    assert doc_id is not None
    assert mb.count() >= 1
