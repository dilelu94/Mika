"""Camera (self-video) mode on an EXISTING voice connection.

Unlike Go Live (a second voice connection for a stream), the camera rides the
same voice connection the account already has: ``self_video=True`` in the
voice state + op 12 VIDEO with the video SSRC, and H.264 over the same UDP
socket / DAVE session.  Only user accounts can do this (selfbots built on
discord.py-self); bot accounts can't send video.

Off by default.  Nothing here touches ``vc.play()`` (audio stays free for the
TTS) and the account's self_mute / self_deaf are preserved.  Every failure is
logged and swallowed by the caller; the voice connection must never break
because of the camera.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Optional

log = logging.getLogger("golive.camera")

DEFAULT_FPS = 15
FIFO_DIR = "/tmp"
DEFAULT_SCALE = "1280:720"
WATCH_INTERVAL_SECONDS = 5.0


def _video_player_module():
    # Lazy: importing video_player runs ffmpeg encoder detection.
    try:
        from mika.golive.slopsoil import video_player
    except ModuleNotFoundError:
        from slopsoil import video_player  # type: ignore[no-redef]
    return video_player


def _video_off_payload(ssrc: int) -> dict:
    try:
        from mika.golive.video_compat import video_off_payload
    except ModuleNotFoundError:
        from video_compat import video_off_payload  # type: ignore[no-redef]
    return video_off_payload(ssrc)


class CameraStream:
    """Camera of one voice client: still image (or any ffmpeg source) as video."""

    def __init__(self, vc: Any) -> None:
        self.vc = vc
        self.source: str = ""
        self.fps = DEFAULT_FPS
        self.scale = DEFAULT_SCALE
        self.still = True
        self.player: Any = None
        self._ssrc: int = 0
        self._watch_task: Optional[asyncio.Task] = None
        self._active = False
        # "Cara que habla": atlas de bocas + hilo que escribe frames crudos a una FIFO.
        self.face: Any = None
        self.feeder: Any = None
        self._fifo: str = ""
        self.rest_emotion: str = "neutral"

    @property
    def active(self) -> bool:
        return self._active

    def status(self) -> dict:
        p = self.player
        f = self.feeder
        return {
            "active": self._active,
            "source": self.source,
            "mode": "face" if self.face is not None else "image",
            "model": getattr(self.face, "kind", "garabato") if self.face is not None else None,
            "fps": self.fps,
            "scale": self.scale,
            "ssrc": self._ssrc,
            "player_alive": bool(p is not None and p.is_alive()),
            "packets_sent": getattr(p, "_packets_sent", 0) if p is not None else 0,
            "mouth_frames": getattr(f, "mouth_frames", 0) if f is not None else 0,
            "emotion": f._shown_emotion(f._clock()) if f is not None else "neutral",
            "rest_emotion": self.rest_emotion,
            "expressions": bool(self.face is not None and getattr(self.face, "has_expressions", False)),
            "blinks": getattr(f, "blinks", 0) if f is not None else 0,
        }

    # ── cara que habla ──
    def speak(
        self, wav_path: str, emotion: Optional[str] = None, rest: Optional[str] = None
    ) -> bool:
        """El Indio esta diciendo ``wav_path``: mover la boca (y poner ``emotion``, si viene).
        False si no hay cara."""
        f = self.feeder
        if not self._active or f is None:
            return False
        if rest is not None:
            self.set_rest_emotion(rest)
        f.speak(wav_path, emotion=emotion)
        return True

    def set_rest_emotion(self, emotion: str) -> None:
        from mika.golive import camera_face

        self.rest_emotion = camera_face.normalize_emotion(emotion)
        if self.feeder is not None:
            self.feeder.set_rest_emotion(self.rest_emotion)

    def clear_speech(self) -> None:
        f = self.feeder
        if f is not None:
            f.clear()

    def _stop_feeder(self) -> None:
        f, self.feeder = self.feeder, None
        if f is not None:
            f.stop()
        fifo, self._fifo = self._fifo, ""
        if fifo:
            try:
                os.remove(fifo)
            except OSError:
                pass

    def _start_face_feeder(self) -> str:
        """Crea la FIFO del ssrc actual y el hilo que le escribe frames. Devuelve su ruta."""
        from mika.golive import camera_face

        self._stop_feeder()
        fifo = os.path.join(FIFO_DIR, f"camera_face_{self.vc.ssrc + 1}.fifo")
        try:
            os.remove(fifo)
        except OSError:
            pass
        os.mkfifo(fifo)
        self._fifo = fifo
        self.feeder = camera_face.FaceFeeder(
            self.face, fifo, fps=self.fps, offset_ms=camera_face.lipsync_offset_ms(),
            rest_emotion=self.rest_emotion,
        )
        self.feeder.start()
        return fifo

    async def _set_self_video(self, enabled: bool) -> None:
        """Flip self_video keeping the current self_mute / self_deaf."""
        vc = self.vc
        guild = vc.guild
        voice = getattr(getattr(guild, "me", None), "voice", None)
        self_mute = bool(getattr(voice, "self_mute", False))
        self_deaf = bool(getattr(voice, "self_deaf", False))
        await guild.change_voice_state(
            channel=vc.channel,
            self_mute=self_mute,
            self_deaf=self_deaf,
            self_video=enabled,
        )
        log.info(
            "[CAMERA] voice state self_video=%s (self_mute=%s self_deaf=%s) channel=%s",
            enabled, self_mute, self_deaf, getattr(vc.channel, "id", None),
        )

    def _start_player(self) -> None:
        vp = _video_player_module()
        if vp._ENCODER is None:
            raise RuntimeError("no H.264 encoder available (ffmpeg libx264/libopenh264)")
        self._ssrc = self.vc.ssrc
        extra: dict = {}
        url = self.source
        if self.face is not None:
            url = self._start_face_feeder()
            extra["raw_video"] = (self.face.W, self.face.H)
        self.player = vp.H264VideoPlayer(
            url=url,
            voice_client=self.vc,
            fps=float(self.fps),
            live=True,
            audio=False,
            still_image=self.still and self.face is None,
            audio_sink=False,
            scale=self.scale,
            title="camera",
            **extra,
        )
        self.player.start()
        log.info(
            "[CAMERA] video player started source=%s fps=%s scale=%s video_ssrc=%s",
            self.source, self.fps, self.scale, self._ssrc + 1,
        )

    @staticmethod
    def _face_scale(face: Any, target_h: int = 720) -> str:
        w = int(getattr(face, "W", 0) or 0)
        h = int(getattr(face, "H", 0) or 0)
        if w <= 0 or h <= 0:
            return DEFAULT_SCALE
        if h == target_h and w % 2 == 0:
            return f"{w}:{h}"
        scaled_w = max(2, int(round(w * (target_h / h) / 2.0)) * 2)
        return f"{scaled_w}:{target_h}"

    async def start(
        self,
        source: str,
        *,
        fps: int = DEFAULT_FPS,
        scale: Optional[str] = None,
        still: bool = True,
        face: Any = None,
        rest_emotion: Optional[str] = None,
    ) -> None:
        """``face``: un ``camera_face.CameraAtlas`` => cara que habla (``source`` se ignora).
        ``rest_emotion``: cara de reposo (neutral, o enojado en un dia cruzado)."""
        if self._active:
            await self.stop()
        if rest_emotion is not None:
            self.rest_emotion = rest_emotion
        self.face = face
        if face is not None:
            source = "face"
            if scale is None:
                scale = self._face_scale(face)
        elif scale is None:
            scale = DEFAULT_SCALE
        self.source, self.fps, self.scale, self.still = source, fps, scale, still
        try:
            await self._set_self_video(True)
            await self.vc.ws.client_connect()
            log.info(
                "[CAMERA] op 12 VIDEO sent audio_ssrc=%s video_ssrc=%s",
                self.vc.ssrc, self.vc.ssrc + 1,
            )
            self._start_player()
        except Exception:
            log.exception("[CAMERA] start failed; turning camera off")
            self._active = True  # so stop() cleans every step
            await self.stop()
            raise
        self._active = True
        self._watch_task = asyncio.create_task(self._watch(), name="camera-watch")

    async def stop(self) -> None:
        was_active = self._active
        self._active = False
        task, self._watch_task = self._watch_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        player, self.player = self.player, None
        if player is not None:
            try:
                player.stop()
            except Exception:
                log.exception("[CAMERA] player.stop failed")
        self._stop_feeder()
        if not was_active:
            return
        vc = self.vc
        try:
            ws = getattr(vc, "ws", None)
            if ws is not None and vc.is_connected():
                await ws.send_as_json(_video_off_payload(vc.ssrc))
                log.info("[CAMERA] op 12 VIDEO off sent")
        except Exception:
            log.warning("[CAMERA] could not send video-off op 12", exc_info=True)
        try:
            if vc.is_connected():
                await self._set_self_video(False)
        except Exception:
            log.warning("[CAMERA] could not clear self_video", exc_info=True)
        log.info("[CAMERA] stopped")

    async def _watch(self) -> None:
        """Restart the player after a voice reconnect (new ssrc); stop if gone."""
        try:
            while self._active:
                await asyncio.sleep(WATCH_INTERVAL_SECONDS)
                if not self._active:
                    return
                vc = self.vc
                if not vc.is_connected():
                    log.info("[CAMERA] voice disconnected; camera off")
                    self._active = False
                    if self.player is not None:
                        self.player.stop()
                        self.player = None
                    self._stop_feeder()
                    return
                if vc.ssrc != self._ssrc or (
                    self.player is not None and not self.player.is_alive()
                ):
                    log.warning(
                        "[CAMERA] ssrc changed or player died (ssrc %s -> %s); restarting",
                        self._ssrc, vc.ssrc,
                    )
                    if self.player is not None:
                        self.player.stop()
                    await self._set_self_video(True)
                    await vc.ws.client_connect()
                    log.info("[CAMERA] op 12 VIDEO re-sent audio_ssrc=%s", vc.ssrc)
                    self._start_player()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("[CAMERA] watchdog failed; camera off")
            self._active = False


_cameras: dict[int, CameraStream] = {}


async def start_camera(vc: Any, source: str, **kwargs: Any) -> CameraStream:
    """Turn the camera on for ``vc``'s guild (replaces a running one)."""
    gid = vc.guild.id
    cam = _cameras.get(gid)
    if cam is None or cam.vc is not vc:
        if cam is not None:
            await cam.stop()
        cam = _cameras[gid] = CameraStream(vc)
    await cam.start(source, **kwargs)
    return cam


async def stop_camera(guild_id: int) -> bool:
    """Turn the camera off. Returns False if it wasn't on."""
    cam = _cameras.pop(guild_id, None)
    if cam is None or not cam.active:
        return False
    await cam.stop()
    return True


def speak_on_camera(
    guild_id: int, wav_path: str, emotion: Optional[str] = None, rest: Optional[str] = None
) -> bool:
    """Mover la boca de la cara con el TTS ``wav_path`` que acaba de arrancar.

    ``emotion``: expresion de esa respuesta (``None`` = no tocarla). No-op (False) si la
    camara esta apagada o en modo imagen. Nunca levanta."""
    try:
        cam = _cameras.get(guild_id)
        return bool(cam is not None and cam.speak(wav_path, emotion=emotion, rest=rest))
    except Exception:
        log.warning("[CAMERA] speak_on_camera failed", exc_info=True)
        return False


def clear_camera_speech(guild_id: int) -> None:
    try:
        cam = _cameras.get(guild_id)
        if cam is not None:
            cam.clear_speech()
    except Exception:
        log.warning("[CAMERA] clear_camera_speech failed", exc_info=True)


def camera_status(guild_id: int) -> dict:
    cam = _cameras.get(guild_id)
    return cam.status() if cam is not None else {"active": False}


def set_camera_background(guild_id: int, bg_spec: str) -> bool:
    """Dynamically change the background behind a transparent GarabatoAtlas (e.g. Mika)."""
    cam = _cameras.get(guild_id)
    if cam is None or not cam.active:
        return False
    feeder = getattr(cam, "_feeder", None)
    atlas = getattr(feeder, "atlas", None) if feeder is not None else None
    if atlas is None or not hasattr(atlas, "set_background"):
        return False
    changed = bool(atlas.set_background(bg_spec))
    if changed and hasattr(feeder, "_comp") and feeder._comp is not None:
        try:
            feeder._comp.set(atlas.silence, feeder._emotion, False)
        except Exception:
            pass
    return changed

