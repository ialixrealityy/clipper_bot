"""Subtítulos ASS animados: grupos de pocas palabras con la palabra activa resaltada."""

from __future__ import annotations

import re

SENTENCE_END = re.compile(r"[.!?…]$")


def ass_bgr(rgb: str) -> str:
    """'RRGGBB' -> 'BBGGRR' (el orden de color de ASS)."""
    rgb = rgb.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", rgb):
        raise SystemExit(f"Color inválido en la configuración: {rgb!r} (usa RRGGBB, p. ej. FFD400)")
    return rgb[4:6] + rgb[2:4] + rgb[0:2]


def ass_time(t: float) -> str:
    cs = int(round(max(0.0, t) * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def clean_text(text: str, upper: bool) -> str:
    t = re.sub(r"[{}\\\r\n]", "", text).strip()
    return t.upper() if upper else t


def prepare_words(words: list[dict], duration: float, upper: bool) -> list[dict]:
    """Palabras con tiempos relativos al clip, saneadas y ordenadas."""
    out = []
    for w in words:
        text = clean_text(w.get("w", ""), upper)
        if not text:
            continue
        s, e = float(w["start"]), float(w["end"])
        e = max(e, s + 0.08)
        if e <= 0 or s >= duration:
            continue
        out.append({"t": text, "s": max(0.0, s), "e": min(e, duration)})
    out.sort(key=lambda x: x["s"])
    for a, b in zip(out, out[1:]):  # sin solapes: cada palabra termina antes de la siguiente
        if a["e"] > b["s"]:
            a["e"] = max(a["s"] + 0.05, b["s"])
    return out


def group_words(words: list[dict], per_line: int, max_chars: int, max_gap: float = 0.8) -> list[list[dict]]:
    groups: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        if cur:
            chars = sum(len(x["t"]) for x in cur) + len(cur) + len(w["t"])
            gap = w["s"] - cur[-1]["e"]
            if len(cur) >= per_line or chars > max_chars or gap > max_gap or SENTENCE_END.search(cur[-1]["t"]):
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def build_ass(words: list[dict], scfg: dict, width: int, height: int, duration: float,
              margin_v: int) -> str:
    """words: lista de {'w','start','end'} con tiempos ya relativos al inicio del clip."""
    prepared = prepare_words(words, duration, scfg["uppercase"])
    groups = group_words(prepared, int(scfg["words_per_line"]), int(scfg["max_chars_per_line"]))
    base = ass_bgr(scfg["color"])
    hi = ass_bgr(scfg["highlight"])

    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{scfg['font']},{int(scfg['size'])},&H00{base},&H00{base},&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{int(scfg['outline'])},2,2,60,60,{int(margin_v)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for gi, g in enumerate(groups):
        next_start = groups[gi + 1][0]["s"] if gi + 1 < len(groups) else duration
        for i, w in enumerate(g):
            start = w["s"]
            if i + 1 < len(g):
                end = g[i + 1]["s"]
            else:
                end = min(w["e"] + 0.25, next_start, duration)
            if end - start < 0.05:
                end = min(duration, start + 0.05)
            parts = []
            for j, x in enumerate(g):
                if j == i:
                    parts.append(f"{{\\1c&H{hi}&\\fscx112\\fscy112}}{x['t']}{{\\r}}")
                else:
                    parts.append(x["t"])
            lines.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Default,,0,0,0,,{' '.join(parts)}")
    return head + "\n".join(lines) + "\n"
