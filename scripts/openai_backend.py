"""Zero-dependency OpenAI-compatible streaming TTS backend (Python stdlib only).

Works with OpenAI (/v1/audio/speech) and any OpenAI-compatible cloud or local TTS
server (e.g., SiliconFlow, Fish Audio gateway, Kokoro-FastAPI, Speaches, OpenedAI-Speech).
Requests 24 kHz mono PCM16 ('pcm') and streams chunks directly to audio_out in real time.
"""
from __future__ import annotations

from http.client import HTTPConnection, HTTPSConnection, HTTPException
import json
import os
import ssl
import threading
import time
from typing import Callable, Iterator
from urllib.parse import urlsplit

import audio_out

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini-tts"
DEFAULT_VOICE = "alloy"

STYLE_INSTRUCTIONS: dict[str, str] = {
    "explain": "Speak clearly and naturally in a calm, helpful conversational tone with natural pauses.",
    "roast": "Speak in a lively, playful, lighthearted conversational tone with expressive intonation.",
    "gentle": "Speak softly, warmly, and gently at a relaxed pace.",
    "default": "Speak concisely and clearly in a natural everyday tone.",
}


def get_config() -> dict[str, str]:
    base_url = (os.getenv("TTS_OPENAI_BASE_URL") or "").strip()
    api_key = (os.getenv("TTS_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip()
    model = (os.getenv("TTS_OPENAI_MODEL") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    voice = (os.getenv("TTS_OPENAI_VOICE") or DEFAULT_VOICE).strip() or DEFAULT_VOICE
    return {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "voice": voice,
    }


def is_configured() -> bool:
    cfg = get_config()
    # Either an API key is provided (cloud), or a custom base URL is configured (e.g. local Kokoro-FastAPI).
    return bool(cfg["api_key"] or cfg["base_url"])


def _endpoint_url(base_url: str) -> str:
    base = (base_url or DEFAULT_BASE_URL).rstrip("/")
    if base.endswith("/audio/speech"):
        return base
    return base + "/audio/speech"


def _open_connection(url: str, timeout: float = 60.0) -> tuple[HTTPConnection, str]:
    parsed = urlsplit(url)
    scheme = (parsed.scheme or "https").lower()
    host = parsed.hostname or ""
    if not host:
        raise RuntimeError(f"Invalid TTS_OPENAI_BASE_URL: {url}")
    port = parsed.port or (443 if scheme == "https" else 80)
    path = parsed.path or "/v1/audio/speech"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    is_loopback = host in ("127.0.0.1", "localhost", "::1")
    proxy_url = ""
    if not is_loopback:
        proxy_url = (
            os.getenv("HTTPS_PROXY" if scheme == "https" else "HTTP_PROXY")
            or os.getenv("https_proxy" if scheme == "https" else "http_proxy")
            or ""
        ).strip()

    if proxy_url:
        p = urlsplit(proxy_url if "://" in proxy_url else f"http://{proxy_url}")
        p_host = p.hostname or ""
        p_port = p.port or 8080
        if scheme == "https":
            conn: HTTPConnection = HTTPSConnection(
                p_host, p_port, timeout=timeout, context=ssl.create_default_context()
            )
            conn.set_tunnel(host, port)
            return conn, path
        conn = HTTPConnection(p_host, p_port, timeout=timeout)
        return conn, url

    if scheme == "https":
        return HTTPSConnection(host, port, timeout=timeout, context=ssl.create_default_context()), path
    return HTTPConnection(host, port, timeout=timeout), path


def iter_pcm_chunks(
    text: str,
    voice: str = "",
    style: str = "explain",
    stop_event: threading.Event | None = None,
    chunk_size: int = 4800,  # 100 ms @ 24 kHz mono PCM16
) -> Iterator[bytes]:
    cfg = get_config()
    url = _endpoint_url(cfg["base_url"])
    chosen_voice = voice.strip() if voice and voice.strip() not in STYLE_INSTRUCTIONS else cfg["voice"]
    payload: dict[str, object] = {
        "model": cfg["model"],
        "voice": chosen_voice,
        "input": text.strip(),
        "response_format": "pcm",
    }
    instr = STYLE_INSTRUCTIONS.get((style or "").strip().lower())
    if instr and "gpt-4o" in cfg["model"].lower():
        payload["instructions"] = instr

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/octet-stream",
        "Connection": "close",
    }
    if cfg["api_key"]:
        headers["Authorization"] = f"Bearer {cfg['api_key']}"

    conn, path = _open_connection(url, timeout=60.0)
    try:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        conn.request("POST", path, body=body, headers=headers)
        resp = conn.getresponse()
        if resp.status != 200:
            err_body = resp.read(512).decode("utf-8", errors="replace")
            raise RuntimeError(f"OpenAI-compatible TTS HTTP {resp.status}: {err_body}")
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            chunk = resp.read(chunk_size)
            if not chunk:
                break
            yield chunk
    except (OSError, HTTPException) as exc:
        if stop_event is None or not stop_event.is_set():
            raise RuntimeError(f"OpenAI-compatible TTS connection error: {exc}") from exc
    finally:
        conn.close()


def speak_once(
    text: str,
    voice: str = "",
    style: str = "explain",
    stop_event: threading.Event | None = None,
    player_factory: Callable[[], audio_out.BaseStreamPlayer] | None = None,
) -> dict:
    if not text or not text.strip():
        return {"skipped": "empty_text", "backend": "openai"}
    if not is_configured():
        return {"skipped": "openai_not_configured", "backend": "openai"}

    t0 = time.monotonic()
    make_player = player_factory or (
        lambda: audio_out.create_stream_player(audio_out.SAMPLE_RATE, audio_out.CHANNELS)
    )
    player: audio_out.BaseStreamPlayer | None = None
    first_audio_ms: int | None = None
    chunk_count = 0
    total_bytes = 0
    cancelled = False

    try:
        for pcm in iter_pcm_chunks(text=text, voice=voice, style=style, stop_event=stop_event):
            if stop_event is not None and stop_event.is_set():
                cancelled = True
                if player is not None:
                    player.abort()
                break
            if first_audio_ms is None:
                first_audio_ms = round((time.monotonic() - t0) * 1000)
            if player is None:
                player = make_player()
            player.write(pcm)
            chunk_count += 1
            total_bytes += len(pcm)

        if stop_event is not None and stop_event.is_set():
            cancelled = True
            if player is not None:
                player.abort()
        elif player is not None:
            player.drain(stop_event=stop_event)
    finally:
        if player is not None:
            player.close()

    total_ms = round((time.monotonic() - t0) * 1000)
    duration = round(total_bytes / (audio_out.SAMPLE_RATE * 2), 3) if total_bytes else 0.0
    cfg = get_config()
    return {
        "ok": not cancelled and total_bytes > 0,
        "cancelled": cancelled,
        "backend": "openai",
        "model": cfg["model"],
        "voice_name": voice or cfg["voice"],
        "first_audio_ms": first_audio_ms,
        "total_ms": total_ms,
        "chunks": chunk_count,
        "bytes": total_bytes,
        "delivery": "stream",
        "duration": duration,
        "error": "",
    }
