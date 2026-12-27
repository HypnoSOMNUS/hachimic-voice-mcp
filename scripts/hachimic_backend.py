"""Direct loopback HTTP backend client for HachiMic (http://127.0.0.1:<port>).

- Connects strictly to 127.0.0.1 via http.client.HTTPConnection (never uses proxies).
- Verifies target service identity (app == 'voice-studio' plus optional HMAC
  instance proof when VOICE_HOME/control is readable) so unrelated services on
  the same port never receive spoken text.
- Dynamically resolves conversational style aliases ('explain', 'roast', 'gentle',
  'default') against HachiMic's live voice list, falling back cleanly to 'kimi'
  or the first available voice on stock HachiMic installations.
"""
from __future__ import annotations

import base64
import hmac
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import secrets
import socket
import threading
import time
from typing import Callable, Iterator

HOST = "127.0.0.1"
DEFAULT_PORT = int(os.getenv("VOICE_PORT", "8794"))
EXPECTED_APP = "voice-studio"

STYLE_ALIASES: dict[str, tuple[str, ...]] = {
    "explain": ("哈基米 · 平稳讲解", "平稳讲解"),
    "讲解": ("哈基米 · 平稳讲解", "平稳讲解"),
    "roast": ("哈基米 · 反转吐槽", "反转吐槽"),
    "chat": ("哈基米 · 反转吐槽", "反转吐槽"),
    "吐槽": ("哈基米 · 反转吐槽", "反转吐槽"),
    "gentle": ("哈基米 · 晚安收尾", "晚安收尾"),
    "晚安": ("哈基米 · 晚安收尾", "晚安收尾"),
    "default": ("kimi",),
    "kimi": ("kimi",),
    "默认": ("kimi",),
}

_VOICE_CACHE_LOCK = threading.Lock()
_VOICE_CACHE_TS = 0.0
_VOICE_CACHE_PORT = 0
_VOICE_CACHE: list[dict] = []


def _instance_proof(key: bytes, home: Path, port: int, peer_port: int, nonce: str) -> bytes:
    directory = os.path.normcase(str(home.resolve()))
    message = f"HachiMic/1 {port} {peer_port} {nonce} {directory}".encode("utf-8")
    return hmac.digest(key, message, "sha256").hex().encode("ascii")


def _verify_control_if_configured(conn: HTTPConnection, port: int) -> None:
    """Optionally verify HachiMic's /api/instance challenge when VOICE_HOME is set."""
    voice_home = os.getenv("VOICE_HOME", "").strip()
    if not voice_home:
        return
    home = Path(voice_home).expanduser()
    control = home / "control"
    if not control.is_file():
        return
    try:
        key = control.read_bytes()
        if len(key) != 64:
            return
        bytes.fromhex(key.decode("ascii"))
    except (OSError, ValueError):
        return

    nonce = secrets.token_hex(32)
    local_port = conn.sock.getsockname()[1]
    conn.request("GET", "/api/instance", headers={"X-Voice-Studio": "1", "X-Voice-Challenge": nonce})
    reply = conn.getresponse()
    body = reply.read()
    if reply.status != 200 or reply.will_close or len(body) != 64:
        raise RuntimeError(f"Port {port} failed HachiMic instance challenge")
    expected = _instance_proof(key, home, port, local_port, nonce)
    if not hmac.compare_digest(body, expected):
        raise RuntimeError(f"Port {port} does not match configured VOICE_HOME")


def is_service_up(port: int = DEFAULT_PORT, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=timeout):
            return True
    except OSError:
        return False


def api_json(
    route: str,
    payload: dict | None = None,
    port: int = DEFAULT_PORT,
    timeout: float = 15.0,
    verify_instance: bool = False,
) -> dict:
    conn = HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.connect()
        if verify_instance:
            _verify_control_if_configured(conn, port)
        headers = {
            "X-Voice-Studio": "1",
            "Connection": "close",
        }
        body = None
        method = "GET"
        if payload is not None:
            method = "POST"
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        conn.request(method, "/api/" + route, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        if resp.status != 200:
            err = data.get("error") if isinstance(data, dict) else f"HTTP {resp.status}"
            raise RuntimeError(err or f"HTTP {resp.status}")
        if route == "status" and (not isinstance(data, dict) or data.get("app") != EXPECTED_APP):
            raise RuntimeError(f"Service on port {port} is not HachiMic ({EXPECTED_APP})")
        return data
    finally:
        conn.close()


def cancel_job(job_id: str, port: int = DEFAULT_PORT) -> None:
    if not job_id:
        return
    try:
        api_json("cancel", {"id": job_id}, port=port, timeout=2.0)
    except Exception:
        pass


def get_status(port: int = DEFAULT_PORT, timeout: float = 2.0) -> dict:
    return api_json("status", port=port, timeout=timeout, verify_instance=True)


def list_voices(port: int = DEFAULT_PORT, force: bool = False) -> list[dict]:
    global _VOICE_CACHE_TS, _VOICE_CACHE_PORT, _VOICE_CACHE
    now = time.monotonic()
    with _VOICE_CACHE_LOCK:
        if not force and _VOICE_CACHE and _VOICE_CACHE_PORT == port and (now - _VOICE_CACHE_TS) < 30.0:
            return list(_VOICE_CACHE)
    try:
        st = get_status(port=port, timeout=2.0)
        voices = [v for v in st.get("voices", []) if isinstance(v, dict)]
    except Exception:
        return []
    with _VOICE_CACHE_LOCK:
        _VOICE_CACHE = voices
        _VOICE_CACHE_PORT = port
        _VOICE_CACHE_TS = time.monotonic()
    return list(voices)


def resolve_voice(voice_or_style: str | None, port: int = DEFAULT_PORT, fallback: str = "kimi") -> str:
    """Resolve style alias, display name, or exact voice ID against live HachiMic voices."""
    key = (voice_or_style or "").strip() or "explain"
    voices = list_voices(port=port)
    for force in (False, True):
        if force:
            voices = list_voices(port=port, force=True)
        if not voices:
            continue
        # 1. Exact voice ID match
        for v in voices:
            if v.get("id") == key:
                return key
        # 2. Style alias match
        targets = STYLE_ALIASES.get(key.lower()) or STYLE_ALIASES.get(key)
        if targets:
            for t in targets:
                if t == "kimi":
                    for v in voices:
                        if v.get("id") == "kimi":
                            return "kimi"
                for v in voices:
                    name = str(v.get("name", ""))
                    if name == t or t in name:
                        return str(v["id"])
        # 3. Direct display name match
        for v in voices:
            name = str(v.get("name", ""))
            if name == key or key in name:
                return str(v["id"])
        # Fall back cleanly to 'kimi' if present, else the first available voice
        for v in voices:
            if v.get("id") == fallback:
                return fallback
        if voices[0].get("id"):
            return str(voices[0]["id"])
    return fallback


def split_for_hachimic(text: str, limit: int = 280) -> list[str]:
    """Split text exceeding HachiMic's 300-char limit cleanly along sentence boundaries."""
    cleaned = " ".join(line.strip() for line in text.strip().splitlines() if line.strip())
    if not cleaned:
        return []
    if len(cleaned) <= limit:
        return [cleaned]
    parts: list[str] = []
    rest = cleaned
    while len(rest) > limit:
        split = 0
        for punct in ("。！？!?；;", "，,：:、", " "):
            split = max(rest.rfind(ch, 0, limit) for ch in punct) + 1
            if split >= limit // 3:
                break
        if split < limit // 3:
            split = limit
        piece = rest[:split].strip()
        if piece:
            parts.append(piece)
        rest = rest[split:].strip()
    if rest:
        parts.append(rest)
    return parts


def submit_render(
    text: str,
    voice_id: str,
    port: int = DEFAULT_PORT,
    stream_preview: bool = True,
) -> str:
    job = api_json(
        "render",
        {
            "voice": voice_id,
            "text": text.strip(),
            "temporary": True,
            "stream_preview": bool(stream_preview),
        },
        port=port,
        timeout=15.0,
        verify_instance=True,
    )
    job_id = job.get("id", "")
    if not job_id:
        raise RuntimeError("HachiMic did not return a job id")
    return str(job_id)


def iter_stream_events(
    job_id: str,
    port: int = DEFAULT_PORT,
    stop_event: threading.Event | None = None,
    timeout: float = 180.0,
) -> Iterator[tuple[str, bytes | dict]]:
    """Yield ('pcm', raw_bytes) chunks followed by ('summary', dict) from /api/stream/<id>."""
    conn = HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.request("GET", f"/api/stream/{job_id}", headers={"X-Voice-Studio": "1", "Connection": "close"})
        resp = conn.getresponse()
        if resp.status != 200:
            raw = resp.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"stream HTTP {resp.status}: {raw}")
        while True:
            if stop_event is not None and stop_event.is_set():
                cancel_job(job_id, port=port)
                break
            line = resp.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            msg = json.loads(line.decode("utf-8"))
            pcm_b64 = msg.get("pcm")
            if pcm_b64:
                pcm = base64.b64decode(pcm_b64)
                if pcm:
                    yield ("pcm", pcm)
            else:
                yield ("summary", msg)
    except (OSError, HTTPException) as exc:
        if stop_event is None or not stop_event.is_set():
            raise RuntimeError(f"stream connection error: {exc}") from exc
    finally:
        conn.close()
