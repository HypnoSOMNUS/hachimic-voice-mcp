#!/usr/bin/env bash
set -euo pipefail

# Cleanly removes hachimic-voice-mcp integrations (Antigravity, OpenAI Codex, DeepSeek DSH) on macOS / Linux.
# Does NOT touch your local HachiMic installation, models, or saved voices.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TARGETS="antigravity"
PLUGIN_DIR=""
RUNTIME_DIR=""
PYTHON_BIN=""
CODEX_HOME_ARG=""
DSH_HOME_ARG=""
DSH_PROFILES=""
REMOVE_RUNTIME="0"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --targets) TARGETS="$2"; shift 2 ;;
    --plugin-dir) PLUGIN_DIR="$2"; shift 2 ;;
    --runtime-dir) RUNTIME_DIR="$2"; shift 2 ;;
    --python) PYTHON_BIN="$2"; shift 2 ;;
    --codex-home) CODEX_HOME_ARG="$2"; shift 2 ;;
    --dsh-home) DSH_HOME_ARG="$2"; shift 2 ;;
    --dsh-profiles) DSH_PROFILES="$2"; shift 2 ;;
    --remove-runtime) REMOVE_RUNTIME="1"; shift ;;
    -h|--help)
      echo "Usage: bash scripts/uninstall.sh [--targets antigravity,codex,dsh|all] [--plugin-dir DIR] [--runtime-dir DIR] [--codex-home DIR] [--dsh-home DIR] [--dsh-profiles web,headless] [--remove-runtime]"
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
    *) echo "Error: unsupported target '${t}'." >&2; exit 1 ;;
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

CLIENT_TARGETS=""
if [[ "${USE_CODEX}" == "1" ]]; then CLIENT_TARGETS="codex"; fi
if [[ "${USE_DSH}" == "1" ]]; then
  CLIENT_TARGETS="${CLIENT_TARGETS:+${CLIENT_TARGETS},}dsh"
fi

if [[ -n "${CLIENT_TARGETS}" ]]; then
  if [[ -z "${PYTHON_BIN}" ]]; then
    PYTHON_BIN="$(command -v python3 || true)"
  fi
  CFG_SCRIPT="${SCRIPT_DIR}/configure_clients.py"
  if [[ ! -f "${CFG_SCRIPT}" ]]; then
    CFG_SCRIPT="${INSTALL_DIR}/scripts/configure_clients.py"
  fi
  if [[ -n "${PYTHON_BIN}" && -f "${CFG_SCRIPT}" ]]; then
    CFG_ARGS=(
      "-u" "-X" "utf8" "${CFG_SCRIPT}" "uninstall"
      "--targets" "${CLIENT_TARGETS}"
      "--runtime-dir" "${INSTALL_DIR}"
    )
    if [[ -n "${CODEX_HOME_ARG}" ]]; then CFG_ARGS+=("--codex-home" "${CODEX_HOME_ARG}"); fi
    if [[ -n "${DSH_HOME_ARG}" ]]; then CFG_ARGS+=("--dsh-home" "${DSH_HOME_ARG}"); fi
    if [[ -n "${DSH_PROFILES}" ]]; then CFG_ARGS+=("--dsh-profiles" "${DSH_PROFILES}"); fi
    "${PYTHON_BIN}" "${CFG_ARGS[@]}"
  fi
fi

if [[ "${USE_AGY}" == "1" || ( "${USE_CODEX}" == "1" && "${USE_DSH}" == "1" ) || "${REMOVE_RUNTIME}" == "1" ]]; then
  if [[ -d "${INSTALL_DIR}" ]]; then
    rm -rf "${INSTALL_DIR}"
    echo "Removed runtime directory: ${INSTALL_DIR}"
  else
    echo "Runtime directory not found (already removed): ${INSTALL_DIR}"
  fi
else
  echo "Kept shared runtime directory (${INSTALL_DIR}) intact for other clients. Pass --remove-runtime to delete it."
fi

echo "Done. Your local HachiMic models and voice library were left untouched."
