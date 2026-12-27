"""Zero-dependency Stdio MCP server for real-time streaming TTS across AI agents.

Works with Google Antigravity, OpenAI Codex (Desktop App / IDE / CLI), DeepSeek DSH, Claude Code,
Cursor, Gemini CLI, and any standard MCP client.

Supports three zero-dependency backends via tts_router:
1. HachiMic (local offline AI voice cloning, real-time streaming, multi-style)
2. OpenAI-compatible streaming PCM API (cloud or self-hosted, no local GPU needed)
3. Native OS speech (Windows SAPI5 / macOS say / Linux espeak-ng, zero-install)

Exposes three lightweight tools:
- hachimic_speak: non-blocking (~5 ms) FIFO queued playback with style & backend routing
- hachimic_stop: immediate playback abort & queue clear
- hachimic_status: active backend status, available voices, queue depth, and latency stats
"""
from __future__ import annotations

import importlib
import json
import os
import queue
import sys
import threading
from typing import Any

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import hachimic_backend  # noqa: E402
import openai_backend  # noqa: E402
import stream_player  # noqa: E402
import system_backend  # noqa: E402
import tts_router  # noqa: E402

SERVER_NAME = "hachimic-voice"
SERVER_VERSION = "0.4.0"
DEFAULT_PORT = int(os.getenv("VOICE_PORT", str(hachimic_backend.DEFAULT_PORT)))
DEFAULT_STYLE = os.getenv("HACHIMIC_DEFAULT_STYLE", "explain")
DEFAULT_VOICE = os.getenv("HACHIMIC_DEFAULT_VOICE", "kimi")
SERVER_INSTRUCTIONS = (
    "Real-time streaming voice playback via hachimic_speak (~5 ms async FIFO queue, never overlaps), "
    "hachimic_stop, and hachimic_status. Pick style='explain' (clear explanation), 'roast' (lively/playful), "
    "'gentle' (warm wrap-up), or 'default'. Pass short natural spoken text without Markdown, code blocks, "
    "URLs, or tables. Silently accept 'skipped' if no backend is running; stop immediately if the user asks to mute."
)

_WATCH_MODULES = (hachimic_backend, openai_backend, system_backend, stream_player, tts_router)
_WATCH_MTIMES = {
    os.path.abspath(m.__file__): os.path.getmtime(m.__file__)
    for m in _WATCH_MODULES
    if getattr(m, "__file__", None) and os.path.exists(m.__file__)
}


def _maybe_reload() -> None:
    changed = False
    for path in list(_WATCH_MTIMES):
        try:
            mt = os.path.getmtime(path)
        except OSError:
            continue
        if _WATCH_MTIMES.get(path) != mt:
            _WATCH_MTIMES[path] = mt
            changed = True
    if changed:
        for mod in _WATCH_MODULES:
            try:
                importlib.reload(mod)
            except Exception:
                pass


class SpeechQueueManager:
    """Thread-safe FIFO speech queue with instant non-blocking enqueue & interrupt."""

    def __init__(self, port: int = DEFAULT_PORT) -> None:
        self.port = port
        self._lock = threading.Lock()
        self._queue: queue.Queue[tuple[int, str, str, str, str] | None] = queue.Queue(maxsize=32)
        self._generation = 0
        self._current_stop = threading.Event()
        self._current_job_id: str | None = None
        self._speaking = False
        self._last_stats: dict[str, Any] | None = None
        self._last_error: str | None = None
        self._shutdown = threading.Event()
        self._worker = threading.Thread(target=self._run, name="hachimic-mcp-player", daemon=True)
        self._worker.start()

    def _drain_locked(self) -> int:
        dropped = 0
        while True:
            try:
                self._queue.get_nowait()
                self._queue.task_done()
                dropped += 1
            except queue.Empty:
                break
        return dropped

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._generation += 1
            dropped = self._drain_locked()
            self._current_stop.set()
            job_id = self._current_job_id
            was_speaking = self._speaking
        if job_id:
            threading.Thread(
                target=hachimic_backend.cancel_job,
                args=(job_id, self.port),
                daemon=True,
            ).start()
        return {"status": "stopped", "was_speaking": was_speaking, "dropped": dropped}

    def enqueue(
        self,
        text: str,
        voice: str = "",
        style: str = DEFAULT_STYLE,
        backend_name: str = "",
        interrupt: bool = False,
    ) -> dict[str, Any]:
        cleaned = (text or "").strip()
        if not cleaned:
            return {"status": "skipped", "reason": "empty_text"}

        resolved_backend = tts_router.resolve_backend(requested=backend_name, port=self.port)
        if not resolved_backend:
            reason = (
                "service_not_running"
                if (backend_name or tts_router.configured_backend()) == "hachimic"
                else "no_active_backend"
            )
            return {"status": "skipped", "reason": reason}

        parts = tts_router.split_text(cleaned, resolved_backend)
        if not parts:
            return {"status": "skipped", "reason": "empty_text"}

        chosen_style = (style or "").strip() or DEFAULT_STYLE
        chosen_voice = (voice or "").strip()
        dropped = 0
        job_to_cancel: str | None = None
        with self._lock:
            if interrupt:
                self._generation += 1
                dropped = self._drain_locked()
                self._current_stop.set()
                job_to_cancel = self._current_job_id
            gen = self._generation
            queued = 0
            for part in parts:
                try:
                    self._queue.put_nowait((gen, part, chosen_voice, chosen_style, resolved_backend))
                    queued += 1
                except queue.Full:
                    break
            depth = self._queue.qsize()
            speaking = self._speaking

        if job_to_cancel:
            threading.Thread(
                target=hachimic_backend.cancel_job,
                args=(job_to_cancel, self.port),
                daemon=True,
            ).start()

        return {
            "status": "queued",
            "backend": resolved_backend,
            "style_or_voice": chosen_voice or chosen_style,
            "queued_parts": queued,
            "queue_depth": depth,
            "speaking": speaking,
            "interrupted": interrupt,
            "dropped": dropped,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            local = {
                "speaking": self._speaking,
                "queue_depth": self._queue.qsize(),
                "last_stats": self._last_stats,
                "last_error": self._last_error,
            }
        return {**tts_router.probe_status(port=self.port), **local}

    def shutdown(self) -> None:
        self._shutdown.set()
        self.stop()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass

    def _run(self) -> None:
        while not self._shutdown.is_set():
            item = self._queue.get()
            if item is None:
                self._queue.task_done()
                break
            gen, text, voice, style, backend_name = item
            try:
                with self._lock:
                    if gen != self._generation:
                        continue
                    stop_ev = threading.Event()
                    self._current_stop = stop_ev
                    self._current_job_id = None
                    self._speaking = True

                def record_job(job_id: str) -> None:
                    with self._lock:
                        if gen == self._generation:
                            self._current_job_id = job_id

                _maybe_reload()
                stats = tts_router.speak_once(
                    text=text,
                    voice=voice,
                    style=style,
                    backend_name=backend_name,
                    port=self.port,
                    stop_event=stop_ev,
                    on_job_id=record_job,
                )
                with self._lock:
                    self._last_stats = stats
                    if stats.get("error"):
                        self._last_error = str(stats["error"])
                    else:
                        self._last_error = None
            except Exception as exc:
                with self._lock:
                    self._last_error = str(exc)
            finally:
                with self._lock:
                    self._speaking = False
                    self._current_job_id = None
                self._queue.task_done()


TOOLS = [
    {
        "name": "hachimic_speak",
        "description": (
            "Speak natural text aloud immediately via local HachiMic streaming TTS, an OpenAI-compatible "
            "TTS endpoint, or built-in OS speech (auto-routed). Returns in ~5 ms without blocking; multiple "
            "calls play seamlessly in FIFO order without overlapping. Silently skips when no backend is active."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": (
                        "Clean spoken text without Markdown symbols, code blocks, URLs, or tables. "
                        "Use short natural conversational clauses and pauses (typically 15-90 chars per segment)."
                    ),
                },
                "style": {
                    "type": "string",
                    "enum": ["explain", "roast", "gentle", "default"],
                    "description": (
                        "Conversational tone preset matched to context: "
                        "'explain' (calm clear explanation, default), "
                        "'roast' (lively playful banter/surprises), "
                        "'gentle' (warm soft wrap-ups or late-night chat), "
                        "'default' (crisp short cue)."
                    ),
                    "default": DEFAULT_STYLE,
                },
                "voice": {
                    "type": "string",
                    "description": (
                        "Optional explicit voice ID or display name override (e.g., a custom HachiMic voice, "
                        "OpenAI voice name like 'coral'/'nova', or OS speech voice)."
                    ),
                },
                "backend": {
                    "type": "string",
                    "enum": ["auto", "hachimic", "openai", "system"],
                    "description": (
                        "Optional per-call backend override. Omit to use configured TTS_BACKEND "
                        "(default auto: HachiMic -> OpenAI-compatible -> optional OS system speech)."
                    ),
                },
                "interrupt": {
                    "type": "boolean",
                    "description": (
                        "If true, immediately stop current audio and clear pending queue before speaking. "
                        "Default false (queues smoothly behind any active segment)."
                    ),
                    "default": False,
                },
            },
            "required": ["text"],
        },
    },
    {
        "name": "hachimic_stop",
        "description": "Immediately stop active audio playback and clear any queued speech segments.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "hachimic_status",
        "description": "Check active TTS backend, HachiMic/OpenAI/System readiness, available voices, queue depth, and last playback latency.",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


def send_message(msg: dict[str, Any]) -> None:
    payload = (json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()


def handle_request(manager: SpeechQueueManager, msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        proto = params.get("protocolVersion") or "2024-11-05"
        init_result: dict[str, Any] = {
            "protocolVersion": proto,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        }
        if os.getenv("HACHIMIC_DISABLE_MCP_INSTRUCTIONS", "").strip().lower() not in ("1", "true", "yes"):
            init_result["instructions"] = SERVER_INSTRUCTIONS
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": init_result,
        }
    if method == "notifications/initialized" or msg_id is None:
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "hachimic_speak":
            res = manager.enqueue(
                text=str(args.get("text", "")),
                voice=str(args.get("voice") or ""),
                style=str(args.get("style") or DEFAULT_STYLE),
                backend_name=str(args.get("backend") or ""),
                interrupt=bool(args.get("interrupt", False)),
            )
        elif name == "hachimic_stop":
            res = manager.stop()
        elif name == "hachimic_status":
            res = manager.status()
        else:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": f"Unknown tool: {name}"},
            }
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                "isError": False,
            },
        }
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> int:
    manager = SpeechQueueManager(port=DEFAULT_PORT)
    try:
        for raw_line in sys.stdin.buffer:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line.decode("utf-8"))
            except Exception as exc:
                send_message(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {exc}"},
                    }
                )
                continue
            if not isinstance(msg, dict):
                continue
            reply = handle_request(manager, msg)
            if reply is not None:
                send_message(reply)
    finally:
        manager.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
