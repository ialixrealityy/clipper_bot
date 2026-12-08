"""Transcripción completa del vídeo (opcional): para leerla o dársela a un LLM que elija los clips.

Se procesa por tramos y se guarda tras cada uno, así que se puede interrumpir y continuar.
Salidas en workdir/<id>/:
  transcript_full.json   segmentos con tiempos (para reutilizar)
  transcript.txt         texto con marcas [HH:MM:SS]
  transcript_llm.txt     el mismo texto precedido de instrucciones para un LLM
"""

from __future__ import annotations

import time
import wave

from .audio import read_wav_segment
from .transcribe import DEFAULT_PROMPTS
from .util import hms, log, read_json, write_json

CHUNK_SECONDS = 600  # 10 min por tramo: progreso visible y reanudable

LLM_PROMPT = """Eres editor de clips virales para TikTok, YouTube Shorts e Instagram Reels.
Abajo tienes la transcripción de un vídeo{title}. Cada línea empieza con el momento [HH:MM:SS] en que se dice.

Elige los {n} mejores momentos para clips verticales cortos. Busca: humor, reacciones fuertes,
sorpresas, frases memorables, momentos tensos o absurdos, y que el clip se entienda sin contexto.
- Cada clip debe durar entre 15 y 60 segundos.
- Empieza justo antes de lo interesante (gancho en los primeros 3 segundos) y termina al acabar la frase.
- Los clips no deben solaparse.
- Ordénalos del mejor al peor.

Responde SOLO con una línea por clip, con este formato exacto:
HH:MM:SS - HH:MM:SS | título corto del clip

Ejemplo:
00:12:31 - 00:13:05 | Se le escapa la policía por un pelo

TRANSCRIPCIÓN:
"""


def _duration(path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def _load_model(tcfg: dict):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise SystemExit("fulltext: falta faster-whisper. Instala con: pip install faster-whisper")
    log(f"fulltext: cargando modelo '{tcfg['model']}' ({tcfg['compute_type']}, CPU). "
        "La primera vez descarga el modelo.")
    return WhisperModel(tcfg["model"], device="cpu", compute_type=tcfg["compute_type"],
                        cpu_threads=tcfg["cpu_threads"])


def to_text(segments: list[dict]) -> str:
    # floor del segundo: el clip que el LLM elija empieza como mucho 1 s antes, nunca a mitad de palabra
    return "\n".join(f"[{hms(int(s['start']))}] {s['text']}" for s in segments if s["text"].strip())


def write_texts(ctx, data: dict) -> None:
    txt = to_text(data["segments"])
    (ctx.dir / "transcript.txt").write_text(txt + "\n", encoding="utf-8")
    title = ctx.meta.get("title")
    header = LLM_PROMPT.format(title=f' ("{title}")' if title else "",
                               n=int(ctx.cfg["cut"].get("top_k") or 10))
    (ctx.dir / "transcript_llm.txt").write_text(header + txt + "\n", encoding="utf-8")


def outputs(ctx):
    return [ctx.dir / "transcript_full.json", ctx.dir / "transcript.txt", ctx.dir / "transcript_llm.txt"]


def run(ctx, model=None) -> None:
    tcfg = ctx.cfg["transcribe"]
    audio = ctx.dir / "audio.wav"
    if not audio.exists():
        raise SystemExit("fulltext: falta audio.wav (¿se ejecutó la etapa download?)")
    path = ctx.dir / "transcript_full.json"
    total = _duration(audio)
    cfg_prompt = tcfg.get("initial_prompt", "auto") or None

    data = read_json(path) if path.exists() else None
    if data and (data.get("model") != tcfg["model"] or data.get("prompt_cfg") != cfg_prompt):
        data = None  # cambió el modelo o el prompt: se rehace
    if data is None:
        data = {"model": tcfg["model"], "prompt_cfg": cfg_prompt, "language": tcfg["language"],
                "done_until": 0.0, "duration": round(total, 2), "segments": []}

    if data["done_until"] >= total - 0.5:
        log("fulltext: ya hecho, se salta")
        write_texts(ctx, data)
        return

    model = model or _load_model(tcfg)
    t = float(data["done_until"])
    n_chunks = max(1, int(-(-total // CHUNK_SECONDS)))
    while t < total - 0.5:
        t0 = time.time()
        end = min(total, t + CHUNK_SECONDS)
        x = read_wav_segment(audio, t, end)
        lang = data.get("language")
        if lang is None and cfg_prompt == "auto":
            try:
                lang = model.detect_language(x)[0]
            except Exception as e:
                log(f"fulltext: no se pudo detectar el idioma ({type(e).__name__}); sin prompt automático")
        prompt = DEFAULT_PROMPTS.get(lang) if cfg_prompt == "auto" else cfg_prompt
        segments, info = model.transcribe(x, language=lang, initial_prompt=prompt,
                                          beam_size=tcfg["beam_size"], vad_filter=tcfg["vad_filter"])
        for s in segments:
            text = s.text.strip()
            if text:
                data["segments"].append({"start": round(t + s.start, 2), "end": round(t + s.end, 2),
                                         "text": text})
        data["language"] = lang or getattr(info, "language", None)
        data["done_until"] = round(end, 2)
        write_json(path, data)  # guarda tras cada tramo: se puede reanudar
        k = int(-(-end // CHUNK_SECONDS))
        log(f"fulltext: {k}/{n_chunks} ({hms(end)} de {hms(total)}) en {time.time() - t0:.0f}s")
        t = end

    write_texts(ctx, data)
    log(f"fulltext: {len(data['segments'])} frases -> transcript.txt y transcript_llm.txt")
