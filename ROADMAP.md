# ROADMAP

- [x] **Phase 1:** Hardware inspection, model probing, and architecture design.
- [x] **Phase 2:** Project scaffold, config, redaction, NVIDIA NIM streaming + Ollama HTTP API router.
- [x] **Phase 3:** Sketch-faithful Textual TUI dashboard with animated `Brain` avatar and 7 `TOOLS` cards.
- [x] **Phase 4:** Streaming conversation, command history, Ctrl+C interrupt, and built-in slash commands.
- [x] **Phase 5:** Security policy, approval modal, emergency stop, and Linux computer control.
- [x] **Phase 6:** Autonomous multi-step task execution engine with bounded retries.
- [x] **Phase 7:** Software development workflow (`INSPECT -> PLAN -> IMPLEMENT -> TEST -> DEBUG -> VERIFY`).
- [x] **Phase 8:** Optional voice controller (opt-in mic, `spd-say` TTS, `silero_vad.onnx` detection).
- [x] **Phase 9:** Persistent SQLite (WAL + FTS5) memory store with export and secret redaction.
- [x] **Phase 10:** Web search, HTTP checks, HTML extraction, and untrusted-input guards.
- [x] **Phase 11:** Workflow store, global `jarvis` CLI (`--doctor`, `--models`, `--setup`, `--reset`).
- [x] **Phase 12:** End-to-end validation, headless TUI tests, and documentation.
- [x] **Phase 13 (OpenJarvis Core):** Migrated foundation onto official `open-jarvis/OpenJarvis` (Python 3.13.18) with `NIMEngine`, `OllamaEngine`, `EventBus`, `ApprovalStore`, `LocalFactStore`, security scanners, and `jarvis oj` CLI pass-through.

## Future Enhancements (Optional)
- Build `openjarvis_rust` extension via `maturin` if you want OpenJarvis's native Rust `SQLiteMemory` vector/storage backend.
- Swap `AgentEngine` planner onto OpenJarvis `native_react` / `research_loop` once `openjarvis_rust` / tool schemas are desired.
- Optional Ollama + `qwen3.5:0.8b` install via `jarvis --setup` when extra RAM is free.
- Optional Playwright integration for JS-rendered browser automation.
