# JTRON

**Cross-platform AI Personal Assistant with a glowing Neural Orb HUD, Terminal TUI, Voice Interaction, and Supervised Autonomy — for Linux & Windows.**

*(Formerly developed under Project JARVIS; `jarvis` remains available as a backward-compatible CLI alias.)*

---

## Features
- **Neural Orb HUD (`jtron` / `jtron --hud`):** Localhost-only (`127.0.0.1:8765`) HTML5 Canvas volumetric orb powered by real-time Server-Sent Events (SSE), 7 backend-driven states (`idle`, `listening`, `thinking`, `speaking`, `executing`, `error`, `offline`), 7 clickable tool tiles, streaming chat, inline `[APPROVE]/[DENY]` cards, tasks/reminders/notes, and an emergency `STOP` button.
- **Terminal TUI (`jtron --terminal`):** Sketch-faithful Textual dashboard (`BRAIN` orb upper-left, `TOOLS` banner upper-right, 3 workspace panels middle, `TYPE / SPEAK` bottom bar).
- **4-Layer Performance-First Router:**
  1. **Layer 1 `INSTANT` (< 5 ms, zero LLM):** time/date, AST-safe math, CPU/RAM/disk/battery, app launching (Brave, Firefox, Chrome, VS Code, VLC, Explorer/Nautilus, Notepad, Calc, etc.), popular sites, file search, web search, weather, clipboard (`wl-copy`/`wl-paste` on Linux, `clip`/`Get-Clipboard` on Windows), tasks/reminders/notes/briefing.
  2. **Layer 2 `LOCAL`:** Optional Ollama (`qwen3.5:0.8b`) offline fallback.
  3. **Layer 3 `CLOUD`:** NVIDIA NIM (`poolside/laguna-xs-2.1`, `qwen/qwen4-35b-a3b`, `nvidia/nemotron-3-ultra-550b-a55b`).
  4. **Layer 4 `AGENT`:** Multi-step autonomous planning & execution with `AgentEngine`.
- **Voice Interaction:** Real microphone STT (`faster-whisper` offline) + strict single-voice deep neural TTS (`edge-tts` `en-GB-RyanNeural`, zero robotic fallback or echo) + live `mic_level` orb reactivity.
- **Security-First:**
  - Never hardcodes or commits API keys (users enter their own `NVIDIA_API_KEY` during install or `jtron setup`, saved in `~/.env` with `chmod 0600` on Linux/macOS or `%USERPROFILE%\.jtron\.env` on Windows).
  - Luhn credit-card scrubber, OTP & env-secret redaction, SQLite action audit log, 3-tier permissions (`SAFE` / `CONTROLLED` / `SENSITIVE`), CSRF + DNS-rebinding guard, CSP headers, and emergency stop.

---

## Install & First-Run API Key Setup

### Linux / macOS
```bash
git clone https://github.com/raxcodder07/jtron.git
cd jtron
chmod +x install.sh
./install.sh
```
The installer creates `.venv`, installs dependencies, **prompts securely (hidden input) for your `NVIDIA_API_KEY`**, installs the global `jtron` command, and runs `jtron doctor`.

### Windows (PowerShell)
```powershell
git clone https://github.com/raxcodder07/jtron.git
cd jtron
powershell -ExecutionPolicy Bypass -File .\install.ps1
```
Prompts securely (`Read-Host -AsSecureString`) for your `NVIDIA_API_KEY`, saves it to `%USERPROFILE%\.jtron\.env`, and runs `jtron doctor`.

*(You can also skip the key during install and run `jtron setup` later, or use offline Ollama.)*

---

## Commands
```bash
jtron            # Launch unified backend + Neural Orb HUD
jtron --terminal # Launch Textual terminal TUI
jtron --safe-mode
jtron doctor     # Run full system & AI diagnostics
jtron setup      # Enter/update NVIDIA_API_KEY and routing mode
jtron models     # List available cloud & local models
jtron status     # Live backend status
jtron logs       # Application & action audit logs
jtron --stop     # Gracefully stop backend
```

## Platform Support Matrix
| Feature | Linux (Ubuntu 22.04–26.04) | Windows 10/11 |
|---|---|---|
| Unified Backend + Neural Orb HUD | Verified | Code-ready (simulated-tested) |
| Terminal TUI | Verified | Code-ready |
| Interactive API-Key Setup | Verified | Code-ready (`install.ps1`) |
| NVIDIA NIM / Ollama Hybrid AI | Verified | Code-ready (standalone fallback included) |
| App Launch / Lock / Clipboard | Verified (`wl-clipboard`, `loginctl`, `gtk-launch`) | Code-ready (`clip`, PowerShell, `rundll32`) |
| AT-SPI2 Pilot | Verified (Wayland/X11) | Linux-only |
| Silent `grim` Screenshots | Blocked on GNOME Wayland (compositor policy) | N/A |

## License & Attribution
Apache-2.0 — see [NOTICE](NOTICE) for upstream attribution (`open-jarvis/OpenJarvis` and `codeWithNitish01/OpenUltron`).
