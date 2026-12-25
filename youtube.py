import asyncio
import os
import re
import aiohttp
from youtubesearchpython.__future__ import VideosSearch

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


async def search_yt(query: str):
    q = (query or "").strip()
    if not q:
        return None
    vid = _extract_video_id(q)
    target = f"https://www.youtube.com/watch?v={vid}" if vid else q
    try:
        vs = VideosSearch(target, limit=1)
        data = await vs.next()
        items = (data or {}).get("result") or []
        if not items:
            return None
        r = items[0]
        rid = r.get("id") or vid
        return {
            "vid": rid,
            "title": (r.get("title") or q)[:80],
            "duration": r.get("duration") or "--:--",
            "url": r.get("link") or f"https://www.youtube.com/watch?v={rid}",
        }
    except Exception:
        if vid:
            return {"vid": vid, "title": vid, "duration": "--:--", "url": f"https://www.youtube.com/watch?v={vid}"}
        return None


async def download_shruti_media(video_id: str, media_type: str = "audio"):
    mtype = "video" if media_type == "video" else "audio"
    vid = _extract_video_id(video_id) or (video_id or "").strip()
    if not vid:
        return None, "Invalid video ID"
    ext = "mp4" if mtype == "video" else "mp3"
    os.makedirs(YT_DIR, exist_ok=True)
    out_path = os.path.join(YT_DIR, f"{vid}.{ext}")
    if os.path.exists(out_path) and os.path.getsize(out_path) > 500:
        return out_path, ""
    timeout_sec = 600 if mtype == "video" else 300
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"{SHRUTI_API_URL}/download",
                params={"url": vid, "type": mtype, "api_key": SHRUTI_API_KEY},
                timeout=aiohttp.ClientTimeout(total=timeout_sec),
            ) as resp:
                if resp.status != 200:
                    return None, f"Shruti API HTTP {resp.status}"
                with open(out_path, "wb") as f:
                    async for chunk in resp.content.iter_chunked(131072):
                        f.write(chunk)
        if os.path.exists(out_path) and os.path.getsize(out_path) > 500:
            return out_path, ""
        try:
            os.remove(out_path)
        except Exception:
            pass
        return None, f"Empty {mtype} file"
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
