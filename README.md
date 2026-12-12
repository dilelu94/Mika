# M.I.K.A. — Media, Interaction, Knowledge & Avatar

Companion interactivo standalone para Discord que combina voz E2EE, cámara con lip-sync en vivo, visión de streams/cámaras, memoria persistente y emisión GoLive en un único proceso userbot.

## Pilares de M.I.K.A.

| Pilar | Subsistemas | Módulos |
| :--- | :--- | :--- |
| **Media** | Emisión **GoLive** (YouTube vía `yt-dlp`, IPTV/M3U8, URLs directas), síntesis TTS multi-voz (**Phonon** + fallback **Piper**), efectos de audio FFmpeg y pistas ASMR. | `mika/golive/streamer.py`, `mika/tts/engine.py`, `mika/proactive/asmr.py` |
| **Interaction** | Recepción de voz **DAVE E2EE** (`discord-ext-voice-recv` + `libdave`), detección por wake-word dual (`vad_stt` y `openWakeWord` `.onnx`), STT con hedging (**Gemini Flash-Lite** + **Groq Whisper**), chat, menciones y DMs. | `mika/bot.py`, `mika/voice/` |
| **Knowledge** | Memoria a corto y largo plazo desde cero (`datos_confirmados`, `gustos`, `notes`), detección de contradicciones, aprendizaje dinámico de usuarios/apodos, planificador de preguntas, galería de imágenes por DM y estados de ánimo. | `mika/brain/` |
| **Avatar** | Cámara self-video H.264 con lip-sync en tiempo real, parpadeo procedimental, expresiones (`neutral`, `feliz`, `enojado`, `triste`, `sassy`), soporte de **fondo dinámico** en vivo y doble persona (`mika` ↔ `indio`). | `mika/golive/camera.py`, `mika/golive/camera_face.py`, `mika/golive/watcher.py` |

---

## Estructura del Proyecto

```text
Mika/
├── main.py                      # Entrypoint principal
├── mika.service                 # Plantilla de servicio systemd
├── .env.example                 # Plantilla completa de configuración
├── requirements.txt             # Dependencias Python
├── mika/
│   ├── config.py                # Carga tipada de variables .env
│   ├── keys.py                  # Pools sticky de API keys (Gemini / Groq) con rotación 429
│   ├── gemini_client.py         # Cliente async REST de Gemini con prompt caching
│   ├── bot.py                   # Runtime Discord userbot (voz, chat, DMs, auto-cámara)
│   ├── relay.py                 # API HTTP local de control (127.0.0.1:8081)
│   ├── brain/                   # Personas, orquestador, herramientas, memoria, moods, imágenes DM
│   ├── voice/                   # DAVE E2EE, RTCP filter, sinks duales (OWW/VAD), STT, wake_text
│   ├── tts/                     # Motor Phonon/Piper, filtros FFmpeg y streaming split
│   ├── golive/                  # Cámara lip-sync, watcher (stream/cam), streamer GoLive y worker
│   └── proactive/               # Reproducción de pistas ASMR
├── scripts/
│   └── build_mika_atlas.py      # Generador de PNGs RGBA sin fondo y atlas .npz con fg_mask
├── assets/                      # Assets de audio, wakeword y sprites fuente (mika_src/, backgrounds/)
├── data/                        # Estado local, memoria (vacía al inicio), voces y atlas .npz/.mp4
└── tests/                       # Suite de tests unitarios y de comportamiento (100% offline)
```

---

## Requisitos Previos

- **Python 3.10+**
- **FFmpeg** instalado en el sistema (`ffmpeg` en `PATH`) con soporte `libx264` (o `h264_nvenc` / `h264_vaapi` / `libopenh264`).
- Un **token de cuenta de usuario de Discord** (las cuentas bot estándar no pueden recibir audio E2EE ni transmitir cámara/GoLive).
- Al menos una **API key de Gemini** (`GEMINI_API_KEYS`). Opcionalmente, API keys de **Groq** (`GROQ_API_KEYS`) para respaldo rápido en STT.

---

## Instalación

```bash
git clone https://github.com/dilelu94/Mika.git
cd Mika

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env
```

Editá `.env` con tus credenciales y preferencias antes de iniciar.

---

## Configuración (`.env`)

Toda la configuración vive en `.env` (ver [.env.example](.env.example)). Las secciones principales son:

### 1. Discord y Control de Acceso
| Variable | Descripción | Default |
| :--- | :--- | :--- |
| `USER_TOKEN` | Token de la cuenta de usuario de Discord **(requerido)**. | *(vacío)* |
| `GUILD_ALLOWLIST` | IDs de servidores permitidos separados por coma. Vacío = todos. | *(vacío)* |
| `ALLOWED_ROLE_IDS` | IDs de roles autorizados para chat/DM. Vacío = todos en guilds permitidos. | *(vacío)* |
| `ALLOWED_USER_IDS` | IDs de usuarios siempre autorizados. | *(vacío)* |
| `IGNORE_USER_IDS` | IDs de usuarios a ignorar en voz y chat (ej. bots de música). | *(vacío)* |
| `TRANSCRIPT_CHANNEL_NAME` | Canal de texto opcional para publicar transcripciones de voz. | *(vacío)* |
| `IDLE_LEAVE_SECONDS` | Segundos sin humanos en voz antes de desconectarse (`0` = inmediato). | `60` |
| `TIMEZONE` | Zona horaria para contexto temporal y horarios. | `America/Argentina/Buenos_Aires` |

### 2. API Keys y Modelos
| Variable | Descripción | Default |
| :--- | :--- | :--- |
| `GEMINI_API_KEYS` | Lista de keys de Gemini separadas por coma (rotación sticky ante 429). | *(vacío)* |
| `GEMINI_KEYS_FILE` | Ruta opcional a JSON con keys (`{"keys": [...]}` o `[...]`). | *(vacío)* |
| `GEMINI_CHAT_MODEL` | Modelo principal de conversación y herramientas. | `gemini-2.5-flash` |
| `GEMINI_STT_MODEL` | Modelo de transcripción de voz. | `gemini-2.5-flash-lite` |
| `GROQ_API_KEYS` | Keys opcionales de Groq para STT paralelo/respaldo (`whisper-large-v3`). | *(vacío)* |
| `STT_HEDGE_SECONDS` | Segundos antes de lanzar Groq en paralelo si Gemini demora. | `2.5` |

### 3. Personas, Voz y Wake-Word
| Variable | Descripción | Default |
| :--- | :--- | :--- |
| `COMPANION_PERSONA` | Persona activa inicial: `mika` (femenina) o `indio` (masculina). | `mika` |
| `WAKE_MODE` | `auto` (usa `.onnx` si la persona tiene modelo; si no, `vad_stt`), `vad_stt` o `oww`. | `auto` |
| `WAKE_OWW_THRESHOLD` | Umbral de disparo de openWakeWord (`0.0`–`1.0`). | `0.70` |
| `MIKA_WAKE_WORDS` | Frases de activación para Mika (separadas por coma). | `mika,che mika,hey mika,mica,che mica,oye mika` |
| `MIKA_VOICE` | Voz Phonon de catálogo (`Lucía-Sol`, `Rebeca`, etc.) o ruta a `.safetensors`. | `Lucía-Sol` |
| `MIKA_PIPER_VOICE` | Modelo Piper local usado como fallback para Mika. | `data/piper_voices/es_AR-daniela-high.onnx` |
| `INDIO_WAKE_WORDS` | Frases de activación para el modo Indio. | `che indio,chendio,cheño,che india` |
| `INDIO_WAKE_ONNX` | Modelo ONNX de wake-word para Indio. | `assets/wakeword/che_indio.onnx` |
| `INDIO_VOICE` | Voz Phonon del Indio. | `data/indio.safetensors` |
| `INDIO_PIPER_VOICE` | Modelo Piper fallback para Indio. | `data/piper_voices/es_ES-davefx-medium.onnx` |

### 4. Cámara y Fondo Dinámico
| Variable | Descripción | Default |
| :--- | :--- | :--- |
| `CAMERA_ENABLED` | Habilita el subsistema de cámara facial. | `true` |
| `CAMERA_AUTO_ENABLED` | Prende la cámara automáticamente cuando otros prenden la suya. | `true` |
| `CAMERA_AUTO_MIN_OTHERS` | Cantidad mínima de usuarios con cámara para auto-encendido. | `2` |
| `MIKA_CAMERA_ATLAS` | Atlas `.npz` de Mika (soporta `fg_mask` transparente). | `data/camera/mika_garabato.npz` |
| `CAMERA_BACKGROUND` | Fondo dinámico para atlas transparentes: ruta de imagen, color `#hex` o `gradient`. | `assets/camera/backgrounds/bedroom.jpg` |
| `INDIO_CAMERA_MODEL` | Modelo del Indio: `garabato` o `video` (LivePortrait). | `garabato` |
| `CAMERA_FACE_FPS` | FPS del stream de cámara (`5`–`30`). | `25` |
| `CAMERA_LIPSYNC_OFFSET_MS` | Ajuste fino de sincronización boca/audio en milisegundos. | `0` |

### 5. Emisión GoLive y Memoria
| Variable | Descripción | Default |
| :--- | :--- | :--- |
| `GOLIVE_MODE` | `integrated` (emite desde la misma cuenta pausando la cámara) o `external` (2da cuenta). | `integrated` |
| `GOLIVE_TOKEN` | Token opcional de 2da cuenta solo si `GOLIVE_MODE=external`. | *(vacío)* |
| `YT_DLP_POT_BASE_URL` | URL opcional de proveedor PoToken para descargas/streams de YouTube. | *(vacío)* |
| `STREAM_FPS` / `STREAM_BITRATE` | FPS y bitrate de video H.264 saliente en GoLive. | `30` / `2500k` |
| `MEMORY_SHARED` | `false` = memoria separada (`mika.json` e `indio.json`); `true` = compartida (`shared.json`). | `false` |
| `RELAY_HOST` / `RELAY_PORT` / `RELAY_SECRET` | Host, puerto y header `X-API-Secret` del servidor HTTP local. | `127.0.0.1` / `8081` / *(vacío)* |

---

## Ejecución

### Modo interactivo
```bash
source .venv/bin/activate
python main.py
```

### Worker GoLive separado (opcional)
Si preferís emitir GoLive desde una segunda cuenta sin pausar la cámara de Mika:
1. Configurá `GOLIVE_MODE=external` y `GOLIVE_TOKEN=...` en `.env`.
2. Ejecutá el worker en una terminal o servicio aparte:
```bash
python -m mika.golive.worker
```

### Servicio systemd (Linux)
Editá las rutas en [mika.service](mika.service) y activalo:
```bash
sudo cp mika.service /etc/systemd/system/mika.service
sudo systemctl daemon-reload
sudo systemctl enable --now mika.service
journalctl -u mika.service -f
```

---

## Uso en Discord (Voz, Chat y DMs)

- **Conversación por voz**: Al entrar a un canal de voz, M.I.K.A. se conecta automáticamente. Hablale diciendo su nombre (ej. *"Mika, ¿cómo estás?"* o *"Che Indio, contate algo"* en modo masculino).
- **Cambio de persona en vivo**: *"Mika, cambiate al Indio"* / *"Che Indio, volvé a Mika"*. Actualiza personalidad, voz TTS, cámara y wake-words sin reiniciar.
- **Cámara y fondo dinámico**:
  - *"Mika, prendé la cámara"* / *"Mika, apagá la cámara"*
  - *"Mika, cambiá el fondo a #1a1b26"* / *"Mika, poné el fondo gradient"* / *"Mika, poné el fondo bedroom.jpg"*
  - En modo Indio: *"Che Indio, poné la cámara video"* / *"poné la cámara garabato"*
- **Visión en vivo**: *"Mika, mirá mi stream"* (`watch_stream`) o *"Mika, mirá mi cámara"* (`watch_camera`).
- **Emisión GoLive**: *"Mika, streameá `<URL de YouTube o M3U8>`"* / *"Mika, frená el stream"*.
- **Galería por DM**: Enviándole imágenes por mensaje directo quedan guardadas en `data/images/manifest.json` para que pueda reutilizarlas en el chat.
- **ASMR**: Colocá archivos `.mp3`/`.ogg`/`.wav` en `data/asmr/` y pedile *"Mika, poné ASMR"*.

---

## API HTTP Local de Control

Por defecto escucha en `http://127.0.0.1:8081`. Si definiste `RELAY_SECRET` en `.env`, incluí el header `-H "X-API-Secret: <tu-secreto>"`.

```bash
# Estado general
curl http://127.0.0.1:8081/health

# Cambiar persona en vivo
curl -X POST http://127.0.0.1:8081/persona \
  -H "Content-Type: application/json" \
  -d '{"persona": "indio", "guild_id": 123456789}'

# Prender cámara o cambiar fondo dinámico
curl -X POST http://127.0.0.1:8081/camera \
  -H "Content-Type: application/json" \
  -d '{"guild_id": 123456789, "action": "set_background", "background": "#1a1b26"}'

# Iniciar / detener GoLive
curl -X POST http://127.0.0.1:8081/stream \
  -H "Content-Type: application/json" \
  -d '{"guild_id": 123456789, "url": "https://example.com/live.m3u8"}'

curl -X POST http://127.0.0.1:8081/stream/control \
  -H "Content-Type: application/json" \
  -d '{"guild_id": 123456789, "action": "stop"}'

# Reiniciar memoria de una persona a cero
curl -X POST http://127.0.0.1:8081/memory/reset \
  -H "Content-Type: application/json" \
  -d '{"persona": "mika"}'
```

---

## Editar la Personalidad (Prompts)

La personalidad de cada persona vive en archivos de texto plano dentro de `prompts/` y se **recarga automáticamente en caliente** en cada turno (podés editar y guardar el archivo sin reiniciar el proceso):

- **Mika**: [prompts/mika.md](prompts/mika.md)
- **Indio**: [prompts/indio.md](prompts/indio.md)

También podés apuntar a archivos propios desde `.env`:
```env
MIKA_PROMPT_FILE=prompts/mi_personaje.md
INDIO_PROMPT_FILE=prompts/mi_version_masculina.md
```

### Qué podés modificar y qué conviene conservar
- **Libre de editar**: nombre, edad/lore, idioma o acento, nivel de sarcasmo, largo de las respuestas, temas favoritos o reglas de comportamiento.
- **Conviene mantener**: la instrucción de la etiqueta inicial de emoción para que la cámara cambie de expresión automáticamente:
  ```text
  [emocion: neutral] | [emocion: feliz] | [emocion: enojado] | [emocion: triste] | [emocion: sassy]
  ```
- Si además querés cambiar el nombre con el que se activa por voz o su voz TTS, ajustá en `.env`:
  ```env
  MIKA_NAME=Mika
  MIKA_WAKE_WORDS=mika,che mika,hey mika
  MIKA_VOICE=Lucía-Sol
  ```

---

## Cambiar el Avatar y los Fondos

M.I.K.A. soporta tres formas de cambiar el avatar de la cámara:

### 1. Cambiar el fondo dinámico (sin tocar el avatar)
El atlas de Mika (`data/camera/mika_garabato.npz`) guarda el personaje recortado con máscara alfa (`fg_mask`), por lo que podés cambiar el fondo detrás de ella en cualquier momento:
- **Por `.env`** (fondo por defecto al iniciar):
  ```env
  # Imagen en assets/camera/backgrounds/ o ruta absoluta
  CAMERA_BACKGROUND=assets/camera/backgrounds/bedroom.jpg
  # O un color sólido hex:
  # CAMERA_BACKGROUND=#1a1b26
  # O degradado oscuro integrado:
  # CAMERA_BACKGROUND=gradient
  ```
- **En vivo por voz o chat**: *"Mika, cambiá el fondo a #1a1b26"*, *"Mika, poné el fondo gradient"*, o agregá cualquier JPG/PNG en `assets/camera/backgrounds/` y pedile *"Mika, poné el fondo oficina.jpg"*.
- **Por API HTTP**: `POST /camera` con `{"guild_id": ..., "action": "set_background", "background": "oficina.jpg"}`.

### 2. Reemplazar el avatar de Mika por otro personaje (con lip-sync y fondo dinámico)
Para crear tu propio avatar compatible con lip-sync, parpadeo, emociones y fondo transparente:
1. Prepará un directorio con las imágenes **exactamente alineadas** (misma pose, escala y encuadre 16:9) con estos prefijos de nombre:
   - `mika_base_neutral.*` (base boca cerrada)
   - `mika_base_feliz.*`, `mika_base_enojado.*`, `mika_base_triste.*`, `mika_base_sassy.*` (expresiones con boca cerrada)
   - `mika_base_blink.*` (ojos cerrados para el parpadeo)
   - `mika_mouth_med.*`, `mika_mouth_wide.*`, `mika_mouth_o.*`, `mika_mouth_teeth.*` (4 bocas abiertas sobre la pose neutral)
   - `mika_chroma_mask.*` (misma pose sobre fondo verde sólido `#00FF00` para extraer la transparencia `fg_mask`)
2. Compilá el nuevo atlas y los PNGs RGBA sin fondo ejecutando:
   ```bash
   python scripts/build_mika_atlas.py --src /ruta/a/tus/imagenes --repo .
   ```
   El script detecta automáticamente las cajas de ojos y boca, guarda los PNGs transparentes en `assets/camera/mika_src/` y genera `data/camera/mika_garabato.npz`.
3. Si querés mantener varios avatares en `data/camera/` y alternarlos sin sobrescribir, apuntá `MIKA_CAMERA_ATLAS=data/camera/otro_avatar.npz` en `.env`.

### 3. Cambiar entre modelos de avatar (Garabato vs Video LivePortrait)
- Para el modo masculino (`indio`), podés usar el atlas cartoon (`INDIO_CAMERA_MODEL=garabato` → `data/camera/indio_garabato.npz`) o el modelo realista con loops LivePortrait (`INDIO_CAMERA_MODEL=video` → `data/camera/indio_video.npz` + `indio_video_loop*.mp4`), y conmutarlos en vivo diciendo *"poné la cámara video"* o *"poné la cámara garabato"*.
- También podés agregar `prompts/` y nuevos `.npz` siguiendo el mismo formato para cualquier personaje.

---

## Tests

La suite de tests corre 100% offline sin requerir tokens de Discord ni conexión a internet:

```bash
PYTHONPATH=. pytest -v tests/
```
