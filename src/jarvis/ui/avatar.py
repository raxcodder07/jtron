"""Animated ASCII/Unicode Brain avatar mirroring the user's reference sketch."""

from __future__ import annotations

from enum import Enum


class AssistantState(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    EXECUTING = "EXECUTING"
    ERROR = "ERROR"


# Each state has a compact list of 5-line frames matching the sketch's
# two oval eyes + curved smile inside the Brain box.
_FRAMES: dict[AssistantState, list[tuple[str, str]]] = {
    AssistantState.IDLE: [
        (
            "  ╭──╮    ╭──╮  \n"
            "  │◉ │    │◉ │  \n"
            "  ╰──╯    ╰──╯  \n"
            "   ╲________╱   \n"
            "    ╰──────╯    ",
            "#38e8ff",
        ),
        (
            "  ╭──╮    ╭──╮  \n"
            "  │◉ │    │◉ │  \n"
            "  ╰──╯    ╰──╯  \n"
            "   ╲________╱   \n"
            "    ╰──────╯    ",
            "#22d3ee",
        ),
        (
            "  ────    ────  \n"
            "  ─  ─    ─  ─  \n"
            "                \n"
            "   ╲________╱   \n"
            "    ╰──────╯    ",
            "#38e8ff",
        ),
    ],
    AssistantState.LISTENING: [
        (
            "  ╭──╮    ╭──╮  \n"
            "  │● │    │● │  \n"
            "  ╰──╯    ╰──╯  \n"
            "  ((  ╰──╯  ))  \n"
            "   ·  MIC ON ·  ",
            "#4ade80",
        ),
        (
            "  ╭──╮    ╭──╮  \n"
            "  │◎ │    │◎ │  \n"
            "  ╰──╯    ╰──╯  \n"
            " ( (  ╰──╯  ) ) \n"
            "   •  MIC ON •  ",
            "#22c55e",
        ),
    ],
    AssistantState.THINKING: [
        (
            "  ╭──╮    ╭──╮  \n"
            "  │ ◉│    │ ◉│  \n"
            "  ╰──╯    ╰──╯  \n"
            "    ╲ ·· ──╱    \n"
            "     ◐ ◑ ◒ ◓    ",
            "#60a5fa",
        ),
        (
            "  ╭──╮    ╭──╮  \n"
            "  │◉ │    │◉ │  \n"
            "  ╰──╯    ╰──╯  \n"
            "    ╲── ·· ╱    \n"
            "     ◑ ◒ ◓ ◐    ",
            "#38bdf8",
        ),
        (
            "  ╭──╮    ╭──╮  \n"
            "  │◌ │    │◌ │  \n"
            "  ╰──╯    ╰──╯  \n"
            "    ╲· · · ╱    \n"
            "     ◒ ◓ ◐ ◑    ",
            "#93c5fd",
        ),
    ],
    AssistantState.SPEAKING: [
        (
            "  ╭──╮    ╭──╮  \n"
            "  │◉ │    │◉ │  \n"
            "  ╰──╯    ╰──╯  \n"
            "   ╲▄▄████▄▄╱   \n"
            "   ▁▃▅▇▅▃▁▃▅    ",
            "#22d3ee",
        ),
        (
            "  ╭──╮    ╭──╮  \n"
            "  │◈ │    │◈ │  \n"
            "  ╰──╯    ╰──╯  \n"
            "   ╲──▀▀▀▀──╱   \n"
            "   ▃▅▂▆▃▅▇▂▁    ",
            "#67e8f9",
        ),
    ],
    AssistantState.EXECUTING: [
        (
            "  ┏━━┓    ┏━━┓  \n"
            "  ┃◈ ┃    ┃◈ ┃  \n"
            "  ┗━━┛    ┗━━┛  \n"
            "   ╲════════╱   \n"
            "   [▓▓░░░░░░]   ",
            "#00f5d4",
        ),
        (
            "  ┏━━┓    ┏━━┓  \n"
            "  ┃◆ ┃    ┃◆ ┃  \n"
            "  ┗━━┛    ┗━━┛  \n"
            "   ╲════════╱   \n"
            "   [░░▓▓▓░░░]   ",
            "#38e8ff",
        ),
        (
            "  ┏━━┓    ┏━━┓  \n"
            "  ┃◈ ┃    ┃◈ ┃  \n"
            "  ┗━━┛    ┗━━┛  \n"
            "   ╲════════╱   \n"
            "   [░░░░░▓▓▓]   ",
            "#4ade80",
        ),
    ],
    AssistantState.ERROR: [
        (
            "  ╭──╮    ╭──╮  \n"
            "  │╳ │    │╳ │  \n"
            "  ╰──╯    ╰──╯  \n"
            "    ╭──────╮    \n"
            "   ! ALERT  !   ",
            "#f87171",
        ),
        (
            "  ╭──╮    ╭──╮  \n"
            "  │! │    │! │  \n"
            "  ╰──╯    ╰──╯  \n"
            "    ╭──────╮    \n"
            "   · RETRY  ·   ",
            "#fb923c",
        ),
    ],
}


_ORB_FRAMES: dict[AssistantState, list[tuple[str, str]]] = {
    AssistantState.IDLE: [
        ("     ╭─···─╮    \n    │ ╭───╮ │   \n    │ │ ◎ │ │   \n    │ ╰───╯ │   \n     ╰─···─╯    ", "#22d3ee"),
        ("     ╭─•─•─╮    \n    │ ╭───╮ │   \n    │ │ ◉ │ │   \n    │ ╰───╯ │   \n     ╰─•─•─╯    ", "#38bdf8"),
    ],
    AssistantState.LISTENING: [
        ("    (( ╭─╮ ))   \n   ( ( │●│ ) )  \n  ( (  │◎│  ) ) \n   ( ( │●│ ) )  \n    (( ╰─╯ ))   ", "#4ade80"),
        ("     ( ╭─╮ )    \n    (( │◎│ ))   \n   ((( │●│ )))  \n    (( │◎│ ))   \n     ( ╰─╯ )    ", "#22c55e"),
    ],
    AssistantState.THINKING: [
        ("     ╭─◐─◑─╮    \n    │  ◌ ◉  │   \n    │ · ◈ · │   \n    │  ◉ ◌  │   \n     ╰─◒─◓─╯    ", "#60a5fa"),
        ("     ╭─◑─◒─╮    \n    │  ◉ ◌  │   \n    │  ·◆·  │   \n    │  ◌ ◉  │   \n     ╰─◓─◐─╯    ", "#93c5fd"),
    ],
    AssistantState.SPEAKING: [
        ("    ▁ ╭───╮ ▁   \n   ▃ │ ▅▇▅ │ ▃  \n   ▇ │ ▇█▇ │ ▇  \n   ▃ │ ▅▇▅ │ ▃  \n    ▁ ╰───╯ ▁   ", "#67e8f9"),
        ("    ▂ ╭───╮ ▂   \n   ▅ │ ▃█▃ │ ▅  \n   ▄ │ █▆█ │ ▄  \n   ▅ │ ▃█▃ │ ▅  \n    ▂ ╰───╯ ▂   ", "#22d3ee"),
    ],
    AssistantState.EXECUTING: [
        ("     ┏━▓▓▓━┓    \n    ┃ ╭◈◆◈╮ ┃   \n    ┃ │▓▓▓│ ┃   \n    ┃ ╰◈◆◈╯ ┃   \n     ┗━░░░━┛    ", "#00f5d4"),
        ("     ┏━░░░━┓    \n    ┃ ╭◆◈◆╮ ┃   \n    ┃ │░░░│ ┃   \n    ┃ ╰◆◈◆╯ ┃   \n     ┗━▓▓▓━┛    ", "#4ade80"),
    ],
    AssistantState.ERROR: [
        ("     ╭─!─!─╮    \n    │ ╭───╮ │   \n    │ │ ╳ │ │   \n    │ ╰───╯ │   \n     ╰─!─!─╯    ", "#f87171"),
    ],
}


def render_avatar_frame(state: AssistantState, tick: int, *, style: str = "face") -> tuple[str, str]:
    table = _ORB_FRAMES if style == "orb" else _FRAMES
    frames = table.get(state, table[AssistantState.IDLE])
    return frames[tick % len(frames)]
