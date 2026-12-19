# TESTING

Run the full test suite from the project root:

```bash
.venv/bin/python -m pytest -v
```

Test suites:
- `tests/test_ai_and_config.py` — Settings roundtrip/secret stripping, log redaction, task classification, hybrid routing modes, unreachable Ollama graceful failure, and live NVIDIA NIM catalog + streaming chat.
- `tests/test_core_modules.py` — Security risk tiers, approval rejection, file search/read/write/organization, dev project scaffold/inspect/pytest execution, SQLite FTS5 memory + secret redaction, system snapshot, URL validation, workflows, voice controller, quick actions, and agent execution/emergency stop.
- `tests/test_tui.py` — Headless Textual Pilot test verifying all sketch panels, 7 tool cards, animated `Brain` states, slash commands (`/system`, `/tools`), compact responsive resize (`80x24`), and `ApprovalModal` keyboard interaction.
