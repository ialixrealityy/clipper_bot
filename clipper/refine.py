"""Etapa 5: ajusta inicio y fin de cada clip a límites de frase (puntuación y pausas de Whisper)."""

from __future__ import annotations

import re

from .transcribe import window_key
from .util import log, read_json, write_json


def load_transcripts(ctx) -> dict:
    p = ctx.dir / "transcripts.json"
    return read_json(p)["items"] if p.exists() else {}


def effective_windows(ctx) -> list[dict]:
    """Ventanas de los candidatos con inicio/fin refinados si existen.

    Cada ventana conserva orig_start/orig_end: son la clave con la que se guardó su transcripción.
    """
    cands = read_json(ctx.dir / "candidates.json")["candidates"]
    p = ctx.dir / "refined.json"
    ref = read_json(p)["items"] if p.exists() else {}
    out = []
    for c in cands:
        w = dict(c)
        w["orig_start"], w["orig_end"] = c["start"], c["end"]
        r = ref.get(str(c["id"]))
        w["refined"] = bool(r)
        if r:
            w["start"], w["end"] = r["start"], r["end"]
        out.append(w)
    return out


STRONG_END = re.compile(r"[.!?…]+[\"')\]]*$")   # fin de frase
WEAK_END = re.compile(r"[,;:]+[\"')\]]*$")        # pausa dentro de la frase
STRONG_BONUS = 0.75  # un fin de frase vale algo más que una pausa débil, sin pasarse de lejos


def _flat_words(item: dict) -> list[tuple[float, float, str]]:
    """Todas las palabras (inicio, fin, texto) en orden. Sin timestamps por palabra, usa los segmentos."""
    out = []
    for seg in item.get("segments", []):
        words = seg.get("words") or []
        if words:
            out.extend((float(w["start"]), float(w["end"]), str(w.get("w", "")).strip()) for w in words)
        elif seg.get("text", "").strip():
            out.append((float(seg["start"]), float(seg["end"]), seg["text"].strip()))
    out.sort()
    return out


def boundaries(words: list[tuple[float, float, str]], pause: float):
    """Posibles inicios y finales. Devuelve (starts, ends) con ends = [(tiempo, fuerte)]."""
    starts, ends = [], []
    n = len(words)
    for i, (s, e, t) in enumerate(words):
        if i == 0 or s - words[i - 1][1] >= pause or STRONG_END.search(words[i - 1][2]) \
                or WEAK_END.search(words[i - 1][2]):
            starts.append(s)
        if i < n - 1:  # la última palabra no cuenta: el audio pudo cortarla
            strong = bool(STRONG_END.search(t))
            if strong or WEAK_END.search(t) or words[i + 1][0] - e >= pause:
                ends.append((e, strong))
    return starts, ends


def refine_manual(c: dict, words, rcfg: dict, audio_end: float) -> dict | None:
    """Clip importado: respeta lo elegido y solo lo encaja al comienzo/fin de frase más cercano.

    Sin límite de duración: quien lo eligió decide cuánto dura.
    """
    starts, ends = boundaries(words, float(rcfg["pause_seconds"]))
    o_start, o_end = float(c["start"]), float(c["end"])
    lead = float(c.get("lead", 0))
    first = words[0][0] if lead > 0 else None  # la 1ª palabra transcrita puede ir a mitad de frase
    near = [x for x in starts if o_start - lead <= x <= o_start + 2.0 and x != first]
    start = min(near, key=lambda x: abs(x - o_start)) if near else o_start
    start = max(0.0, start - rcfg["pad_before"])
    hi = min(audio_end - 0.4, o_end + rcfg["search_before"])
    cand_ends = [(e, st) for e, st in ends if o_end - rcfg["search_before"] <= e <= hi and e > start + 3]
    end = o_end
    if cand_ends:
        end = min(cand_ends, key=lambda x: (abs(x[0] - o_end) - (STRONG_BONUS if x[1] else 0.0), -x[0]))[0]
        end += rcfg["pad_after"]
    if end - start < 3:
        return None
    return {"start": round(start, 2), "end": round(end, 2)}


def refine_window(c: dict, item: dict, rcfg: dict) -> dict | None:
    """Devuelve {'start','end'} refinados para el candidato c, o None si no se puede mejorar."""
    words = _flat_words(item)
    if not words:
        return None
    if c.get("manual"):
        return refine_manual(c, words, rcfg, float(item.get("audio_end", c["end"])))
    starts, ends = boundaries(words, float(rcfg["pause_seconds"]))
    o_start, o_end, peak = float(c["start"]), float(c["end"]), float(c["peak"])
    audio_end = float(item.get("audio_end", o_end))

    # Inicio: primera frase que arranca limpia (la ventana puede empezar a mitad de una frase en marcha).
    start = o_start
    for s in starts:
        if s >= o_start + 0.5:
            if s - o_start <= rcfg["max_start_shift"] and s <= peak - 3.0:
                start = s
            break
    start = max(0.0, start - rcfg["pad_before"])

    # Fin: el final de frase más cercano al fin original (sin pasarse del audio transcrito).
    lo = max(peak + 3.0, o_end - rcfg["search_before"])
    cand_ends = [(e, st) for e, st in ends if lo <= e <= audio_end - 0.4]
    end = o_end
    if cand_ends:
        end = min(cand_ends, key=lambda x: (abs(x[0] - o_end) - (STRONG_BONUS if x[1] else 0.0), -x[0]))[0]
        end += rcfg["pad_after"]
    else:  # sin pausas ni puntuación: al menos no cortar una palabra por la mitad
        word_ends = [e for _, e, _ in words[:-1] if lo <= e <= audio_end - 0.4]
        if word_ends:
            end = min(word_ends, key=lambda e: abs(e - o_end)) + rcfg["pad_after"]

    dur = end - start
    if dur < rcfg["min_clip_seconds"]:
        return None
    if dur > rcfg["max_clip_seconds"]:
        end = start + rcfg["max_clip_seconds"]
    return {"start": round(start, 2), "end": round(end, 2)}


def outputs(ctx):
    return [ctx.dir / "refined.json"]


def run(ctx) -> None:
    out = ctx.dir / "refined.json"
    rcfg = ctx.cfg["refine"]
    cpath = ctx.dir / "candidates.json"
    if not cpath.exists():
        raise SystemExit("refine: falta candidates.json")
    if not rcfg["enabled"]:
        out.unlink(missing_ok=True)
        log("refine: desactivado")
        return
    tx = load_transcripts(ctx)
    items, n_ok = {}, 0
    for c in read_json(cpath)["candidates"]:
        item = tx.get(window_key(c))
        r = refine_window(c, item, rcfg) if item else None
        if r:
            items[str(c["id"])] = {**r, "orig_start": c["start"], "orig_end": c["end"]}
            n_ok += 1
    write_json(out, {"items": items})
    if not tx:
        log("refine: sin transcripciones, se mantienen las ventanas originales")
    else:
        log(f"refine: {n_ok}/{len(read_json(cpath)['candidates'])} clips ajustados a límites de frase")
