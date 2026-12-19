"""Tests for Linux-native OpenUltron port: AT-SPI2 Pilot, Voice ID, and Screen Awareness."""

from __future__ import annotations

import asyncio
import math
import struct
import wave
from pathlib import Path

from jarvis.tools.linux_pilot import (
    pilot_click,
    pilot_list_elements,
    pilot_list_windows,
    pilot_type,
)
from jarvis.tools.screen_vision import describe_screen_local
from jarvis.voice.voice_id import VoiceIDStore, compute_speaker_embedding


def _write_tone_wav(path: Path, freq_hz: float, dur_s: float = 1.5, sr: int = 16000) -> None:
    n = int(dur_s * sr)
    samples = [
        int(12000 * (0.6 * math.sin(2 * math.pi * freq_hz * i / sr) + 0.4 * math.sin(2 * math.pi * freq_hz * 2.5 * i / sr)))
        for i in range(n)
    ]
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n}h", *samples))


def test_voice_id_offline_embedding_and_verify(tmp_path: Path) -> None:
    w_a1 = tmp_path / "a1.wav"
    w_a2 = tmp_path / "a2.wav"
    w_b = tmp_path / "b.wav"
    _write_tone_wav(w_a1, 180.0)
    _write_tone_wav(w_a2, 182.0)
    _write_tone_wav(w_b, 920.0)

    e1 = compute_speaker_embedding(str(w_a1))
    assert e1 is not None
    store = VoiceIDStore(tmp_path / "vp.npz")
    assert store.save_embedding([e1]) is True
    assert store.enrolled is True

    ok_same, score_same = store.verify_wav(str(w_a2), threshold=0.72)
    ok_diff, score_diff = store.verify_wav(str(w_b), threshold=0.72)
    assert ok_same is True and score_same > 0.85
    assert ok_diff is False and score_diff < score_same
    assert store.forget() is True
    assert store.enrolled is False


def test_linux_pilot_live_atspi_and_guards() -> None:
    ok_w, wins = asyncio.run(pilot_list_windows())
    assert ok_w and "Open Linux Desktop Windows" in wins

    # Sensitive field typing refused
    ok_pw, msg_pw = asyncio.run(pilot_type("Chromium", "password", "secret"))
    assert not ok_pw and "security policy" in msg_pw.lower()

    # Risky click requires approval
    async def deny(cmd: str, reason: str) -> bool:
        return False

    ok_del, msg_del = asyncio.run(pilot_click("Nautilus", "Delete permanently", approver=deny))
    assert not ok_del and "denied" in msg_del.lower()


def test_openultron_integrated_modules(tmp_path: Path) -> None:
    from jarvis import owner_lock
    from jarvis.ui.app import _PERSONA_PROMPTS
    from jarvis.voice.pipeline import is_hindi
    from jarvis.voice.voice_id import ENROLL_LINES

    # OpenUltron owner_lock (isolated path)
    orig_key = owner_lock.KEY_PATH
    owner_lock.KEY_PATH = tmp_path / "owner.key"
    try:
        assert not owner_lock.locked()
        assert owner_lock.allowed("self_dev") is True
        tok = owner_lock.enable()
        assert owner_lock.locked() is True
        assert owner_lock.verify(tok) is True
        assert owner_lock.verify("wrong") is False
        assert owner_lock.allowed("self_dev") is False
        owner_lock.disable()
        assert not owner_lock.locked()
    finally:
        owner_lock.KEY_PATH = orig_key

    # OpenUltron Hindi & Hinglish voice detection
    assert is_hindi("Haan, sir, batao kya karna hai?") is True
    assert is_hindi("नमस्ते सर") is True
    assert is_hindi("Open Firefox and check my system RAM.") is False

    # OpenUltron personas loaded & adapted
    assert "ultron" in _PERSONA_PROMPTS and "British" in _PERSONA_PROMPTS["ultron"]
    assert "neutral" in _PERSONA_PROMPTS
    assert len(ENROLL_LINES) == 3


def test_linux_pilot_elements_and_screen_local() -> None:
    ok_el, els = asyncio.run(pilot_list_elements("gnome-shell", limit=10))
    assert ok_el or "not found" in els.lower()
    desc = asyncio.run(describe_screen_local())
    assert "Desktop Windows" in desc
