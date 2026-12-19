"""Headless Textual Pilot tests verifying the HUD layout, slash commands, modals, and resize."""

from __future__ import annotations

import asyncio

from jarvis.config import Settings
from jarvis.ui.app import JarvisApp
from jarvis.ui.avatar import AssistantState
from jarvis.ui.widgets import ApprovalModal, BrainPanel


def test_tui_layout_sketch_and_slash_commands() -> None:
    async def run() -> None:
        app = JarvisApp(settings=Settings(), text_only=True)
        async with app.run_test(size=(130, 38)) as pilot:
            await pilot.pause(0.2)
            # Verify all sketch-faithful sections exist
            assert app.query_one("#outer-frame") is not None
            assert app.query_one("#brain-panel", BrainPanel) is not None
            assert app.query_one("#tools-banner") is not None
            assert len(app.query(".tool-card")) == 7
            assert app.query_one("#tasks-panel") is not None
            assert app.query_one("#assistant-panel") is not None
            assert app.query_one("#activity-panel") is not None
            assert app.query_one("#input-bar") is not None
            assert app.query_one("#status-bar") is not None

            # Verify avatar state switching
            brain = app.query_one("#brain-panel", BrainPanel)
            brain.update_state(state=AssistantState.THINKING, thinking=True)
            assert brain.state == AssistantState.THINKING

            # Verify slash commands work cleanly
            await pilot.press(*list("/system"))
            await pilot.press("enter")
            await pilot.pause(0.2)

            await pilot.press(*list("/tools"))
            await pilot.press("enter")
            await pilot.pause(0.2)

            # Verify compact responsive resize (80x24) has zero overlaps and plenty of output height
            await pilot.resize_terminal(80, 24)
            await pilot.pause(0.2)
            assert app.screen.has_class("compact")
            asst_reg = app.query_one("#assistant-panel").region
            inp_reg = app.query_one("#input-bar").region
            status_reg = app.query_one("#status-bar").region
            assert asst_reg.height >= 10, f"Assistant panel too small at 80x24: {asst_reg}"
            assert asst_reg.bottom <= inp_reg.y, f"Overlap: {asst_reg} vs {inp_reg}"
            assert inp_reg.bottom <= status_reg.y, f"Overlap: {inp_reg} vs {status_reg}"

            # Verify back to wide layout
            await pilot.resize_terminal(130, 38)
            await pilot.pause(0.2)
            assert not app.screen.has_class("compact")

            # Verify ApprovalModal approve/deny via real _request_approval path
            result_holder: list[bool] = []

            async def ask() -> None:
                res = await app._request_approval("sudo apt install jq", "Test approval")
                result_holder.append(res)

            task = asyncio.create_task(ask())
            await pilot.pause(0.2)
            await pilot.press("n")
            await task
            assert result_holder == [False]

    asyncio.run(run())
