# Changelog

All notable changes to **hachimic-voice-mcp** are documented here.

## [0.4.0] - 2026-12-27

### Added
- **Zero-dependency Stdio MCP server** (`scripts/hachimic_mcp.py`) exposing `hachimic_speak`, `hachimic_stop`, and `hachimic_status` with ~5 ms async FIFO queue enqueue, instant interruption (`interrupt=true`), and concise MCP `initialize` `instructions`.
- **Multi-Agent Client Support (`scripts/configure_clients.py`)**: One-click install & non-destructive uninstall via `-Targets` / `--targets` (`antigravity`, `codex`, `dsh`, or `all`):
  - **Google Antigravity**: Native plugin bundle (`plugin.json`, `mcp_config.json`, `rules/AGENTS.md`, `assets/logo.svg`).
  - **OpenAI Codex (Desktop App / IDE Extension / CLI)**: Surgically manages `[mcp_servers.hachimic-voice]` in `~/.codex/config.toml` and delimited auto-speak rules in `~/.codex/AGENTS.md`.
  - **DeepSeek DSH (Desktop / Web / Headless / TUI)**: Generates an official configuration-only Cordis MCP bundle (`dsh-bundle/` targeting `@deepseek-ai/dsh-mcp-client`), installs global instructions in `~/.dsh/AGENTS.md`, and installs a filesystem skill in `~/.dsh/skills/hachimic-voice/SKILL.md`.
  - **Standard MCP Clients**: Ready-to-use templates under `clients/` for Claude Code, Cursor, and Gemini CLI.
- **Multi-Backend TTS Router (`scripts/tts_router.py`)**:
  - **`hachimic`** (`scripts/hachimic_backend.py`): Local offline AI voice cloning with direct `127.0.0.1` streaming, `app == "voice-studio"` identity verification, optional `/api/instance` HMAC validation, multi-style routing (`explain` / `roast` / `gentle` / `default`), and `temporary: true` in-memory synthesis.
  - **`openai`** (`scripts/openai_backend.py`): OpenAI-compatible `/v1/audio/speech` streaming `24 kHz` PCM16 client with tone `instructions` mapping.
  - **`system`** (`scripts/system_backend.py`): Zero-install OS speech (Windows SAPI5 / macOS `say` / Linux `espeak-ng`).
- **Cross-platform streaming audio output (`scripts/audio_out.py`)**: Native Windows `winmm.dll` (`80 ms` pre-roll silence, `240 ms` tail drain silence, `2 ms` raised-cosine seam smoothing) and Unix raw PCM pipe (`pw-cat` / `paplay` / `aplay` / `ffplay`, with macOS `afplay` fallback).
- **Self-contained unit test suite & 3-OS CI**: 11 stdlib `unittest` cases and Windows / macOS / Linux GitHub Actions workflow testing `--targets all` install and uninstall.
