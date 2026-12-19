"""Owner lock — adapted from OpenUltron (Apache-2.0, github.com/codeWithNitish01/OpenUltron).

Stores a local secret in ~/.config/jarvis/owner.key (chmod 0600, never committed).
When enabled, owner-only operations (self-modification, restart, reset) require it.
"""

from __future__ import annotations

import os
import secrets
from contextvars import ContextVar

from jarvis.config import CONFIG_DIR, ensure_dirs

KEY_PATH = CONFIG_DIR / "owner.key"
OWNER_ONLY = {"self_dev", "restart", "reset_config"}
owner_ok: ContextVar[bool] = ContextVar("owner_ok", default=False)


def locked() -> bool:
    return KEY_PATH.exists()


def enable() -> str:
    """Turn the owner lock on (idempotent) and return the generated key."""
    ensure_dirs()
    if not KEY_PATH.exists():
        KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
        KEY_PATH.write_text(secrets.token_hex(32), encoding="utf-8")
        try:
            os.chmod(KEY_PATH, 0o600)
        except OSError:
            pass
    return KEY_PATH.read_text(encoding="utf-8").strip()


def disable() -> None:
    KEY_PATH.unlink(missing_ok=True)


def verify(token: str | None) -> bool:
    if not token or not KEY_PATH.exists():
        return False
    return secrets.compare_digest(
        token.strip(), KEY_PATH.read_text(encoding="utf-8").strip()
    )


def allowed(action_name: str) -> bool:
    return action_name not in OWNER_ONLY or not locked() or owner_ok.get()
