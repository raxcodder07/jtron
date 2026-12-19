# PROJECT JARVIS

Terminal-native AI personal assistant for Ubuntu Linux, launched globally via `jarvis`.

## Overview
- **Interface:** Native Textual + Rich TUI styled with a dark Iron Man cyan/electric-blue HUD mirroring the hand-drawn reference sketch (`Brain` panel upper-left, wide `TOOLS` panel upper-right, 3 side-by-side workspace panels middle, slim `TYPE / SPEAK` bar bottom, live status bar footer).
- **Intelligence:** Hybrid cloud (`https://integrate.api.nvidia.com/v1` via `NVIDIA_API_KEY`) + local Ollama HTTP API (`http://127.0.0.1:11434`).
- **Target Hardware:** Ubuntu 26.04 LTS, AMD A6-9225 (2C/2T), 6.2 GiB RAM (1.6 GiB free during active desktop session), integrated Radeon graphics — engineered for low memory and CPU overhead.

## Quick Start
```bash
jarvis              # Launch full dashboard from any directory
jarvis --doctor     # Verify hardware, API keys, models, audio, and paths
jarvis --models     # List discovered cloud and local models
jarvis --setup      # Configure routing mode & Ollama endpoint
jarvis --text       # Force text-only mode
jarvis --voice      # Launch with voice mode enabled
jarvis --reset      # Reset settings with confirmation
```
