"""Cross-platform zero-dependency 24 kHz mono PCM16 streaming audio output.

Backends (stdlib only, zero third-party packages):
- Windows: native winmm.dll (waveOutOpen/waveOutWrite) with pre-roll silence,
  tail drain silence, and raised-cosine seam de-clicking.
- macOS / Linux: real-time raw PCM pipe via pw-cat / paplay / aplay / ffplay,
  falling back to macOS built-in afplay for complete utterances when no
  streaming CLI tool is installed.
"""
from __future__ import annotations

import array
import ctypes
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import wave

SAMPLE_RATE = 24000
CHANNELS = 1
BITS_PER_SAMPLE = 16

PREROLL_MS = int(os.getenv("HACHIMIC_PREROLL_MS", "80"))
TAIL_SILENCE_MS = int(os.getenv("HACHIMIC_TAIL_SILENCE_MS", "240"))
SEAM_SMOOTH_SAMPLES = 48  # 2.0 ms @ 24 kHz
SEAM_JUMP_THRESHOLD = 400  # ~1.2% full scale
FADE_IN_SAMPLES = 96  # 4.0 ms @ 24 kHz


class PCMConditioner:
    """Stateful lightweight PCM16 smoother that suppresses chunk-seam clicks."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self.block_align = channels * (BITS_PER_SAMPLE // 8)
        self._carry = b""
        self._first_chunk = True
        self._last_sample: int | None = None

    def silence_bytes(self, duration_ms: int) -> bytes:
        if duration_ms <= 0:
            return b""
        return bytes(int(self.sample_rate * duration_ms / 1000) * self.block_align)

    def process(self, pcm: bytes) -> bytes:
        if not pcm:
            return b""
        data = self._carry + pcm
        rem = len(data) % self.block_align
        if rem:
            self._carry = data[-rem:]
            data = data[:-rem]
        else:
            self._carry = b""
        if not data:
            return b""

        samples = array.array("h")
        samples.frombytes(data)
        if not samples:
            return b""

        modified = False
        if self._first_chunk:
            self._first_chunk = False
            n = min(FADE_IN_SAMPLES, len(samples))
            if n > 1 and abs(samples[0]) > 64:
                for i in range(n):
                    gain = 0.5 * (1.0 - math.cos(math.pi * i / n))
                    samples[i] = int(round(samples[i] * gain))
                modified = True
        elif self._last_sample is not None:
            delta = self._last_sample - samples[0]
            if abs(delta) >= SEAM_JUMP_THRESHOLD:
                n = min(SEAM_SMOOTH_SAMPLES, len(samples))
                for i in range(n):
                    decay = 0.5 * (1.0 + math.cos(math.pi * i / n))
                    val = int(round(samples[i] + delta * decay))
                    if val > 32767:
                        val = 32767
                    elif val < -32768:
                        val = -32768
                    samples[i] = val
                modified = True

        self._last_sample = samples[-1]
        return samples.tobytes() if modified else data

    def tail_bytes(self, silence_ms: int = TAIL_SILENCE_MS) -> bytes:
        ramp = array.array("h")
        if self._last_sample and abs(self._last_sample) > 32:
            for i in range(SEAM_SMOOTH_SAMPLES):
                decay = 0.5 * (1.0 + math.cos(math.pi * (i + 1) / SEAM_SMOOTH_SAMPLES))
                ramp.append(int(round(self._last_sample * decay)))
            self._last_sample = 0
        return ramp.tobytes() + self.silence_bytes(silence_ms)


class BaseStreamPlayer:
    """Common interface for platform streaming PCM output backends."""

    def write(self, pcm: bytes) -> None:
        raise NotImplementedError

    def abort(self) -> None:
        raise NotImplementedError

    def drain(self, stop_event: threading.Event | None = None) -> None:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


if sys.platform == "win32":
    WAVE_MAPPER = 0xFFFFFFFF
    WAVE_FORMAT_PCM = 1
    CALLBACK_EVENT = 0x00050000
    WHDR_DONE = 0x00000001

    class WAVEFORMATEX(ctypes.Structure):
        _pack_ = 1
        _fields_ = [
            ("wFormatTag", ctypes.c_uint16),
            ("nChannels", ctypes.c_uint16),
            ("nSamplesPerSec", ctypes.c_uint32),
            ("nAvgBytesPerSec", ctypes.c_uint32),
            ("nBlockAlign", ctypes.c_uint16),
            ("wBitsPerSample", ctypes.c_uint16),
            ("cbSize", ctypes.c_uint16),
        ]

    class WAVEHDR(ctypes.Structure):
        _fields_ = [
            ("lpData", ctypes.c_void_p),
            ("dwBufferLength", ctypes.c_uint32),
            ("dwBytesRecorded", ctypes.c_uint32),
            ("dwUser", ctypes.c_size_t),
            ("dwFlags", ctypes.c_uint32),
            ("dwLoops", ctypes.c_uint32),
            ("lpNext", ctypes.c_void_p),
            ("reserved", ctypes.c_size_t),
        ]

    _winmm = ctypes.WinDLL("winmm")
    _kernel32 = ctypes.WinDLL("kernel32")

    _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
    _kernel32.CreateEventW.restype = ctypes.c_void_p
    _kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CloseHandle.restype = ctypes.c_int

    _winmm.waveOutOpen.argtypes = [
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_uint32,
        ctypes.POINTER(WAVEFORMATEX),
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_uint32,
    ]
    _winmm.waveOutOpen.restype = ctypes.c_uint32
    _winmm.waveOutPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint32]
    _winmm.waveOutPrepareHeader.restype = ctypes.c_uint32
    _winmm.waveOutWrite.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint32]
    _winmm.waveOutWrite.restype = ctypes.c_uint32
    _winmm.waveOutUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(WAVEHDR), ctypes.c_uint32]
    _winmm.waveOutUnprepareHeader.restype = ctypes.c_uint32
    _winmm.waveOutReset.argtypes = [ctypes.c_void_p]
    _winmm.waveOutReset.restype = ctypes.c_uint32
    _winmm.waveOutClose.argtypes = [ctypes.c_void_p]
    _winmm.waveOutClose.restype = ctypes.c_uint32

    class WinMMStreamPlayer(BaseStreamPlayer):
        """Streaming 24 kHz mono PCM16 audio output using native Windows winmm.dll."""

        def __init__(self, sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> None:
            self._cond = PCMConditioner(sample_rate=sample_rate, channels=channels)
            self._hwo = ctypes.c_void_p(0)
            self._event = _kernel32.CreateEventW(None, 0, 0, None)
            if not self._event:
                raise OSError("CreateEventW failed")
            wfx = WAVEFORMATEX(
                wFormatTag=WAVE_FORMAT_PCM,
                nChannels=channels,
                nSamplesPerSec=sample_rate,
                nAvgBytesPerSec=sample_rate * self._cond.block_align,
                nBlockAlign=self._cond.block_align,
                wBitsPerSample=BITS_PER_SAMPLE,
                cbSize=0,
            )
            res = _winmm.waveOutOpen(
                ctypes.byref(self._hwo),
                WAVE_MAPPER,
                ctypes.byref(wfx),
                self._event,
                0,
                CALLBACK_EVENT,
            )
            if res != 0:
                _kernel32.CloseHandle(self._event)
                self._event = None
                raise RuntimeError(f"waveOutOpen failed with code {res}")
            self._inflight: list[tuple[ctypes.Array, WAVEHDR]] = []
            self._closed = False
            self._tail_flushed = False
            preroll = self._cond.silence_bytes(PREROLL_MS)
            if preroll:
                self._submit_raw(preroll)

        def _reap(self) -> None:
            remaining: list[tuple[ctypes.Array, WAVEHDR]] = []
            for buf, hdr in self._inflight:
                if hdr.dwFlags & WHDR_DONE:
                    _winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
                else:
                    remaining.append((buf, hdr))
            self._inflight = remaining

        def _submit_raw(self, data: bytes) -> None:
            if not data:
                return
            buf = ctypes.create_string_buffer(data, len(data))
            hdr = WAVEHDR()
            hdr.lpData = ctypes.addressof(buf)
            hdr.dwBufferLength = len(data)
            res = _winmm.waveOutPrepareHeader(self._hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if res != 0:
                raise RuntimeError(f"waveOutPrepareHeader failed with code {res}")
            res = _winmm.waveOutWrite(self._hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
            if res != 0:
                _winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(hdr), ctypes.sizeof(hdr))
                raise RuntimeError(f"waveOutWrite failed with code {res}")
            self._inflight.append((buf, hdr))

        def write(self, pcm: bytes) -> None:
            if self._closed or not pcm:
                return
            self._reap()
            data = self._cond.process(pcm)
            if data:
                self._submit_raw(data)

        def abort(self) -> None:
            if self._closed or not self._hwo.value:
                return
            _winmm.waveOutReset(self._hwo)
            self._reap()

        def drain(self, stop_event: threading.Event | None = None) -> None:
            if self._closed:
                return
            if not self._tail_flushed and (stop_event is None or not stop_event.is_set()):
                self._tail_flushed = True
                tail = self._cond.tail_bytes(TAIL_SILENCE_MS)
                if tail:
                    self._submit_raw(tail)
            while self._inflight:
                self._reap()
                if not self._inflight:
                    break
                if stop_event is not None and stop_event.is_set():
                    self.abort()
                    break
                _kernel32.WaitForSingleObject(self._event, 30)

        def close(self) -> None:
            if self._closed:
                return
            self._closed = True
            try:
                if self._hwo.value:
                    self._reap()
                    if self._inflight:
                        _winmm.waveOutReset(self._hwo)
                        self._reap()
                    _winmm.waveOutClose(self._hwo)
                    self._hwo = ctypes.c_void_p(0)
            finally:
                if self._event:
                    _kernel32.CloseHandle(self._event)
                    self._event = None


def _find_unix_stream_command(sample_rate: int, channels: int) -> list[str] | None:
    if shutil.which("pw-cat"):
        return [
            "pw-cat", "--playback", "--raw",
            "--format", "s16", "--rate", str(sample_rate), "--channels", str(channels), "-",
        ]
    if shutil.which("paplay"):
        return [
            "paplay", "--raw",
            "--format=s16le", f"--rate={sample_rate}", f"--channels={channels}",
        ]
    if shutil.which("aplay"):
        return [
            "aplay", "-q", "-t", "raw",
            "-f", "S16_LE", "-r", str(sample_rate), "-c", str(channels),
        ]
    if shutil.which("ffplay"):
        return [
            "ffplay", "-v", "quiet", "-nodisp", "-autoexit",
            "-f", "s16le", "-ar", str(sample_rate), "-ac", str(channels), "-",
        ]
    return None


class SubprocessPCMPlayer(BaseStreamPlayer):
    """Streaming raw PCM16 playback via system audio pipe (pw-cat/paplay/aplay/ffplay)."""

    def __init__(self, command: list[str], sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> None:
        self._cond = PCMConditioner(sample_rate=sample_rate, channels=channels)
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._closed = False
        preroll = self._cond.silence_bytes(PREROLL_MS)
        if preroll and self._proc.stdin:
            self._proc.stdin.write(preroll)

    def write(self, pcm: bytes) -> None:
        if self._closed or not pcm or not self._proc.stdin:
            return
        data = self._cond.process(pcm)
        if data:
            try:
                self._proc.stdin.write(data)
                self._proc.stdin.flush()
            except BrokenPipeError:
                pass

    def abort(self) -> None:
        if self._closed:
            return
        try:
            self._proc.terminate()
        except OSError:
            pass

    def drain(self, stop_event: threading.Event | None = None) -> None:
        if self._closed:
            return
        if self._proc.stdin:
            try:
                if stop_event is None or not stop_event.is_set():
                    tail = self._cond.tail_bytes(TAIL_SILENCE_MS)
                    if tail:
                        self._proc.stdin.write(tail)
                self._proc.stdin.close()
            except OSError:
                pass
            self._proc.stdin = None
        while self._proc.poll() is None:
            if stop_event is not None and stop_event.is_set():
                self.abort()
                break
            try:
                self._proc.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                continue

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._proc.stdin:
            try:
                self._proc.stdin.close()
            except OSError:
                pass
            self._proc.stdin = None
        if self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self._proc.kill()
                except OSError:
                    pass


class BufferedAfplayPlayer(BaseStreamPlayer):
    """macOS fallback using built-in afplay when no streaming pipe CLI is installed."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> None:
        self._sample_rate = sample_rate
        self._channels = channels
        self._cond = PCMConditioner(sample_rate=sample_rate, channels=channels)
        self._buf = bytearray()
        self._proc: subprocess.Popen | None = None
        self._closed = False

    def write(self, pcm: bytes) -> None:
        if self._closed or not pcm:
            return
        data = self._cond.process(pcm)
        if data:
            self._buf.extend(data)

    def abort(self) -> None:
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except OSError:
                pass

    def drain(self, stop_event: threading.Event | None = None) -> None:
        if self._closed or not self._buf:
            return
        if stop_event is not None and stop_event.is_set():
            return
        with tempfile.TemporaryDirectory() as folder:
            wav_path = Path(folder) / "speech.wav"
            with wave.open(str(wav_path), "wb") as out:
                out.setnchannels(self._channels)
                out.setsampwidth(BITS_PER_SAMPLE // 8)
                out.setframerate(self._sample_rate)
                out.writeframes(bytes(self._buf) + self._cond.tail_bytes(120))
            self._proc = subprocess.Popen(
                ["afplay", str(wav_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            while self._proc.poll() is None:
                if stop_event is not None and stop_event.is_set():
                    self.abort()
                    break
                try:
                    self._proc.wait(timeout=0.05)
                except subprocess.TimeoutExpired:
                    continue

    def close(self) -> None:
        self._closed = True
        self.abort()


def create_stream_player(sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> BaseStreamPlayer:
    """Create the best zero-dependency PCM streaming player for the current OS."""
    if sys.platform == "win32":
        return WinMMStreamPlayer(sample_rate=sample_rate, channels=channels)
    cmd = _find_unix_stream_command(sample_rate=sample_rate, channels=channels)
    if cmd is not None:
        return SubprocessPCMPlayer(cmd, sample_rate=sample_rate, channels=channels)
    if sys.platform == "darwin" and shutil.which("afplay"):
        return BufferedAfplayPlayer(sample_rate=sample_rate, channels=channels)
    raise RuntimeError(
        "No supported audio output backend found. Install pw-cat, paplay, aplay, or ffplay."
    )
