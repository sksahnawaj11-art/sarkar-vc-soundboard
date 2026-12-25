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
        entry = next((e for e in info["entries"] if e), None) if "entries" in info and info["entries"] else info
        if not entry:
            return None
        vid = entry.get("id") or _extract_vid(target)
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
        await on_progress(15, "ꜱᴇᴀʀᴄʜɪɴɢ ʏᴏᴜᴛᴜʙᴇ...")
    vid = _extract_vid(q)
    target = f"https://www.youtube.com/watch?v={vid}" if vid else q
    try:
        details, vidid = await asyncio.wait_for(YouTube.track(target), timeout=12)
        track = {
            "vid": vidid or vid,
            "title": (details.get("title") or q)[:80],
            "duration": details.get("duration_min") or "--:--",
            "url": details.get("link") or f"https://www.youtube.com/watch?v={vidid or vid}",
        }
        if on_progress:
            await on_progress(40, "ᴛʀᴀᴄᴋ ꜰᴏᴜɴᴅ...")
        return track, ""
    except Exception as e:
        if on_progress:
            await on_progress(30, "ꜰᴀʟʟʙᴀᴄᴋ ꜱᴇᴀʀᴄʜ...")
        yt_target = f"https://www.youtube.com/watch?v={vid}" if vid else f"ytsearch1:{q}"
        track = await asyncio.to_thread(_search_ytdlp_sync, yt_target)
        if track:
            if on_progress:
                await on_progress(40, "ᴛʀᴀᴄᴋ ꜰᴏᴜɴᴅ...")
            return track, ""
        if vid:
            if on_progress:
                await on_progress(40, "ᴛʀᴀᴄᴋ ꜰᴏᴜɴᴅ...")
            return {"vid": vid, "title": vid, "duration": "--:--", "url": f"https://www.youtube.com/watch?v={vid}"}, ""
        return None, f"{type(e).__name__}: {e}"


async def download_shruti_media(video_id: str, media_type: str = "audio", on_progress=None):
    mtype = "video" if media_type == "video" else "audio"
    vid = _extract_vid(video_id) or (video_id or "").strip()
    if not vid:
        return None, "Invalid video ID"

    stop_tick = asyncio.Event()

    async def _ticker():
        for pct in (52, 64, 76, 88):
            if stop_tick.is_set():
                break
            if on_progress:
                await on_progress(pct, "ᴅᴏᴡɴʟᴏᴀᴅɪɴɢ ꜰʀᴏᴍ ᴀᴘɪ...")
            try:
                await asyncio.wait_for(stop_tick.wait(), timeout=1.8)
            except asyncio.TimeoutError:
                pass

    tick_task = asyncio.create_task(_ticker()) if on_progress else None
    try:
        path = await (download_video(vid) if mtype == "video" else download_song(vid))
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"
    finally:
        stop_tick.set()
        if tick_task:
            try:
                await tick_task
            except Exception:
                pass

    if path:
        if on_progress:
            await on_progress(96, "ᴘʀᴇᴘᴀʀɪɴɢ ᴠᴄ ꜱᴛʀᴇᴀᴍ...")
        return path, ""
    return None, "Shruti API se file download nahi hui (API key/URL ya response check karo)."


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
