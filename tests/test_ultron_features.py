"""Tests for OpenUltron-inspired upgrades: JarvisBrowser, reminders, briefing, OTP/card scrubbing."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from jarvis.logging_setup import redact_secrets
from jarvis.tools.jarvis_browser import JarvisBrowser
from jarvis.tools.reminders import ReminderStore, parse_reminder_text


def test_secret_scrubbing_otp_and_cards() -> None:
    sample = "My OTP is 482910 and card 4111 2222 3333 4444."
    scrubbed = redact_secrets(sample)
    assert "482910" not in scrubbed
    assert "4111 2222 3333 4444" not in scrubbed
    assert "[REDACTED]" in scrubbed


def test_reminders_parse_and_store(tmp_path: Path) -> None:
    now = 1_700_000_000.0
    parsed = parse_reminder_text("in 10m call mom", now=now)
    assert parsed is not None
    assert parsed[0] == "call mom" and abs(parsed[1] - (now + 600)) < 1.0

    parsed2 = parse_reminder_text("dinner at 23:55", now=now)
    assert parsed2 is not None and parsed2[0] == "dinner"

    store = ReminderStore(tmp_path / "rem.sqlite3")
    r = store.add("Stretch", time.time() - 5)
    assert len(store.list_pending()) == 1
    due = store.pop_due()
    assert len(due) == 1 and due[0].id == r.id
    assert len(store.list_pending()) == 0
    r2 = store.add("Check build", time.time() + 3600)
    assert store.delete(r2.id)
    store.close()


def test_desktop_controls_and_orb_avatar() -> None:
    from jarvis.tools.automation import try_quick_action
    from jarvis.tools.desktop import get_time_date, safe_calculate, volume_control
    from jarvis.ui.avatar import AssistantState, render_avatar_frame

    ok, res = safe_calculate("(12 * 30) + 7")
    assert ok and "= 367" in res
    assert "Current time:" in get_time_date()

    ok_v, v_msg = volume_control("status")
    # wpctl returns status or clean message on headless setups
    assert isinstance(ok_v, bool) and isinstance(v_msg, str)

    q_calc = asyncio.run(try_quick_action("what is 12 * 30"))
    assert q_calc.handled and "360" in q_calc.output
    q_time = asyncio.run(try_quick_action("what time is it"))
    assert q_time.handled and "Current time:" in q_time.output

    face_art, _ = render_avatar_frame(AssistantState.IDLE, 0, style="face")
    orb_art, _ = render_avatar_frame(AssistantState.IDLE, 0, style="orb")
    assert face_art != orb_art


def test_jarvis_browser_live_and_security() -> None:
    async def run() -> None:
        jb = JarvisBrowser()
        try:
            # SSRF blocked
            ok_s, _ = await jb.open("http://169.254.169.254/latest/meta-data/")
            assert not ok_s

            ok_open, msg = await jb.open("https://example.com", headless=True)
            assert ok_open, msg
            ok_read, text = await jb.read(max_chars=500)
            assert ok_read and "Example Domain" in text
            ok_el, els = await jb.list_elements(limit=10)
            assert ok_el and "Interactive elements" in els
            # Password field typing refused
            ok_pw, err_pw = await jb.type_text("input[name='password']", "secret123")
            assert not ok_pw and "security policy" in err_pw.lower()
            ok_shot, shot_msg = await jb.screenshot()
            assert ok_shot and "Saved screenshot" in shot_msg
        finally:
            await jb.close()

    asyncio.run(run())
