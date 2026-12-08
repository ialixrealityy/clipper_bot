"""Etapa 2: señales por segundo (audio + chat), normalizadas contra el propio VOD."""

from __future__ import annotations

import numpy as np
from scipy.ndimage import median_filter, uniform_filter1d

from .audio import rms_per_hop
from .util import log, read_json, write_json


def robust_z(x: np.ndarray) -> np.ndarray:
    """z-score robusto (mediana/MAD). Cae a la desviación típica si el MAD es ~0."""
    x = np.asarray(x, dtype=np.float64)
    med = np.median(x)
    scale = np.median(np.abs(x - med)) * 1.4826
    if scale < 1e-6:
        scale = float(np.std(x))
    if scale < 1e-6:
        return np.zeros_like(x)
    return (x - med) / scale


def _odd(n: float) -> int:
    n = max(1, int(round(n)))
    return n if n % 2 == 1 else n + 1


def _shift_left(x: np.ndarray, n: int) -> np.ndarray:
    """Adelanta la señal n muestras (el chat reacciona tarde)."""
    if n <= 0:
        return x
    out = np.zeros_like(x)
    if n < len(x):
        out[:-n] = x[n:]
    return out


def heatmap_series(points: list[dict], n: int, hop: float, ignore_first: bool = True) -> list[float] | None:
    """Heatmap de YouTube (~100 tramos) -> señal por segundo, normalizada como las demás.

    Se interpola entre los centros de los tramos para que la curva sea suave. El primer tramo
    casi siempre sale alto (todo el mundo ve el principio), así que por defecto se neutraliza.
    """
    pts = sorted((p for p in points or [] if p["end"] > p["start"]), key=lambda p: p["start"])
    if len(pts) < 3 or n <= 0:
        return None
    centers = np.array([(p["start"] + p["end"]) / 2 for p in pts])
    values = np.array([p["value"] for p in pts], dtype=np.float64)
    if ignore_first:
        values[0] = np.median(values)
    t = np.arange(n) * hop + hop / 2
    z = robust_z(np.interp(t, centers, values))
    return np.round(z, 2).tolist()


def compute(audio_path, chat_times, scfg: dict) -> dict:
    hop = float(scfg["hop_seconds"])
    rms = rms_per_hop(audio_path, hop)
    n = len(rms)
    if n == 0:
        raise SystemExit("signals: el audio está vacío.")

    db = 20.0 * np.log10(rms + 1e-5)
    baseline = median_filter(
        db, size=_odd(scfg["burst_baseline_seconds"] / hop), mode="nearest"
    )

    out = {
        "hop": hop,
        "n": int(n),
        "audio_energy": robust_z(db),            # volumen alto respecto al VOD
        "audio_burst": robust_z(db - baseline),  # subida brusca respecto a su entorno
    }

    if chat_times is not None and len(chat_times) > 0:
        t = np.asarray(chat_times, dtype=np.float64)
        idx = (t / hop).astype(int)
        idx = idx[(idx >= 0) & (idx < n)]
        counts = np.bincount(idx, minlength=n).astype(np.float64)[:n]
        smooth = uniform_filter1d(
            counts, size=max(1, int(round(scfg["chat_smooth_seconds"] / hop))), mode="nearest"
        )
        z = robust_z(np.log1p(smooth))
        out["chat_rate"] = _shift_left(z, int(round(scfg["chat_delay_seconds"] / hop)))

    for k, v in list(out.items()):
        if isinstance(v, np.ndarray):
            out[k] = np.round(v, 2).tolist()
    return out


def outputs(ctx):
    return [ctx.dir / "signals.json"]


def run(ctx) -> None:
    out = ctx.dir / "signals.json"
    if out.exists():
        log("signals: ya hecho, se salta")
        return
    audio = ctx.dir / "audio.wav"
    if not audio.exists():
        raise SystemExit("signals: falta audio.wav (¿se ejecutó la etapa download?)")
    chat = read_json(ctx.dir / "chat.json") if (ctx.dir / "chat.json").exists() else {}
    times = chat.get("times") or None
    log(f"signals: analizando audio{' + chat (' + str(len(times)) + ' mensajes)' if times else ' (sin chat)'}")
    sig = compute(audio, times, ctx.cfg["signals"])
    write_json(out, sig, indent=None)
    log(f"signals: {sig['n']} s analizados")
