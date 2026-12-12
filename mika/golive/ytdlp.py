"""yt-dlp download and live-stream extraction helpers.

Used by the TV cog to serve `!play <URL>`: ``_yt_extract_live_url`` returns a
direct stream URL for live broadcasts (metadata only, no download), while
``_yt_download`` downloads VODs into a temp dir for streaming, with cleanup
helpers for the temp directory.

Instagram feed discovery uses instaloader (preferred, with Chrome 150 UA)
or falls back to yt-dlp flat-playlist extraction.  A persistent cache
(``data/reel_cache.json``) keeps the reel queue alive across rate-limits
and restarts.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

_CHROME_150_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/150.0.0.0 Safari/537.36"
)

_REEL_CACHE_PATH: str | None = None


def _set_reel_cache_path(path: str) -> None:
    global _REEL_CACHE_PATH
    _REEL_CACHE_PATH = path


def _reel_cache_shortcodes() -> list[str]:
    if not _REEL_CACHE_PATH:
        return []
    try:
        import json
        with open(_REEL_CACHE_PATH) as f:
            data = json.load(f)
        return data.get("shortcodes", [])
    except Exception:
        return []


def _save_reel_cache(shortcodes: list[str]) -> None:
    if not _REEL_CACHE_PATH:
        return
    try:
        import json
        from datetime import datetime
        data = {
            "shortcodes": shortcodes[:200],
            "last_updated": datetime.now().isoformat(),
        }
        os.makedirs(os.path.dirname(_REEL_CACHE_PATH), exist_ok=True)
        with open(_REEL_CACHE_PATH, "w") as f:
            json.dump(data, f)
    except Exception as e:
        log.warning("cache save fallo: %s", e)


def _cache_reel_urls(urls: list[str]) -> None:
    try:
        cached = _reel_cache_shortcodes()
        new_shortcodes = [u.rstrip("/").rsplit("/", 1)[-1] for u in urls]
        merged = list(dict.fromkeys(new_shortcodes + cached))[:200]
        _save_reel_cache(merged)
    except Exception as e:
        log.warning("cache merge save fallo: %s", e)


def _get_cookies_path() -> str | None:
    parent_cookies = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "cookies.txt"))
    if os.path.exists(parent_cookies):
        return parent_cookies
    local_cookies = os.path.abspath(os.path.join(os.path.dirname(__file__), "cookies.txt"))
    if os.path.exists(local_cookies):
        return local_cookies
    return None


def _get_instagram_cookies_path() -> str | None:
    candidates = [
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "instagram_cookies.txt")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "instagram_cookies.txt")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "cookies.txt")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "cookies.txt")),
    ]
    import http.cookiejar
    first: str | None = None
    for path in candidates:
        if not os.path.exists(path):
            continue
        if first is None:
            first = path
        try:
            cj = http.cookiejar.MozillaCookieJar(path)
            cj.load()
            if any(c.name == "sessionid" for c in cj):
                return path
        except Exception:
            continue
    return first


def _resolve_shared_ytdlp_site_packages() -> str | None:
    """Return site-packages path of the shared YT_DLP_PATH venv (resolving symlinks)."""
    repo_root = Path(__file__).resolve().parent.parent
    candidates = [
        os.environ.get("YT_DLP_PATH", "").strip(),
        str(repo_root / "venv" / "bin" / "yt-dlp"),
        shutil.which("yt-dlp") or "",
    ]
    py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    for cand in candidates:
        if not cand:
            continue
        p = Path(cand)
        if not p.exists():
            continue
        resolved = p.resolve()
        venv_root = resolved.parent.parent
        preferred = venv_root / "lib" / py_ver / "site-packages"
        if preferred.is_dir():
            return str(preferred)
        lib_dir = venv_root / "lib"
        if lib_dir.is_dir():
            for sp in sorted(lib_dir.glob("python*/site-packages")):
                if sp.is_dir():
                    return str(sp)
    return None


def _import_yt_dlp():
    """Import yt_dlp, preferring the shared YT_DLP_PATH venv when not mocked."""
    if "yt_dlp" in sys.modules:
        return sys.modules["yt_dlp"]
    site_pkg = _resolve_shared_ytdlp_site_packages()
    if site_pkg and site_pkg not in sys.path:
        sys.path.insert(0, site_pkg)
    import yt_dlp
    return yt_dlp


def _resolve_ytdlp_bin() -> str | None:
    """Return the yt-dlp executable path (preferring YT_DLP_PATH, matching /play)."""
    repo_root = Path(__file__).resolve().parent.parent
    candidates = [
        os.environ.get("YT_DLP_PATH", "").strip(),
        str(repo_root / "venv" / "bin" / "yt-dlp"),
        shutil.which("yt-dlp") or "",
    ]
    for cand in candidates:
        if not cand:
            continue
        if os.path.isabs(cand) or os.sep in cand:
            if os.path.exists(cand):
                return cand
        else:
            found = shutil.which(cand)
            if found:
                return found
    return None


def _get_extractor_args() -> dict | None:
    pot_url = os.environ.get("YT_DLP_POT_BASE_URL", "http://127.0.0.1:4416").strip()
    if pot_url:
        return {"youtubepot-bgutilhttp": {"base_url": [pot_url]}}
    return None


def _parse_ytdlp_info(info: dict | None, url: str) -> tuple[str, str, bool] | None:
    """Extract (stream_url_or_pair, title, is_live) from a yt-dlp info dict."""
    if not info:
        return None

    is_twitch = "twitch.tv" in url.lower()
    default_title = "Twitch Stream" if is_twitch else "YouTube Stream"
    title: str = info.get("title") or info.get("uploader") or default_title
    is_live = info.get("live_status") == "is_live" or info.get("is_live") is True

    # HLS for live streams only (avoids YouTube's unreliable HLS for VODs).
    formats: list[dict] = info.get("formats") or []
    hls = [
        f for f in formats
        if f.get("protocol", "").startswith("m3u8")
        and f.get("url")
        and f.get("vcodec") not in (None, "none")
    ]
    if is_live and hls:
        best = max(hls, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        return best["url"], title, is_live

    if info.get("requested_formats"):
        req = info["requested_formats"]
        if len(req) == 2:
            return (req[0]["url"], req[1]["url"]), title, is_live

    if info.get("url"):
        return info["url"], title, is_live

    return None


def _build_cli_args(
    yt_bin: str,
    url: str,
    *,
    fmt: str | None = None,
    cookies: str | None = None,
    user_agent: str | None = None,
    socket_timeout: int | None = None,
    no_playlist: bool = True,
    flat_playlist: bool = False,
    playlist_end: int | None = None,
) -> list[str]:
    cmd = [yt_bin, "--no-warnings", "--dump-single-json", "--no-download"]
    if no_playlist:
        cmd.append("--no-playlist")
    if flat_playlist:
        cmd.append("--flat-playlist")
    if playlist_end is not None:
        cmd += ["--playlist-end", str(playlist_end)]
    if socket_timeout is not None:
        cmd += ["--socket-timeout", str(socket_timeout)]
    if fmt:
        cmd += ["--remote-components", "ejs:github", "-f", fmt]
    if user_agent:
        cmd += ["--user-agent", user_agent]
    if cookies:
        cmd += ["--cookies", cookies]
    pot_url = os.environ.get("YT_DLP_POT_BASE_URL", "http://127.0.0.1:4416").strip()
    if pot_url:
        cmd += ["--extractor-args", f"youtubepot-bgutilhttp:base_url={pot_url}"]
    cmd.append(url)
    return cmd


async def _yt_extract_url(url: str) -> tuple[str, str, bool] | None:
    """Return (stream_url, title, is_live) if url can be streamed directly, else None.

    Uses yt-dlp metadata only — no download — so it's fast.
    """
    fmt = "bestvideo[vcodec!*=av01]+bestaudio/best[vcodec!*=av01]"
    is_instagram = "instagram.com" in url.lower()
    cookies = _get_instagram_cookies_path() if is_instagram else _get_cookies_path()

    # Prefer the standalone yt-dlp CLI binary (same as /play) so Python 3.10
    # processes don't fail importing yt-dlp builds that require Python 3.11+.
    if "yt_dlp" not in sys.modules:
        yt_bin = _resolve_ytdlp_bin()
        if yt_bin:
            cmd = _build_cli_args(
                yt_bin,
                url,
                fmt=fmt,
                cookies=cookies,
                user_agent=_CHROME_150_UA if is_instagram else None,
                socket_timeout=15,
                no_playlist=True,
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode != 0:
                err_msg = stderr.decode("utf-8", errors="replace").strip()
                raise RuntimeError(err_msg or f"yt-dlp exited with code {proc.returncode}")
            raw = stdout.decode("utf-8", errors="replace").strip()
            info = json.loads(raw) if raw else None
            return _parse_ytdlp_info(info, url)

    yt_dlp = _import_yt_dlp()

    def _run() -> tuple[str, str, bool] | None:
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": 15,
            "remote_components": ["ejs:github"],
            "format": fmt,
        }
        if is_instagram:
            opts["http_headers"] = {"User-Agent": _CHROME_150_UA}
        if cookies:
            opts["cookiefile"] = cookies
        ext_args = _get_extractor_args()
        if ext_args:
            opts["extractor_args"] = ext_args

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)

        return _parse_ytdlp_info(info, url)

    return await asyncio.to_thread(_run)


def _extract_instagram_sync(url: str) -> dict | None:
    """Return ``{video_url, audio_url, title}`` for an Instagram reel (sync).

    Instagram delivers audio and video as separate DASH streams, so we
    return both URLs.  The caller passes them as ``(-i video -i audio)``
    to FFmpeg.  This is the synchronous version for use in player threads.

    Returns ``None`` if extraction fails.
    """
    cookies = _get_instagram_cookies_path()
    info = None

    if "yt_dlp" not in sys.modules:
        yt_bin = _resolve_ytdlp_bin()
        if yt_bin:
            cmd = _build_cli_args(
                yt_bin,
                url,
                fmt="bestvideo+bestaudio/best",
                cookies=cookies,
                no_playlist=True,
            )
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            if res.returncode != 0 or not res.stdout.strip():
                return None
            info = json.loads(res.stdout)

    if info is None:
        yt_dlp = _import_yt_dlp()

        opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "format": "bestvideo+bestaudio/best",
        }
        if cookies:
            opts["cookiefile"] = cookies
        ext_args = _get_extractor_args()
        if ext_args:
            opts["extractor_args"] = ext_args

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except (yt_dlp.utils.DownloadError, yt_dlp.utils.ExtractorError):
            return None

    if not info:
        return None

    title = info.get("title") or "Instagram Reel"
    video_url = None
    audio_url = None

    if info.get("requested_formats") and len(info["requested_formats"]) >= 2:
        req = info["requested_formats"]
        video_url = req[0].get("url")
        audio_url = req[1].get("url")
    elif info.get("url"):
        video_url = info["url"]

    if not video_url:
        return None

    if audio_url == video_url:
        audio_url = None

    return {
        "video_url": video_url,
        "audio_url": audio_url,
        "title": title,
    }


async def _yt_extract_instagram(url: str) -> dict | None:
    """Return ``{video_url, audio_url, title}`` for an Instagram reel.

    Instagram delivers audio and video as separate DASH streams, so we
    return both URLs.  The caller passes them as ``(-i video -i audio)``
    to FFmpeg.

    Returns ``None`` if extraction fails.
    """
    return await asyncio.to_thread(_extract_instagram_sync, url)


def _instagram_api_reel_feed_urls(limit: int = 20) -> list[str]:
    """Fetch reel URLs from Instagram's Reels tab feed API.

    Uses session cookies from ``instagram_cookies.txt`` to authenticate as
    the logged-in user and retrieves their Reels tab feed (the same reels
    you see on the Reels tab in the Instagram app or web) directly via
    Instagram's private Web API (``clips/discover/``).

    Returns up to ``limit`` reel page URLs (e.g.
    ``https://www.instagram.com/reel/<shortcode>/``) or an empty list on
    any error (missing cookies, network failure, rate-limit, auth rejection).
    """
    cookies_path = _get_instagram_cookies_path()
    if not cookies_path:
        log.warning("[INSTA-API] No instagram_cookies.txt found")
        return []

    import http.cookiejar
    import requests as _requests
    import time

    cj = http.cookiejar.MozillaCookieJar(cookies_path)
    try:
        cj.load()
    except Exception as e:
        log.warning("[INSTA-API] cookie load fallo: %s", e)
        return []

    csrftoken = ""
    for c in cj:
        if c.name == "csrftoken" and c.value:
            csrftoken = c.value
            break

    session = _requests.Session()
    for c in cj:
        session.cookies.set(c.name, c.value, domain=c.domain, path=c.path)
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/135.0.0.0 Safari/537.36"
        ),
        "X-IG-App-ID": "936619743392459",
        "X-Requested-With": "XMLHttpRequest",
        "X-CSRFToken": csrftoken,
        "Referer": "https://www.instagram.com/",
        "Origin": "https://www.instagram.com/",
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
    })

    urls: list[str] = []
    max_id: str | None = None
    retries = 0

    try:
        while len(urls) < limit:
            data_dict: dict[str, str] = {}
            if max_id:
                data_dict["max_id"] = max_id

            resp = session.post(
                "https://www.instagram.com/api/v1/clips/discover/",
                data=data_dict,
                timeout=15,
            )
            if resp.status_code == 429:
                retries += 1
                if retries > 3:
                    log.warning("[INSTA-API] rate-limit agotado tras %d reintos", retries)
                    break
                wait = 10 * retries
                log.warning("[INSTA-API] rate-limit (429), esperando %ds...", wait)
                time.sleep(wait)
                continue

            if resp.status_code != 200:
                log.warning(
                    "[INSTA-API] HTTP %d en clips/discover: %s",
                    resp.status_code, resp.text[:300],
                )
                break

            data = resp.json()
            items = data.get("items", [])
            for item in items:
                if not isinstance(item, dict):
                    continue
                media = item.get("media", item)
                media_type = media.get("media_type", 0)
                code = media.get("code") or ""
                if media_type == 2 and code:
                    urls.append(f"https://www.instagram.com/reel/{code}/")
                    if len(urls) >= limit:
                        break

            paging = data.get("paging_info") or {}
            max_id = paging.get("max_id") or None
            if not max_id or not items:
                break
    except Exception as e:
        log.warning("[INSTA-API] fallo: %s", e)
        return []

    return urls


def _instaloader_reel_feed_urls(url: str, limit: int = 20) -> list[str]:
    """Return up to ``limit`` reel page URLs using instaloader.

    Strategy 0: Instagram Reels tab feed API (clips/discover/ via
    session cookies in ``instagram_cookies.txt``).  This replaces the old
    instaloader ``get_feed_posts()`` approach, which requires a ``username``
    attribute that we cannot set without full password login.

    If the API returns nothing (no cookies, rate-limited, etc.), falls
    through to:
    1. ``Hashtag.get_posts()`` — tag page with SectionIterator
    2. ``Hashtag.get_posts_resumable()`` — tag page with GraphQL
    3. ``Profile.from_username().get_posts()`` — user profile
    4. ``_ytdlp_reel_feed_urls()`` — yt-dlp flat playlist

    Results are saved to the persistent reel cache on success.
    """
    # Strategy 0: Instagram Reels tab feed API (clips/discover/)
    all_urls = _instagram_api_reel_feed_urls(limit)
    if all_urls:
        log.info("[INSTALOADER] API clips/discover: %d reels", len(all_urls))
        _cache_reel_urls(all_urls)
        return all_urls

    try:
        import http.cookiejar
        from urllib.parse import urlparse

        import instaloader
    except ImportError:
        log.warning("instaloader not installed, falling back to yt-dlp")
        return _ytdlp_reel_feed_urls(url, limit)

    def _build_loader() -> instaloader.Instaloader | None:
        try:
            L = instaloader.Instaloader(quiet=True)
            L.context.user_agent = _CHROME_150_UA
            cookies_path = _get_instagram_cookies_path()
            if cookies_path:
                cj = http.cookiejar.MozillaCookieJar(cookies_path)
                cj.load()
                for c in cj:
                    domain = c.domain.lstrip(".")
                    L.context._session.cookies.set(
                        c.name, c.value,
                        domain=domain,
                        path=c.path,
                    )
                    if c.name == "ds_user_id" and c.value:
                        L.context.user_id = int(c.value)
                        L.context.username = str(c.value)
            return L
        except Exception as e:
            log.warning("instaloader init falló: %s", e)
            return None

    def _take_reels(posts, limit: int) -> list[str]:
        urls = []
        for post in posts:
            if post.is_video and len(urls) < limit:
                urls.append(f"https://www.instagram.com/reel/{post.shortcode}/")
            if len(urls) >= limit:
                break
        return urls

    L = _build_loader()
    if not L:
        return _ytdlp_reel_feed_urls(url, limit)

    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    tag = None
    if "/tags/" in path or "/explore/tags/" in path:
        tag = path.rsplit("/tags/", 1)[-1].split("/")[0]
    username = path.strip("/") if path.count("/") == 1 and path.strip("/") else None

    # Strategy 1: logged-in home feed (different endpoint)
    all_urls: list[str] = []
    try:
        log.info("[INSTALOADER] Trying get_feed_posts() limit=%d", limit)
        feed_posts = L.get_feed_posts()
        all_urls = _take_reels(feed_posts, limit)
        if all_urls:
            log.info("[INSTALOADER] feed: %d reels", len(all_urls))
    except Exception as e:
        log.warning("get_feed_posts falló: %s", e)

    # Strategy 2: Hashtag.get_posts() — SectionIterator
    if not all_urls and tag:
        try:
            log.info("[INSTALOADER] Trying Hashtag.get_posts() tag=%s", tag)
            hashtag = instaloader.Hashtag.from_name(L.context, tag)
            posts = hashtag.get_posts()
            all_urls = _take_reels(posts, limit)
            if all_urls:
                log.info("[INSTALOADER] get_posts: %d reels", len(all_urls))
        except Exception as e:
            log.warning("Hashtag.get_posts falló: %s", e)

    # Strategy 3: Hashtag.get_posts_resumable()
    if not all_urls and tag:
        try:
            log.info("[INSTALOADER] Trying Hashtag.get_posts_resumable() tag=%s", tag)
            hashtag = instaloader.Hashtag.from_name(L.context, tag)
            posts = hashtag.get_posts_resumable()
            all_urls = _take_reels(posts, limit)
            if all_urls:
                log.info("[INSTALOADER] get_posts_resumable: %d reels", len(all_urls))
        except Exception as e:
            log.warning("get_posts_resumable falló: %s", e)

    # Strategy 4: user profile
    if not all_urls and username:
        try:
            log.info("[INSTALOADER] Trying profile.get_posts() user=%s", username)
            profile = instaloader.Profile.from_username(L.context, username)
            posts = profile.get_posts()
            all_urls = _take_reels(posts, limit)
            if all_urls:
                log.info("[INSTALOADER] profile: %d reels", len(all_urls))
        except Exception as e:
            log.warning("profile.get_posts falló: %s", e)

    if not all_urls:
        log.warning("instaloader: todas las fuentes fallaron, usando yt-dlp")
        return _ytdlp_reel_feed_urls(url, limit)

    _cache_reel_urls(all_urls)

    return all_urls


def _ytdlp_reel_feed_urls(url: str, limit: int = 20) -> list[str]:
    """Fallback: use yt-dlp's flat playlist to discover reel URLs."""
    cookies = _get_instagram_cookies_path()
    info = None

    if "yt_dlp" not in sys.modules:
        yt_bin = _resolve_ytdlp_bin()
        if yt_bin:
            cmd = _build_cli_args(
                yt_bin,
                url,
                cookies=cookies,
                no_playlist=False,
                flat_playlist=True,
                playlist_end=limit,
            )
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            if res.returncode != 0 or not res.stdout.strip():
                return []
            info = json.loads(res.stdout)

    if info is None:
        yt_dlp = _import_yt_dlp()

        opts: dict = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
            "playlistend": limit,
        }
        if cookies:
            opts["cookiefile"] = cookies

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)

    if not info or not info.get("entries"):
        return []

    urls = []
    for entry in info["entries"]:
        if not entry:
            continue
        entry_url = entry.get("url") or entry.get("webpage_url") or ""
        if entry_url and "instagram.com" in entry_url:
            urls.append(entry_url)
        if len(urls) >= limit:
            break

    return urls


def _instagram_reel_feed_urls(url: str, limit: int = 20) -> list[str]:
    """Return up to ``limit`` reel page URLs from an Instagram page.

    Uses instaloader (preferred) or yt-dlp (fallback) to list entries
    from a profile, hashtag, or explore page.  Returns reel URLs like
    ``https://www.instagram.com/reel/<shortcode>/``.

    The source ``url`` is configurable via ``INSTAGRAM_REEL_SOURCE`` env var
    (default ``https://www.instagram.com/explore/tags/reels/``).  Any page
    that instaloader understands will work: a user profile
    (``https://www.instagram.com/username/``) or a hashtag
    (``https://www.instagram.com/explore/tags/tag/``).
    """
    return _instaloader_reel_feed_urls(url, limit)
