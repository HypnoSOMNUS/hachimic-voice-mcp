<p align="center">
  <img src="assets/logo.svg" width="96" height="96" alt="hachimic-voice-mcp logo" />
</p>

<h1 align="center">hachimic-voice-mcp</h1>

<p align="center">
  <a href="https://github.com/HypnoSOMNUS/hachimic-voice-mcp/actions/workflows/ci.yml"><img src="https://github.com/HypnoSOMNUS/hachimic-voice-mcp/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/dependencies-Python%203%20stdlib%20only-brightgreen.svg" alt="Zero Dependencies" />
  <img src="https://img.shields.io/badge/agents-Antigravity%20%7C%20Codex%20%7C%20DSH%20%7C%20MCP-blueviolet.svg" alt="Supported Agents" />
</p>

<p align="center">
  <a href="README.md">中文</a> | <b>English</b>
</p>

> Zero-dependency real-time streaming TTS MCP plugin for AI coding agents. Supports **Google Antigravity**, **OpenAI Codex (Desktop App / IDE Extension / CLI)**, **DeepSeek DSH**, and any standard MCP client, routing across local **[HachiMic](https://github.com/Hajimi0721owo/HachiMic)**, OpenAI-compatible streaming APIs, and OS speech. Bundles no model weights or audio assets.

---

## Supported Clients

| Client | Integration | Flag | Managed Paths |
| :--- | :--- | :--- | :--- |
| **Google Antigravity** | Native plugin | `-Targets antigravity` *(default)* | `~/.gemini/config/plugins/hachimic-voice/` |
| **OpenAI Codex (App / IDE / CLI)** | Stdio MCP + rules | `-Targets codex` | `~/.codex/config.toml`, `~/.codex/AGENTS.md` |
| **DeepSeek DSH** | Cordis MCP bundle + rules + skill | `-Targets dsh` | `<runtime>/dsh-bundle/`, `~/.dsh/AGENTS.md`, `~/.dsh/skills/hachimic-voice/` |
| **Claude Code / Cursor / Gemini CLI** | Standard Stdio MCP | See [`clients/generic-mcp.json.example`](clients/generic-mcp.json.example) | Client MCP config |

---

## TTS Backends

| Backend (`TTS_BACKEND`) | Prerequisites | Notes |
| :--- | :--- | :--- |
| **`hachimic`** | Local [HachiMic](https://github.com/Hajimi0721owo/HachiMic) | Offline AI voice cloning with multi-style references; silently skips when stopped |
| **`openai`** | API key or local endpoint | Works with OpenAI (`gpt-4o-mini-tts`), SiliconFlow, Kokoro-FastAPI, Speaches, etc. (`/v1/audio/speech`, `pcm`) |
| **`system`** | None | Windows SAPI5 / macOS `say` / Linux `espeak-ng` |
| **`auto`** | Optional | Fallback chain: `hachimic` → `openai` → `system` (if `TTS_SYSTEM_FALLBACK=1`) |

---

## Highlights

* **Non-blocking Stdio MCP (`hachimic-voice`)**: Exposes `hachimic_speak`, `hachimic_stop`, and `hachimic_status` (~5 ms enqueue, FIFO non-overlapping queue, `interrupt=true`).
* **Real-Time 24 kHz PCM16 Streaming**:
  * **Windows**: native `winmm.dll` with `80 ms` pre-roll silence, `240 ms` tail drain silence, and `2 ms` raised-cosine seam de-clicking.
  * **macOS / Linux**: direct raw PCM pipe via `pw-cat` / `paplay` / `aplay` / `ffplay` (macOS falls back to built-in `afplay`).
* **Tone Styles**: `explain`, `roast`, `gentle`, and `default` map to HachiMic style references or OpenAI `instructions`.
* **Non-Destructive Setup**: Preserves existing `config.toml` comments/tables and uses delimited `<!-- BEGIN hachimic-voice-mcp -->` markers in `AGENTS.md`.

---

## Quick Install

```bash
git clone https://github.com/HypnoSOMNUS/hachimic-voice-mcp.git
cd hachimic-voice-mcp
```

### By Target Client

```powershell
# Windows (PowerShell)
.\scripts\install.ps1 -Targets all                 # Antigravity + Codex + DSH
.\scripts\install.ps1 -Targets codex,dsh           # Codex + DSH only (runtime in ~/.hachimic-voice)
.\scripts\install.ps1                              # Antigravity only (default)
```

```bash
# macOS / Linux
bash scripts/install.sh --targets all
bash scripts/install.sh --targets codex,dsh
bash scripts/install.sh
```

> Standalone installs default to `TTS_BACKEND=auto` + `TTS_SYSTEM_FALLBACK=1`. Passing `-HachiMicDir` / `--voice-home` sets `TTS_BACKEND=hachimic` + `TTS_SYSTEM_FALLBACK=0` so stopping HachiMic stays silent.

### With Local HachiMic

```powershell
# Windows
.\scripts\install.ps1 -Targets all -HachiMicDir "D:\HachiMic" -VoiceHome "D:\HachiMicData" -EnableAutostart
```

```bash
# macOS / Linux
bash scripts/install.sh --targets all --voice-home "$HOME/HachiMicData" --port 8794
```

### With an OpenAI-Compatible TTS Server

```powershell
# Windows (set OPENAI_API_KEY or TTS_OPENAI_API_KEY in your environment for cloud providers)
.\scripts\install.ps1 -Targets all -Backend openai -OpenAiBaseUrl "https://api.openai.com/v1" -OpenAiModel "gpt-4o-mini-tts" -OpenAiVoice "coral"
```

```bash
# macOS / Linux (e.g. local Kokoro-FastAPI)
bash scripts/install.sh --targets all --backend openai --openai-base-url "http://127.0.0.1:8880/v1" --openai-model "kokoro" --openai-voice "af_heart"
```

---

## Client Notes

### OpenAI Codex (Desktop App / IDE Extension / CLI)
* Desktop App, VS Code / Cursor extensions, and CLI all share `~/.codex/config.toml` and `~/.codex/AGENTS.md` (remote cloud-only web sandboxes excluded).
* Pass `-NoAgentsMd` / `--no-agents-md` to install tools without auto-speak rules.
* Manual registration is also supported:
  ```bash
  codex mcp add hachimic-voice --env TTS_BACKEND=auto --env TTS_SYSTEM_FALLBACK=1 -- python3 -u -X utf8 /path/to/scripts/hachimic_mcp.py
  ```

### DeepSeek DSH (Desktop / Web / Headless / TUI)
* Activate the generated `<runtime_dir>/dsh-bundle/` via any of three ways:
  1. **Desktop / Web UI**: **Plugins → Add plugin** → select `<runtime_dir>/dsh-bundle`.
  2. **CLI profile**: `dsh plugin --profile web add "<runtime_dir>/dsh-bundle"` (or pass `-DshProfiles "web,headless"` during install).
  3. **One-shot overlay**: `dsh headless --patch "<runtime_dir>/dsh-bundle/cordis.patch.yml" "..."`.
* **OpenAI API key note**: DSH scrubs `*KEY`/`*TOKEN`/`*SECRET` variables from stdio MCP subprocesses. When installing with `-Backend openai`, `dsh-bundle/cordis.patch.yml` automatically emits `TTS_OPENAI_API_KEY: !!js ...` (or use `${credential:TTS_OPENAI_API_KEY}`).

### Uninstall

```powershell
# Windows
.\scripts\uninstall.ps1 -Targets all
.\scripts\uninstall.ps1 -Targets codex
.\scripts\uninstall.ps1 -Targets dsh
```

```bash
# macOS / Linux
bash scripts/uninstall.sh --targets all
bash scripts/uninstall.sh --targets codex
bash scripts/uninstall.sh --targets dsh
```

---

## Running Tests

```bash
python -m unittest discover -s tests -v
```

## Related

* **[antigravity-external-cli-subagents](https://github.com/HypnoSOMNUS/antigravity-external-cli-subagents)** — Zero-dependency cross-platform Node.js orchestrator for delegating parallel subtasks across local Codex CLI, DSH CLI, and Antigravity subagents.

## License & Credits

* Independent community tool under the [MIT License](LICENSE).
* Local cloning backend integrates with **[Hajimi0721owo/HachiMic](https://github.com/Hajimi0721owo/HachiMic)** (Apache-2.0 for code; bundled voice presets remain under HachiMic's [`presets/LICENSE.md`](https://github.com/Hajimi0721owo/HachiMic/blob/main/presets/LICENSE.md)).
