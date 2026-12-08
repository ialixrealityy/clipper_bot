"""Etapa 3: combina señales, detecta picos y abre ventanas candidatas."""

from __future__ import annotations

import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import find_peaks

from .signals import heatmap_series
from .util import log, read_json, write_json

LABELS = {
    "audio_energy": "volumen alto",
    "audio_burst": "subida brusca de audio",
    "chat_rate": "pico de chat",
    "heatmap": "lo más repetido en YouTube",
}


def add_heatmap(sig: dict, heat: dict | None, ccfg: dict) -> str:
    """Añade la señal 'heatmap' a sig si el vídeo la tiene. Devuelve el estado para el log."""
    if not heat:
        return "sin datos"
    series = None
    if heat.get("status") == "ok":
        series = heatmap_series(heat.get("points", []), int(sig["n"]), float(sig["hop"]),
                                ccfg.get("heatmap_ignore_first", True))
    if series is None:
        return heat.get("status", "sin datos")
    sig["heatmap"] = series
    return "ok"


def find_candidates(sig: dict, ccfg: dict) -> dict:
    hop = float(sig["hop"])
    n = int(sig["n"])
    duration = n * hop

    parts: dict[str, tuple[np.ndarray, float]] = {}
    total = np.zeros(n)
    wsum = 0.0
    for name, w in ccfg["weights"].items():
        if w <= 0 or name not in sig:
            continue
        z = np.clip(np.asarray(sig[name], dtype=np.float64), -2.0, ccfg["z_clip"])
        parts[name] = (z, float(w))
        total += w * z
        wsum += w
    if wsum == 0:
        raise SystemExit("candidates: no hay ninguna señal con peso > 0 disponible.")

    score = total / wsum
    smooth = uniform_filter1d(
        score, size=max(1, int(round(ccfg["smooth_seconds"] / hop))), mode="nearest"
    )

    dist = max(1, int(round(ccfg["min_peak_distance_seconds"] / hop)))
    idx, props = find_peaks(smooth, height=ccfg["min_score"], distance=dist)
    order = np.argsort(-props["peak_heights"]) if len(idx) else []

    accepted: list[dict] = []
    near = max(1, int(round(3.0 / hop)))
    for k in order:
        i = int(idx[k])
        peak = i * hop
        start = max(0.0, peak - ccfg["pre_seconds"])
        end = min(duration, peak + ccfg["post_seconds"])
        if end - start < ccfg["min_clip_seconds"]:
            continue
        if any(not (end <= a["start"] or start >= a["end"]) for a in accepted):
            continue

        lo, hi = max(0, i - near), min(n, i + near + 1)
        contrib = {name: round(float(z[lo:hi].max()), 1) for name, (z, _) in parts.items()}
        ranked = sorted(
            ((contrib[nm] * parts[nm][1], nm) for nm in contrib if contrib[nm] >= 1.0),
            reverse=True,
        )[:2]
        reason = ", ".join(f"{LABELS.get(nm, nm)} (z={contrib[nm]})" for _, nm in ranked)

        accepted.append(
            {
                "id": len(accepted) + 1,  # ranking por puntuación (1 = mejor)
                "peak": round(peak, 1),
                "start": round(start, 1),
                "end": round(end, 1),
                "score": round(float(smooth[i]), 2),
                "signals": contrib,
                "reason": reason or "señal débil",
            }
        )
        if len(accepted) >= ccfg["max_candidates"]:
            break

    # curva reducida (máximo por tramo de ~10 s) para dibujarla en el informe
    b = max(1, int(round(10.0 / hop)))
    pad = (-n) % b
    padded = np.concatenate([smooth, np.full(pad, smooth.min())]) if pad else smooth
    curve = padded.reshape(-1, b).max(axis=1)

    return {
        "duration": duration,
        "peaks_found": int(len(idx)),
        "curve_hop": b * hop,
        "curve": np.round(curve, 2).tolist(),
        "candidates": accepted,
    }


def outputs(ctx):
    return [ctx.dir / "candidates.json"]


def run_manual(ctx, out) -> None:
    from .manual import build_candidates, parse_clips

    src = ctx.cfg["candidates"]["manual_file"]
    try:
        text = open(src, encoding="utf-8").read()
        clips = parse_clips(text)
        sp = ctx.dir / "signals.json"
        sig = read_json(sp) if sp.exists() else None
        duration = float(ctx.meta.get("duration") or 0) or (sig["n"] * sig["hop"] if sig else None)
        cands = build_candidates(clips, duration)
    except (OSError, ValueError) as e:
        raise SystemExit(f"candidates: no se pudieron importar los clips: {e}")
    write_json(ctx.dir / "manual_clips.json", {"clips": clips})
    res = {"duration": duration or max(c["end"] for c in cands), "peaks_found": 0, "manual": True,
           "curve_hop": 10.0, "curve": [], "heatmap": None, "candidates": cands}
    write_json(out, res)
    log(f"candidates: {len(cands)} clips importados (modo manual)")


def run(ctx) -> None:
    out = ctx.dir / "candidates.json"
    manual = bool(ctx.cfg["candidates"].get("manual_file"))
    if manual:  # importar es instantáneo: siempre se rehace con el archivo actual
        return run_manual(ctx, out)
    if out.exists() and not read_json(out).get("manual"):
        log("candidates: ya hecho, se salta")
        return
    sp = ctx.dir / "signals.json"
    if not sp.exists():
        raise SystemExit("candidates: falta signals.json (¿se ejecutó la etapa signals?)")
    sig = read_json(sp)
    hp = ctx.dir / "heatmap.json"
    hstate = add_heatmap(sig, read_json(hp) if hp.exists() else None, ctx.cfg["candidates"])
    w = ctx.cfg["candidates"]["weights"]
    log("candidates: pesos " + ", ".join(f"{k}={v}" for k, v in w.items()) + f" · heatmap: {hstate}")
    res = find_candidates(sig, ctx.cfg["candidates"])
    res["heatmap"] = hstate
    write_json(out, res)
    n = len(res["candidates"])
    log(f"candidates: {res['peaks_found']} picos -> {n} candidatos")
    if n == 0:
        log("candidates: ninguno supera min_score; bájalo en config.yaml (candidates.min_score)")
