# M.I.K.A. — Media, Interaction, Knowledge & Avatar

<p align="center">
  <a href="README.md">Español</a> | <strong>English</strong>
</p>

<p align="center">
  <img src="assets/demo/mika_preview.gif" alt="M.I.K.A. — Live lip-sync, expressions, and dynamic backgrounds" width="640" />
</p>

Standalone interactive Discord companion combining E2EE voice, live lip-synced camera, **real-time Discord screen-share & camera vision** (a unique capability not available in any public Discord bot to date), persistent memory, and GoLive streaming in a single userbot process.

## Pillars of M.I.K.A.

| Pillar | Subsystems | Modules |
| :--- | :--- | :--- |
| **Media** | **GoLive** streaming (YouTube via `yt-dlp`, IPTV/M3U8, direct URLs), **live Discord stream & camera reception/vision** (`watch_stream` / `watch_camera` with DAVE E2EE decryption + H.264/VP8 — unique on Discord, unsupported by any public bot), multi-voice **Phonon** TTS synthesis, FFmpeg audio effects, and ASMR tracks. | `mika/golive/streamer.py`, `mika/golive/watcher.py`, `mika/tts/engine.py`, `mika/proactive/asmr.py` |
| **Interaction** | **DAVE E2EE** voice reception (`discord-ext-voice-recv` + `libdave`), dual wake-word detection (`vad_stt` and `openWakeWord` `.onnx`), configurable STT (**Gemini Flash-Lite** by default or any compatible endpoint), text chat, mentions, and DMs. | `mika/bot.py`, `mika/voice/` |
| **Knowledge** | Zero-dependency short- and long-term memory (`datos_confirmados`, `gustos`, `notes`), contradiction detection, dynamic user/nickname learning, question planner, DM image gallery, and mood states. | `mika/brain/` |
| **Avatar** | Real-time H.264 lip-synced self-video camera, procedural blinking, expressions (`neutral`, `feliz`, `enojado`, `triste`, `sassy`), live **dynamic backgrounds**, and dual persona switching (`mika` ↔ `indio`). | `mika/golive/camera.py`, `mika/golive/camera_face.py` |

---

## Requirements

- **Python 3.10+**
- **FFmpeg** installed on `PATH` with `libx264` support (or `h264_nvenc` / `h264_vaapi` / `libopenh264`).
- **Resource usage**:
  - **Idle (E2EE voice + chat + wake-word)**: ~250–450 MB RAM.
  - **Active peaks (Phonon TTS + lip-sync camera + FFmpeg GoLive)**: ~0.7–1.5 GB RAM.
  - Runs comfortably on any **Linux VPS/mini-PC with 2 GB+ RAM** or on an **Oracle Cloud Infrastructure (OCI) Always Free** VM (e.g., Ampere ARM `A1.Flex` 1–2 OCPU and 4–12 GB RAM, Ubuntu 22.04+ `aarch64`, with plenty of headroom).
- A **Discord user account token** (standard bot accounts cannot receive E2EE voice or broadcast camera/GoLive streams).
- A **Gemini API key** (`GEMINI_API_KEYS`) by default, **or any OpenAI-compatible API** (`LLM_PROVIDER=openai` + `LLM_BASE_URL` for OpenAI, OpenRouter, DeepSeek, local Ollama, etc.).

---

## Project Structure

```text
Mika/
├── main.py                      # Main entrypoint
├── mika.service                 # systemd service unit template
├── .env.example                 # Full configuration template
├── requirements.txt             # Python dependencies
├── characters/                  # Extensible character manifests (*.json)
├── prompts/                     # Hot-reloaded personality prompts (*.md)
├── mika/
│   ├── config.py                # Typed .env configuration loader
│   ├── keys.py                  # Sticky API key pools with 429 rotation
│   ├── gemini_client.py         # Async REST client (Gemini + OpenAI-compatible APIs)
│   ├── bot.py                   # Discord userbot runtime (voice, chat, DMs, auto-camera)
│   ├── relay.py                 # Web Selector UI and local HTTP API (127.0.0.1:8081)
│   ├── brain/                   # Personas, orchestrator, tools, memory, moods, DM images
│   ├── voice/                   # DAVE E2EE, RTCP filter, dual sinks (OWW/VAD), STT, wake_text
│   ├── tts/                     # Phonon engine, FFmpeg filters, and streaming split
│   ├── golive/                  # Lip-sync camera, dynamic backgrounds, watcher, GoLive streamer & worker
│   └── proactive/               # ASMR track playback
├── scripts/
│   └── build_mika_atlas.py      # Backgroundless RGBA PNG + .npz atlas builder with fg_mask
├── assets/                      # Audio assets, wake-word models, source sprites, and backgrounds
├── data/                        # Local state, memory (empty at start), voices, and .npz/.mp4 atlases
└── tests/                       # Unit & behavioral test suite (100% offline)
```

---

## Installation

```bash
git clone https://github.com/dilelu94/Mika.git
cd Mika

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

cp .env.example .env
```

Edit `.env` with your credentials and preferences before starting.

---

## Configuration (`.env`)

All configuration lives in `.env` (see [.env.example](.env.example)):

### 1. Discord & Access Control
| Variable | Description | Default |
| :--- | :--- | :--- |
| `USER_TOKEN` | Discord user account token **(required)**. | *(empty)* |
| `GUILD_ALLOWLIST` | Comma-separated allowed server IDs. Empty = all servers. | *(empty)* |
| `ALLOWED_ROLE_IDS` | Authorized role IDs for chat/DM. Empty = everyone in allowed guilds. | *(empty)* |
| `ALLOWED_USER_IDS` | Always-authorized user IDs. | *(empty)* |
| `IGNORE_USER_IDS` | User IDs to ignore in voice and chat (e.g., music bots). | *(empty)* |
| `TRANSCRIPT_CHANNEL_NAME` | Optional text channel to post voice transcripts. | *(empty)* |
| `IDLE_LEAVE_SECONDS` | Seconds with no humans in voice before leaving (`0` = immediate). | `60` |
| `TIMEZONE` | Timezone for temporal context and schedules (e.g. `America/Argentina/Buenos_Aires`, `UTC`, `America/New_York`). | `America/Argentina/Buenos_Aires` |
| `LANGUAGE` | Primary language (`es`, `en`, `pt`, `fr`, `de`, etc.). Sets reply language, date/time format, and default TTS/STT language. | `es` |
| `TTS_LANG` / `STT_LANG` | Optional override language for Phonon TTS and STT (inherits `LANGUAGE` if empty). | *(inherits `LANGUAGE`)* |
| `STT_PROMPT` / `PHONON_MODEL_URI` | Optional custom STT prompt and Phonon model URI. | *(auto)* |
| `SYNC_DISCORD_PROFILE` | Automatically sync Discord nickname and profile avatar when switching personas. | `true` |
| `SLEEP_START_HOUR` / `MORNING_START_HOUR` / `SUNSET_START_HOUR` / `NIGHT_START_HOUR` | Local hours (0–23) controlling automatic time-of-day dynamic backgrounds. | `2` / `6` / `17` / `21` |

### 2. API Keys & Models (Gemini default or any OpenAI-compatible API)
| Variable | Description | Default |
| :--- | :--- | :--- |
| `LLM_PROVIDER` | Chat/tool-calling provider: `gemini` or `openai` (OpenAI, OpenRouter, Ollama, etc.). | `gemini` |
| `LLM_BASE_URL` | Base URL when using an OpenAI-compatible API (e.g., `https://openrouter.ai/api/v1` or `http://localhost:11434/v1`). | *(empty)* |
| `LLM_API_KEYS` / `LLM_MODEL` | API keys and model name for custom providers. | *(empty)* |
| `GEMINI_API_KEYS` | Comma-separated Gemini API keys (sticky rotation on HTTP 429). | *(empty)* |
| `GEMINI_KEYS_FILE` | Optional JSON file path with keys (`{"keys": [...]}` or `[...]`). | *(empty)* |
| `GEMINI_CHAT_MODEL` | Primary Gemini model for conversation and tool calling. | `gemini-2.5-flash` |
| `GEMINI_STT_MODEL` | Gemini model for voice transcription. | `gemini-2.5-flash-lite` |
| `STT_PROVIDER` / `STT_BASE_URL` / `STT_API_KEYS` / `STT_MODEL` | STT provider (`gemini` default, or `openai` for any `/audio/transcriptions` endpoint). | `gemini` |

### 3. Personas, Voice & Wake-Word
| Variable | Description | Default |
| :--- | :--- | :--- |
| `COMPANION_PERSONA` | Initial active persona: `mika` (female) or `indio` (male). | `mika` |
| `WAKE_MODE` | `auto` (uses `.onnx` if configured for the persona; otherwise `vad_stt`), `vad_stt`, or `oww`. | `auto` |
| `WAKE_OWW_THRESHOLD` | openWakeWord trigger threshold (`0.0`–`1.0`). | `0.70` |
| `MIKA_WAKE_WORDS` | Comma-separated wake phrases for Mika. | `mika,che mika,hey mika,mica,che mica,oye mika` |
| `MIKA_VOICE` | Phonon catalog voice (`Coralie`, `Ximena`, `Candela`, etc.) or path to `.safetensors`. | `Coralie` |
| `INDIO_WAKE_WORDS` | Wake phrases for Indio mode. | `che indio,chendio,cheño,che india` |
| `INDIO_WAKE_ONNX` | ONNX wake-word model for Indio. | `assets/wakeword/che_indio.onnx` |
| `INDIO_VOICE` | Phonon voice for Indio. | `data/indio.safetensors` |

### 4. Camera & Dynamic Background
| Variable | Description | Default |
| :--- | :--- | :--- |
| `CAMERA_ENABLED` | Enables the facial camera subsystem. | `true` |
| `CAMERA_AUTO_ENABLED` | Automatically turns on camera when others turn theirs on. | `true` |
| `CAMERA_AUTO_MIN_OTHERS` | Minimum number of users with camera on to trigger auto-camera. | `2` |
| `MIKA_CAMERA_ATLAS` | Mika `.npz` atlas (supports transparent `fg_mask`). | `data/camera/mika.npz` |
| `CAMERA_BACKGROUND` | Dynamic background for transparent atlases: `auto`, image name, path, `#hex`, or `gradient`. | `auto` |
| `INDIO_CAMERA_MODEL` | Indio camera model: `garabato` or `video` (LivePortrait). | `garabato` |
| `CAMERA_FACE_FPS` | Camera stream FPS (`5`–`30`). | `25` |
| `CAMERA_LIPSYNC_OFFSET_MS` | Fine-tuned audio/mouth sync offset in milliseconds. | `0` |

### 5. GoLive Streaming & Memory
| Variable | Description | Default |
| :--- | :--- | :--- |
| `GOLIVE_MODE` | `integrated` (streams from the same account, pausing camera) or `external` (2nd account). | `integrated` |
| `GOLIVE_TOKEN` | Optional 2nd account token only when `GOLIVE_MODE=external`. | *(empty)* |
| `YT_DLP_POT_BASE_URL` | Optional PoToken provider URL for YouTube downloads/streams. | *(empty)* |
| `STREAM_FPS` / `STREAM_BITRATE` | Outgoing H.264 FPS and bitrate for GoLive. | `30` / `2500k` |
| `MEMORY_SHARED` | `true` = shared memory across all characters/avatars; `false` = isolated per character. | `true` |
| `RELAY_HOST` / `RELAY_PORT` / `RELAY_SECRET` | Host, port, and `X-API-Secret` header for the local HTTP server. | `127.0.0.1` / `8081` / *(empty)* |

---

## Running

### Interactive mode
```bash
source .venv/bin/activate
python main.py
```

### Separate GoLive worker (optional)
If you prefer streaming GoLive from a second account without pausing Mika's camera:
1. Set `GOLIVE_MODE=external` and `GOLIVE_TOKEN=...` in `.env`.
2. Run the worker in a separate terminal or service:
```bash
python -m mika.golive.worker
```

### systemd service (Linux)
Edit the paths in [mika.service](mika.service) and enable it:
```bash
sudo cp mika.service /etc/systemd/system/mika.service
sudo systemctl daemon-reload
sudo systemctl enable --now mika.service
journalctl -u mika.service -f
```

---

## Discord Usage (Voice, Chat & DMs)

- **Voice conversation**: Joins automatically when you enter a voice channel. Talk to her by saying her name (e.g., *"Mika, how are you?"* or *"Che Indio, tell a joke"* in male mode).
- **Live persona switching**: *"Mika, switch to Indio"* / *"Che Indio, switch back to Mika"*. Updates personality, TTS voice, camera, and wake-words without restarting.
- **Camera & dynamic background**:
  - *"Mika, turn on the camera"* / *"Mika, turn off the camera"*
  - *"Mika, change the background to #1a1b26"* / *"Mika, set background to gradient"* / *"Mika, set background to bedroom_night.jpg"*
  - In Indio mode: *"Che Indio, switch to video camera"* / *"switch to garabato camera"*
- **Live stream & camera vision**: *"Mika, watch my stream"* (`watch_stream`) or *"Mika, look at my camera"* (`watch_camera`).
- **GoLive streaming**: *"Mika, stream `<YouTube or M3U8 URL>`"* / *"Mika, stop the stream"*.
- **DM image gallery**: Images sent via DM are saved to `data/images/manifest.json` so she can reuse them in chat.
- **Social mini-games (voice & chat, no betting)**: *"Mika, let's play trivia"*, *"rock paper scissors"*, *"hangman"*, *"roll 2d6"*, *"truth or dare"*, or *"roulette between pizza, sushi, and tacos"*.
- **ASMR**: Drop `.mp3`/`.ogg`/`.wav` files into `data/asmr/` and say *"Mika, play ASMR"*.

---

## Local HTTP Control API

Listens on `http://127.0.0.1:8081` by default. If `RELAY_SECRET` is set in `.env`, include `-H "X-API-Secret: <your-secret>"`.

```bash
# Health status
curl http://127.0.0.1:8081/health

# Switch persona live
curl -X POST http://127.0.0.1:8081/persona \
  -H "Content-Type: application/json" \
  -d '{"persona": "indio", "guild_id": 123456789}'

# Turn on camera or change dynamic background
curl -X POST http://127.0.0.1:8081/camera \
  -H "Content-Type: application/json" \
  -d '{"guild_id": 123456789, "action": "set_background", "background": "#1a1b26"}'

# Start / stop GoLive
curl -X POST http://127.0.0.1:8081/stream \
  -H "Content-Type: application/json" \
  -d '{"guild_id": 123456789, "url": "https://example.com/live.m3u8"}'

curl -X POST http://127.0.0.1:8081/stream/control \
  -H "Content-Type: application/json" \
  -d '{"guild_id": 123456789, "action": "stop"}'

# Reset a persona's memory to zero
curl -X POST http://127.0.0.1:8081/memory/reset \
  -H "Content-Type: application/json" \
  -d '{"persona": "mika"}'
```

---

## Editing Personality (Prompts)

Each persona's personality lives in plain-text files inside `prompts/` and is **hot-reloaded automatically** on every turn (just edit and save without restarting):

- **Mika**: [prompts/mika.md](prompts/mika.md)
- **Indio**: [prompts/indio.md](prompts/indio.md)

You can also point `.env` to custom prompt files:
```env
MIKA_PROMPT_FILE=prompts/my_character.md
INDIO_PROMPT_FILE=prompts/my_male_persona.md
```

### What you can customize vs. what to keep
- **Free to edit**: name, age/lore, language or accent, sarcasm level, reply length, favorite topics, or behavior rules.
- **Recommended to keep**: the leading emotion tag instruction so the camera switches expressions automatically:
  ```text
  [emocion: neutral] | [emocion: feliz] | [emocion: enojado] | [emocion: triste] | [emocion: sassy]
  ```
- To change her voice activation name or TTS voice, update `.env`:
  ```env
  MIKA_NAME=Mika
  MIKA_WAKE_WORDS=mika,che mika,hey mika
  MIKA_VOICE=Coralie
  ```

### Voice options (100% Phonon) & audio samples
By default, **Mika** uses **`Coralie`** (young, airy, sweet female voice from `gradium/phonon-40m-es`, no mic filter). Change it in `.env` (`MIKA_VOICE`) or in `characters/<id>.json` (`"voice"`):

| Option | Description | Audio sample | How to configure |
| :--- | :--- | :--- | :--- |
| `Coralie` *(default)* | Airy, sweet, and lively | [mika_coralie.wav](assets/demo/voices/mika_coralie.wav) | `MIKA_VOICE=Coralie` |
| `Ximena` | Expressive and playful | [mika_ximena.wav](assets/demo/voices/mika_ximena.wav) | `MIKA_VOICE=Ximena` |
| `Candela` | Enthusiastic and bubbly | [mika_candela.wav](assets/demo/voices/mika_candela.wav) | `MIKA_VOICE=Candela` |
| `Noa` | Fast, expressive, and bright | [mika_noa.wav](assets/demo/voices/mika_noa.wav) | `MIKA_VOICE=Noa` |
| `Alba` | Sweet and soft-toned | [mika_alba.wav](assets/demo/voices/mika_alba.wav) | `MIKA_VOICE=Alba` |
| `Zoey` | Playful Gen Z energy | [mika_zoey.wav](assets/demo/voices/mika_zoey.wav) | `MIKA_VOICE=Zoey` |
| `Manuela-Lu` | Bright, sweet, and upbeat | [mika_manuela_lu.wav](assets/demo/voices/mika_manuela_lu.wav) | `MIKA_VOICE=Manuela-Lu` |
| `Lucía-Sol` | Clear Spanish female voice | [mika_lucia_sol.wav](assets/demo/voices/mika_lucia_sol.wav) | `MIKA_VOICE=Lucía-Sol` |
| `Rebeca` | Alternative female voice | [mika_rebeca.wav](assets/demo/voices/mika_rebeca.wav) | `MIKA_VOICE=Rebeca` |
| `Svea` | Soft female voice | [mika_svea.wav](assets/demo/voices/mika_svea.wav) | `MIKA_VOICE=Svea` |
| `data/indio.safetensors` | Cloned Indio voice | [indio_phonon.wav](assets/demo/voices/indio_phonon.wav) | `INDIO_VOICE=data/indio.safetensors` |
| Custom `.safetensors` file | Any cloned voice embedding | — | `MIKA_VOICE=data/my_voice.safetensors` |

---

## Extensible Character Selector

M.I.K.A. automatically discovers all characters defined in `characters/*.json`. Two are included out of the box ([characters/mika.json](characters/mika.json) and [characters/indio.json](characters/indio.json)), and you can add as many as you want without touching Python code:

1. Create `characters/<id>.json` (e.g., `characters/hana.json`):
   ```json
   {
     "id": "hana",
     "display_name": "Hana",
     "gender": "female",
     "description": "Energetic gamer streamer.",
     "prompt_file": "prompts/hana.md",
     "voice": "Rebeca",
     "use_indio_mic_filter": false,
     "wake_words": ["hana", "hey hana"],
     "wake_onnx_path": "",
     "default_camera_model": "garabato",
     "garabato_atlas_path": "data/camera/hana_garabato.npz",
     "video_atlas_path": "",
     "default_background": "auto",
     "enable_svea": false
   }
   ```
2. Create her personality prompt in `prompts/hana.md` (hot-reloaded).
3. Switch live via voice/chat (*"Mika, switch to Hana"*), the **Web Selector** (`http://127.0.0.1:8081/`), or `POST /persona`.

---

## Dynamic Occasion Background Selector

Mika's atlas (`data/camera/mika.npz`) stores the character with a transparent cutout (`fg_mask`) and composites backgrounds live:

### Included backgrounds (`assets/camera/backgrounds/`)
| Background | Selected automatically when |
| :--- | :--- |
| `morning_cafe.jpg` | Mornings (`06:00`–`12:59`) |
| `sunset_rooftop.jpg` | Sunset (`17:00`–`20:59`) or `super_inspirada` special day |
| `bedroom_night.jpg` | Weeknight afternoons/evenings (Monday–Thursday) |
| `cyberpunk_neon.jpg` | Friday/Saturday nights or `super_competitiva` special day |
| `rainy_window.jpg` | Sunday nights or `triste` emotion |
| `drama_stage.jpg` | `super_dramatica` special day |
| `cozy_sleepy.jpg` | Late night (`02:00`–`05:59`) or `super_dormir` special day |

Drop any `.jpg`/`.png`/`.webp` into `assets/camera/backgrounds/` and it will automatically show up in the selector.

### How to change background or avatar
- **Local Web Selector**: open `http://127.0.0.1:8081/` in your browser to pick a character, preview background thumbnails, toggle `auto`, or pick a `#hex` color in 1 click.
- **Via `.env`**: `CAMERA_BACKGROUND=auto` (default), or a specific name (`cyberpunk_neon`, `morning_cafe`, `gradient`, `#1a1b26`).
- **Live via voice or chat**: *"Mika, set background to cyberpunk_neon"*, *"Mika, set background to auto"*, or *"Mika, change background to #1a1b26"*.
- **Build your own lip-sync avatar**: place aligned sprites (`mika_base_neutral`, expressions, `blink`, mouths, and `mika_chroma_mask` on `#00FF00`) and run:
  ```bash
  python scripts/build_mika_atlas.py --src /path/to/your/images --repo .
  ```
- **Garabato vs. LivePortrait Video models**: for characters with both atlases (such as `indio`), switch live between `garabato` and `video`.

---

## Wake-Word Training (`hey mika` / `che mika`)

By default (`WAKE_MODE=auto`), **Mika** works out of the box using `vad_stt` (detects voice activity, transcribes with Gemini, and checks `MIKA_WAKE_WORDS`), while **Indio** uses his pre-trained ONNX model (`assets/wakeword/che_indio.onnx`).

If you also want Mika to use local CPU **openWakeWord (`.onnx`)** detection for *"hey mika"* / *"che mika"* without sending audio to STT beforehand:

1. *(Optional, recommended)* Record 10–30 short 16 kHz `.wav` clips of you and your friends saying *"hey mika"*, *"che mika"*, *"mika"* in `data/wake_samples/positive/`, and normal speech in `data/wake_samples/negative/`.
2. Install PyTorch + ONNX (`pip install torch onnx`) and run the trainer:
   ```bash
   python scripts/train_wakeword.py \
     --phrases "ey mika,hey mika,che mika,mika" \
     --out assets/wakeword/che_mika.onnx
   ```
   The script mixes your recordings with synthetic Phonon voices + noise/pitch augmentation, extracts `(16, 96)` embeddings via `melspectrogram.onnx` and `embedding_model.onnx`, and exports `assets/wakeword/che_mika.onnx`.
3. Enable the model in `.env`:
   ```env
   MIKA_WAKE_ONNX=assets/wakeword/che_mika.onnx
   ```
   With `WAKE_MODE=auto`, M.I.K.A. will load and use it automatically.

---

## Tests

The test suite runs 100% offline with no Discord tokens or internet connection required:

```bash
PYTHONPATH=. pytest -v tests/
```
