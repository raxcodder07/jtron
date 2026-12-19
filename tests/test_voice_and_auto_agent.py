"""Tests for automatic OpenUltron-style agent execution and enhanced voice listening."""

from __future__ import annotations

import asyncio
import struct
from pathlib import Path

from jarvis.agent.engine import AgentEngine, StepStatus, TaskPlan, TaskStep, needs_agent_execution
from jarvis.ai.router import ModelRouter
from jarvis.config import Settings
from jarvis.security import EmergencyStop
from jarvis.tools.registry import ToolRegistry
from jarvis.voice.pipeline import _normalize_pcm, extract_wake_command, is_hallucination


def test_needs_agent_execution_routing() -> None:
    assert needs_agent_execution("create a portfolio website and run it") is True
    assert needs_agent_execution("open youtube and search lo-fi music") is True
    assert needs_agent_execution("write notes.txt saying hello") is True
    assert needs_agent_execution("check if example.com is working") is True
    assert needs_agent_execution("remember my favorite color is cyan") is True

    assert needs_agent_execution("hi") is False
    assert needs_agent_execution("who are you?") is False
    assert needs_agent_execution("explain how TCP works") is False


def test_enhanced_voice_listening_helpers() -> None:
    # Fuzzy wake-word matching
    ok1, cmd1 = extract_wake_command("Hey JARVIS, open Firefox")
    assert ok1 and cmd1 == "open Firefox"
    ok2, cmd2 = extract_wake_command("Hey Travis check RAM")
    assert ok2 and cmd2 == "check RAM"
    ok3, _ = extract_wake_command("The weather is nice today")
    assert not ok3

    # Hallucination filtering
    assert is_hallucination("Thank you.") is True
    assert is_hallucination("[BLANK_AUDIO]") is True
    assert is_hallucination("open firefox") is False

    # Quiet mic normalization boosts speech without clipping or amplifying silence
    quiet = struct.pack("<10h", 500, -500, 300, -200, 0, 100, -100, 400, -400, 250)
    boosted = struct.unpack("<10h", _normalize_pcm(quiet))
    assert max(abs(s) for s in boosted) > 3000

    silence = struct.pack("<10h", 0, 10, -10, 5, -5, 0, 0, 2, -2, 0)
    assert _normalize_pcm(silence) == silence


def test_agent_executes_write_file_and_calc(tmp_path: Path) -> None:
    engine = AgentEngine(
        ModelRouter(Settings()),
        ToolRegistry(),
        EmergencyStop(),
        workspace_root=str(tmp_path),
    )
    plan = TaskPlan(
        goal="Create note and calculate",
        steps=[
            TaskStep(1, "Write hello file", "write_file", "hello.txt|||Hello JARVIS"),
            TaskStep(2, "Compute math", "calculate", "12 * 30 + 7"),
        ],
    )
    done = asyncio.run(engine.run_plan(plan))
    assert done.status == "done"
    assert done.steps[0].status == StepStatus.DONE
    assert (tmp_path / "hello.txt").read_text(encoding="utf-8") == "Hello JARVIS"
    assert "367" in done.steps[1].result
