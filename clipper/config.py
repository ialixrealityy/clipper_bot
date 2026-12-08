from __future__ import annotations

import copy
from pathlib import Path

import yaml

# Todo lo que no pongas en tu config.yaml usa estos valores.
DEFAULTS = {
    "download": {
        "cookies_from_browser": None,  # p. ej. "chrome" o "firefox" (útil si Kick/YouTube bloquean)
        "cookies_file": None,          # alternativa: ruta a un cookies.txt
        "concurrent_fragments": 4,     # descargas HLS en paralelo
        "download_chat": True,         # intenta bajar el chat (Twitch / replay de YouTube)
        "extra_args": [],              # argumentos extra para yt-dlp
    },
    "signals": {
        "hop_seconds": 1.0,            # resolución temporal de las señales
        "burst_baseline_seconds": 60,  # ventana para medir "subida respecto a lo normal"
        "chat_smooth_seconds": 5,
        "chat_delay_seconds": 6,       # el chat reacciona con retraso: se adelanta esto
    },
    "candidates": {
        "weights": {"audio_energy": 1.0, "audio_burst": 1.0, "chat_rate": 1.0, "heatmap": 1.5},
        "heatmap_ignore_first": True,
        "manual_file": None,           # archivo con clips elegidos a mano / por un LLM (sustituye a la detección)  # el 1er tramo del heatmap siempre sale alto: se neutraliza
        "z_clip": 8.0,                 # tope para que una señal no domine por completo
        "smooth_seconds": 5,
        "min_score": 1.5,              # puntuación mínima para ser candidato
        "pre_seconds": 20,             # segundos antes del pico
        "post_seconds": 15,            # segundos después del pico
        "min_peak_distance_seconds": 45,
        "max_candidates": 30,
        "min_clip_seconds": 10,
    },
    "transcribe": {
        "model": "small",              # tiny / base / small / medium
        "compute_type": "int8",
        "language": None,              # "es", "en"... None = autodetectar
        "beam_size": 1,
        "vad_filter": True,
        "cpu_threads": 0,              # 0 = por defecto
        "top_n": None,                 # None = transcribir todos los candidatos
        "margin_seconds": 8,           # audio extra tras la ventana, para poder acabar la frase
        "initial_prompt": "auto",      # auto = texto puntuado según el idioma (Whisper puntúa más y los
                                       # clips acaban en fin de frase); null = sin prompt; o tu propio texto
    },
    "refine": {
        "enabled": True,               # ajusta inicio/fin del clip a límites de frase
        "pause_seconds": 0.3,          # pausa entre palabras que cuenta como límite de frase
        "pad_before": 0.25,            # holgura antes de la primera palabra
        "pad_after": 0.35,             # holgura tras la última palabra
        "search_before": 6.0,          # cuánto se puede acortar el final para acabar en frase
        "max_start_shift": 8.0,        # cuánto se puede retrasar el inicio para empezar en frase
        "min_clip_seconds": 12,
        "max_clip_seconds": 60,
    },
    "cut": {
        "top_k": 10,                   # cuántos clips cortar
        "height": 720,                 # calidad máxima al bajar el fragmento (URLs)
        "crf": 20,
        "preset": "veryfast",
    },
    "vertical": {
        "enabled": True,
        "layout": "blur",              # blur = gameplay entero sobre fondo desenfocado
                                       # crop = recorte central 9:16 a pantalla completa
                                       # stack = gameplay arriba + facecam abajo (requiere facecam)
        "width": 1080,
        "height": 1920,
        "crop_x": 0.5,                 # crop/stack: 0 = izquierda, 0.5 = centro, 1 = derecha
        "blur": 20,
        "facecam": None,               # {x: 0.0, y: 0.0, w: 0.25, h: 0.25}, fracciones del fotograma
        "stack_top_ratio": 0.66,       # stack: parte de la altura para el gameplay
        "crf": 20,
        "preset": "veryfast",
        "subtitles": {
            "enabled": True,
            "font": "Arial",
            "fontsdir": None,          # carpeta con fuentes propias (opcional)
            "size": 84,
            "words_per_line": 3,
            "max_chars_per_line": 18,
            "margin_v": 520,           # píxeles desde el borde inferior
            "uppercase": True,
            "color": "FFFFFF",         # RGB hex
            "highlight": "FFD400",     # palabra que se está diciendo
            "outline": 7,
        },
    },
}


def _deep_merge(base: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def load_config(path: str | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    if path is None and Path("config.yaml").exists():
        path = "config.yaml"
    if path:
        with open(path, encoding="utf-8") as f:
            user = yaml.safe_load(f) or {}
        _deep_merge(cfg, user)
    return cfg
