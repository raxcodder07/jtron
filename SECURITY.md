# SECURITY

## Principles
- **No hardcoded credentials:** `NVIDIA_API_KEY` is read strictly at runtime from env or `~/.env` and never written to `config.json`, SQLite memory, or logs.
- **Secret redaction:** `redact_secrets()` masks `nvapi-*`, `Bearer *`, `sk-*`, and key/password assignments across logs, audit trails, shell output, and memory.
- **Risk-tiered shell policy:**
  - `BLOCKED`: fork bombs, root `rm -rf`, `mkfs`, raw `/dev/sd*` writes, `curl|bash`, `chmod -R 777 /`.
  - `CONFIRM`: `sudo`, package installs/removals, deletions, service control, process kills, permission changes, firewall/cron, destructive git, sensitive paths (`.ssh`, `.gnupg`, `.env`, `/etc`).
  - `SAFE`: routine read-only commands without shell chaining.
- **Emergency Stop:** `Ctrl+C`, `Esc`, or `[STOP]` sets the global `EmergencyStop` latch, stops TTS, and cancels active async tasks.
- **Untrusted Web Input:** Webpage extraction enforces size caps (200 KB), strips scripts/styles, and tags content as `[UNTRUSTED WEB CONTENT]`.
- **Voice Privacy:** Microphone listening is strictly opt-in and visually indicated (`MIC` active badge + green `Brain` avatar).
