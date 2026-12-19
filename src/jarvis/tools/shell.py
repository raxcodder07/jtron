"""Validated async shell command runner gated by JARVIS security policy."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from jarvis.logging_setup import redact_secrets
from jarvis.security import AuditLogger, PolicyDecision, RiskLevel, classify_command

ApprovalCallback = Callable[[str, str], Awaitable[bool]]


@dataclass(slots=True)
class CommandResult:
    command: str
    allowed: bool
    returncode: int
    stdout: str
    stderr: str
    decision: PolicyDecision


async def run_validated_command(
    command: str,
    *,
    cwd: str | None = None,
    timeout_s: float = 30.0,
    approver: ApprovalCallback | None = None,
    audit: AuditLogger | None = None,
    reason: str = "",
) -> CommandResult:
    """Validate, optionally request user approval, then execute a shell command."""
    decision = classify_command(command)
    audit_log = audit or AuditLogger()

    if decision.level == RiskLevel.BLOCKED:
        audit_log.record("shell", command, "blocked", "denied_by_policy")
        return CommandResult(
            command=command,
            allowed=False,
            returncode=-1,
            stdout="",
            stderr=f"BLOCKED by security policy: {decision.reason}",
            decision=decision,
        )

    if decision.level == RiskLevel.CONFIRM:
        if approver is None:
            audit_log.record("shell", command, "confirm_required", "denied_no_approver")
            return CommandResult(
                command=command,
                allowed=False,
                returncode=-2,
                stdout="",
                stderr=f"Approval required ({decision.reason}), but no interactive approver attached.",
                decision=decision,
            )
        approved = await approver(command, reason or decision.reason)
        if not approved:
            audit_log.record("shell", command, "confirm", "denied_by_user")
            return CommandResult(
                command=command,
                allowed=False,
                returncode=-3,
                stdout="",
                stderr="Denied by user.",
                decision=decision,
            )

    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            audit_log.record("shell", command, decision.level.value, "timeout")
            return CommandResult(
                command=command,
                allowed=True,
                returncode=-9,
                stdout="",
                stderr=f"Command timed out after {timeout_s:.0f}s.",
                decision=decision,
            )
        out = redact_secrets(stdout_b.decode("utf-8", errors="replace"))[:12000]
        err = redact_secrets(stderr_b.decode("utf-8", errors="replace"))[:4000]
        audit_log.record("shell", command, decision.level.value, f"exit_{proc.returncode}")
        return CommandResult(
            command=command,
            allowed=True,
            returncode=proc.returncode or 0,
            stdout=out,
            stderr=err,
            decision=decision,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        audit_log.record("shell", command, decision.level.value, f"error_{type(exc).__name__}")
        return CommandResult(
            command=command,
            allowed=False,
            returncode=-4,
            stdout="",
            stderr=str(exc),
            decision=decision,
        )
