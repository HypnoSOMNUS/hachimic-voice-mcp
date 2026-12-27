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
  <b>中文</b> | <a href="README_EN.md">English</a>
</p>

> 零第三方依赖的 AI Agent 实时流式语音播报 MCP 插件。支持 **Google Antigravity**、**OpenAI Codex（Desktop App / IDE 插件 / CLI）**、**DeepSeek DSH** 及任意标准 MCP 客户端；内置本地 **[HachiMic](https://github.com/Hajimi0721owo/HachiMic)**、OpenAI 兼容流式接口与系统语音三后端路由。不包含任何模型权重或音频素材。

---

## 支持的客户端

| 客户端 | 接入方式 | 安装参数 | 配置位置 |
| :--- | :--- | :--- | :--- |
| **Google Antigravity** | 原生插件 | `-Targets antigravity`（默认） | `~/.gemini/config/plugins/hachimic-voice/` |
| **OpenAI Codex（App / IDE / CLI）** | Stdio MCP + 规则 | `-Targets codex` | `~/.codex/config.toml`、`~/.codex/AGENTS.md` |
| **DeepSeek DSH** | Cordis MCP Bundle + 规则 + Skill | `-Targets dsh` | `<runtime>/dsh-bundle/`、`~/.dsh/AGENTS.md`、`~/.dsh/skills/hachimic-voice/` |
| **Claude Code / Cursor / Gemini CLI** | 标准 Stdio MCP | 参考 [`clients/generic-mcp.json.example`](clients/generic-mcp.json.example) | 各客户端 MCP 配置文件 |

---

## TTS 后端

| 后端 (`TTS_BACKEND`) | 前置依赖 | 说明 |
| :--- | :--- | :--- |
| **`hachimic`** | 本地 [HachiMic](https://github.com/Hajimi0721owo/HachiMic) | 离线 AI 语音克隆，支持多语气参考音与自定义音色；停掉服务即静默跳过 |
| **`openai`** | API Key 或自建服务 | 兼容 OpenAI（`gpt-4o-mini-tts`）、硅基流动、Kokoro-FastAPI、Speaches 等 `/v1/audio/speech` 流式 `pcm` 接口 |
| **`system`** | 无 | 直接调用 Windows SAPI5 / macOS `say` / Linux `espeak-ng` |
| **`auto`** | 可选 | 依次回退：`hachimic` → `openai` → `system`（需 `TTS_SYSTEM_FALLBACK=1`） |

---

## 核心特性

* **非阻塞 Stdio MCP（`hachimic-voice`）**：提供 `hachimic_speak`、`hachimic_stop`、`hachimic_status`，调用约 5 ms 返回；内置 FIFO 队列防叠音，支持 `interrupt=true` 即时打断。
* **24 kHz PCM16 实时流式输出**：
  * **Windows**：原生 `winmm.dll`，内置 `80 ms` 起播缓冲、`240 ms` 尾垫防掐音与 `2 ms` 余弦接缝平滑；
  * **macOS / Linux**：直连 `pw-cat` / `paplay` / `aplay` / `ffplay` 管道播放（macOS 无上述工具时回退内置 `afplay`）。
* **多语气切换**：`explain`、`roast`、`gentle`、`default` 自动映射 HachiMic 多参考音或 OpenAI `instructions`。
* **无损安装与卸载**：编辑 `config.toml` 保留已有配置与注释；写入 `AGENTS.md` 使用 `<!-- BEGIN hachimic-voice-mcp -->` 标记区块，卸载只清理本插件条目。

## 架构

```mermaid
flowchart LR
    AGY["Google Antigravity"] -->|"Stdio MCP"| MCP["hachimic_mcp.py<br/>FIFO 队列 & 语气路由"]
    CDX["OpenAI Codex<br/>App / IDE / CLI"] -->|"Stdio MCP"| MCP
    DSH["DeepSeek DSH"] -->|"dsh-mcp-client"| MCP
    OTH["Claude Code / Cursor / ..."] -->|"Stdio MCP"| MCP
    MCP --> RT["tts_router.py"]
    RT -->|"Loopback HTTP Stream"| HM["HachiMic<br/>127.0.0.1:8794"]
    RT -->|"HTTP/S PCM Stream"| OAI["OpenAI 兼容 API<br/>/v1/audio/speech"]
    RT -->|"OS Speech"| SYS["Win SAPI / say / espeak"]
    HM -->|"24kHz PCM16"| OUT["audio_out.py"]
    OAI -->|"24kHz PCM16"| OUT
    OUT --> SPK["音频输出"]
    SYS --> SPK
```

---

## 快速安装

```bash
git clone https://github.com/HypnoSOMNUS/hachimic-voice-mcp.git
cd hachimic-voice-mcp
```

### 按目标客户端安装

```powershell
# Windows (PowerShell)
.\scripts\install.ps1 -Targets all                 # Antigravity + Codex + DSH
.\scripts\install.ps1 -Targets codex,dsh           # 仅 Codex 与 DSH（独立目录 ~/.hachimic-voice）
.\scripts\install.ps1                              # 默认仅 Antigravity
```

```bash
# macOS / Linux
bash scripts/install.sh --targets all
bash scripts/install.sh --targets codex,dsh
bash scripts/install.sh
```

> 独立安装默认启用 `TTS_BACKEND=auto` + `TTS_SYSTEM_FALLBACK=1`；传入 `-HachiMicDir` / `--voice-home` 时默认设为 `TTS_BACKEND=hachimic` + `TTS_SYSTEM_FALLBACK=0`（停掉 HachiMic 即静默，不会切系统音）。

### 搭配本地 HachiMic

```powershell
# Windows
.\scripts\install.ps1 -Targets all -HachiMicDir "D:\HachiMic" -VoiceHome "D:\HachiMicData" -EnableAutostart
```

```bash
# macOS / Linux
bash scripts/install.sh --targets all --voice-home "$HOME/HachiMicData" --port 8794
```

### 搭配 OpenAI 兼容接口

```powershell
# Windows（云端 API Key 通过环境变量 OPENAI_API_KEY / TTS_OPENAI_API_KEY 提供）
.\scripts\install.ps1 -Targets all -Backend openai -OpenAiBaseUrl "https://api.openai.com/v1" -OpenAiModel "gpt-4o-mini-tts" -OpenAiVoice "coral"
```

```bash
# macOS / Linux（例：本机 Kokoro-FastAPI）
bash scripts/install.sh --targets all --backend openai --openai-base-url "http://127.0.0.1:8880/v1" --openai-model "kokoro" --openai-voice "zf_xiaobei"
```

---

## 客户端说明

### OpenAI Codex（Desktop App / IDE 插件 / CLI）
* 桌面 App、VS Code / Cursor 插件与 CLI 共用 `~/.codex/config.toml` 和 `~/.codex/AGENTS.md`，安装一次全端生效（纯网页云端容器除外）。
* 只需 MCP 工具、不需要自动播报规则时，安装时加上 `-NoAgentsMd` / `--no-agents-md`。
* 也可用原生命令手动添加：
  ```bash
  codex mcp add hachimic-voice --env TTS_BACKEND=auto --env TTS_SYSTEM_FALLBACK=1 -- python3 -u -X utf8 /path/to/scripts/hachimic_mcp.py
  ```

### DeepSeek DSH（Desktop / Web / Headless / TUI）
* 安装脚本会生成官方配置型 Bundle `<runtime_dir>/dsh-bundle/`，任选以下一种方式加载：
  1. **Desktop / Web UI**：打开 **Plugins → Add plugin**，选择 `<runtime_dir>/dsh-bundle`；
  2. **CLI profile 持久化**：`dsh plugin --profile web add "<runtime_dir>/dsh-bundle"`（或在安装时传 `-DshProfiles "web,headless"`）；
  3. **单次叠加**：`dsh headless --patch "<runtime_dir>/dsh-bundle/cordis.patch.yml" "..."`。
* **OpenAI 密钥透传**：DSH 默认会从 stdio 子进程清洗含 `KEY`/`TOKEN`/`SECRET` 的环境变量。使用 `-Backend openai` 生成时，脚本会自动在 `cordis.patch.yml` 中注入 `TTS_OPENAI_API_KEY: !!js ...`（也可改用 `${credential:TTS_OPENAI_API_KEY}`）。

### 其他标准 MCP 客户端
参考 [`clients/generic-mcp.json.example`](clients/generic-mcp.json.example) 配置 [`scripts/hachimic_mcp.py`](scripts/hachimic_mcp.py) 即可（如 Claude Code：`claude mcp add hachimic-voice -- python3 -u -X utf8 /path/to/scripts/hachimic_mcp.py`）。

---

## 进阶配置

### 导入 HachiMic 官方扩展语气参考音

确认同意本地 HachiMic 目录下的 `presets/LICENSE.md` 后，在 HachiMic 运行时执行：

```bash
python scripts/import_bundled_styles.py --hachimic-dir /path/to/HachiMic --consent-bundled-license
```

### 环境变量

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `TTS_BACKEND` | `auto` | `auto` / `hachimic` / `openai` / `system` |
| `TTS_SYSTEM_FALLBACK` | `0`（独立安装 `1`） | `auto` 模式下是否回退系统语音 |
| `VOICE_PORT` | `8794` | 本地 HachiMic 端口 |
| `VOICE_HOME` | — | HachiMic 数据目录；设置后启用 `/api/instance` HMAC 校验 |
| `HACHIMIC_DEFAULT_STYLE` | `explain` | 默认语气（`explain` / `roast` / `gentle` / `default`） |
| `TTS_OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI 兼容服务地址 |
| `TTS_OPENAI_API_KEY` | 回退读 `OPENAI_API_KEY` | API 密钥（本机自建可留空） |
| `TTS_OPENAI_MODEL` | `gpt-4o-mini-tts` | 模型名 |
| `TTS_OPENAI_VOICE` | `alloy` | 音色名 |
| `TTS_SYSTEM_VOICE` | 系统默认 | 系统语音指定音色（如 macOS `Tingting`） |
| `HACHIMIC_PREROLL_MS` | `80` | 起播静音缓冲（蓝牙耳机吞头可调至 `150`） |
| `HACHIMIC_TAIL_SILENCE_MS` | `240` | 结尾静音尾垫 |
| `HACHIMIC_DISABLE_MCP_INSTRUCTIONS` | `0` | 设为 `1` 关闭 MCP `initialize` 自带 `instructions` |

### 卸载

```powershell
# Windows
.\scripts\uninstall.ps1 -Targets all         # 全端卸载
.\scripts\uninstall.ps1 -Targets codex       # 仅移除 Codex（保留共享运行时）
.\scripts\uninstall.ps1 -Targets dsh         # 仅移除 DSH
```

```bash
# macOS / Linux
bash scripts/uninstall.sh --targets all
bash scripts/uninstall.sh --targets codex
bash scripts/uninstall.sh --targets dsh
```

---

## FAQ

* **日常播报会占硬盘吗？** 不会。HachiMic 后端全程带 `temporary: true` 仅内存合成不落盘；OpenAI 与系统后端均为流式即播即丢。
* **如何临时静音？** 对话中直接让 Agent 调用 `hachimic_stop` 即可；Antigravity 用户也可在插件管理页一键启停 **HachiMic 本地语音播报**。

---

## 单元测试

```bash
python -m unittest discover -s tests -v
```

## 相关项目

* **[antigravity-external-cli-subagents](https://github.com/HypnoSOMNUS/antigravity-external-cli-subagents)**：零依赖 Node.js 跨平台编排器，并行调度本机 Codex CLI、DSH CLI 与 Antigravity 内置子代理。

## 许可与致谢

* 代码采用 [MIT License](LICENSE) 开源，为独立社区工具。
* 本地离线克隆后端适配 **[Hajimi0721owo/HachiMic](https://github.com/Hajimi0721owo/HachiMic)**（代码 Apache-2.0；参考录音遵循原仓库 [`presets/LICENSE.md`](https://github.com/Hajimi0721owo/HachiMic/blob/main/presets/LICENSE.md)）。
