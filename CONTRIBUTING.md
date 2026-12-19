# Contributing to JTRON

Thank you for contributing to **JTRON**!

## Development Setup
1. Fork and clone the repository:
   ```bash
   git clone https://github.com/raxcodder07/jtron.git
   cd jtron
   ```
2. Run `./install.sh` (Linux/macOS) or `.\install.ps1` (Windows) — skip the API key prompt if running unit tests only.
3. Run the test suite:
   ```bash
   pytest -q
   ```

## Guidelines
- **Never commit secrets:** Keep API keys in `~/.env` (Linux/macOS) or `%USERPROFILE%\.jtron\.env` (Windows).
- **Keep tests passing:** Run `pytest` before opening a pull request.
- **Cross-platform mindset:** Guard Linux-only calls (`loginctl`, `wpctl`, `wl-copy`, `AT-SPI2`) and keep Windows paths working cleanly.
- **Respect attribution:** Preserve Apache-2.0 headers and `NOTICE` credits for upstream components.
