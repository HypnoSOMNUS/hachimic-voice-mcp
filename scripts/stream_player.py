"""High-level HachiMic streaming speech player and standalone CLI entrypoint."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Callable

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import audio_out  # noqa: E402
import hachimic_backend as backend  # noqa: E402

DEFAULT_PORT = backend.DEFAULT_PORT


def stream_speak_once(
    text: str,
    voice: str = "explain",
    port: int = DEFAULT_PORT,
    stop_event: threading.Event | None = None,
    on_job_id: Callable[[str], None] | None = None,
    stream_preview: bool = True,
    player_factory: Callable[[], audio_out.BaseStreamPlayer] | None = None,
) -> dict:
    """Submit a temporary render to HachiMic and play its 24 kHz PCM stream in real time."""
    if not text or not text.strip():
        return {"skipped": "empty_text"}
    if not backend.is_service_up(port=port, timeout=0.25):
        return {"skipped": "service_not_running"}

    # Verify target port actually runs HachiMic before submitting speech text.
    try:
        st = backend.get_status(port=port, timeout=1.5)
    except Exception:
        return {"skipped": "service_not_hachimic"}
    if not st.get("tts"):
        return {"skipped": "tts_not_installed"}

    resolved_voice = backend.resolve_voice(voice, port=port)
    t0 = time.monotonic()
    job_id = backend.submit_render(
        text=text.strip(),
        voice_id=resolved_voice,
        port=port,
        stream_preview=stream_preview,
    )
    if on_job_id is not None:
        on_job_id(job_id)

    if stop_event is not None and stop_event.is_set():
        backend.cancel_job(job_id, port=port)
        return {"cancelled": True, "job_id": job_id}

    make_player = player_factory or (lambda: audio_out.create_stream_player(audio_out.SAMPLE_RATE, audio_out.CHANNELS))
    player: audio_out.BaseStreamPlayer | None = None
    first_audio_ms: int | None = None
    chunk_count = 0
    total_bytes = 0
    summary: dict = {}
    cancelled = False

    try:
        for kind, payload in backend.iter_stream_events(job_id=job_id, port=port, stop_event=stop_event):
            if stop_event is not None and stop_event.is_set():
                cancelled = True
                backend.cancel_job(job_id, port=port)
                if player is not None:
                    player.abort()
                break
            if kind == "pcm":
                assert isinstance(payload, bytes)
                if first_audio_ms is None:
                    first_audio_ms = round((time.monotonic() - t0) * 1000)
                if player is None:
                    player = make_player()
                player.write(payload)
                chunk_count += 1
                total_bytes += len(payload)
            elif kind == "summary" and isinstance(payload, dict):
                summary = payload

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
    result = summary.get("result") if isinstance(summary, dict) else {}
    if not isinstance(result, dict):
        result = {}
    return {
        "ok": not cancelled and (summary.get("state") in (None, "done")),
        "cancelled": cancelled,
        "job_id": job_id,
        "voice_id": resolved_voice,
        "voice_name": result.get("name"),
        "first_audio_ms": first_audio_ms,
        "total_ms": total_ms,
        "chunks": chunk_count,
        "bytes": total_bytes,
        "delivery": result.get("delivery"),
        "duration": result.get("duration"),
        "infer_ms": result.get("infer_ms"),
        "first_ms": result.get("first_ms"),
        "playable_ms": result.get("playable_ms"),
        "error": summary.get("error") if isinstance(summary, dict) else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="HachiMic direct streaming PCM player")
    parser.add_argument("--text-file", type=Path, help="UTF-8 file containing spoken text")
    parser.add_argument("--voice", default=os.getenv("HACHIMIC_DEFAULT_STYLE", "explain"),
                        help="Style alias (explain/roast/gentle/default), display name, or voice ID")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="HachiMic loopback port")
    parser.add_argument("--backend", default="", help="TTS backend override (auto/hachimic/openai/system)")
    parser.add_argument("--no-preview", action="store_true", help="Disable stream_preview")
    args = parser.parse_args()

    if not args.text_file or not args.text_file.is_file():
        print(json.dumps({"skipped": "missing_text_file"}, ensure_ascii=False))
        return 0
    text = args.text_file.read_text(encoding="utf-8-sig").strip()
    if not text:
        print(json.dumps({"skipped": "empty_text"}, ensure_ascii=False))
        return 0

    if args.backend and args.backend != "hachimic":
        import tts_router
        res = tts_router.speak_once(text=text, voice=args.voice, backend_name=args.backend, port=args.port)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    parts = backend.split_for_hachimic(text)
    last_out: dict = {"skipped": "empty_text"}
    for part in parts:
        last_out = stream_speak_once(
            part,
            voice=args.voice,
            port=args.port,
            stream_preview=not args.no_preview,
        )
        if last_out.get("skipped") or not last_out.get("ok"):
            break
    print(json.dumps(last_out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
