#!/usr/bin/env bash
set -euo pipefail

echo "=== JTRON Installer (Linux / macOS) ==="

# Find compatible Python 3.11-3.13
PY=""
for cand in python3.13 python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    VER="$("$cand" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
    MAJ="${VER%%.*}"
    MIN="${VER#*.}"
    if [[ "$MAJ" -eq 3 && "$MIN" -ge 11 && "$MIN" -le 13 ]]; then
      PY="$cand"
      break
    fi
  fi
done

if [[ -z "$PY" ]]; then
  if command -v uv >/dev/null 2>&1; then
    echo "Installing Python 3.13 via uv..."
    uv python install 3.13
    PY="$(uv python find 3.13)"
  else
    echo "ERROR: Python 3.11–3.13 is required. Install Python 3.13 or uv and re-run."
    exit 1
  fi
fi

echo "Using Python: $PY ($("$PY" --version))"
"$PY" -m venv .venv
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/pip install -e . -q

# Optional voice & browser extras
read -r -p "Install optional voice (edge-tts, numpy) and browser (playwright)? [Y/n]: " OPT
OPT="${OPT:-Y}"
if [[ "$OPT" =~ ^[Yy]$ ]]; then
  .venv/bin/pip install -e ".[voice,browser]" -q || true
  .venv/bin/playwright install chromium || true
fi

# Prompt securely for NVIDIA_API_KEY (never echoed or committed!)
ENV_FILE="$HOME/.env"
echo
read -r -s -p "Enter your NVIDIA_API_KEY (hidden; Enter to skip & use offline Ollama): " API_KEY
echo
if [[ -n "$API_KEY" ]]; then
  umask 077
  touch "$ENV_FILE"
  grep -vE '^(export )?NVIDIA_API_KEY=' "$ENV_FILE" > "${ENV_FILE}.tmp" || true
  printf 'NVIDIA_API_KEY=%s\n' "$API_KEY" >> "${ENV_FILE}.tmp"
  mv "${ENV_FILE}.tmp" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  unset API_KEY
  echo "Saved NVIDIA_API_KEY securely to $ENV_FILE (chmod 0600)."
else
  echo "Skipped API key. You can run 'jtron setup' anytime later."
fi

# Global launcher symlinks in ~/.local/bin
mkdir -p "$HOME/.local/bin"
ln -sf "$(pwd)/.venv/bin/jtron" "$HOME/.local/bin/jtron"
ln -sf "$(pwd)/.venv/bin/jarvis" "$HOME/.local/bin/jarvis"
echo "Installed global commands: ~/.local/bin/jtron (and alias: jarvis)"
echo "Ensure ~/.local/bin is in your PATH."

echo
.venv/bin/jtron doctor || true
echo
echo "Done! Launch with: jtron   (or: jtron --terminal)"
