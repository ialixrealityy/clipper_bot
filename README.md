# Clipper 0.1.2

Novedades de la 0.1.2:
- **Transcripción completa del vídeo** descargable en texto (`[HH:MM:SS] frase` por línea), y una versión
  "para LLM" con las instrucciones y el formato de respuesta delante, lista para pegar en ChatGPT/Claude/Gemini.
- **Importar clips**: pega dónde quieres los clips (p. ej. la respuesta del LLM) y Clipper corta exactamente
  esos, los encaja al comienzo/fin de frase y los pone en vertical con subtítulos.
- Botón **Texto** en cada clip para bajar su transcripción.

Novedades de la 0.1.1:
- **Heatmap de YouTube ("Lo más repetido")** como nueva señal: lo que la gente vuelve a ver en el vídeo.
  Se lee gratis con yt-dlp; solo existe en vídeos de YouTube con suficientes vistas.
- **Pesos del algoritmo editables en la interfaz** (desplegable "Pesos del algoritmo"). Se guardan solos
  y se usan en el siguiente vídeo que proceses.

# Clipper – fase 1

Dado un VOD largo de gameplay (YouTube, Twitch, Kick o un archivo local), busca los momentos con más
probabilidad de ser buenos clips y te deja una carpeta con los clips candidatos (horizontales) y un
`report.html` para revisarlos y votarlos.

Además ajusta cada clip a límites de frase y lo renderiza en vertical 9:16 con subtítulos animados palabra a palabra.
Todavía no hay puntuación con LLM ni publicación automática.

## Inicio rápido en Windows (3 pasos)

1. Descomprime el zip en una carpeta con permisos de escritura (por ejemplo `Documentos`), **no** dentro del zip.
2. Haz doble clic en **`setup.bat`**. Te explica lo que va a hacer y pide confirmación una sola vez. Instala
   las dependencias en esta carpeta (entorno virtual `.venv`), descarga ffmpeg a la subcarpeta `ffmpeg` si no
   lo tienes y termina con una prueba automática. Tarda unos minutos y necesita conexión a internet.
   Si no tienes Python 3.11–3.13, intenta instalarlo con winget; si no puede, te dice cómo hacerlo a mano
   ([python.org](https://www.python.org/downloads/), marcando *Add python.exe to PATH*).
3. Haz doble clic en **`clip.bat`**, pega la URL del VOD (o la ruta de un vídeo) y responde si quieres
   transcribir con Whisper. Al terminar se abre `report.html` en el navegador.

Los clips y el informe quedan en `workdir\<id-del-video>\`. Para usar opciones avanzadas desde una terminal:
`run.bat process "<url>" --top-k 10 --skip transcribe --open`.

Notas:
- La primera transcripción descarga el modelo de Whisper (`small`, ~500 MB). Después se reutiliza.
- Un VOD de varias horas tarda bastante en un PC sin GPU. Prueba primero con uno de 30–60 minutos.
- Solo Windows tiene `setup.bat`; en macOS/Linux sigue la sección "Instalación desde cero" más abajo.

## Cómo funciona

```
download → signals → candidates → transcribe → refine → cut → vertical → report
```

| Etapa | Qué hace | Salida (en `workdir/<id>/`) |
|---|---|---|
| download | Baja **solo el audio** (WAV mono 16 kHz), el chat y el heatmap de YouTube si existen | `audio.wav`, `chat.json`, `heatmap.json`, `meta.json` |
| signals | Energía de audio, subidas bruscas y mensajes de chat por segundo, normalizados contra el propio VOD | `signals.json` |
| candidates | Combina señales con pesos, detecta picos y abre ventanas (−20 s / +15 s) | `candidates.json` |
| transcribe | faster-whisper (CPU) **solo en las ventanas candidatas** | `transcripts.json` |
| refine | Mueve inicio y fin a límites de frase usando los segmentos de Whisper (el clip ya no acaba a mitad de frase) | `refined.json` |
| cut | Corta los K mejores (con las ventanas ajustadas). En URLs descarga únicamente ese fragmento del VOD | `clips/`, `clips.json` |
| vertical | Renderiza 1080×1920 con subtítulos animados (palabra activa resaltada) | `vertical/*_v.mp4`, `vertical.json` |
| report | Página con curva de puntuación, vídeos verticales, motivo, transcripción y votación | `report.html` |

## Instalación desde cero

### 1. Python 3.12 y ffmpeg

**Windows** (PowerShell):
```powershell
winget install Python.Python.3.12
winget install Gyan.FFmpeg
```
Cierra y vuelve a abrir la terminal después.

**macOS** (con [Homebrew](https://brew.sh)):
```bash
brew install python@3.12 ffmpeg
```

**Ubuntu / Debian:**
```bash
sudo apt install python3 python3-venv ffmpeg
```

Comprueba que ambos funcionan:
```bash
python --version      # en macOS/Linux puede ser python3
ffmpeg -version
```

### 2. Entorno virtual y dependencias

```bash
cd clipper-bot
python -m venv .venv

# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Comprobar la instalación

```bash
python -m clipper selftest
```

No descarga nada: genera audio y chat sintéticos, ejecuta el pipeline sobre un vídeo de prueba y debe
terminar con `selftest: TODO OK` en unos 15 segundos.

## Primer uso

```bash
python -m clipper process "https://www.twitch.tv/videos/XXXXXXXX"
python -m clipper process "https://www.youtube.com/watch?v=XXXXXXXXXXX"
python -m clipper process "C:\videos\gameplay.mp4"      # archivo local
```

Para la primera prueba elige un VOD corto (30–60 min) y así ves tiempos reales antes de lanzar uno de 6 horas.
Al terminar te dice la ruta del informe: `workdir/<id>/report.html`. Ábrelo con el navegador.

Opciones útiles:

```bash
--top-k 15                  # cortar más clips
--skip transcribe           # sin Whisper (más rápido, para probar señales)
--open                      # abre report.html en el navegador al terminar
--stages download,signals   # ejecutar solo esas etapas
--force candidates          # rehacer una etapa (y las que dependen de ella)
--config otro.yaml
```

## El informe y el feedback

Cada candidato muestra su puntuación, **por qué** se eligió (qué señales saltaron), la transcripción y un
enlace al minuto exacto en la plataforma (YouTube/Twitch). Vota 👍 / 😐 / 👎 en cada uno; los votos se
guardan en el navegador. El botón **Exportar feedback.json** descarga tus votos con las señales de cada
clip: es lo que usaremos para ajustar los pesos con datos reales de GTA VI.

## Formato vertical y subtítulos

Todo se ajusta en la sección `vertical` de `config.yaml`; tras cambiarla, `--force vertical` rehace solo ese paso.

- `layout: blur` (por defecto): el gameplay completo centrado sobre un fondo desenfocado del mismo vídeo.
- `layout: crop`: recorte 9:16 a pantalla completa. `crop_x` decide qué parte se conserva (0 izquierda, 0.5 centro, 1 derecha).
- `layout: stack`: gameplay arriba y facecam abajo. Hay que indicar dónde está la facecam, como fracciones del fotograma:
  ```yaml
  vertical:
    layout: stack
    facecam: {x: 0.75, y: 0.0, w: 0.25, h: 0.28}   # esquina superior derecha
  ```
  La detección automática de la facecam todavía no existe: se indica a mano una vez por streamer.
- `subtitles`: fuente (`font`, y `fontsdir` si quieres una propia), tamaño, palabras por línea, color y color de
  resaltado, posición (`margin_v`). Los subtítulos usan los timestamps por palabra de Whisper, así que solo
  aparecen en clips transcritos. `subtitles.enabled: false` los quita.
- La etapa `refine` se controla con la sección `refine` (`enabled: false` para conservar las ventanas fijas).
  Para poder terminar la frase, la transcripción incluye `transcribe.margin_seconds` (8 s) extra tras la ventana.
- **Por qué los clips acaban en fin de frase:** `refine` busca puntuación y pausas en la transcripción. Whisper
  puntúa poco por defecto, así que `transcribe.initial_prompt: auto` le da un texto puntuado de contexto según el
  idioma (detectado o el de `transcribe.language`). Si cambias el prompt, se retranscribe solo lo necesario.
  Sin puntuación ni pausas, el clip al menos no corta una palabra por la mitad.
- **Velocidad:** el render vertical tarda aproximadamente 2× la duración del clip en un PC normal sin GPU
  (~70 s por clip de 35 s). Para ir más rápido: `--skip vertical`, o `vertical.width: 720` y `height: 1280`.
- **YouTube y el error 403:** a veces YouTube rechaza la descarga de fragmentos. Si pasa, `cut` baja el vídeo
  completo una sola vez (`source.mp4`, puede ocupar cientos de MB) y corta en local. Instalar Deno
  (el runtime de JavaScript que pide yt-dlp) suele evitarlo.

## Transcripción completa y clips elegidos por un LLM

Flujo en la interfaz:
1. Pega la URL y pulsa **Solo transcribir** (o, en un vídeo ya procesado, **Transcribir vídeo completo**).
   Whisper transcribe el vídeo entero en tramos de 10 min; si cancelas, al volver a lanzarlo continúa donde iba.
   En CPU tarda bastante en VODs largos (con el modelo `small`, del orden de la duración del vídeo o más;
   `transcribe.model: base` va más rápido a cambio de algo de calidad).
2. En el vídeo, **Descargar para LLM** o **Copiar para LLM** y pégalo en el LLM que quieras.
3. Copia su respuesta y pégala en **Importar clips** → **Crear estos clips**.

Formato de los clips (una línea por clip; las líneas sin tiempos se ignoran, así que vale la respuesta entera):
```
00:12:31 - 00:13:05 | Se le escapa la policía por un pelo
12:31-13:05 Título           (MM:SS también vale)
```
También acepta JSON: `[{"start": "00:12:31", "end": "00:13:05", "title": "..."}]` (o segundos).

- Los clips importados **sustituyen** a los detectados en ese vídeo, en el orden en que los pegas. Al volver a
  pulsar "Buscar clips" vuelve la detección automática.
- Con "Transcribir" marcado, cada clip se encaja al comienzo de frase más cercano (±2 s) y al final de frase más
  cercano (±6 s). Sin límite de 60 s: dura lo que pidas.
- Archivos: `transcript.txt`, `transcript_llm.txt`, `transcript_full.json` (segmentos), `manual_input.txt`
  (lo último que importaste).

Desde la terminal:
```
run.bat transcript "<url>"                 # transcripción completa
run.bat process "<url>" --clips clips.txt  # corta los clips de clips.txt
```

## Ajustar la detección

Edita `config.yaml` y relanza con `--force candidates` (recalcula en segundos, sin volver a descargar):

- `candidates.weights`: cuánto pesa cada señal (`0` la ignora). Cuenta la proporción entre pesos: la
  puntuación es la media ponderada de las señales que tiene ese vídeo (si no hay chat o heatmap, el peso se
  reparte entre las demás). Desde la interfaz se cambian en "Pesos del algoritmo".
  - `audio_energy`: volumen alto respecto al resto del VOD.
  - `audio_burst`: subida brusca respecto a los segundos anteriores.
  - `chat_rate`: mensajes de chat por segundo.
  - `heatmap`: "Lo más repetido" de YouTube. Tiene poca resolución (unos 100 tramos para todo el vídeo:
    18 s por tramo en un vídeo de 30 min), así que marca la zona y el audio afina el momento exacto.
    El primer tramo siempre sale alto (todo el mundo ve el principio) y se ignora
    (`candidates.heatmap_ignore_first: false` para tenerlo en cuenta).
- `candidates.min_score`: sube para menos candidatos, baja si salen pocos.
- `pre_seconds` / `post_seconds`: contexto antes y después del pico.
- `transcribe.language`: pon `"es"` o `"en"` si lo sabes (más rápido y preciso).
- `transcribe.model`: `tiny`/`base`/`small`/`medium`. `small` es buen punto de partida en CPU.

## Reanudar y forzar

Cada etapa guarda su salida y se salta si ya existe. `--force X` borra la salida de `X` y de las etapas
que dependen de ella (`download` → `signals` → `candidates`). `transcribe` y `cut` comparan las ventanas
candidatas: si cambian, hacen solo lo que falta (los clips y transcripciones de ventanas idénticas se reutilizan).
`transcribe` guarda tras cada candidato, así que se puede interrumpir con Ctrl+C y continuar.

## Chat

- **Twitch** y **replay de chat de YouTube**: se baja solo, vía `chat-downloader`.
- **Kick**: no hay descarga de chat soportada; funciona solo con audio.
- **Archivo local**: si junto a `gameplay.mp4` hay un `gameplay.chat.json` con `{"times": [12.5, 13.1, ...]}`
  (segundos desde el inicio), se usa como chat.

## Problemas frecuentes

- **`No encuentro 'ffmpeg'`**: ciérrate y reabre la terminal tras instalarlo; comprueba `ffmpeg -version`.
- **YouTube falla o no ofrece formatos**: actualiza (`pip install -U yt-dlp`). Las versiones recientes de
  yt-dlp piden además un runtime de JavaScript externo para YouTube (Deno es el recomendado); si ves errores
  de "challenge" o de formatos no disponibles, instala Deno y mira la documentación de yt-dlp.
- **Kick falla** (suele ser Cloudflare): pon `download.cookies_from_browser: chrome` (o `firefox`) en
  `config.yaml`, con el navegador cerrado, y reintenta.
- **La primera transcripción tarda**: faster-whisper descarga el modelo la primera vez.
- **Chat vacío en Twitch/YouTube**: el VOD puede no tener chat disponible. No es un error; sigue con audio.

## Qué está probado y qué no

Probado con datos sintéticos (`selftest`): señales, candidatos, ajuste a frases, corte de archivos locales con
ffmpeg, render vertical con subtítulos (los tres layouts), informe, reanudación y `--force`.

Probado en Windows con un vídeo real de YouTube (30 min, español): descarga con yt-dlp (audio y fragmentos),
transcripción con faster-whisper, ajuste a frases, render vertical con subtítulos y el informe.
El layout `stack` (con facecam) está probado con vídeo sintético, no todavía con un VOD real.

**No probado todavía**: Twitch y Kick (descarga y chat), y VODs de varias horas.
Si algo falla, copia el error completo y lo ajustamos.

## Aviso

Cortar VODs de otros creadores requiere su permiso, y descargar de forma masiva puede chocar con los
términos de las plataformas. Empieza con volumen bajo.

## Siguiente fase

Detección automática de la facecam, detectores visuales específicos de GTA VI, puntuación con LLM y
automatización con n8n.

## Interfaz web (ui.bat)

`ui.bat` (o `run.bat ui`) abre una página local en http://127.0.0.1:8765: pegas la URL, eliges nº de clips,
sensibilidad, formato e idioma, y ves el avance por etapas y los clips verticales con vista previa, descarga y
transcripción. Debajo quedan los vídeos procesados antes. Solo escucha en tu propio PC. Usa la misma carpeta
`workdir` y `config.yaml` que la línea de comandos; las opciones de la página tienen prioridad en cada ejecución.
