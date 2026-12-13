# M.I.K.A. — Media, Interaction, Knowledge & Avatar

<p align="center">
  <strong>Español</strong> | <a href="README.en.md">English</a>
</p>

<p align="center">
  <img src="assets/demo/mika_preview.gif" alt="M.I.K.A. — Lip-sync, expresiones y fondos dinámicos en vivo" width="640" />
</p>

Companion interactivo standalone para Discord que combina voz E2EE, cámara con lip-sync en vivo, **visión real de streams y cámaras de Discord en tiempo real** (algo único que no existe en ningún bot público hasta la fecha), memoria persistente y emisión GoLive en un único proceso userbot.

## Pilares de M.I.K.A.

| Pilar | Subsistemas | Módulos |
| :--- | :--- | :--- |
| **Media** | Emisión **GoLive** (YouTube vía `yt-dlp`, IPTV/M3U8, URLs directas), **recepción y visión en vivo de streams de pantalla y cámaras** (`watch_stream` / `watch_camera` con descifrado DAVE E2EE + H.264/VP8 — único en Discord, ningún bot público lo soporta), síntesis TTS multi-voz (**Phonon**), efectos de audio FFmpeg y pistas ASMR. | `mika/golive/streamer.py`, `mika/golive/watcher.py`, `mika/tts/engine.py`, `mika/proactive/asmr.py` |
| **Interaction** | Recepción de voz **DAVE E2EE** (`discord-ext-voice-recv` + `libdave`), detección por wake-word dual (`vad_stt` y `openWakeWord` `.onnx`), STT configurable (**Gemini Flash-Lite** por defecto o cualquier endpoint compatible), chat, menciones y DMs. | `mika/bot.py`, `mika/voice/` |
| **Knowledge** | Memoria a corto y largo plazo desde cero (`datos_confirmados`, `gustos`, `notes`), detección de contradicciones, aprendizaje dinámico de usuarios/apodos, planificador de preguntas, galería de imágenes por DM y estados de ánimo. | `mika/brain/` |
| **Avatar** | Cámara self-video H.264 con lip-sync en tiempo real, parpadeo procedimental, expresiones (`neutral`, `feliz`, `enojado`, `triste`, `sassy`), soporte de **fondo dinámico** en vivo y doble persona (`mika` ↔ `indio`). | `mika/golive/camera.py`, `mika/golive/camera_face.py` |

---

## Requisitos Previos

- **Python 3.10+**
- **FFmpeg** instalado en el sistema (`ffmpeg` en `PATH`) con soporte `libx264` (o `h264_nvenc` / `h264_vaapi` / `libopenh264`).
- **Consumo de recursos**:
  - **En reposo (voz E2EE + chat + wake-word)**: ~250–450 MB de RAM.
  - **Picos en uso activo (TTS Phonon + cámara lip-sync + FFmpeg GoLive)**: ~0.7–1.5 GB de RAM.
  - Corre cómodamente en cualquier **VPS/mini-PC Linux con 2 GB+ de RAM** o en una VM gratuita **Oracle Cloud Infrastructure (OCI) Always Free** (por ejemplo Ampere ARM `A1.Flex` de 1–2 OCPU y 4–12 GB de RAM, Ubuntu 22.04+ `aarch64`, sobrando la mayor parte de la memoria).
- Un **token de cuenta de usuario de Discord** (las cuentas bot estándar no pueden recibir audio E2EE ni transmitir cámara/GoLive).
- Una **API key de Gemini** (`GEMINI_API_KEYS`) por defecto, **o cualquier API compatible con OpenAI** (`LLM_PROVIDER=openai` + `LLM_BASE_URL` para OpenAI, OpenRouter, DeepSeek, Ollama local, etc.).

---

## Estructura del Proyecto

```text
Mika/
├── main.py                      # Entrypoint principal
├── mika.service                 # Plantilla de servicio systemd
├── .env.example                 # Plantilla completa de configuración
├── requirements.txt             # Dependencias Python
├── characters/                  # Manifiestos de personajes extensibles (*.json)
├── prompts/                     # Personalidades editables en caliente (*.md)
├── mika/
│   ├── config.py                # Carga tipada de variables .env
│   ├── keys.py                  # Pools sticky de API keys con rotación ante 429
│   ├── gemini_client.py         # Cliente async REST (Gemini + APIs compatibles OpenAI)
│   ├── bot.py                   # Runtime Discord userbot (voz, chat, DMs, auto-cámara)
│   ├── relay.py                 # Selector Web y API HTTP local (127.0.0.1:8081)
│   ├── brain/                   # Personas, orquestador, herramientas, memoria, moods, imágenes DM
│   ├── voice/                   # DAVE E2EE, RTCP filter, sinks duales (OWW/VAD), STT, wake_text
│   ├── tts/                     # Motor Phonon, filtros FFmpeg y streaming split
│   ├── golive/                  # Cámara lip-sync, fondos dinámicos, watcher, streamer GoLive y worker
│   └── proactive/               # Reproducción de pistas ASMR
├── scripts/
│   └── build_mika_atlas.py      # Generador de PNGs RGBA sin fondo y atlas .npz con fg_mask
├── assets/                      # Assets de audio, wakeword, sprites fuente y fondos
├── data/                        # Estado local, memoria (vacía al inicio), voces y atlas .npz/.mp4
└── tests/                       # Suite de tests unitarios y de comportamiento (100% offline)
```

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
| `TIMEZONE` | Zona horaria para contexto temporal y horarios (ej. `America/Argentina/Buenos_Aires`, `UTC`, `America/New_York`). | `America/Argentina/Buenos_Aires` |
| `LANGUAGE` | Idioma principal (`es`, `en`, `pt`, `fr`, `de`, etc.). Ajusta idioma de respuesta, fecha/hora y default de TTS/STT. | `es` |
| `TTS_LANG` / `STT_LANG` | Idioma específico para Phonon TTS y transcripción STT (si se dejan vacíos heredan `LANGUAGE`). | *(hereda `LANGUAGE`)* |
| `STT_PROMPT` / `PHONON_MODEL_URI` | Instrucción custom para STT y checkpoint Phonon opcional. | *(auto)* |
| `SYNC_DISCORD_PROFILE` | Sincroniza apodo del servidor y foto de perfil de Discord al cambiar de personaje. | `true` |
| `SLEEP_START_HOUR` / `MORNING_START_HOUR` / `SUNSET_START_HOUR` / `NIGHT_START_HOUR` | Horarios (0–23h) para los fondos dinámicos automáticos por momento del día. | `2` / `6` / `17` / `21` |

### 2. API Keys y Modelos (Gemini por defecto o cualquier API compatible)
| Variable | Descripción | Default |
| :--- | :--- | :--- |
| `LLM_PROVIDER` | Proveedor de chat/tools: `gemini` o `openai` (compatible con OpenAI, OpenRouter, Ollama, etc.). | `gemini` |
| `LLM_BASE_URL` | URL base cuando usás una API OpenAI-compatible (ej. `https://openrouter.ai/api/v1` o `http://localhost:11434/v1`). | *(vacío)* |
| `LLM_API_KEYS` / `LLM_MODEL` | Keys y modelo cuando usás un proveedor personalizado. | *(vacío)* |
| `GEMINI_API_KEYS` | Lista de keys de Gemini separadas por coma (rotación sticky ante 429). | *(vacío)* |
| `GEMINI_KEYS_FILE` | Ruta opcional a JSON con keys (`{"keys": [...]}` o `[...]`). | *(vacío)* |
| `GEMINI_CHAT_MODEL` | Modelo principal de Gemini para conversación y herramientas. | `gemini-2.5-flash` |
| `GEMINI_STT_MODEL` | Modelo de Gemini para transcripción de voz. | `gemini-2.5-flash-lite` |
| `STT_PROVIDER` / `STT_BASE_URL` / `STT_API_KEYS` / `STT_MODEL` | Proveedor STT (`gemini` por defecto, u `openai` para cualquier endpoint `/audio/transcriptions`). | `gemini` |

### 3. Personas, Voz y Wake-Word
| Variable | Descripción | Default |
| :--- | :--- | :--- |
| `COMPANION_PERSONA` | Persona activa inicial: `mika` (femenina) o `indio` (masculina). | `mika` |
| `WAKE_MODE` | `auto` (usa `.onnx` si la persona tiene modelo; si no, `vad_stt`), `vad_stt` o `oww`. | `auto` |
| `WAKE_OWW_THRESHOLD` | Umbral de disparo de openWakeWord (`0.0`–`1.0`). | `0.70` |
| `MIKA_WAKE_WORDS` | Frases de activación para Mika (separadas por coma). | `mika,che mika,hey mika,mica,che mica,oye mika` |
| `MIKA_VOICE` | Voz Phonon de catálogo (`Coralie`, `Ximena`, `Candela`, etc.) o ruta a `.safetensors`. | `Coralie` |
| `INDIO_WAKE_WORDS` | Frases de activación para el modo Indio. | `che indio,chendio,cheño,che india` |
| `INDIO_WAKE_ONNX` | Modelo ONNX de wake-word para Indio. | `assets/wakeword/che_indio.onnx` |
| `INDIO_VOICE` | Voz Phonon del Indio. | `data/indio.safetensors` |

### 4. Cámara y Fondo Dinámico
| Variable | Descripción | Default |
| :--- | :--- | :--- |
| `CAMERA_ENABLED` | Habilita el subsistema de cámara facial. | `true` |
| `CAMERA_AUTO_ENABLED` | Prende la cámara automáticamente cuando otros prenden la suya. | `true` |
| `CAMERA_AUTO_MIN_OTHERS` | Cantidad mínima de usuarios con cámara para auto-encendido. | `2` |
| `MIKA_CAMERA_ATLAS` | Atlas `.npz` de Mika (soporta `fg_mask` transparente). | `data/camera/mika.npz` |
| `CAMERA_BACKGROUND` | Fondo dinámico para atlas transparentes: `auto`, nombre de imagen, ruta, `#hex` o `gradient`. | `auto` |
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
| `MEMORY_SHARED` | `true` = memoria compartida entre todos los personajes/avatares; `false` = separada por personaje. | `true` |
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
- **Mini-juegos sociales (voz y chat, sin apuestas)**: *"Mika, juguemos una trivia"*, *"piedra papel o tijera"*, *"ahorcado"*, *"tirá 2d6"*, *"verdad o reto"* o *"ruleta entre pizza, sushi y tacos"*.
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
  MIKA_VOICE=Coralie
  ```

### Opciones de voz (100% Phonon) y ejemplos de audio
Por defecto, **Mika** usa **`Coralie`** (voz femenina joven, aireada y dulce del catálogo `gradium/phonon-40m-es`, sin filtro de micrófono). Podés cambiarla en `.env` (`MIKA_VOICE`) o en `characters/<id>.json` (`"voice"`):

| Opción | Descripción | Ejemplo de audio | Cómo configurarla |
| :--- | :--- | :--- | :--- |
| `Coralie` *(default)* | Aireada, dulce y rápida | [mika_coralie.wav](assets/demo/voices/mika_coralie.wav) | `MIKA_VOICE=Coralie` |
| `Ximena` | Expresiva y juguetona | [mika_ximena.wav](assets/demo/voices/mika_ximena.wav) | `MIKA_VOICE=Ximena` |
| `Candela` | Joven entusiasta y chispeante | [mika_candela.wav](assets/demo/voices/mika_candela.wav) | `MIKA_VOICE=Candela` |
| `Noa` | Joven rápida, expresiva y coqueta | [mika_noa.wav](assets/demo/voices/mika_noa.wav) | `MIKA_VOICE=Noa` |
| `Alba` | Dulce y expresiva, tono suave | [mika_alba.wav](assets/demo/voices/mika_alba.wav) | `MIKA_VOICE=Alba` |
| `Zoey` | Energía Gen Z juguetona | [mika_zoey.wav](assets/demo/voices/mika_zoey.wav) | `MIKA_VOICE=Zoey` |
| `Manuela-Lu` | Brillante, dulce y muy animada | [mika_manuela_lu.wav](assets/demo/voices/mika_manuela_lu.wav) | `MIKA_VOICE=Manuela-Lu` |
| `Lucía-Sol` | Voz femenina clara en español | [mika_lucia_sol.wav](assets/demo/voices/mika_lucia_sol.wav) | `MIKA_VOICE=Lucía-Sol` |
| `Rebeca` | Voz femenina alternativa | [mika_rebeca.wav](assets/demo/voices/mika_rebeca.wav) | `MIKA_VOICE=Rebeca` |
| `Svea` | Voz femenina suave | [mika_svea.wav](assets/demo/voices/mika_svea.wav) | `MIKA_VOICE=Svea` |
| `data/indio.safetensors` | Voz clonada del Indio | [indio_phonon.wav](assets/demo/voices/indio_phonon.wav) | `INDIO_VOICE=data/indio.safetensors` |
| Archivo `.safetensors` propio | Cualquier voz clonada | — | `MIKA_VOICE=data/mi_voz.safetensors` |

---

## Selector de Personajes (Extensible)

M.I.K.A. descubre automáticamente todos los personajes definidos en `characters/*.json`. Trae dos incluidos ([characters/mika.json](characters/mika.json) y [characters/indio.json](characters/indio.json)) y podés agregar cuantos quieras sin tocar código Python:

1. Creá un archivo `characters/<id>.json` (ej. `characters/hana.json`):
   ```json
   {
     "id": "hana",
     "display_name": "Hana",
     "gender": "female",
     "description": "Streamer gamer energética.",
     "prompt_file": "prompts/hana.md",
     "voice": "Rebeca",
     "use_indio_mic_filter": false,
     "wake_words": ["hana", "che hana"],
     "wake_onnx_path": "",
     "default_camera_model": "garabato",
     "garabato_atlas_path": "data/camera/hana_garabato.npz",
     "video_atlas_path": "",
     "default_background": "auto",
     "enable_svea": false
   }
   ```
2. Creá su personalidad en `prompts/hana.md` (con recarga en caliente).
3. Cambiá a tu personaje en vivo por voz/chat (*"Mika, cambiate a Hana"*), desde el **Selector Web** (`http://127.0.0.1:8081/`) o por `POST /persona`.

---

## Selector Dinámico de Fondos por Ocasión

El atlas de Mika (`data/camera/mika.npz`) guarda el personaje recortado sin fondo (`fg_mask`) y compone el fondo en vivo.

### Fondos incluidos (`assets/camera/backgrounds/`)
| Fondo | Cuándo se elige en modo `auto` |
| :--- | :--- |
| `morning_cafe.jpg` | Mañanas (`06:00`–`12:59`) |
| `sunset_rooftop.jpg` | Atardecer (`17:00`–`20:59`) o día especial `super_inspirada` |
| `bedroom_night.jpg` | Tardes y noches tranquilas (lunes a jueves) |
| `cyberpunk_neon.jpg` | Viernes/sábado a la noche o día especial `super_competitiva` |
| `rainy_window.jpg` | Domingos a la noche o emoción `triste` |
| `drama_stage.jpg` | Día especial `super_dramatica` |
| `cozy_sleepy.jpg` | Madrugada (`02:00`–`05:59`) o día especial `super_dormir` |

Podés agregar cualquier imagen `.jpg`/`.png`/`.webp` en `assets/camera/backgrounds/` y aparecerá automáticamente en el selector.

### Cómo cambiar el fondo o el avatar
- **Selector Web local**: abrí `http://127.0.0.1:8081/` en tu navegador para elegir personaje, ver miniaturas de todos los fondos, activar `auto` o elegir un color `#hex` en 1 clic.
- **Por `.env`**: `CAMERA_BACKGROUND=auto` (default), o un nombre (`cyberpunk_neon`, `morning_cafe`, `gradient`, `#1a1b26`).
- **En vivo por voz o chat**: *"Mika, poné el fondo cyberpunk_neon"*, *"Mika, poné el fondo en automático"* o *"Mika, cambiá el fondo a #1a1b26"*.
- **Crear tu propio avatar con lip-sync**: colocá tus imágenes alineadas (`mika_base_neutral`, expresiones, `blink`, bocas y `mika_chroma_mask` sobre `#00FF00`) y corré:
  ```bash
  python scripts/build_mika_atlas.py --src /ruta/a/tus/imagenes --repo .
  ```
- **Modelos Garabato vs Video LivePortrait**: en personajes que tengan ambos atlas (como `indio`), podés alternar en vivo entre `garabato` y `video`.

---

## Entrenamiento de Wake-Word (`ey mika` / `che mika`)

Por defecto (`WAKE_MODE=auto`), **Mika** funciona desde el primer arranque usando `vad_stt` (detecta actividad vocal, transcribe con Gemini y valida `MIKA_WAKE_WORDS=mika,che mika,hey mika,mica,che mica,oye mika`), mientras que **Indio** usa su modelo ONNX ya entrenado (`assets/wakeword/che_indio.onnx`).

Si querés que Mika también use detección local en CPU por **openWakeWord (`.onnx`)** para disparar *"ey mika"* / *"che mika"* sin enviar audio previo al STT:

1. *(Opcional pero recomendado)* Grabá 10–30 clips cortos en `.wav` (16 kHz) tuyos y de amigos diciendo *"ey mika"*, *"che mika"*, *"mika"* en `data/wake_samples/positive/`, y clips de charla normal en `data/wake_samples/negative/`.
2. Instalá PyTorch + ONNX (`pip install torch onnx`) y ejecutá el entrenador:
   ```bash
   python scripts/train_wakeword.py \
     --phrases "ey mika,hey mika,che mika,mika" \
     --out assets/wakeword/che_mika.onnx
   ```
   El script combina tus grabaciones con voces sintéticas de Phonon + ruido/pitch augmentation, extrae los embeddings `(16, 96)` usando `melspectrogram.onnx` y `embedding_model.onnx`, y exporta `assets/wakeword/che_mika.onnx`.
3. Activá el modelo en `.env`:
   ```env
   MIKA_WAKE_ONNX=assets/wakeword/che_mika.onnx
   ```
   Con `WAKE_MODE=auto`, M.I.K.A. lo detectará y lo usará automáticamente.

---

## Tests

La suite de tests corre 100% offline sin requerir tokens de Discord ni conexión a internet:

```bash
PYTHONPATH=. pytest -v tests/
```
