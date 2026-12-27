#!/usr/bin/env bash
set -euo pipefail

# One-click installer for hachimic-voice-mcp on macOS / Linux (Antigravity, OpenAI Codex App/IDE/CLI, DeepSeek DSH).
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

TARGETS="antigravity"
PLUGIN_DIR=""
RUNTIME_DIR=""
VOICE_HOME="${VOICE_HOME:-}"
VOICE_PORT="${VOICE_PORT:-8794}"
TTS_BACKEND=""
SYSTEM_FALLBACK=""
DEFAULT_STYLE="${HACHIMIC_DEFAULT_STYLE:-explain}"
OPENAI_BASE_URL=""
OPENAI_MODEL=""
OPENAI_VOICE=""
PYTHON_BIN=""
CODEX_HOME_ARG=""
DSH_HOME_ARG=""
DSH_PROFILES=""
NO_AGENTS_MD="0"
NO_DSH_SKILL="0"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --targets) TARGETS="$2"; shift 2 ;;
    --plugin-dir) PLUGIN_DIR="$2"; shift 2 ;;
    --runtime-dir) RUNTIME_DIR="$2"; shift 2 ;;
    --voice-home) VOICE_HOME="$2"; shift 2 ;;
    --port) VOICE_PORT="$2"; shift 2 ;;
    --backend) TTS_BACKEND="$2"; shift 2 ;;
    --system-fallback) SYSTEM_FALLBACK="1"; shift ;;
    --no-system-fallback) SYSTEM_FALLBACK="0"; shift ;;
    --default-style) DEFAULT_STYLE="$2"; shift 2 ;;
    --openai-base-url) OPENAI_BASE_URL="$2"; shift 2 ;;
    --openai-model) OPENAI_MODEL="$2"; shift 2 ;;
    --openai-voice) OPENAI_VOICE="$2"; shift 2 ;;
    --python) PYTHON_BIN="$2"; shift 2 ;;
    --codex-home) CODEX_HOME_ARG="$2"; shift 2 ;;
    --dsh-home) DSH_HOME_ARG="$2"; shift 2 ;;
    --dsh-profiles) DSH_PROFILES="$2"; shift 2 ;;
    --no-agents-md) NO_AGENTS_MD="1"; shift ;;
    --no-dsh-skill) NO_DSH_SKILL="1"; shift ;;
    -h|--help)
      echo "Usage: bash scripts/install.sh [--targets antigravity,codex,dsh|all] [--backend auto|hachimic|openai|system] [--voice-home DIR] [--port 8794] [--system-fallback] [--openai-base-url URL] [--openai-model MODEL] [--openai-voice VOICE] [--default-style explain] [--python /path/to/python3] [--plugin-dir DIR] [--runtime-dir DIR] [--codex-home DIR] [--dsh-home DIR] [--dsh-profiles web,headless] [--no-agents-md] [--no-dsh-skill]"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac
done

USE_AGY=0
USE_CODEX=0
USE_DSH=0
IFS=',' read -r -a RAW_TARGETS <<< "${TARGETS}"
for raw in "${RAW_TARGETS[@]}"; do
  t="$(echo "${raw}" | tr '[:upper:]' '[:lower:]' | xargs)"
  case "${t}" in
    "") ;;
    all) USE_AGY=1; USE_CODEX=1; USE_DSH=1 ;;
    antigravity) USE_AGY=1 ;;
    codex) USE_CODEX=1 ;;
    dsh) USE_DSH=1 ;;
    *) echo "Error: unsupported target '${t}' (expected antigravity, codex, dsh, or all)." >&2; exit 1 ;;
  esac
done

if [[ -n "${PLUGIN_DIR}" ]]; then
  INSTALL_DIR="${PLUGIN_DIR}"
elif [[ -n "${RUNTIME_DIR}" ]]; then
  INSTALL_DIR="${RUNTIME_DIR}"
elif [[ "${USE_AGY}" == "1" ]]; then
  INSTALL_DIR="${HOME}/.gemini/config/plugins/hachimic-voice"
else
  INSTALL_DIR="${HOME}/.hachimic-voice"
fi

if [[ -z "${TTS_BACKEND}" ]]; then
  if [[ -n "${VOICE_HOME}" ]]; then
    TTS_BACKEND="hachimic"
  else
    TTS_BACKEND="auto"
  fi
fi
if [[ -z "${SYSTEM_FALLBACK}" ]]; then
  if [[ "${TTS_BACKEND}" == "auto" && -z "${VOICE_HOME}" && -z "${OPENAI_BASE_URL}" ]]; then
    SYSTEM_FALLBACK="1"
  else
    SYSTEM_FALLBACK="0"
  fi
fi

if [[ -z "${PYTHON_BIN}" ]]; then
  PYTHON_BIN="$(command -v python3 || true)"
fi
if [[ -z "${PYTHON_BIN}" ]]; then
  echo "Error: python3 not found. Pass --python /path/to/python3." >&2
  exit 1
fi

echo "Installing hachimic-voice-mcp (targets: ${TARGETS})"
echo "Runtime dir : ${INSTALL_DIR}"
echo "Python      : ${PYTHON_BIN}"
echo "TTS backend : ${TTS_BACKEND} (system fallback: ${SYSTEM_FALLBACK})"

mkdir -p "${INSTALL_DIR}/assets" "${INSTALL_DIR}/scripts"
cp -f "${REPO_ROOT}/README.md" "${REPO_ROOT}/LICENSE" "${INSTALL_DIR}/"
cp -f "${REPO_ROOT}/assets/"* "${INSTALL_DIR}/assets/"
for f in audio_out.py hachimic_backend.py openai_backend.py system_backend.py tts_router.py stream_player.py hachimic_mcp.py import_bundled_styles.py configure_clients.py; do
  cp -f "${REPO_ROOT}/scripts/${f}" "${INSTALL_DIR}/scripts/${f}"
done

MCP_SCRIPT="${INSTALL_DIR}/scripts/hachimic_mcp.py"
ENV_JSON="$("${PYTHON_BIN}" - "${VOICE_PORT}" "${DEFAULT_STYLE}" "${VOICE_HOME}" "${TTS_BACKEND}" "${SYSTEM_FALLBACK}" "${OPENAI_BASE_URL}" "${OPENAI_MODEL}" "${OPENAI_VOICE}" <<'PY'
import json, sys
port, style, voice_home, tts_backend, sys_fallback, oai_url, oai_model, oai_voice = sys.argv[1:9]
env = {
    "TTS_BACKEND": tts_backend,
    "TTS_SYSTEM_FALLBACK": sys_fallback,
    "VOICE_PORT": port,
    "HACHIMIC_DEFAULT_STYLE": style,
    "HACHIMIC_DEFAULT_VOICE": "kimi",
    "NO_PROXY": "127.0.0.1,localhost",
}
if voice_home:
    env["VOICE_HOME"] = voice_home
if oai_url:
    env["TTS_OPENAI_BASE_URL"] = oai_url
if oai_model:
    env["TTS_OPENAI_MODEL"] = oai_model
if oai_voice:
    env["TTS_OPENAI_VOICE"] = oai_voice
print(json.dumps(env, ensure_ascii=False))
PY
)"

if [[ "${USE_AGY}" == "1" ]]; then
  mkdir -p "${INSTALL_DIR}/rules"
  cp -f "${REPO_ROOT}/plugin.json" "${INSTALL_DIR}/"
  cp -f "${REPO_ROOT}/rules/"* "${INSTALL_DIR}/rules/"
  "${PYTHON_BIN}" - "${INSTALL_DIR}/mcp_config.json" "${PYTHON_BIN}" "${MCP_SCRIPT}" "${ENV_JSON}" <<'PY'
import json, sys
out_path, py_bin, mcp_script, env_json = sys.argv[1:5]
cfg = {
    "mcpServers": {
        "hachimic-voice": {
            "command": py_bin,
            "args": ["-u", "-X", "utf8", mcp_script],
            "env": json.loads(env_json),
        }
    }
}
with open(out_path, "w", encoding="utf-8") as fh:
    json.dump(cfg, fh, ensure_ascii=False, indent=2)
    fh.write("\n")
PY
fi

CLIENT_TARGETS=""
if [[ "${USE_CODEX}" == "1" ]]; then CLIENT_TARGETS="codex"; fi
if [[ "${USE_DSH}" == "1" ]]; then
  CLIENT_TARGETS="${CLIENT_TARGETS:+${CLIENT_TARGETS},}dsh"
fi

if [[ -n "${CLIENT_TARGETS}" ]]; then
  CFG_ARGS=(
    "-u" "-X" "utf8" "${INSTALL_DIR}/scripts/configure_clients.py" "install"
    "--targets" "${CLIENT_TARGETS}"
    "--python" "${PYTHON_BIN}"
    "--mcp-script" "${MCP_SCRIPT}"
    "--runtime-dir" "${INSTALL_DIR}"
    "--repo-root" "${REPO_ROOT}"
    "--env-json" "${ENV_JSON}"
  )
  if [[ -n "${CODEX_HOME_ARG}" ]]; then CFG_ARGS+=("--codex-home" "${CODEX_HOME_ARG}"); fi
  if [[ -n "${DSH_HOME_ARG}" ]]; then CFG_ARGS+=("--dsh-home" "${DSH_HOME_ARG}"); fi
  if [[ -n "${DSH_PROFILES}" ]]; then CFG_ARGS+=("--dsh-profiles" "${DSH_PROFILES}"); fi
  if [[ "${NO_AGENTS_MD}" == "1" ]]; then CFG_ARGS+=("--no-agents-md"); fi
  if [[ "${NO_DSH_SKILL}" == "1" ]]; then CFG_ARGS+=("--no-dsh-skill"); fi
  "${PYTHON_BIN}" "${CFG_ARGS[@]}"
fi

echo ""
echo "Done!"
if [[ "${USE_AGY}" == "1" ]]; then
  echo "  - Antigravity : Open Plugins -> HachiMic 本地语音播报 to manage it."
fi
if [[ "${USE_CODEX}" == "1" ]]; then
  echo "  - OpenAI Codex: Registered [mcp_servers.hachimic-voice] in config.toml and rules in AGENTS.md (shared by Desktop App, IDE & CLI)."
fi
if [[ "${USE_DSH}" == "1" ]]; then
  echo "  - DeepSeek DSH: Generated official bundle at ${INSTALL_DIR}/dsh-bundle"
  echo "                  * Desktop/Web UI : Plugins -> Add plugin -> select ${INSTALL_DIR}/dsh-bundle"
  echo "                  * CLI profile    : dsh plugin --profile web add \"${INSTALL_DIR}/dsh-bundle\""
  echo "                  * One-shot patch : dsh headless --patch \"${INSTALL_DIR}/dsh-bundle/cordis.patch.yml\" \"...\""
fi
if [[ "$(uname -s)" == "Darwin" ]] && ! command -v ffplay >/dev/null 2>&1; then
  echo "Tip (macOS): Built-in afplay works out of the box; install ffmpeg (ffplay) if you want zero-wait chunk streaming."
fi
