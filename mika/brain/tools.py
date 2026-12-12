"""Gemini function declarations for Mika / Indio companion capabilities."""

from __future__ import annotations

from typing import Any

COMPANION_TOOLS: list[dict[str, Any]] = [
    {
        "name": "switch_persona",
        "description": (
            "Cambia el personaje activo del companion a cualquiera de los registrados en characters/ "
            "(ej. 'mika', 'indio', o cualquier personaje personalizado listado en [PERSONAJES DISPONIBLES]). "
            "Cambia voz, personalidad, cámara y wake-word en vivo."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "persona": {
                    "type": "STRING",
                    "description": "ID del personaje destino (ej. 'mika', 'indio' o custom).",
                },
                "frase": {
                    "type": "STRING",
                    "description": "Confirmación corta en personaje (2 a 6 palabras).",
                },
            },
            "required": ["persona", "frase"],
        },
    },
    {
        "name": "camera_control",
        "description": (
            "Controla la cámara facial con lip-sync del companion: prender ('start'), apagar ('stop'), "
            "cambiar modelo ('switch_model': 'garabato' o 'video'), o cambiar el fondo dinámico "
            "('set_background': 'auto' según hora/día especial, nombre de fondo en [FONDOS DISPONIBLES], "
            "color hex como '#1a1b26', o 'gradient')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "enum": ["start", "stop", "switch_model", "set_background", "status"],
                },
                "model": {
                    "type": "STRING",
                    "enum": ["garabato", "video"],
                    "description": "Modelo de cámara para start o switch_model.",
                },
                "background": {
                    "type": "STRING",
                    "description": "Fondo dinámico para set_background (ej. 'auto', 'cyberpunk_neon', 'morning_cafe', '#1a1b26', 'gradient').",
                },
                "frase": {
                    "type": "STRING",
                    "description": "Confirmación corta en personaje (2 a 6 palabras).",
                },
            },
            "required": ["action", "frase"],
        },
    },
    {
        "name": "watch_stream",
        "description": "Mira una captura en vivo del stream GoLive de alguien en el canal de voz para comentarlo.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "target": {
                    "type": "STRING",
                    "description": "Nombre opcional de quien está streameando (si no se especifica, elige el activo).",
                },
            },
        },
    },
    {
        "name": "watch_camera",
        "description": "Mira una captura en vivo de la cámara de alguien en el canal de voz para comentarla.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "target": {
                    "type": "STRING",
                    "description": "Nombre opcional de quien tiene la cámara prendida.",
                },
            },
        },
    },
    {
        "name": "start_stream",
        "description": (
            "Inicia una transmisión GoLive en el canal de voz actual reproduciendo una URL de YouTube, "
            "stream M3U8/IPTV, enlace directo de video o búsqueda de YouTube."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query_or_url": {
                    "type": "STRING",
                    "description": "URL directa, enlace de YouTube/M3U8 o búsqueda de YouTube.",
                },
                "frase": {
                    "type": "STRING",
                    "description": "Confirmación corta en personaje (2 a 6 palabras).",
                },
            },
            "required": ["query_or_url", "frase"],
        },
    },
    {
        "name": "stop_stream",
        "description": "Detiene la transmisión GoLive actual y restaura la cámara si estaba encendida.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "frase": {
                    "type": "STRING",
                    "description": "Confirmación corta en personaje (2 a 6 palabras).",
                },
            },
            "required": ["frase"],
        },
    },
    {
        "name": "stream_status",
        "description": "Consulta si hay un stream GoLive activo, qué se está pasando y cuántos viewers hay.",
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
    {
        "name": "voice_control",
        "description": "Controla acciones de voz: unirse ('join'), salir ('leave'), frenar audio ('stop_audio') o reproducir ASMR ('play_asmr').",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "enum": ["join", "leave", "stop_audio", "play_asmr"],
                },
                "track": {
                    "type": "STRING",
                    "description": "Nombre opcional de pista ASMR para play_asmr.",
                },
                "frase": {
                    "type": "STRING",
                    "description": "Confirmación corta en personaje (2 a 6 palabras).",
                },
            },
            "required": ["action", "frase"],
        },
    },
    {
        "name": "save_memory",
        "description": "Guarda un dato confirmado importante sobre un usuario en la memoria a largo plazo.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "user": {
                    "type": "STRING",
                    "description": "Nombre del usuario al que corresponde el dato.",
                },
                "fact": {
                    "type": "STRING",
                    "description": "Dato concreto y conciso a recordar.",
                },
                "topic": {
                    "type": "STRING",
                    "description": "Tema opcional (ej. comida, musica, juego, mascota).",
                },
                "frase": {
                    "type": "STRING",
                    "description": "Confirmación corta en personaje (2 a 6 palabras).",
                },
            },
            "required": ["user", "fact", "frase"],
        },
    },
    {
        "name": "use_image",
        "description": "Envía en el chat una imagen/meme guardada previamente en la galería del companion.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Descripción o palabras clave de la imagen a buscar.",
                },
                "frase": {
                    "type": "STRING",
                    "description": "Texto corto acompañando la imagen.",
                },
            },
            "required": ["query", "frase"],
        },
    },
    {
        "name": "set_voice_effect",
        "description": "Aplica o quita un efecto de voz FFmpeg al TTS ('normal', 'robot', 'ardilla', 'grave', 'eco', 'telefono', 'cueva').",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "effect": {
                    "type": "STRING",
                    "enum": ["normal", "robot", "ardilla", "grave", "eco", "telefono", "cueva"],
                },
                "frase": {
                    "type": "STRING",
                    "description": "Confirmación corta en personaje (2 a 6 palabras).",
                },
            },
            "required": ["effect", "frase"],
        },
    },
    {
        "name": "get_voice_context",
        "description": "Obtiene información actualizada de quién está en el canal de voz, quién tiene cámara o stream y el estado del companion.",
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
    {
        "name": "play_game",
        "description": (
            "Inicia o avanza un mini-juego social por voz o chat (sin apuestas ni economía): "
            "'trivia' (preguntas), 'ppt' (piedra papel o tijera), 'ahorcado' (adivinar palabra), "
            "'dados' (ej. '1d20' o '2d6'), 'verdad_o_reto', 'ruleta_decision' (elige entre opciones o gente en voz), "
            "o 'puntaje' (ver puntos de la sesión)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "game": {
                    "type": "STRING",
                    "enum": ["trivia", "ppt", "ahorcado", "dados", "verdad_o_reto", "ruleta_decision", "puntaje"],
                },
                "action": {
                    "type": "STRING",
                    "enum": ["start", "answer", "guess", "skip"],
                    "description": "Acción dentro del juego (default 'start').",
                },
                "input_text": {
                    "type": "STRING",
                    "description": "Respuesta, jugada ('piedra'), letra, dados ('2d6'), 'verdad'/'reto', u opciones separadas por coma.",
                },
            },
            "required": ["game"],
        },
    },
]
