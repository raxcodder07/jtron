# ARCHITECTURE

JARVIS separates the Textual TUI completely from the AI engine, tools, memory, and security policy.

## Package Layout (OpenJarvis-Backed)
- `vendor/OpenJarvis/` — Official **`open-jarvis/OpenJarvis`** core framework (`engine/nim.py`, `engine/ollama.py`, `core/events.py`, `memory/store.py` `LocalFactStore`, `security/`, `tools/approval_store.py`, `cli/`), running on Python **3.13.18**.
- `src/jarvis/oj_bridge.py` — Thin integration layer bridging OpenJarvis `NIMEngine`, `OllamaEngine`, `EventBus`, `CredentialStripper`, `InjectionScanner`, `check_ssrf`, `ApprovalStore`, and `LocalFactStore` into JARVIS's custom HUD (maps `NVIDIA_API_KEY` → `NIM_API_KEY` in-memory; outbound analytics disabled by default).
- `src/jarvis/cli.py` — Global `jarvis` launcher (custom HUD default; `jarvis oj <args>` and `openjarvis <args>` forward to official OpenJarvis CLI).
- `src/jarvis/config.py` — Pydantic `Settings`, XDG paths, and runtime-only `NVIDIA_API_KEY` loader (`env` or `~/.env`).
- `src/jarvis/logging_setup.py` — Rotating file logger with regex secret redaction.
- `src/jarvis/security.py` — `RiskLevel` (`SAFE`, `CONFIRM`, `BLOCKED`), command/file classifiers, `EmergencyStop`, JSONL `AuditLogger`.
- `src/jarvis/ai/` — `base.py` types and `router.py` delegating inference, health, and catalog discovery to `OpenJarvisEngineRuntime`. (`nvidia.py`/`ollama.py` kept temporarily for backward compatibility.)
- `src/jarvis/tools/` — `registry.py` (7 HUD tool statuses), `system.py` (psutil + app launcher), `files.py` (search/read/write/disk/organize), `shell.py` (policy-gated runner), `dev.py` (inspect/scaffold/test/git), `browser.py` (SSRF guard, prompt-injection scan, health probe, DuckDuckGo Instant Answer + Wikipedia API search), `automation.py` (workflows + offloaded NL quick actions).
- `src/jarvis/agent/engine.py` — Autonomous planner/executor with bounded steps, duplicate-failure halt, and emergency stop checks.
- `src/jarvis/memory/store.py` — SQLite (WAL + FTS5) persistent memory mirrored into OpenJarvis `LocalFactStore` (`openjarvis_facts.json`).
- `src/jarvis/voice/pipeline.py` — Zero-idle-RAM opt-in mic (`arecord` + adaptive RMS VAD + on-demand `~/.venvs/clip` `faster-whisper` `tiny` worker) + `spd-say` TTS.
- `src/jarvis/ui/` — Sketch-faithful Textual HUD (`Brain`, `TOOLS`, `REASONING & TASKS` / `ASSISTANT OUTPUT` / `TOOL ACTIVITY`, `TYPE / SPEAK`, `StatusBar`, `ApprovalModal`, `80x24` compact layout, `#stream-live` preview) subscribed to OpenJarvis `EventBus`.

## Data & Control Flow
1. User enters natural language, slash command (`/help`, `/task`, ...), or `!shell` in `TYPE / SPEAK`.
2. Fast local quick actions execute immediately without an LLM call.
3. Complex goals run through `AgentEngine` with live progress pushed to `REASONING & TASKS` and `TOOL ACTIVITY`.
4. All risky shell/file operations pass through `security.py` and suspend awaiting `ApprovalModal`.
