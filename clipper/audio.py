from __future__ import annotations

import wave

import numpy as np


def read_wav_segment(path, start: float, end: float) -> np.ndarray:
    """Lee [start, end) segundos de un WAV PCM16 como float32 mono en [-1, 1]."""
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        total = w.getnframes()
        s = max(0, min(total, int(round(start * sr))))
        e = max(s, min(total, int(round(end * sr))))
        w.setpos(s)
        raw = w.readframes(e - s)
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x


def rms_per_hop(path, hop: float = 1.0, chunk_hops: int = 600) -> np.ndarray:
    """RMS por tramo de `hop` segundos, leyendo el WAV en bloques (poca memoria)."""
    out: list[float] = []
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        hop_n = max(1, int(round(sr * hop)))
        frames_per_chunk = hop_n * chunk_hops
        leftover = np.zeros(0, dtype=np.float32)
        while True:
            raw = w.readframes(frames_per_chunk)
            if not raw:
                break
            x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            if ch > 1:
                x = x.reshape(-1, ch).mean(axis=1)
            x = np.concatenate([leftover, x])
            n = len(x) // hop_n
            if n:
                blocks = x[: n * hop_n].reshape(n, hop_n)
                out.extend(np.sqrt((blocks**2).mean(axis=1)).tolist())
            leftover = x[n * hop_n :]
        if len(leftover) >= hop_n // 2 and len(leftover) > 0:
            out.append(float(np.sqrt((leftover**2).mean())))
    return np.asarray(out, dtype=np.float64)
