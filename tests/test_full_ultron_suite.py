"""Tests for full OpenUltron Linux parity: scheduler, localhost API server, Ollama ctl, OpenRouter, /learn."""

from __future__ import annotations

import asyncio
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from jarvis.ai.openrouter import load_openrouter_api_key
from jarvis.config import Settings
from jarvis.server_api import LocalAPIServer
from jarvis.tools import phone_link
from jarvis.tools.ollama_ctl import ollama_running
from jarvis.tools.scheduler import ScheduleStore, parse_schedule_spec
from jarvis.ui.app import JarvisApp


def test_scheduler_parse_and_recurrence(tmp_path: Path) -> None:
    p1 = parse_schedule_spec("every 30m check my system RAM")
    assert p1 == (1800, "check my system RAM")
    p2 = parse_schedule_spec("daily 07:30 morning briefing")
    assert p2 == (86400, "morning briefing")

    st = ScheduleStore(tmp_path / "sched.sqlite3")
    item = st.add("ram_check", 60, "check my system RAM", next_run_ts=time.time() - 2)
    due = st.pop_due()
    assert len(due) == 1 and due[0].id == item.id
    # Recurring task automatically rescheduled into the future
    assert st.list_all()[0].next_run_ts > time.time() + 30
    assert st.delete(item.id)
    st.close()


def test_localhost_api_server_and_phone_guard(tmp_path: Path) -> None:
    orig = phone_link.KEY_PATH
    phone_link.KEY_PATH = tmp_path / "phone.key"
    srv = LocalAPIServer(port=18765, chat_callback=lambda m: f"ECHO:{m}")
    try:
        ok, msg = srv.start()
        assert ok, msg
        # Local health OK
        with urllib.request.urlopen("http://127.0.0.1:18765/health", timeout=3) as r:
            data = json.loads(r.read().decode())
            assert data["ok"] is True

        # Local /chat OK
        req = urllib.request.Request(
            "http://127.0.0.1:18765/chat",
            data=json.dumps({"message": "hi"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=3) as r:
            assert json.loads(r.read().decode())["reply"] == "ECHO:hi"

        # Remote (X-Forwarded-For) blocked with 403 when unpaired / missing key
        bad_req = urllib.request.Request(
            "http://127.0.0.1:18765/health",
            headers={"X-Forwarded-For": "10.0.0.42"},
        )
        try:
            urllib.request.urlopen(bad_req, timeout=3)
            raise AssertionError("Should have raised 403")
        except urllib.error.HTTPError as exc:
            assert exc.code == 403

        # Remote WITH valid phone_link key succeeds
        key = phone_link.pair()
        ok_req = urllib.request.Request(
            "http://127.0.0.1:18765/health",
            headers={"X-Forwarded-For": "10.0.0.42", "X-JARVIS-Phone": key},
        )
        with urllib.request.urlopen(ok_req, timeout=3) as r:
            assert json.loads(r.read().decode())["ok"] is True
    finally:
        srv.stop()
        phone_link.KEY_PATH = orig


def test_ollama_ctl_and_openrouter_optional() -> None:
    assert isinstance(ollama_running("http://127.0.0.1:19998"), bool)
    # Optional OpenRouter key returns str or None cleanly without raising
    val = load_openrouter_api_key()
    assert val is None or isinstance(val, str)


def test_new_ultron_slash_commands() -> None:
    async def run() -> None:
        app = JarvisApp(settings=Settings(), text_only=True)
        async with app.run_test(size=(120, 32)) as pilot:
            await pilot.pause(0.3)
            for cmd in ("/schedule list", "/server status", "/ollama status", "/channels", "/learn"):
                inp = app.query_one("#command-input")
                inp.value = cmd
                await pilot.press("enter")
                await pilot.pause(0.25)
            out = "\n".join(str(l.text) for l in app.query_one("#assistant-log").lines)
            assert "Local API:" in out
            assert "Ollama daemon:" in out
            assert "Multi-channel integrations" in out
            assert "Learning & Usage Summary" in out

    asyncio.run(run())
