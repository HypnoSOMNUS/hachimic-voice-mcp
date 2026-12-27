"""Zero-install native OS speech backend (Windows SAPI5 / macOS say / Linux espeak-ng).

Requires zero third-party packages, zero GPU, zero API keys, and zero external servers.
Passes text via UTF-8 temporary files (never inline shell strings) to prevent command
injection and encoding issues across platforms.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

DEFAULT_VOICE = os.getenv("TTS_SYSTEM_VOICE", "").strip()
DEFAULT_RATE = os.getenv("TTS_SYSTEM_RATE", "").strip()


def detect_engine() -> str | None:
    """Return available built-in OS speech engine name or None."""
    if sys.platform == "win32":
        if shutil.which("powershell") or shutil.which("powershell.exe"):
            return "windows-sapi"
        return None
    if sys.platform == "darwin":
        return "macos-say" if shutil.which("say") else None
    for tool in ("espeak-ng", "espeak", "spd-say"):
        if shutil.which(tool):
            return tool
    return None


def is_available() -> bool:
    return detect_engine() is not None


def _windows_sapi_command(text_file: Path, voice: str, rate: str) -> list[str]:
    ps_script = (
        "$ErrorActionPreference='Stop'; "
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$v = $env:HACHIMIC_SYS_VOICE; "
        "if ($v) { try { $s.SelectVoice($v) } catch {} }; "
        "$r = $env:HACHIMIC_SYS_RATE; "
        "if ($r) { try { $s.Rate = [int]$r } catch {} }; "
        "$t = [System.IO.File]::ReadAllText($env:HACHIMIC_SYS_FILE, [System.Text.Encoding]::UTF8); "
        "$s.Speak($t)"
    )
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script]


def speak_once(
    text: str,
    voice: str = "",
    stop_event: threading.Event | None = None,
) -> dict:
    cleaned = (text or "").strip()
    if not cleaned:
        return {"skipped": "empty_text", "backend": "system"}
    engine = detect_engine()
    if not engine:
        return {"skipped": "system_tts_unavailable", "backend": "system"}

    t0 = time.monotonic()
    chosen_voice = (voice or "").strip()
    if chosen_voice.lower() in ("explain", "roast", "gentle", "default", "kimi"):
        chosen_voice = DEFAULT_VOICE
    chosen_rate = DEFAULT_RATE

    cancelled = False
    with tempfile.TemporaryDirectory() as folder:
        txt_path = Path(folder) / "utterance.txt"
        txt_path.write_text(cleaned, encoding="utf-8")

        env = os.environ.copy()
        creationflags = 0
        if engine == "windows-sapi":
            cmd = _windows_sapi_command(txt_path, chosen_voice, chosen_rate)
            env["HACHIMIC_SYS_FILE"] = str(txt_path)
            env["HACHIMIC_SYS_VOICE"] = chosen_voice
            env["HACHIMIC_SYS_RATE"] = chosen_rate
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        elif engine == "macos-say":
            cmd = ["say", "-f", str(txt_path)]
            if chosen_voice:
                cmd.extend(["-v", chosen_voice])
            if chosen_rate:
                cmd.extend(["-r", chosen_rate])
        elif engine in ("espeak-ng", "espeak"):
            cmd = [engine, "-f", str(txt_path)]
            if chosen_voice:
                cmd.extend(["-v", chosen_voice])
        else:  # spd-say
            cmd = ["spd-say", "--wait", "--", cleaned]

        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=env,
            creationflags=creationflags,
        )
        first_audio_ms = round((time.monotonic() - t0) * 1000)
        try:
            while proc.poll() is None:
                if stop_event is not None and stop_event.is_set():
                    cancelled = True
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    break
                time.sleep(0.03)
            _, err_bytes = proc.communicate(timeout=2.0)
        finally:
            if proc.poll() is None:
                proc.kill()

    total_ms = round((time.monotonic() - t0) * 1000)
    err_text = (err_bytes or b"").decode("utf-8", errors="replace").strip()
    ok = (not cancelled) and (proc.returncode == 0)
    return {
        "ok": ok,
        "cancelled": cancelled,
        "backend": "system",
        "engine": engine,
        "voice_name": chosen_voice or engine,
        "first_audio_ms": first_audio_ms,
        "total_ms": total_ms,
        "delivery": "system",
        "error": "" if ok or cancelled else (err_text or f"exit code {proc.returncode}"),
    }
