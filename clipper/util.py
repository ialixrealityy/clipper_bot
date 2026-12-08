from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path


def log(msg: str) -> None:
    print(f"[clipper] {msg}", flush=True)


def require_binary(name: str) -> None:
    if shutil.which(name) is None:
        raise SystemExit(
            f"No encuentro '{name}' en el PATH. Mira la sección 'Instalación' del README."
        )


def run_cmd(cmd, **kwargs):
    """subprocess.run con check=True y rutas convertidas a str."""
    return subprocess.run([str(c) for c in cmd], check=True, **kwargs)


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, data, indent=1) -> None:
    """Escritura atómica: escribe a .tmp y renombra, para no dejar JSON a medias."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
    os.replace(tmp, path)


def hms(t: float, ms: bool = False) -> str:
    total_ms = int(round(max(0.0, float(t)) * 1000))
    s, milli = divmod(total_ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    base = f"{h:02d}:{m:02d}:{s:02d}"
    return f"{base}.{milli:03d}" if ms else base


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("._") or "video"
