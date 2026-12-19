"""User-space Ollama daemon control helper (/ollama start|stop|status|models)."""

from __future__ import annotations

import shutil
import subprocess
import time

import httpx


def ollama_running(base_url: str = "http://127.0.0.1:11434") -> bool:
    try:
        r = httpx.get(f"{base_url.rstrip('/')}/api/tags", timeout=1.5)
        return r.status_code == 200
    except Exception:
        return False


def ollama_models(base_url: str = "http://127.0.0.1:11434") -> list[str]:
    try:
        r = httpx.get(f"{base_url.rstrip('/')}/api/tags", timeout=2.0)
        if r.status_code != 200:
            return []
        return [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]
    except Exception:
        return []


def start_ollama(base_url: str = "http://127.0.0.1:11434") -> tuple[bool, str]:
    if ollama_running(base_url):
        models = ollama_models(base_url)
        return True, f"Ollama already running ({', '.join(models) or 'no models'})."
    binary = shutil.which("ollama")
    if not binary:
        return False, "Ollama binary not found in PATH."
    try:
        subprocess.Popen(
            [binary, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(12):
            time.sleep(0.4)
            if ollama_running(base_url):
                models = ollama_models(base_url)
                return True, f"Ollama started ({', '.join(models) or 'no models'})."
        return False, "Ollama process started but API did not respond in time."
    except Exception as exc:
        return False, f"Failed to start Ollama: {exc}"


def stop_ollama() -> tuple[bool, str]:
    try:
        r = subprocess.run(["pkill", "-TERM", "-x", "ollama"], capture_output=True, text=True, timeout=4)
        return (r.returncode == 0), ("Ollama stopped." if r.returncode == 0 else "Ollama was not running.")
    except Exception as exc:
        return False, f"Stop failed: {exc}"
