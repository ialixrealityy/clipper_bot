"""Clips elegidos a mano (o por un LLM): convierte el texto importado en candidatos.

Formatos aceptados (se pueden mezclar con texto libre; las líneas sin dos tiempos se ignoran):
  00:12:31 - 00:13:05 | Título del clip
  12:31-13:05 Título           (MM:SS)
  [00:12:31] -> [00:13:05] título
  JSON: [{"start": "00:12:31", "end": "00:13:05", "title": "..."}]   (start/end en segundos o HH:MM:SS)
"""

from __future__ import annotations

import json
import re

TS = r"\d{1,2}(?::\d{1,2}){1,2}(?:[.,]\d+)?"
LINE = re.compile(rf"\[?({TS})\]?\s*(?:-|–|—|->|→|a|to|hasta)?\s*\[?({TS})\]?\s*[|:\-–—]*\s*(.*)$", re.I)

LEAD_SECONDS = 2.0  # se transcribe un poco antes del inicio para poder encajarlo en el comienzo de frase


def parse_time(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", ".")
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    if not re.fullmatch(TS, s):
        raise ValueError(f"tiempo no válido: {v!r}")
    parts = [float(p) for p in s.split(":")]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def _from_json(text: str):
    m = re.search(r"[\[{].*[\]}]", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return None
    if isinstance(obj, dict):
        obj = obj.get("clips") or obj.get("items") or [obj]
    if not isinstance(obj, list):
        return None
    out = []
    for i, it in enumerate(obj, 1):
        if not isinstance(it, dict):
            continue
        s = it.get("start", it.get("inicio"))
        e = it.get("end", it.get("fin"))
        if s is None or e is None:
            raise ValueError(f"clip {i} del JSON sin start/end")
        title = it.get("title") or it.get("titulo") or it.get("título") or it.get("reason") or ""
        out.append((parse_time(s), parse_time(e), str(title).strip(), f"clip {i} del JSON"))
    return out


def parse_clips(text: str) -> list[dict]:
    """Devuelve [{start, end, title}] en el orden dado. Lanza ValueError con un mensaje claro."""
    text = (text or "").strip()
    if not text:
        raise ValueError("No hay clips que importar.")
    rows = _from_json(text) if text.lstrip()[:1] in "[{" or "```" in text else None
    if rows is None:
        rows = []
        for n, raw in enumerate(text.splitlines(), 1):
            m = LINE.search(raw.strip().strip("`*"))  # busca los tiempos en cualquier parte de la línea
            if m:
                rows.append((parse_time(m.group(1)), parse_time(m.group(2)),
                             m.group(3).strip().strip('"“”'), f"línea {n}"))
    if not rows:
        raise ValueError("No encuentro clips. Usa una línea por clip: 00:12:31 - 00:13:05 | título")
    clips = []
    for s, e, title, where in rows:
        if e <= s:
            raise ValueError(f"{where}: el fin ({e:.0f}s) no es posterior al inicio ({s:.0f}s)")
        if e - s < 3:
            raise ValueError(f"{where}: el clip dura menos de 3 s")
        clips.append({"start": round(s, 2), "end": round(e, 2), "title": title})
    return clips


def build_candidates(clips: list[dict], duration: float | None) -> list[dict]:
    out = []
    for i, c in enumerate(clips, 1):
        s, e = c["start"], c["end"]
        if duration:
            if s >= duration:
                raise ValueError(f"clip {i}: empieza ({s:.0f}s) después del final del vídeo ({duration:.0f}s)")
            e = min(e, duration)
        title = c.get("title") or ""
        out.append({
            "id": i,
            "manual": True,
            "lead": round(min(LEAD_SECONDS, s), 2),
            "peak": round((s + e) / 2, 1),
            "start": round(s, 2),
            "end": round(e, 2),
            "score": None,
            "signals": {},
            "title": title,
            "reason": f"importado: {title}" if title else "importado",
        })
    return out
