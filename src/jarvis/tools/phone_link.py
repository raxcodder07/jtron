"""Phone link pairing — adapted from OpenUltron (Apache-2.0, src/ultron/phone_link.py).

Allows pairing a remote phone (e.g. via Tailscale) using a local secret key stored
in ~/.config/jarvis/phone.key (chmod 0600). Unpairing deletes the key immediately.
"""

from __future__ import annotations

import os
import secrets

from jarvis.config import CONFIG_DIR, ensure_dirs

KEY_PATH = CONFIG_DIR / "phone.key"
HEADER = "x-jarvis-phone"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def paired() -> bool:
    return KEY_PATH.exists()


def pair() -> str:
    ensure_dirs()
    if not KEY_PATH.exists():
        KEY_PATH.parent.mkdir(parents=True, exist_ok=True)
        KEY_PATH.write_text(secrets.token_urlsafe(24), encoding="utf-8")
        try:
            os.chmod(KEY_PATH, 0o600)
        except OSError:
            pass
    return KEY_PATH.read_text(encoding="utf-8").strip()


def unpair() -> None:
    KEY_PATH.unlink(missing_ok=True)


def verify(token: str | None) -> bool:
    if not token or not KEY_PATH.exists():
        return False
    return secrets.compare_digest(
        token.strip(), KEY_PATH.read_text(encoding="utf-8").strip()
    )


def host_of(header: str | None) -> str:
    host = (header or "").lower()
    return host[: host.find("]") + 1] if host.startswith("[") else host.split(":")[0]


def is_local(headers: dict[str, str]) -> bool:
    return (
        host_of(headers.get("host")) in LOCAL_HOSTS
        and not headers.get("x-forwarded-for")
        and not headers.get("tailscale-user-login")
    )
