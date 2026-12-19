<div align="center">

<img src="assets/jtron-banner.jpg" alt="JTRON — Personal AI Operating Assistant" width="100%" />

# JTRON

**A fast, local-first, cross-platform AI Personal Operating Assistant with a glowing Neural Orb HUD, Terminal TUI, Voice Interaction, and Supervised Autonomy — for Linux & Windows.**

[![License](https://img.shields.io/badge/License-Apache--2.0-00e5ff?style=for-the-badge)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%E2%80%933.13-2f9bff?style=for-the-badge&logo=python&logoColor=white)](pyproject.toml)
[![Platform](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows-00ff9d?style=for-the-badge)](README.md#platform-support-matrix)
[![Version](https://img.shields.io/badge/Version-2.0.0-00e5ff?style=for-the-badge)](CHANGELOG.md)
[![Tests](https://img.shields.io/badge/Tests-43%20Passing-00ff9d?style=for-the-badge)](TESTING.md)

[Features](#features) · [Visual HUD](#neural-orb-hud) · [Architecture](#architecture) · [Install](#quick-install) · [Commands](#cli-reference) · [Security](#security--privacy) · [License](#license--attribution)

</div>

---

## Features

- **Unified Local Backend (`127.0.0.1:8765`):** Single zero-bloat HTTP + Server-Sent Events (SSE) backend driving both the Visual HUD and Terminal TUI with zero duplicated AI engines.
- **4-Layer Performance-First Execution:** Deterministic local commands execute in milliseconds without calling an LLM, reserving local/cloud models and autonomous agents for complex requests.
- **Hybrid AI Intelligence:** Fast NVIDIA NIM cloud inference (`poolside/laguna-xs-2.1`, `qwen/qwen4-35b-a3b`, `nvidia/nemotron-3-ultra-550b-a55b`) paired with optional local Ollama (`qwen3.5:0.8b`) offline fallback.
- **Voice-First Interaction:** Local microphone capture + offline `faster-whisper` STT + strict single-voice deep neural TTS (`edge-tts` `en-GB-RyanNeural`, zero robotic fallback or double-voice echo) + live audio-reactive orb pulsing.
- **Supervised Computer Control:** App launching, file search, web search, weather, clipboard (`wl-clipboard` on Linux, `clip`/PowerShell on Windows), tasks, reminders, notes, briefings, AT-SPI2 Linux Pilot, and Playwright Chromium automation.
- **Security by Design:** Luhn credit-card scrubber, OTP & env-secret redaction, 3-tier permissions (`SAFE` / `CONTROLLED` / `SENSITIVE`), SQLite action audit log, CSRF & DNS-rebinding guard, CSP headers, and an emergency `STOP` latch.

---

## Neural Orb HUD

<div align="center">
  <img src="assets/jtron-hud.jpg" alt="JTRON Neural Orb HUD Concept Layout" width="96%" />
  <br />
  <sub>Concept showcase of the JTRON HUD layout — upper-left Neural Orb, 7 clickable tool tiles, 3 middle workspace panels, and bottom command deck.</sub>
</div>

<br />

### State-Driven Neural Orb

<div align="center">
  <img src="assets/jtron-orb-states.jpg" alt="JTRON Neural Orb States — IDLE, LISTENING, THINKING, SPEAKING, EXECUTING" width="96%" />
  <br />
  <sub>Live HTML5 Canvas orb states driven by real backend SSE events and microphone amplitude (plus <code>ERROR</code> and <code>OFFLINE</code>).</sub>
</div>

---

## Architecture

```mermaid
flowchart TD
    U["User (Voice / Text / Terminal)"] --> HUD["Neural Orb HUD (jtron --hud)"]
    U --> TUI["Terminal TUI (jtron --terminal)"]
    HUD <-->|"HTTP + SSE (127.0.0.1:8765 · CSRF/CSP)"| BE["Unified JTRON Backend"]
    TUI <-->|"HTTP + SSE (127.0.0.1:8765 · CSRF/CSP)"| BE
    BE --> SEC["Safety Layer (Luhn · Redact · 3-Tier Perms · Audit Log · Stop)"]
    BE --> RT["4-Layer Intelligent Router"]
    RT --> L1["L1 INSTANT (<5 ms · zero LLM: time, math, apps, sys, tasks, clip)"]
    RT --> L2["L2 LOCAL (Ollama qwen3.5:0.8b · offline fallback)"]
    RT --> L3["L3 CLOUD (NVIDIA NIM: laguna-xs / qwen4 / nemotron-3-ultra)"]
    RT --> L4["L4 AGENT (Autonomous Plan & Execute · Browser · AT-SPI2 Pilot)"]
    L1 & L2 & L3 & L4 --> OS["Linux / Windows · SQLite Memory · Voice STT/TTS"]
```

---

## Quick Install

Users supply their **own** `NVIDIA_API_KEY` during install (hidden input — never echoed, logged, or committed).

### Linux / macOS

```bash
git clone https://github.com/raxcodder07/jtron.git
cd jtron
chmod +x install.sh
./install.sh
```

The installer:
1. Finds/installs compatible Python (`3.11–3.13`) and creates `.venv`.
2. Installs `jtron` and optional voice/browser extras.
3. Prompts securely (`read -s`) for your `NVIDIA_API_KEY` and saves it to `~/.env` (`chmod 0600`).
4. Installs global `jtron` (and `jarvis` alias) symlinks and runs `jtron doctor`.

### Windows (PowerShell)

```powershell
git clone https://github.com/raxcodder07/jtron.git
cd jtron
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Prompts securely (`Read-Host -AsSecureString`) for your `NVIDIA_API_KEY`, saves it to `%USERPROFILE%\.jtron\.env`, and runs `jtron doctor`.

> **Tip:** You can press **Enter** to skip the API key during install and run offline with Ollama, or configure your key anytime later with `jtron setup`.

---

## CLI Reference

| Command | Description |
|---|---|
| `jtron` | Launch unified backend + Neural Orb HUD |
| `jtron --hud` | Launch Neural Orb Visual HUD |
| `jtron --terminal` | Launch Textual terminal TUI |
| `jtron --safe-mode` | Disable autonomous coding, browser & automation tools |
| `jtron setup` | Securely enter/update `NVIDIA_API_KEY` and routing mode |
| `jtron doctor` | Run full system, network, AI, voice & browser diagnostics |
| `jtron models` | List available NVIDIA NIM & Ollama models |
| `jtron status` | Show live unified backend telemetry |
| `jtron logs` | Inspect application and SQLite action audit logs |
| `jtron --stop` | Gracefully stop running backend |

*(The legacy `jarvis` CLI alias remains available for backward compatibility.)*

### Interactive Slash Commands
`/help` · `/status` · `/models` · `/tools` · `/agents` · `/memory` · `/tasks` · `/reminders` · `/notes` · `/system` · `/voice [on|off|tts on|tts off]` · `/logs` · `/clear` · `/stop`

---

## Security & Privacy

- **Zero hardcoded credentials:** API keys live strictly in `~/.env` (`chmod 0600` on Linux/macOS) or `%USERPROFILE%\.jtron\.env` (Windows).
- **Automatic egress/log scrubbing:** Redacts API keys, Bearer tokens, OTP codes, and Luhn-valid payment card numbers.
- **Localhost isolation:** Binds strictly to `127.0.0.1` with Host/Origin CSRF checks, DNS-rebinding protection, and strict Content-Security-Policy headers.
- **Supervised autonomy:** Destructive, privileged, or sensitive operations require explicit user `[APPROVE] / [DENY]` confirmation; hardcoded dangerous commands are always blocked.
- **Local voice & memory:** STT (`faster-whisper`), memory (SQLite WAL + FTS5), tasks, notes, reminders, and action logs stay on your machine.

See [SECURITY.md](SECURITY.md) for details.

---

## Platform Support Matrix

| Feature | Linux (Ubuntu 22.04–26.04) | Windows 10/11 |
|---|---|---|
| Unified Backend + Neural Orb HUD | ✅ Verified | 🧪 Simulated-tested |
| Terminal TUI | ✅ Verified | 🧪 Code-ready |
| Hidden API-Key Setup | ✅ Verified (`install.sh`) | 🧪 Code-ready (`install.ps1`) |
| NVIDIA NIM + Ollama Hybrid AI | ✅ Verified | 🧪 Standalone fallback included |
| App Launch / Lock / Clipboard | ✅ Verified (`wl-clipboard`, `loginctl`, `gtk-launch`) | 🧪 Simulated-tested (`clip`, PowerShell, `rundll32`) |
| Voice STT & Single-Voice Deep TTS | ✅ Verified (`arecord`, `faster-whisper`, `edge-tts`) | 🧪 Optional extras |
| AT-SPI2 Pilot Mode | ✅ Wayland/X11 | Linux-only |
| Silent `grim` Screenshots | ⚠️ Blocked by GNOME Wayland policy (uses AT-SPI2) | N/A |

---

## Contributing

Contributions are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request.

## License & Attribution

<img align="left" src="assets/jtron-logo.svg" width="56" alt="JTRON Logo" />

Licensed under the **Apache License, Version 2.0** — see [LICENSE](LICENSE) for full terms.

JTRON integrates and adapts Apache-2.0 components from [open-jarvis/OpenJarvis](https://github.com/open-jarvis/OpenJarvis) and [codeWithNitish01/OpenUltron](https://github.com/codeWithNitish01/OpenUltron). See [NOTICE](NOTICE) for full upstream attribution.
