import asyncio
import re
from youtube import YouTube, download_song, download_video


def _extract_vid(s: str) -> str:
    s = (s or "").strip()
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{6,})", s)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    return ""


async def search_yt(query: str, on_progress=None):
    q = (query or "").strip()
    if not q:
        return None, "Query khali hai."
    if on_progress:
        await on_progress(15, "Searching YouTube...")
    vid = _extract_vid(q)
    target = f"https://www.youtube.com/watch?v={vid}" if vid else q
    try:
        details, vidid = await asyncio.wait_for(YouTube.track(target), timeout=15)
        track = {
            "vid": vidid or vid,
            "title": (details.get("title") or q)[:80],
            "duration": details.get("duration_min") or "--:--",
            "url": details.get("link") or f"https://www.youtube.com/watch?v={vidid or vid}",
        }
        if on_progress:
            await on_progress(40, "Found track...")
        return track, ""
    except Exception as e:
        if vid:
            if on_progress:
                await on_progress(40, "Found track...")
            return {"vid": vid, "title": vid, "duration": "--:--", "url": f"https://www.youtube.com/watch?v={vid}"}, ""
        return None, f"{type(e).__name__}: {e}"


async def download_shruti_media(video_id: str, media_type: str = "audio", on_progress=None):
    mtype = "video" if media_type == "video" else "audio"
    vid = _extract_vid(video_id) or (video_id or "").strip()
    if not vid:
        return None, "Invalid video ID"
    if on_progress:
        await on_progress(60, "Downloading from Shruti API...")
    try:
        path = await (download_video(vid) if mtype == "video" else download_song(vid))
        if path:
            if on_progress:
                await on_progress(95, "Preparing VC stream...")
            return path, ""
        return None, "Shruti API se file download nahi hui (URL/API key ya response check karo)."
    except Exception as e:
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
