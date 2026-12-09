from __future__ import annotations

import io
import math
import os
import struct
import wave
from functools import lru_cache

try:
    import winsound
except ImportError:  # pragma: no cover - non-Windows
    winsound = None  # type: ignore[assignment]

_SOUNDS_ENABLED = True


def is_sounds_enabled() -> bool:
    return _SOUNDS_ENABLED


def set_sounds_enabled(enabled: bool) -> None:
    global _SOUNDS_ENABLED
    _SOUNDS_ENABLED = bool(enabled)


def _render_wav(samples: list[float], sample_rate: int = 22050) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        pcm = bytearray()
        for s in samples:
            clamped = max(-1.0, min(1.0, s))
            pcm.extend(struct.pack("<h", int(clamped * 32767)))
        wf.writeframes(bytes(pcm))
    return buf.getvalue()


@lru_cache(maxsize=16)
def _build_sound(kind: str) -> bytes:
    sr = 22050
    if kind == "step":
        n = int(sr * 0.036)
        samples = []
        for i in range(n):
            t = i / sr
            env = math.exp(-t * 95.0) * min(1.0, i / (sr * 0.003))
            freq = 460.0 - 150.0 * (i / max(1, n))
            samples.append(0.11 * env * math.sin(2.0 * math.pi * freq * t))
        return _render_wav(samples, sr)
    if kind == "flip":
        n = int(sr * 0.085)
        samples = []
        for i in range(n):
            t = i / sr
            env = math.sin(math.pi * (i / max(1, n))) ** 1.3
            freq = 260.0 + 240.0 * (i / max(1, n))
            samples.append(0.12 * env * math.sin(2.0 * math.pi * freq * t))
        return _render_wav(samples, sr)
    if kind == "open_case":
        n = int(sr * 0.11)
        samples = []
        for i in range(n):
            t = i / sr
            click = math.exp(-t * 140.0) * math.sin(2.0 * math.pi * 1120.0 * t)
            whoosh = math.sin(math.pi * (i / max(1, n))) ** 1.4 * math.sin(2.0 * math.pi * (220.0 + 180.0 * (i / max(1, n))) * t)
            samples.append(0.10 * click + 0.08 * whoosh)
        return _render_wav(samples, sr)
    if kind == "open_cardboard":
        n = int(sr * 0.12)
        samples = []
        for i in range(n):
            t = i / sr
            env = math.sin(math.pi * (i / max(1, n))) ** 1.2
            rustle = math.sin(2.0 * math.pi * (160.0 + 90.0 * math.sin(t * 95.0)) * t)
            samples.append(0.11 * env * rustle)
        return _render_wav(samples, sr)
    if kind == "eject_media":
        n = int(sr * 0.13)
        samples = []
        for i in range(n):
            t = i / sr
            pop = math.exp(-t * 110.0) * math.sin(2.0 * math.pi * 880.0 * t)
            glide = math.sin(math.pi * (i / max(1, n))) ** 1.3 * math.sin(2.0 * math.pi * (320.0 + 280.0 * (i / max(1, n))) * t)
            samples.append(0.09 * pop + 0.08 * glide)
        return _render_wav(samples, sr)
    if kind == "insert_media":
        n = int(sr * 0.09)
        samples = []
        for i in range(n):
            t = i / sr
            snap = math.exp(-t * 145.0) * math.sin(2.0 * math.pi * 1240.0 * t)
            samples.append(0.11 * snap)
        return _render_wav(samples, sr)
    if kind == "open_steelbook":
        n = int(sr * 0.14)
        samples = []
        for i in range(n):
            t = i / sr
            ring = math.exp(-t * 28.0) * (0.6 * math.sin(2.0 * math.pi * 1680.0 * t) + 0.4 * math.sin(2.0 * math.pi * 2540.0 * t))
            latch = math.exp(-t * 160.0) * math.sin(2.0 * math.pi * 1420.0 * t)
            samples.append(0.09 * ring + 0.09 * latch)
        return _render_wav(samples, sr)
    if kind == "open_cartridge":
        n = int(sr * 0.08)
        samples = []
        for i in range(n):
            t = i / sr
            snap = math.exp(-t * 185.0) * math.sin(2.0 * math.pi * 920.0 * t)
            thud = math.exp(-t * 95.0) * math.sin(2.0 * math.pi * 210.0 * t)
            samples.append(0.11 * snap + 0.07 * thud)
        return _render_wav(samples, sr)
    if kind == "disc_spin":
        n = int(sr * 0.24)
        samples = []
        for i in range(n):
            t = i / sr
            env = math.sin(math.pi * (i / max(1, n))) ** 1.1
            freq = 135.0 + 185.0 * (i / max(1, n))
            samples.append(0.06 * env * math.sin(2.0 * math.pi * freq * t))
        return _render_wav(samples, sr)
    if kind == "launch":
        n = int(sr * 0.19)
        samples = []
        for i in range(n):
            t = i / sr
            env1 = math.exp(-t * 18.0) * min(1.0, i / (sr * 0.006))
            env2 = math.exp(-max(0.0, t - 0.045) * 16.0) if t >= 0.045 else 0.0
            s = 0.09 * env1 * math.sin(2.0 * math.pi * 440.0 * t)
            s += 0.09 * env2 * math.sin(2.0 * math.pi * 659.25 * t)
            samples.append(s)
        return _render_wav(samples, sr)
    return b""


def play_ui_sound(kind: str) -> None:
    if not _SOUNDS_ENABLED or winsound is None:
        return
    if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
        return
    wav = _build_sound(kind)
    if not wav:
        return
    try:
        winsound.PlaySound(
            wav,
            winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
    except RuntimeError:
        pass
