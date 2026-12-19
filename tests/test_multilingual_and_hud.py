"""Tests for multilingual auto-detection, OpenUltron phone link, and Mark-LXXXV HUD hotkeys."""

from __future__ import annotations

import asyncio
from pathlib import Path

from jarvis.config import Settings
from jarvis.tools import phone_link
from jarvis.tools.lang import detect_language, language_instruction, voice_for_language
from jarvis.ui.app import JarvisApp


def test_multilingual_autodetect_and_voices() -> None:
    cases = [
        ("Open Firefox and check RAM", "en", "en-GB-RyanNeural"),
        ("Haan sir batao kya karna hai", "hi", "hi-IN-MadhurNeural"),
        ("नमस्ते आप कैसे हैं", "hi", "hi-IN-MadhurNeural"),
        ("तुम्ही कसे आहात काय आहे", "mr", "mr-IN-ManoharNeural"),
        ("வணக்கம் எப்படி இருக்கிறீர்கள்", "ta", "ta-IN-ValluvarNeural"),
        ("Hola amigo, como estas gracias", "es", "es-ES-AlvaroNeural"),
        ("Bonjour merci beaucoup pour vous", "fr", "fr-FR-HenriNeural"),
        ("Hallo danke, wie ist das bitte", "de", "de-DE-ConradNeural"),
        ("مرحبا كيف حالك", "ar", "ar-SA-HamedNeural"),
        ("こんにちは、元気ですか", "ja", "ja-JP-KeitaNeural"),
        ("你好，请问今天天气怎么样", "zh", "zh-CN-YunxiNeural"),
        ("Привет, как дела", "ru", "ru-RU-DmitryNeural"),
    ]
    for sample, expected_lang, expected_voice in cases:
        got = detect_language(sample)
        assert got == expected_lang, f"Expected {expected_lang} for {sample!r}, got {got}"
        assert voice_for_language(got) == expected_voice

    assert language_instruction("en") == ""
    assert "Hindi" in language_instruction("hi")


def test_openultron_phone_link(tmp_path: Path) -> None:
    orig = phone_link.KEY_PATH
    phone_link.KEY_PATH = tmp_path / "phone.key"
    try:
        assert not phone_link.paired()
        key = phone_link.pair()
        assert phone_link.paired() is True
        assert phone_link.verify(key) is True
        assert phone_link.verify("bad-key") is False
        assert phone_link.is_local({"host": "127.0.0.1:8000"}) is True
        assert phone_link.is_local({"host": "127.0.0.1:8000", "x-forwarded-for": "10.0.0.5"}) is False
        phone_link.unpair()
        assert not phone_link.paired()
    finally:
        phone_link.KEY_PATH = orig


def test_mark_lxxxv_hud_hotkeys_and_commands() -> None:
    async def run() -> None:
        app = JarvisApp(settings=Settings(), text_only=True)
        async with app.run_test(size=(120, 32)) as pilot:
            await pilot.pause(0.3)
            # F2 maximizes Assistant Output, pressing F2 again restores 3 panels
            await pilot.press("f2")
            await pilot.pause(0.15)
            assert app.query_one("#assistant-panel").has_class("maximized")
            assert app.query_one("#tasks-panel").has_class("hidden-panel")
            await pilot.press("f2")
            await pilot.pause(0.15)
            assert not app.query_one("#assistant-panel").has_class("maximized")

            # F4 toggles Face <-> Orb
            before = app.settings.avatar_style
            await pilot.press("f4")
            await pilot.pause(0.15)
            assert app.settings.avatar_style != before

            # /lang, /phone, /voice fx, /workflow presets
            for cmd in ("/lang", "/phone status", "/voice fx", "/workflow presets"):
                inp = app.query_one("#command-input")
                inp.value = cmd
                await pilot.press("enter")
                await pilot.pause(0.2)

            out = "\n".join(str(l.text) for l in app.query_one("#assistant-log").lines)
            assert "Language mode:" in out
            assert "Phone link:" in out
            assert "resonance FX:" in out
            assert "workflow presets" in out

            # Verify live CPU/RAM Sparklines mounted
            assert app.query_one("#cpu-spark") is not None
            assert app.query_one("#ram-spark") is not None

            # F6 cycles jarvis -> ultron -> matrix -> jarvis
            await pilot.press("f6")
            await pilot.pause(0.15)
            assert app.screen.has_class("theme-ultron")
            await pilot.press("f6")
            await pilot.pause(0.15)
            assert app.screen.has_class("theme-matrix")
            await pilot.press("f6")
            await pilot.pause(0.15)
            assert not app.screen.has_class("theme-ultron") and not app.screen.has_class("theme-matrix")

            # Verify 80x24 compact non-overlap still clean
            await pilot.resize_terminal(80, 24)
            await pilot.pause(0.2)
            ra = app.query_one("#assistant-panel").region
            ri = app.query_one("#input-bar").region
            rs = app.query_one("#status-bar").region
            assert ra.height >= 10 and ra.bottom <= ri.y and ri.bottom <= rs.y

    asyncio.run(run())
