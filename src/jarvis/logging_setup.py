"""Structured rotating logging with automatic secret redaction."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from jarvis.config import LOG_PATH, ensure_dirs

_SECRET_PATTERNS = [
    re.compile(r"nvapi-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9_\-\.]{10,}", re.IGNORECASE),
    re.compile(r"(api[_-]?key|password|secret|token)\s*[:=]\s*['\"]?[^\s'\"]{6,}", re.IGNORECASE),
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    # OpenUltron-style privacy scrubbing: card numbers and explicit OTP codes
    re.compile(r"\b(?:\d[ -]*?){13,16}\b"),
    re.compile(r"\b(?:otp|verification code|one[- ]time code|pin)(?:\s+is)?[:\s]+(\d{4,8})\b", re.IGNORECASE),
]


def redact_secrets(text: str) -> str:
    """Mask API keys, bearer tokens, and password assignments."""
    result = text
    for pattern in _SECRET_PATTERNS:
        result = pattern.sub("[REDACTED]", result)
    return result


class _RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            record.args = tuple(
                redact_secrets(a) if isinstance(a, str) else a for a in record.args
            )
        return True


def setup_logging(level: int = logging.INFO, log_path: Path = LOG_PATH) -> logging.Logger:
    """Configure JARVIS file logger (no stdout spam to protect TUI)."""
    ensure_dirs()
    logger = logging.getLogger("jarvis")
    if logger.handlers:
        return logger
    logger.setLevel(level)
    handler = RotatingFileHandler(
        log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
    )
    handler.addFilter(_RedactingFilter())
    logger.addHandler(handler)
    logger.propagate = False
    return logger
