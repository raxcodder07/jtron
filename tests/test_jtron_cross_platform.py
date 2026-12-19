"""Cross-platform JTRON tests covering Linux & simulated Windows paths, API key onboarding, and standalone fallback."""

from __future__ import annotations

import getpass
import importlib
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.cli import _prompt_api_key_if_missing, build_parser
from jarvis.config import load_nvidia_api_key, save_api_key
from jarvis.oj_bridge import OpenJarvisEngineRuntime
from jarvis.router import route_request
from jarvis.tools import desktop


def test_save_and_load_api_key_hidden_prompt(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    dest = save_api_key("NVIDIA_API_KEY", "nvapi-fake-test-key-0001", target_file=env_file)
    assert dest == env_file
    assert "NVIDIA_API_KEY=nvapi-fake-test-key-0001" in env_file.read_text(encoding="utf-8")

    # Overwrite cleanly without duplicating the line
    save_api_key("NVIDIA_API_KEY", "nvapi-fake-test-key-0002", target_file=env_file)
    lines = [ln for ln in env_file.read_text(encoding="utf-8").splitlines() if "NVIDIA_API_KEY" in ln]
    assert lines == ["NVIDIA_API_KEY=nvapi-fake-test-key-0002"]

    # Interactive prompt saves via getpass (never echoes key)
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    with (
        patch("jarvis.cli.load_nvidia_api_key", return_value=None),
        patch.object(getpass, "getpass", return_value="nvapi-prompted-fake-key"),
        patch("jarvis.cli.save_api_key", return_value=env_file) as mock_save,
    ):
        assert _prompt_api_key_if_missing(force=True) is True
        mock_save.assert_called_once_with("NVIDIA_API_KEY", "nvapi-prompted-fake-key")

    # CLI prog branded as jtron
    assert build_parser().prog == "jtron"


def test_windows_desktop_paths_simulated() -> None:
    fake_proc = SimpleNamespace(returncode=0, stdout="win-clip-value\r\n", stderr="")
    with patch.object(sys, "platform", "win32"), patch("subprocess.run", return_value=fake_proc) as mock_run:
        ok_lock, msg_lock = desktop.lock_screen()
        assert ok_lock is True and "locked" in msg_lock.lower()
        assert "rundll32.exe" in mock_run.call_args_list[0].args[0][0]

        ok_copy, msg_copy = desktop.clipboard_copy("hello")
        assert ok_copy is True and "Windows" in msg_copy
        assert mock_run.call_args_list[1].args[0] == ["clip"]

        ok_paste, val_paste = desktop.clipboard_paste()
        assert ok_paste is True and val_paste == "win-clip-value"
        assert mock_run.call_args_list[2].args[0][0] == "powershell"


def test_windows_config_and_router_aliases() -> None:
    import jarvis.config as cfg

    # Verify Windows APPDATA/LOCALAPPDATA path computation cleanly
    with patch.object(sys, "platform", "win32"), patch.dict(
        "os.environ", {"APPDATA": "/tmp/fake_roaming", "LOCALAPPDATA": "/tmp/fake_local"}
    ):
        importlib.reload(cfg)
        assert "jtron" in str(cfg.CONFIG_DIR)
        assert "jtron" in str(cfg.DATA_DIR)
    # Restore Linux module state
    importlib.reload(cfg)

    # Cross-platform app aliases route instantly
    for phrase in ("open notepad", "open explorer", "open calculator", "open brave"):
        d = route_request(phrase, execute_instant=False)
        assert d.intent == "open_app"


def test_standalone_oj_bridge_fallback_without_openjarvis() -> None:
    rt = OpenJarvisEngineRuntime()
    rt._oj_available = False
    assert rt._has_openjarvis() is False
    # Ensures fallback providers instantiate cleanly without openjarvis installed
    assert rt._fallback_nvidia() is not None
    assert rt._fallback_ollama() is not None
