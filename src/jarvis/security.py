"""Security policy, risk classification, emergency stop, and audit logging."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from jarvis.config import AUDIT_LOG_PATH, ensure_dirs
from jarvis.logging_setup import redact_secrets


class RiskLevel(str, Enum):
    SAFE = "safe"
    CONFIRM = "confirm"
    BLOCKED = "blocked"


@dataclass(slots=True)
class PolicyDecision:
    level: RiskLevel
    reason: str
    category: str = "general"


_BLOCKED_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "Fork bomb detected"),
    (re.compile(r"\brm\s+(-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r)\s+(/|/\*|~|\$HOME)\s*$"), "Destructive root/home deletion"),
    (re.compile(r"\bmkfs(\.[a-z0-9]+)?\b"), "Filesystem formatting is blocked"),
    (re.compile(r"\bdd\b.*\bof=/dev/(sd|nvme|mmcblk|vd)"), "Raw disk overwrite is blocked"),
    (re.compile(r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(sh|bash|zsh)\b"), "Piping remote script directly to shell is blocked"),
    (re.compile(r"\bchmod\s+-R\s+777\s+/(\s|$)"), "Recursive 777 on root is blocked"),
]

_CONFIRM_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"\bsudo\b"), "Privileged command requires approval", "privilege"),
    (re.compile(r"\b(apt|apt-get|dpkg|snap|flatpak|dnf|pacman|brew)\s+(install|remove|purge|upgrade|dist-upgrade)\b"), "Installing or removing system software", "package"),
    (re.compile(r"\b(pip|pip3|uv\s+pip|npm|pnpm|yarn|cargo)\s+(install|uninstall|add|remove)\b"), "Installing or removing project dependencies", "package"),
    (re.compile(r"\brm\s+"), "Deleting files or directories", "destructive"),
    (re.compile(r"\b(mv|cp)\s+.*(/etc|/usr|/boot|/var/lib)"), "Modifying system directories", "system"),
    (re.compile(r"\b(systemctl|service)\s+(start|stop|restart|enable|disable|mask)\b"), "Changing system service state", "system"),
    (re.compile(r"\b(reboot|shutdown|poweroff|halt)\b"), "Power/reboot command", "system"),
    (re.compile(r"\b(kill|killall|pkill)\b"), "Terminating running processes", "process"),
    (re.compile(r"\b(chmod|chown)\b"), "Changing file permissions or ownership", "system"),
    (re.compile(r"\b(ufw|iptables|nft)\b"), "Modifying firewall rules", "network"),
    (re.compile(r"\bcrontab\b"), "Modifying scheduled jobs", "system"),
    (re.compile(r"\bgit\s+(push\s+.*--force|reset\s+--hard|clean\s+-[a-zA-Z]*f)"), "Destructive Git operation", "git"),
    (re.compile(r"(\.ssh|\.gnupg|/etc/shadow|/etc/passwd|/etc/sudoers)"), "Accessing sensitive system or key files", "sensitive"),
]

_SAFE_PREFIXES = (
    "ls", "pwd", "echo", "cat", "head", "tail", "wc", "find", "df", "du", "free",
    "ps", "top -b", "uname", "whoami", "id", "hostname", "uptime", "date", "cal",
    "ip ", "ss ", "ping -c", "dig ", "nslookup ", "grep", "rg ", "which ", "whereis ",
    "git status", "git log", "git diff", "git branch", "python3 --version", "node --version",
    "pytest", "env -u", "lscpu", "lsblk", "lspci", "systemctl status", "systemctl --failed",
    "journalctl -n", "curl -I", "curl -sI",
)


def classify_command(command: str) -> PolicyDecision:
    """Classify a shell command into SAFE, CONFIRM, or BLOCKED."""
    cmd = command.strip()
    if not cmd:
        return PolicyDecision(RiskLevel.BLOCKED, "Empty command", "validation")

    for pattern, reason in _BLOCKED_PATTERNS:
        if pattern.search(cmd):
            return PolicyDecision(RiskLevel.BLOCKED, reason, "blocked")

    for pattern, reason, category in _CONFIRM_PATTERNS:
        if pattern.search(cmd):
            return PolicyDecision(RiskLevel.CONFIRM, reason, category)

    # Chained commands require checking each segment for unknown risk
    has_chain = any(tok in cmd for tok in (";", "&&", "||", "|", ">", ">>", "`", "$("))
    if not has_chain and any(cmd == p.strip() or cmd.startswith(p) for p in _SAFE_PREFIXES):
        return PolicyDecision(RiskLevel.SAFE, "Routine read-only inspection", "readonly")

    return PolicyDecision(
        RiskLevel.CONFIRM,
        "Shell command requires confirmation before execution",
        "shell",
    )


def classify_file_action(action: str, target: Path) -> PolicyDecision:
    """Classify filesystem write/delete operations."""
    resolved = target.expanduser().resolve(strict=False)
    sensitive_roots = (Path("/etc"), Path("/boot"), Path("/usr"), Path("/bin"), Path("/sbin"))
    home = Path.home().resolve()
    sensitive_home = (home / ".ssh", home / ".gnupg", home / ".env")

    if action in ("read", "list", "search", "stat"):
        if any(resolved == s or s in resolved.parents for s in sensitive_home):
            return PolicyDecision(RiskLevel.CONFIRM, f"Reading sensitive file {resolved}", "sensitive")
        return PolicyDecision(RiskLevel.SAFE, "Read-only file operation", "files")

    if any(resolved == s or s in resolved.parents for s in sensitive_roots):
        if action == "delete":
            return PolicyDecision(RiskLevel.BLOCKED, f"Deleting system path {resolved} is blocked", "blocked")
        return PolicyDecision(RiskLevel.CONFIRM, f"Modifying system path {resolved}", "system")

    if any(resolved == s or s in resolved.parents for s in sensitive_home):
        return PolicyDecision(RiskLevel.CONFIRM, f"Modifying sensitive path {resolved}", "sensitive")

    if action == "delete":
        return PolicyDecision(RiskLevel.CONFIRM, f"Deleting {resolved}", "destructive")

    return PolicyDecision(RiskLevel.SAFE, f"Routine file {action}", "files")


class EmergencyStop:
    """Global stop latch to immediately abort active tasks and autonomous loops."""

    def __init__(self) -> None:
        self._tripped = False

    @property
    def tripped(self) -> bool:
        return self._tripped

    def trigger(self) -> None:
        self._tripped = True

    def reset(self) -> None:
        self._tripped = False


class AuditLogger:
    """Append-only JSONL security audit trail (redacts secrets automatically)."""

    def __init__(self, path: Path = AUDIT_LOG_PATH) -> None:
        self.path = path

    def record(self, event: str, detail: str, decision: str, outcome: str) -> None:
        ensure_dirs()
        entry = {
            "ts": round(time.time(), 3),
            "event": event,
            "detail": redact_secrets(detail)[:500],
            "decision": decision,
            "outcome": outcome,
        }
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        except OSError:
            pass
