"""Multi-backend TTS router: HachiMic (local AI) -> OpenAI-compatible API -> Built-in OS TTS.

Backend mode is controlled via TTS_BACKEND env var (or per-call override):
- 'auto' (default):
    1. HachiMic local server (if listening & verified on 127.0.0.1:<VOICE_PORT>)
    2. OpenAI-compatible streaming API (if TTS_OPENAI_API_KEY or TTS_OPENAI_BASE_URL is set)
    3. Built-in OS speech (only when TTS_SYSTEM_FALLBACK is '1'/'true')
    4. Otherwise silently skip
- 'hachimic': strictly use HachiMic; silently skip when HachiMic is stopped
  (recommended for gamers who stop HachiMic to free VRAM and expect silence).
- 'openai': strictly use OpenAI-compatible streaming PCM API.
- 'system': strictly use built-in OS speech (Windows SAPI / macOS say / Linux espeak-ng).
"""
from __future__ import annotations

import os
import threading
from typing import Any, Callable

import audio_out
import hachimic_backend
import openai_backend
import stream_player
import system_backend

VALID_BACKENDS = ("auto", "hachimic", "openai", "system")


def configured_backend() -> str:
    val = (os.getenv("TTS_BACKEND") or "auto").strip().lower()
    return val if val in VALID_BACKENDS else "auto"


def system_fallback_enabled() -> bool:
    return (os.getenv("TTS_SYSTEM_FALLBACK") or "0").strip().lower() in ("1", "true", "yes", "on")


def resolve_backend(requested: str = "", port: int = hachimic_backend.DEFAULT_PORT) -> str | None:
    mode = (requested or configured_backend()).strip().lower()
    if mode not in VALID_BACKENDS:
        mode = "auto"

    if mode == "hachimic":
        return "hachimic" if hachimic_backend.is_service_up(port=port, timeout=0.18) else None
    if mode == "openai":
        return "openai" if openai_backend.is_configured() else None
    if mode == "system":
        return "system" if system_backend.is_available() else None

    # auto mode: HachiMic -> OpenAI-compatible -> optional OS system fallback
    if hachimic_backend.is_service_up(port=port, timeout=0.18):
        return "hachimic"
    if openai_backend.is_configured():
        return "openai"
    if system_fallback_enabled() and system_backend.is_available():
        return "system"
    return None


def split_text(text: str, backend_name: str) -> list[str]:
    if backend_name == "hachimic":
        return hachimic_backend.split_for_hachimic(text, limit=280)
    return hachimic_backend.split_for_hachimic(text, limit=600)


def speak_once(
    text: str,
    voice: str = "",
    style: str = "explain",
    backend_name: str = "",
    port: int = hachimic_backend.DEFAULT_PORT,
    stop_event: threading.Event | None = None,
    on_job_id: Callable[[str], None] | None = None,
    player_factory: Callable[[], audio_out.BaseStreamPlayer] | None = None,
) -> dict[str, Any]:
    chosen = resolve_backend(requested=backend_name, port=port)
    if not chosen:
        return {"skipped": "no_active_backend", "configured_backend": backend_name or configured_backend()}

    if chosen == "hachimic":
        target = (voice or "").strip() or (style or "").strip() or "explain"
        res = stream_player.stream_speak_once(
            text=text,
            voice=target,
            port=port,
            stop_event=stop_event,
            on_job_id=on_job_id,
            stream_preview=True,
            player_factory=player_factory,
        )
        res.setdefault("backend", "hachimic")
        return res

    if chosen == "openai":
        return openai_backend.speak_once(
            text=text,
            voice=voice,
            style=style,
            stop_event=stop_event,
            player_factory=player_factory,
        )

    return system_backend.speak_once(
        text=text,
        voice=voice,
        stop_event=stop_event,
    )


def probe_status(port: int = hachimic_backend.DEFAULT_PORT) -> dict[str, Any]:
    hachi_up = hachimic_backend.is_service_up(port=port, timeout=0.2)
    hachi_info: dict[str, Any] = {"running": False}
    if hachi_up:
        try:
            srv = hachimic_backend.get_status(port=port, timeout=2.0)
            hachi_info = {
                "running": True,
                "profile": srv.get("profile"),
                "platform": srv.get("platform"),
                "loaded": srv.get("loaded"),
                "cuda_graph": srv.get("cuda_graph"),
                "main_graph": srv.get("main_graph"),
                "cuda_preview": srv.get("cuda_preview"),
                "voices": [
                    {"id": v.get("id"), "name": v.get("name")}
                    for v in srv.get("voices", [])
                    if isinstance(v, dict)
                ],
            }
        except Exception as exc:
            hachi_info = {"running": False, "error": str(exc)}

    openai_cfg = openai_backend.get_config()
    sys_engine = system_backend.detect_engine()
    active = resolve_backend(port=port)

    return {
        "running": active is not None,
        "configured_backend": configured_backend(),
        "active_backend": active,
        "system_fallback": system_fallback_enabled(),
        "styles": ["explain", "roast", "gentle", "default"],
        "backends": {
            "hachimic": hachi_info,
            "openai": {
                "configured": openai_backend.is_configured(),
                "model": openai_cfg["model"],
                "voice": openai_cfg["voice"],
                "custom_base_url": bool(openai_cfg["base_url"]),
            },
            "system": {
                "available": sys_engine is not None,
                "engine": sys_engine,
            },
        },
        # Top-level compatibility fields when HachiMic is active
        **({"voices": hachi_info.get("voices", [])} if hachi_info.get("running") else {}),
    }
