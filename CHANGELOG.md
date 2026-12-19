# CHANGELOG

## 2.0.0 — 2026-12-19 (Sketch-Faithful Neural Orb HUD, Unified Backend & 4-Layer Router)
- **Unified Localhost Backend (`src/jarvis/backend.py`):** Single `127.0.0.1:8765` HTTP + **Server-Sent Events (SSE)** backend powering both the Terminal TUI (`jarvis --terminal`) and the Neural Orb Visual HUD (`jarvis --hud`) with zero duplicate AI engine, CSRF/DNS-rebinding guard, CSP security headers, PID lock, real-time state broadcasts (`idle`/`listening`/`thinking`/`speaking`/`executing`/`error`/`offline`), interactive approvals queue, and emergency stop.
- **Sketch-Faithful Neural Orb HUD (`src/jarvis/hud/index.html`):** Zero-build HTML5 Canvas volumetric Neural Orb (concentric orbital rings, particles, glowing core, 7 backend-driven states) inside the exact hand-drawn `TERMINAL JARVIS` layout (upper-left `BRAIN`, upper-right 7-tile `TOOLS`, 3 middle workspace panels, bottom `TYPE / SPEAK` deck with `MIC`/`TTS`/`STOP`, inline `[APPROVE]/[DENY]` cards).
- **OpenUltron Safety Layer (`src/jarvis/safety.py`):** Ported Luhn credit-card scrubber, env-secret & OTP redaction, 3-tier permissions (`SAFE`/`CONTROLLED`/`SENSITIVE`), untrusted-data wrapper, CSRF/DNS-rebinding guard, and SQLite action audit log (`~/.local/state/jarvis/actions.sqlite3`).
- **4-Layer Intelligent Router (`src/jarvis/router.py`):** Confidence-scored routing (`INSTANT` zero-LLM <5 ms → `LOCAL` Ollama → `CLOUD` NVIDIA NIM → `AGENT` autonomous → `CLARIFY` for ambiguous/destructive commands).
- **Personal Productivity (`src/jarvis/tools/productivity.py`):** Local SQLite tasks/todos, notes, and daily briefing summary.
- **Part 15 CLI Alignment (`src/jarvis/cli.py`):** Added `doctor`, `setup`, `models`, `status`, `logs` subcommands plus `--terminal`, `--hud`, `--safe-mode`, and `--stop`. Default `jarvis` launches the unified backend + Neural Orb HUD in app-mode Chromium (auto-falling back to TUI when headless).
- **Tests:** Added `tests/test_unified_jarvis.py` (5/5 passing; 39 tests total).

## 1.8.0 — 2026-12-19 (Mark-XC Holographic HUD: Sparklines & Live Themes)
- Added real-time **`CPU`** & **`RAM`** unicode **`Sparkline`** telemetry meters inside the `TOOLS` banner (hidden automatically on tiny `80x24` terminals).
- Added 3 instant sci-fi HUD themes via **`F6`**, **`[UI]`** button, or **`/theme [jarvis|ultron|matrix]`**: Iron Man electric cyan (`jarvis`), OpenUltron laser crimson (`ultron`), and tactical emerald (`matrix`) — dynamically re-tinting borders, `BrainPanel`, sparklines, and status bar.
- Upgraded borders to chunky sci-fi `heavy`/`tall`/`double` hierarchy for active focus, live output, and maximized workspace panels.

## 1.7.0 — 2026-12-19 (Complete Linux OpenUltron Parity)
- Added persistent recurring scheduler (`src/jarvis/tools/scheduler.py`, `/schedule [every <Nm|Nh> <cmd> | daily <HH:MM> <cmd> | list | del <id>]`).
- Added zero-dependency localhost-only (`127.0.0.1:8765`) JSON API server (`src/jarvis/server_api.py`, `/server [start|stop|status]`) guarded by OpenUltron `phone_link` (`X-JARVIS-Phone` returns `403` for unauthenticated relayed requests).
- Added user-space Ollama daemon controller (`src/jarvis/tools/ollama_ctl.py`, `/ollama [start|stop|status|models]`).
- Added optional OpenRouter `:free` fallback provider (`src/jarvis/ai/openrouter.py`, auto-activates if `OPENROUTER_API_KEY` is set in env/`~/.env`).
- Added `/channels` (bridges OpenJarvis multi-channel CLI) and `/learn` (local task, memory, fact, and tool-usage telemetry summary).

## 1.6.0 — 2026-12-19 (Multilingual Auto-Detection, Phone Link & Mark-LXXXV HUD)
- **Multilingual Auto-Detection (`src/jarvis/tools/lang.py`):** Automatic detection for 20+ languages across typed text (Unicode scripts + Hinglish/European cues) and spoken audio (`faster-whisper` `language=None`), automatically routing TTS to matched natural Edge neural voices (`en-GB-RyanNeural`, `hi-IN-MadhurNeural`, `mr-IN-ManoharNeural`, `ta-IN-ValluvarNeural`, `es`, `fr`, `de`, `ar`, `ja`, `zh`, `ko`, `ru`, etc.) and matching LLM reply language (`/lang [auto|<code>]`).
- **Remaining OpenUltron Features:** Ported `phone_link.py` (`/phone [status|pair|unpair]`), optional zero-scipy metallic resonance FX (`/voice fx [on|off]` via `ffmpeg`), and OpenUltron workflow presets (`/workflow presets`: `morning`, `sys-audit`, `code-review`, `deep-research`).
- **Mark-LXXXV Terminal HUD Redesign:** Obsidian void palette, holographic cyan/emerald active states, `❯` command deck with `[ORB] [MIC] [STOP]` buttons, live `[LANG]` status telemetry, and quick hotkeys (`F1` Tasks, `F2` Chat, `F3` Logs, `F4` Face/Orb, `F5` Mic) while preserving full `80x24` compact non-overlap layout.

## 1.5.0 — 2026-12-19 (Direct OpenUltron Open-Source Code Integration)
- Integrated Apache-2.0 source modules directly from **`codeWithNitish01/OpenUltron`** (`vendor/openultron_ref/`, full attribution in `NOTICE`):
  - `src/jarvis/owner_lock.py` (ported from `src/ultron/owner_lock.py`) — local secret key lock (`~/.config/jarvis/owner.key`, `chmod 0600`) with `/owner [status|lock|unlock]`.
  - Hindi / Hinglish auto-detection (`is_hindi()` from `src/ultron/ultron_voice.py`) routing Hindi/Hinglish speech to `hi-IN-MadhurNeural` and English to deep `-6% / -8Hz` tuned `en-GB-RyanNeural`.
  - Short-utterance `_speech_seconds()` guard and read-aloud `ENROLL_LINES` from `src/ultron/voice_id.py` inside `src/jarvis/voice/voice_id.py`.
  - Real persona prompts (`ultron.md`, `neutral.md`) loaded via `/persona ultron` and `/persona neutral`.

## 1.4.0 — 2026-12-19 (Linux-Native OpenUltron Port)
- **Linux Pilot Mode (`src/jarvis/tools/linux_pilot.py`):** Native Ubuntu Wayland/X11 desktop control via **AT-SPI2** (zero sudo, zero mouse hijack) — list open windows, inspect buttons/inputs by name, click controls, type into non-password fields, and read window text (`/pilot`, natural language, and 5 `AgentEngine` tools). Refuses password/card/OTP fields and gates destructive/purchase clicks with `ApprovalModal`.
- **Offline Voice ID (`src/jarvis/voice/voice_id.py`):** Pure-`numpy` log-spectral speaker fingerprint enrollment & verification stored locally at `~/.local/share/jarvis/voiceprint.npz` (`/voice enroll|verify|lock|forget`) so JARVIS answers only your voice when enabled.
- **Private Local Screen Awareness (`src/jarvis/tools/screen_vision.py`):** `/screen [app]` and `"what's on my screen?"` inspect visible window contents 100% locally via AT-SPI2 (never silently uploading pixels to the cloud).
- **Verified `26/26` pytest tests passing** on Python `3.13.18` (including live AT-SPI2 window listing of `Chromium`, `Nautilus`, `antigravity`, and `ptyxis`).

## 1.3.0 — 2026-12-19 (Full OpenJarvis + OpenUltron Parity Pass)
- Added instant 0.1 s Linux desktop controls (`src/jarvis/tools/desktop.py`): PipeWire `wpctl` volume/mute, MPRIS `gdbus`/`playerctl` media control, `loginctl` screen lock, time/date, AST-safe calculator (zero `eval()`), and `/clip` clipboard helper.
- Added `/avatar [face|orb]` toggling between your sketch Face and a glowing animated Neural Orb inside `BrainPanel`.
- Added `/persona [jarvis|coder|concise|neutral]` persisted in `config.json`.
- Verified **20/20 pytest tests passing** and every `jarvis --doctor` row green (including OpenJarvis Core, `NIMEngine`, `OllamaEngine` online, Playwright Chromium, `edge-tts` + `piper` + `kokoro` + `spd-say`, `faster-whisper`, and `jarvis oj`).

## 1.2.0 — 2026-12-19 (Dedicated Browser, Neural Voice & OpenUltron Upgrades)
- Installed **Playwright Chromium** (`1.66.1`) and added dedicated persistent **`JarvisBrowser`** (`~/.local/share/jarvis/browser_profile`, isolated downloads at `~/Downloads/jarvis`, Pilot-style `/browser links|click|type|read|screenshot|download|show|back|close`, SSRF + injection checks, password/card field refusal).
- Upgraded voice stack to natural British neural **`edge-tts` (`en-GB-RyanNeural`)** → offline **`piper` (`en_GB-alan-medium`, 61 MB)** → optional **`kokoro` (`bm_george`)** → **`spd-say`** fallback, with auto-enabled replies on `[MIC]`/`/voice on` and `/voice wake` (`"Hey JARVIS"`).
- Added OpenUltron-inspired **persistent SQLite reminders** (`/remind`, natural-language `"remind me ..."`, live 15 s checker + `notify-send` + spoken alerts), **weather** (`/weather`), **daily briefing** (`/briefing`), and **OTP/card number scrubbing** before cloud inference.
- Installed user-space **Ollama `v0.40.24`** (`~/.local/opt/ollama`) and pulled **`qwen3.5:0.8b`** (`1.3 GB`, verified live via OpenJarvis `OllamaEngine`: `9.61 s` cold response, routing `LIGHTWEIGHT` tasks locally with cloud fallbacks).

## 1.1.0 — 2026-12-19 (OpenJarvis Core Migration)
- Integrated official **`open-jarvis/OpenJarvis`** (`vendor/OpenJarvis`, Python 3.13.18) as the underlying AI foundation while preserving the previous Python 3.14 venv at `.venv-py314.bak`.
- Added `src/jarvis/oj_bridge.py` delegating cloud/local inference to OpenJarvis `NIMEngine` + `OllamaEngine`, live events to `EventBus`, approvals to `ApprovalStore`, security checks to `CredentialStripper`/`InjectionScanner`/`check_ssrf`, and fact mirroring to pure-Python `LocalFactStore`.
- Kept `NVIDIA_API_KEY` → `NIM_API_KEY` mapping strictly in memory; outbound PostHog analytics verified disabled (`enabled=False`).
- Added global `~/.local/bin/jarvis` (custom HUD default), `jarvis oj <args>`, and `~/.local/bin/openjarvis` wrappers so OpenJarvis's CLI does not shadow the custom sketch dashboard.
- Fixed `80x24` compact layout overlap, added `#stream-live` token preview, reduced startup latency by removing eager ML imports, and enabled on-demand `faster-whisper` (`tiny`, offline) voice STT via `~/.venvs/clip`.

## 1.0.0 — 2026-12-19
- Initial complete release of terminal-native `jarvis` assistant.
- Live-verified NVIDIA NIM cloud integration (33 accessible models) with `nemotron-3-ultra-550b-a55b`, `nemotron-3.5-lightning-30b-a3b`, `qwen/qwen4-35b-a3b`, and `poolside/laguna-xs-2.1`.
- Built Ollama HTTP API client (`/api/tags`, `/api/chat`, `/api/pull`) with graceful offline fallback.
- Designed Iron Man cyan/electric-blue Textual HUD faithfully matching the user's hand-drawn sketch.
- Added security policy engine, interactive `ApprovalModal`, emergency stop, audit logging, and secret redaction.
- Added Linux system/file/dev/browser/research/automation tools, autonomous task engine, SQLite FTS5 memory store, and opt-in voice controller.
- Installed global `jarvis` launcher into `~/.local/bin/jarvis`.
