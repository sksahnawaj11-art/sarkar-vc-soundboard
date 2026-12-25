import asyncio
import os
import re
import aiohttp

SHRUTI_API_URL = os.environ.get("SHRUTI_API_URL", "https://api.shrutibots.in").rstrip("/")
SHRUTI_API_KEY = os.environ.get("SHRUTI_API_KEY", "ShrutiBotsliY6k1MDfhIDFM1HJFys")
YT_DIR = "downloads"


def _extract_video_id(query_or_url: str) -> str:
    s = (query_or_url or "").strip()
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", s)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    return ""


def _fmt_dur(sec):
    try:
        s = int(float(sec or 0))
        if s <= 0:
            return "--:--"
        m, r = divmod(s, 60)
        return f"{m}:{r:02d}"
    except Exception:
        return "--:--"


def _search_ytdlp_sync(target: str):
    try:
        import yt_dlp
        opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": True}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(target, download=False)
        if not info:
            return None
        if "entries" in info and info["entries"]:
            entry = next((e for e in info["entries"] if e), None)
        else:
            entry = info
        if not entry:
            return None
        vid = entry.get("id") or _extract_video_id(target)
        if not vid:
            return None
        return {
            "vid": vid,
            "title": (entry.get("title") or target)[:80],
            "duration": _fmt_dur(entry.get("duration")),
            "url": entry.get("webpage_url") or entry.get("url") or f"https://www.youtube.com/watch?v={vid}",
        }
    except Exception:
        return None


async def search_yt(query: str, on_progress=None):
    q = (query or "").strip()
    if not q:
        return None, "Query khali hai."
    if on_progress:
        await on_progress(15, "Searching YouTube...")
    vid = _extract_video_id(q)
    target = f"https://www.youtube.com/watch?v={vid}" if vid else q

    track = None
    try:
        from youtubesearchpython.__future__ import VideosSearch
        vs = VideosSearch(target, limit=1)
        data = await asyncio.wait_for(vs.next(), timeout=12)
        items = (data or {}).get("result") or []
        if items:
            r = items[0]
            rid = r.get("id") or vid
            track = {
                "vid": rid,
                "title": (r.get("title") or q)[:80],
                "duration": r.get("duration") or "--:--",
                "url": r.get("link") or f"https://www.youtube.com/watch?v={rid}",
            }
    except Exception:
        track = None

    if not track:
        if on_progress:
            await on_progress(30, "Fallback search...")
        yt_target = f"https://www.youtube.com/watch?v={vid}" if vid else f"ytsearch1:{q}"
        track = await asyncio.to_thread(_search_ytdlp_sync, yt_target)

    if not track and vid:
        track = {"vid": vid, "title": vid, "duration": "--:--", "url": f"https://www.youtube.com/watch?v={vid}"}

    if not track:
        return None, "YouTube par gaana nahi mila."
    if on_progress:
        await on_progress(40, "Found track...")
    return track, ""


async def download_shruti_media(video_id: str, media_type: str = "audio", on_progress=None):
    mtype = "video" if media_type == "video" else "audio"
    vid = _extract_video_id(video_id) or (video_id or "").strip()
    if not vid:
        return None, "Invalid video ID"
    ext = "mp4" if mtype == "video" else "mp3"
    os.makedirs(YT_DIR, exist_ok=True)
    out_path = os.path.join(YT_DIR, f"{vid}.{ext}")
    if os.path.exists(out_path) and os.path.getsize(out_path) > 1024:
        if on_progress:
            await on_progress(95, "Cached audio ready...")
        return out_path, ""

    timeout_sec = 600 if mtype == "video" else 240
    total_bytes = 0
    written = 0
    last_pct = 40
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{SHRUTI_API_URL}/download",
                params={"url": vid, "type": mtype, "api_key": SHRUTI_API_KEY},
                timeout=aiohttp.ClientTimeout(total=timeout_sec),
            ) as resp:
                if resp.status != 200:
                    body = (await resp.text())[:120]
                    return None, f"Shruti API HTTP {resp.status}: {body}"
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "application/json" in ctype or "text/html" in ctype:
                    body = (await resp.text())[:160]
                    return None, f"API error response: {body}"
                total_bytes = int(resp.headers.get("Content-Length") or 0)
                with open(out_path, "wb") as f:
                    async for chunk in resp.content.iter_chunked(131072):
                        f.write(chunk)
                        written += len(chunk)
                        if on_progress:
                            if total_bytes > 0:
                                pct = 45 + int(min(1.0, written / total_bytes) * 50)
                            else:
                                pct = min(90, last_pct + 5)
                            if pct - last_pct >= 5:
                                last_pct = pct
                                await on_progress(pct, "Downloading from Shruti API...")
        if os.path.exists(out_path) and os.path.getsize(out_path) > 1024:
            if on_progress:
                await on_progress(96, "Preparing VC stream...")
            return out_path, ""
        try:
            os.remove(out_path)
        except Exception:
            pass
        return None, "Empty/invalid media file from API"
    except asyncio.TimeoutError:
        return None, "Shruti API timeout"
    except Exception as e:
        if os.path.exists(out_path):
            try:
                os.remove(out_path)
            except Exception:
                pass
        return None, f"{type(e).__name__}: {e}"


class YTQueueManager:
    def __init__(self):
        self.queues = {}
        self.current = {}

    def enqueue(self, uid: int, track: dict):
        uid = int(uid)
        q = self.queues.setdefault(uid, [])
        if uid not in self.current:
            self.current[uid] = track
            return True, 0
        q.append(track)
        return False, len(q)

    def get_current(self, uid: int):
        return self.current.get(int(uid))

    def get_queue(self, uid: int):
        return list(self.queues.get(int(uid), []))

    def pop_next(self, uid: int):
        uid = int(uid)
        q = self.queues.get(uid) or []
        if q:
            nxt = q.pop(0)
            self.current[uid] = nxt
            return nxt
        self.current.pop(uid, None)
        return None

    def clear(self, uid: int):
        uid = int(uid)
        self.queues.pop(uid, None)
        self.current.pop(uid, None)
