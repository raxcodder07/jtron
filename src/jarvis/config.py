"""Configuration, paths, and safe credential lookup for JARVIS."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

if sys.platform == "win32":
    _BASE_CFG = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    _BASE_DATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    CONFIG_DIR = _BASE_CFG / "jtron"
    DATA_DIR = _BASE_DATA / "jtron"
    STATE_DIR = _BASE_DATA / "jtron" / "state"
    CACHE_DIR = _BASE_DATA / "jtron" / "cache"
else:
    CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "jarvis"
    DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "jarvis"
    STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "jarvis"
    CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "jarvis"

CONFIG_PATH = CONFIG_DIR / "config.json"
MEMORY_DB_PATH = DATA_DIR / "jarvis_memory.sqlite3"
LOG_PATH = STATE_DIR / "jarvis.log"
AUDIT_LOG_PATH = STATE_DIR / "audit.jsonl"
WORKFLOWS_PATH = DATA_DIR / "workflows.json"


def ensure_dirs() -> None:
    """Ensure all XDG JARVIS directories exist with user-only permissions."""
    for directory in (CONFIG_DIR, DATA_DIR, STATE_DIR, CACHE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass


def _read_dotenv_var(var_name: str, env_file: Path) -> str | None:
    if not env_file.is_file():
        return None
    try:
        for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if not line.startswith(f"{var_name}="):
                continue
            value = line.split("=", 1)[1].strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            return value or None
    except OSError:
        return None
    return None


def load_nvidia_api_key() -> str | None:
    """Load NVIDIA_API_KEY from environment, ~/.jtron/.env, ~/.env, or config dir."""
    env_val = os.environ.get("NVIDIA_API_KEY", "").strip()
    if env_val:
        return env_val
    for candidate in (Path.home() / ".jtron" / ".env", Path.home() / ".env", CONFIG_DIR / ".env"):
        found = _read_dotenv_var("NVIDIA_API_KEY", candidate)
        if found:
            return found
    return None


def save_api_key(var_name: str, value: str, target_file: Path | None = None) -> Path:
    """Atomically store an API key in a protected user-only .env file (never in repo/config.json)."""
    env_path = target_file or (Path.home() / ".jtron" / ".env" if sys.platform == "win32" else Path.home() / ".env")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    replaced = False
    prefix = f"{var_name}="
    if env_path.is_file():
        for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = raw.strip()
            if stripped.startswith((prefix, f"export {prefix}")):
                lines.append(f"{var_name}={value.strip()}")
                replaced = True
            else:
                lines.append(raw)
    if not replaced:
        lines.append(f"{var_name}={value.strip()}")
    content = "\n".join(lines) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=str(env_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if os.name != "nt":
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
        os.replace(tmp_name, env_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return env_path


class Settings(BaseModel):
    """User-configurable JARVIS settings (never stores secrets)."""

    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    ollama_base_url: str = "http://127.0.0.1:11434"

    # Verified live-tested NVIDIA NIM defaults
    reasoning_model: str = "nvidia/nemotron-3-ultra-550b-a55b"
    fast_model: str = "poolside/laguna-xs-2.1"
    coding_model: str = "qwen/qwen4-35b-a3b"
    helper_model: str = "nvidia/nemotron-3.5-lightning-30b-a3b"

    # Lightweight local Ollama default candidate
    ollama_model: str = "qwen3.5:0.8b"

    routing_mode: Literal["hybrid", "cloud", "local"] = "hybrid"
    active_model_override: str | None = None
    request_timeout_s: float = Field(default=60.0, ge=5.0, le=300.0)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_agent_steps: int = Field(default=8, ge=1, le=20)

    # Voice settings (strictly opt-in; mic never active silently)
    voice_enabled: bool = False
    tts_enabled: bool = False
    tts_engine: Literal["auto", "edge", "piper", "kokoro", "spd-say"] = "auto"
    edge_voice: str = "en-GB-RyanNeural"
    voice_fx: bool = False
    language: str = "auto"
    stt_model: str = "tiny"
    wake_word_enabled: bool = False
    voice_id_enabled: bool = False
    voice_id_threshold: float = Field(default=0.72, ge=0.4, le=0.95)
    continuous_voice: bool = False
    vad_model_path: str = str(CACHE_DIR / "silero_vad.onnx")

    # Security / autonomy & persona
    require_approval_for_high_risk: bool = True
    workspace_root: str = str(Path.cwd())
    persona: Literal["jarvis", "ultron", "coder", "concise", "neutral"] = "jarvis"
    avatar_style: Literal["face", "orb"] = "face"
    hud_theme: Literal["jarvis", "ultron", "matrix"] = "jarvis"


def load_settings(path: Path = CONFIG_PATH) -> Settings:
    """Load settings from disk, falling back to safe defaults."""
    ensure_dirs()
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            # Strip any accidental secret fields
            for forbidden in ("nvidia_api_key", "api_key", "password", "token"):
                data.pop(forbidden, None)
            return Settings.model_validate(data)
        except Exception:
            return Settings()
    return Settings()


def save_settings(settings: Settings, path: Path = CONFIG_PATH) -> None:
    """Persist settings safely with 0600 permissions."""
    ensure_dirs()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = settings.model_dump_json(indent=2)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(payload, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def reset_settings(path: Path = CONFIG_PATH) -> Settings:
    """Reset settings back to defaults and write to disk."""
    defaults = Settings()
    save_settings(defaults, path)
    return defaults
