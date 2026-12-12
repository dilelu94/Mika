from __future__ import annotations

"""DAVE E2EE decryption & SSRC patch for discord-ext-voice-recv."""

import asyncio
import collections
import logging
import os
import re
import struct
import sys
import threading
import time
import wave
from typing import Any, Optional

import discord
import numpy as np

try:
    from mika import config
    from mika.voice import dave_guard, dave_metrics, rtcp_filter, wake_oww
except ImportError:
    import config
    import dave_guard
    import dave_metrics
    import rtcp_filter
    import wake_experiments
    import wake_oww
    import wake_shadow
    import wake_verifier

try:
    from discord.ext import voice_recv
except ImportError:
    voice_recv = None  # type: ignore

try:
    import davey
except ImportError:
    davey = None  # type: ignore

try:
    import soxr
except ImportError:
    soxr = None  # type: ignore

try:
    import audioop
except ImportError:
    audioop = None  # type: ignore

log = logging.getLogger("userbot")
logger = log
_UB_MOD_REF = None
_dave_stats_last_log = 0.0


def set_userbot_module(mod) -> None:
    global _UB_MOD_REF
    _UB_MOD_REF = mod


def _ub_attr(name: str, default=None):
    mod = _UB_MOD_REF or sys.modules.get("userbot.bot") or sys.modules.get("bot")
    return getattr(mod, name, default) if mod is not None else default

def _install_dave_patch():
    try:
        import discord.opus as _discord_opus
        _ub_attr('_make_decoder_loss_safe')(_discord_opus.Decoder)
    except Exception:
        _ub_attr('log').warning("[DAVE] could not make the Opus decoder loss-safe", exc_info=True)

    # Patch VoiceRecvClient._remove_ssrc to avoid crash when _reader is MISSING/None
    if hasattr(voice_recv, "VoiceRecvClient"):
        orig_remove_ssrc = getattr(voice_recv.VoiceRecvClient, "_remove_ssrc", None)
        if orig_remove_ssrc is not None and not getattr(orig_remove_ssrc, "_is_safe_wrapped", False):
            def _safe_remove_ssrc(self, *, user_id: int) -> None:
                ssrc = self._id_to_ssrc.pop(user_id, None)
                if ssrc:
                    reader = getattr(self, "_reader", None)
                    if reader and hasattr(reader, "speaking_timer"):
                        try:
                            reader.speaking_timer.drop_ssrc(ssrc)
                        except Exception:
                            pass
                    self._ssrc_to_id.pop(ssrc, None)

            _safe_remove_ssrc._is_safe_wrapped = True
            voice_recv.VoiceRecvClient._remove_ssrc = _safe_remove_ssrc

    # Track video SSRCs announced on the main voice WebSocket (op 12 VIDEO / op 18 CLIENT_CONNECT)
    try:
        import discord.gateway as _dgw
        _vws_cls = getattr(_dgw, "DiscordVoiceWebSocket", None)
        _orig_recv_msg = getattr(_vws_cls, "received_message", None) if _vws_cls is not None else None
        if _orig_recv_msg is not None and not getattr(_orig_recv_msg, "_is_video_ssrc_wrapped", False):
            async def _wrapped_received_message(self, msg):
                try:
                    if isinstance(msg, dict):
                        op = msg.get("op")
                        d = msg.get("d")
                        if op in (12, 18) and isinstance(d, dict) and d.get("user_id"):
                            uid = int(d["user_id"])
                            state = getattr(self, "_connection", None)
                            if state is not None:
                                v_map = getattr(state, "_video_ssrc_to_id", None)
                                if not isinstance(v_map, dict):
                                    v_map = {}
                                    state._video_ssrc_to_id = v_map
                                id_to_v = getattr(state, "_id_to_video_ssrc", None)
                                if not isinstance(id_to_v, dict):
                                    id_to_v = {}
                                    state._id_to_video_ssrc = id_to_v
                                raw_v = d.get("video_ssrc")
                                if raw_v is not None:
                                    v_ssrc = int(raw_v)
                                    if v_ssrc > 0:
                                        v_map[v_ssrc] = uid
                                        id_to_v[uid] = v_ssrc
                                    elif op == 12:
                                        old_v = id_to_v.pop(uid, None)
                                        if old_v is not None:
                                            v_map.pop(old_v, None)
                                for st in d.get("streams") or []:
                                    if isinstance(st, dict) and st.get("ssrc"):
                                        s_ssrc = int(st["ssrc"])
                                        if s_ssrc > 0:
                                            v_map[s_ssrc] = uid
                                            id_to_v.setdefault(uid, s_ssrc)
                except Exception:
                    pass
                return await _orig_recv_msg(self, msg)

            _wrapped_received_message._is_video_ssrc_wrapped = True
            _vws_cls.received_message = _wrapped_received_message
    except Exception:
        pass

    _orig_init = _ub_attr('AudioReader').__init__

    def _patched_init(self, sink, voice_client, *args, **kwargs):
        _orig_init(self, sink, voice_client, *args, **kwargs)
        # Stash the voice _ub_attr('client') reference on the decryptor so the wrapped
        # _decrypt_rtp_* method can read dave_session + ssrc_user_map.
        # Upstream _ub_attr('AudioReader') signature is (self, sink, voice_client, ...).
        self.decryptor._voice_client = voice_client

    _orig_callback = getattr(_ub_attr('AudioReader'), "callback", None)
    if _orig_callback is not None:
        def _patched_callback(self, packet_data: bytes) -> None:
            if _ub_attr('_detach_if_stale_reader')(self):
                return None
            if rtcp_filter.drop_feedback(packet_data, log):
                return None
            return _orig_callback(self, packet_data)
        _ub_attr('AudioReader').callback = _patched_callback

    def _wrap_method(method_name):
        original = getattr(_ub_attr('PacketDecryptor'), method_name, None)
        if original is None:
            return
        if getattr(original, "_is_dave_wrapped", False):
            return

        def wrapped(self, packet):
            global _dave_stats_last_log
            vc = getattr(self, "_voice_client", None)
            if vc is not None:
                ssrc_map = getattr(vc, "_ssrc_to_id", None)
                if not ssrc_map:
                    ssrc_map = getattr(vc, "ssrc_user_map", {}) or {}
                uid = ssrc_map.get(packet.ssrc) if ssrc_map else None
                if uid and uid in config.IGNORE_USER_IDS:
                    return _ub_attr('_OPUS_SILENCE')

            raw = original(self, packet)

            pkt_pt = getattr(packet, "pt", None)
            if pkt_pt is None and hasattr(packet, "header") and len(packet.header) >= 2:
                pkt_pt = packet.header[1] & 0x7F
            elif pkt_pt is None and isinstance(packet, (bytes, bytearray)) and len(packet) >= 2:
                pkt_pt = packet[1] & 0x7F

            is_video = (pkt_pt is not None) and (pkt_pt not in (120, 111, 121, 77))

            vc = getattr(self, "_voice_client", None)
            if not vc and hasattr(_ub_attr('client'), "voice_clients"):
                for v in _ub_attr('client').voice_clients:
                    if v and v.is_connected():
                        vc = v
                        try:
                            self._voice_client = v
                        except Exception:
                            pass
                        break

            state = getattr(vc, "_connection", None) if vc else None
            dave = getattr(state, "dave_session", None) or getattr(vc, "dave_session", None)

            ssrc_map = (getattr(vc, "_ssrc_to_id", None) or getattr(vc, "ssrc_user_map", {}) or getattr(state, "_ssrc_to_id", {})) if vc else {}
            video_ssrc_map = (getattr(state, "_video_ssrc_to_id", None) or getattr(vc, "_video_ssrc_to_id", None) or {}) if vc else {}
            uid = (video_ssrc_map.get(packet.ssrc) if is_video else None) or (ssrc_map.get(packet.ssrc) if ssrc_map else None)

            # Fallback SSRC resolution if ssrc_map is empty or missing entry
            if not uid and vc:
                if getattr(packet, "ssrc", None):
                    for offset in (1, 2, -1, -2):
                        if (packet.ssrc - offset) in ssrc_map:
                            uid = ssrc_map[packet.ssrc - offset]
                            break
                if not uid:
                    channel = getattr(vc, "channel", None)
                    if channel and hasattr(channel, "members"):
                        bot_id = getattr(getattr(vc, "user", None), "id", None)
                        non_bots = [m.id for m in channel.members if not getattr(m, "bot", False) and m.id != bot_id and m.id not in config.IGNORE_USER_IDS]
                        if len(non_bots) == 1:
                            uid = non_bots[0]

            if uid and vc and getattr(packet, "ssrc", None) and not is_video:
                if hasattr(vc, "_add_ssrc") and callable(vc._add_ssrc):
                    try:
                        vc._add_ssrc(uid, packet.ssrc)
                    except Exception:
                        pass
                if hasattr(vc, "_ssrc_to_id") and isinstance(vc._ssrc_to_id, dict):
                    vc._ssrc_to_id[packet.ssrc] = uid

            if is_video:
                # Pass transport-decrypted RTP packet directly; StreamSnapshotReceiver
                # depacketizes into a full Annex-B frame before calling DAVE decrypt_h264.
                try:
                    from mika.golive.watcher import dispatch_rtp_packet
                    if hasattr(packet, "header") and len(packet.header) >= 12:
                        hdr = bytes(packet.header)
                        clean_hdr = bytes([hdr[0] & ~0x10]) + hdr[1:12]
                        dispatch_rtp_packet(clean_hdr + raw)
                    elif hasattr(packet, "pt"):
                        hdr = struct.pack("!BBHII", 0x80, packet.pt, packet.sequence & 0xFFFF, packet.timestamp & 0xFFFFFFFF, packet.ssrc)
                        dispatch_rtp_packet(hdr + raw)
                except Exception:
                    pass
                return None
            _ub_attr('_dave_stats')["total"] += 1
            payload = raw
            decrypted_ok = False
            dave_ready = getattr(dave, "ready", False) if dave is not None else False

            has_dave_channel = (
                (dave is not None) or
                (vc is not None and getattr(getattr(vc, "_connection", None), "dave_protocol_version", 0) > 0)
            )

            if davey is not None and dave is not None and dave_ready and uid:
                try:
                    decrypted = dave.decrypt(uid, davey.MediaType.audio, raw)
                    if decrypted:
                        if decrypted != raw:
                            _ub_attr('_dave_stats')["dave_ok"] += 1
                            decrypted_ok = True
                        else:
                            _ub_attr('_dave_stats')["dave_skip"] += 1
                except Exception as e:
                    _ub_attr('_dave_stats')["dave_fail"] += 1
                    if _ub_attr('_dave_stats')["dave_fail"] <= 5 or _ub_attr('_dave_stats')["dave_fail"] % 100 == 0:
                        _ub_attr('log').warning(f"[DAVE] Decryption failed for ssrc={getattr(packet, 'ssrc', None)} uid={uid}: {e}")
            else:
                _ub_attr('_dave_stats')["dave_skip"] += 1

            # A DAVE frame that was not decrypted is ciphertext: hand Opus a lost
            # packet (None -> concealment) instead of decoding it into noise.
            payload = dave_guard.audio_payload(raw, decrypted if decrypted_ok else None)

            try:
                outcome = dave_metrics.classify_audio_packet(
                    raw, decrypted_ok=decrypted_ok, dave_ready=dave_ready, uid=uid
                )
                _ub_attr('_dave_metrics').record(uid, outcome)
                _ub_attr('_dave_outage').record(
                    decrypted_ok=decrypted_ok,
                    failed=outcome in dave_metrics.FAIL_REASONS,
                    now=time.monotonic(),
                )
                summary = _ub_attr('_dave_metrics').flush_if_due()
                if summary is not None:
                    _ub_attr('_emit_dave_audio_health')(summary, dave)
            except Exception:
                pass  # metrics must never break the audio path

            now_mono = time.monotonic()
            if now_mono - _dave_stats_last_log >= _ub_attr('_DAVE_STATS_INTERVAL_SEC'):
                _dave_stats_last_log = now_mono
                _ub_attr('log').info(
                    f"[DAVE-STATS] total={_ub_attr('_dave_stats')['total']} ok={_ub_attr('_dave_stats')['dave_ok']} "
                    f"skip={_ub_attr('_dave_stats')['dave_skip']} fail={_ub_attr('_dave_stats')['dave_fail']} | "
                    f"ssrc={getattr(packet, 'ssrc', None)} -> uid={uid} | "
                    f"dave_exists={dave is not None} ready={dave_ready} "
                    f"decrypted_ok={decrypted_ok} | ssrc_map_len={len(ssrc_map)}"
                )

            return payload

        wrapped._is_dave_wrapped = True
        setattr(_ub_attr('PacketDecryptor'), method_name, wrapped)

    for mode in [
        "xsalsa20_poly1305",
        "xsalsa20_poly1305_suffix",
        "xsalsa20_poly1305_lite",
        "aead_xchacha20_poly1305_rtpsize",
        "aead_aes256_gcm_rtpsize",
        "aead_aes256_gcm",
    ]:
        _wrap_method(f"_decrypt_rtp_{mode}")

    for attr in dir(_ub_attr('PacketDecryptor')):
        if attr.startswith("_decrypt_rtp_"):
            _wrap_method(attr)
