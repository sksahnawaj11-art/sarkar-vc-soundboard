import vc_guard as _vcg
import asyncio
import os
import re
import shutil
import subprocess
import time
import traceback
import wave
from pyrogram import Client, raw
from pyrogram.errors import FloodWait, UserAlreadyParticipant
from pyrogram.handlers import RawUpdateHandler
from pytgcalls import PyTgCalls

try:
    from pytgcalls.types import MediaStream, AudioQuality, StreamEnded
except Exception:
    from pytgcalls.types import MediaStream, StreamEnded
    AudioQuality = None

from config import API_ID, API_HASH, CACHE_DIR
import database as db

SILENCE_FILE = os.path.join(CACHE_DIR, "silence.wav")


def _fix_ld_library_path():
    extra = []
    skip = {"python", "python3", "perl", "gcc", "pkgconfig", "gconv", "dri", "locale"}
    for base in (
        "/app/.apt/usr/lib",
        "/app/.apt/lib",
        "/usr/lib/x86_64-linux-gnu/pulseaudio",
        "/usr/lib/x86_64-linux-gnu/blas",
    ):
        if not os.path.isdir(base):
            continue
        for root, _dirs, files in os.walk(base):
            parts_l = set(root.lower().split(os.sep))
            if parts_l & skip:
                continue
            if any(fn.startswith("lib") and ".so" in fn for fn in files):
                extra.append(root)
    if extra:
        cur = os.environ.get("LD_LIBRARY_PATH", "")
        parts = [p for p in cur.split(":") if p]
        merged = extra + [p for p in parts if p not in extra]
        os.environ["LD_LIBRARY_PATH"] = ":".join(merged)
        print(f"[LD_LIBRARY_PATH] added {len(extra)} dirs")


_fix_ld_library_path()


def _diag_ffmpeg():
    lines = []
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        if not path:
            lines.append(f"{tool}: NOT FOUND")
            continue
        try:
            r = subprocess.run([tool, "-version"], capture_output=True, text=True, check=False)
            if r.returncode != 0:
                err = (r.stderr or r.stdout or "").strip().splitlines()
                lines.append(f"{tool} BROKEN: {' | '.join(err[-2:])}")
            else:
                ver = (r.stdout or "").splitlines()[0] if r.stdout else "OK"
                lines.append(f"{tool}: OK ({ver[:45]})")
        except Exception as exc:
            lines.append(f"{tool} ERR: {type(exc).__name__}: {exc}")
    return lines


def _ffmpeg_ok_or_error():
    diag = _diag_ffmpeg()
    bad = [x for x in diag if "NOT FOUND" in x or "BROKEN" in x or "ERR:" in x]
    if bad:
        return False, "FFmpeg issue:\n" + "\n".join(bad)
    return True, ""


def _short_tb(e: Exception) -> str:
    tb = traceback.format_exc().replace("`", "'").strip()
    if len(tb) > 700:
        tb = tb[-700:]
    diag = " | ".join(_diag_ffmpeg())
    return f"{type(e).__name__}: {str(e).strip() or '(no msg)'}\n{diag}\n```\n{tb}\n```"


def _fmt_err(e: Exception) -> str:
    msg = str(e).strip()
    return f"{type(e).__name__}: {msg}" if msg else f"{type(e).__name__} (details Heroku logs mein dekho)"


def ensure_silence_file():
    if not os.path.exists(SILENCE_FILE) or os.path.getsize(SILENCE_FILE) <= 1000:
        os.makedirs(os.path.dirname(SILENCE_FILE) or ".", exist_ok=True)
        frames = b"\x00" * (48000 * 2 * 2 * 3)
        with wave.open(SILENCE_FILE, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(48000)
            wf.writeframes(frames)
    if not getattr(ensure_silence_file, "_checked", False):
        ensure_silence_file._checked = True
        if shutil.which("ffmpeg"):
            r = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=False)
            if r.returncode == 0:
                print("[ffmpeg OK]", (r.stdout or "").splitlines()[0])
            else:
                print("[ffmpeg WARN]", (r.stderr or "").strip()[-200:])
        else:
            print("[ffmpeg WARN] ffmpeg binary not found on PATH")


def _probe_duration_sync(path: str) -> float:
    if not path or not os.path.exists(path):
        return 0.0
    if shutil.which("ffprobe"):
        r = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path,
            ],
            capture_output=True, text=True, check=False,
        )
        if r.returncode == 0 and (r.stdout or "").strip():
            try:
                return max(0.0, float(r.stdout.strip()))
            except ValueError:
                pass
    if shutil.which("ffmpeg"):
        r = subprocess.run(["ffmpeg", "-i", path], capture_output=True, text=True, check=False)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    if path.lower().endswith(".wav"):
        try:
            with wave.open(path, "rb") as wf:
                fr = wf.getframerate()
                if fr:
                    return wf.getnframes() / float(fr)
        except Exception:
            pass
    return 0.0


def _build_seek_sync(src_path: str, start_sec: float, aid: str) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    ts = int(time.time() * 1000)
    out_mp3 = os.path.join(CACHE_DIR, f"seek_{aid}_{ts}.mp3")
    r = subprocess.run(
        [
            "ffmpeg", "-y", "-ss", f"{start_sec:.2f}", "-i", src_path,
            "-vn", "-ar", "48000", "-ac", "2",
            "-c:a", "libmp3lame", "-b:a", "96k", out_mp3,
        ],
        capture_output=True, text=True, check=False,
    )
    if r.returncode == 0 and os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 300:
        return out_mp3
    ext = src_path.rsplit(".", 1)[-1].lower() if "." in src_path else "ogg"
    out_cp = os.path.join(CACHE_DIR, f"seek_{aid}_{ts}.{ext}")
    r2 = subprocess.run(
        ["ffmpeg", "-y", "-ss", f"{start_sec:.2f}", "-i", src_path, "-vn", "-c:a", "copy", out_cp],
        capture_output=True, text=True, check=False,
    )
    if r2.returncode == 0 and os.path.exists(out_cp) and os.path.getsize(out_cp) > 300:
        return out_cp
    raise RuntimeError((r.stderr or r2.stderr or "seek failed")[-200:])


def make_audio_stream(path: str):
    kwargs = {}
    if AudioQuality is not None:
        kwargs["audio_parameters"] = AudioQuality.HIGH
    flags = getattr(MediaStream, "Flags", None)
    if flags is not None and hasattr(flags, "IGNORE"):
        kwargs["video_flags"] = flags.IGNORE
    try:
        return MediaStream(path, **kwargs)
    except TypeError:
        return MediaStream(path)


async def _safe_call(obj, names, *args, **kwargs):
    for name in names:
        fn = getattr(obj, name, None)
        if fn is not None:
            return await fn(*args, **kwargs)
    return None


def ensure_silence_file():
    if not os.path.exists(SILENCE_FILE) or os.path.getsize(SILENCE_FILE) <= 1000:
        os.makedirs(os.path.dirname(SILENCE_FILE) or ".", exist_ok=True)
        frames = b"\x00" * (48000 * 2 * 2 * 3)
        with wave.open(SILENCE_FILE, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(48000)
            wf.writeframes(frames)
    if not getattr(ensure_silence_file, "_checked", False):
        ensure_silence_file._checked = True
        if shutil.which("ffmpeg"):
            r = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=False)
            if r.returncode == 0:
                print("[ffmpeg OK]", (r.stdout or "").splitlines()[0])
            else:
                print("[ffmpeg WARN]", (r.stderr or "").strip()[-200:])
        else:
            print("[ffmpeg WARN] ffmpeg binary not found on PATH")


def _probe_duration_sync(path: str) -> float:
    if not path or not os.path.exists(path):
        return 0.0
    if shutil.which("ffprobe"):
        r = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path,
            ],
            capture_output=True, text=True, check=False,
        )
        if r.returncode == 0 and (r.stdout or "").strip():
            try:
                return max(0.0, float(r.stdout.strip()))
            except ValueError:
                pass
    if shutil.which("ffmpeg"):
        r = subprocess.run(["ffmpeg", "-i", path], capture_output=True, text=True, check=False)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    if path.lower().endswith(".wav"):
        try:
            with wave.open(path, "rb") as wf:
                fr = wf.getframerate()
                if fr:
                    return wf.getnframes() / float(fr)
        except Exception:
            pass
    return 0.0


def _build_seek_sync(src_path: str, start_sec: float, aid: str) -> str:
    os.makedirs(CACHE_DIR, exist_ok=True)
    ts = int(time.time() * 1000)
    out_mp3 = os.path.join(CACHE_DIR, f"seek_{aid}_{ts}.mp3")
    r = subprocess.run(
        [
            "ffmpeg", "-y", "-ss", f"{start_sec:.2f}", "-i", src_path,
            "-vn", "-ar", "48000", "-ac", "2",
            "-c:a", "libmp3lame", "-b:a", "96k", out_mp3,
        ],
        capture_output=True, text=True, check=False,
    )
    if r.returncode == 0 and os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 300:
        return out_mp3
    ext = src_path.rsplit(".", 1)[-1].lower() if "." in src_path else "ogg"
    out_cp = os.path.join(CACHE_DIR, f"seek_{aid}_{ts}.{ext}")
    r2 = subprocess.run(
        ["ffmpeg", "-y", "-ss", f"{start_sec:.2f}", "-i", src_path, "-vn", "-c:a", "copy", out_cp],
        capture_output=True, text=True, check=False,
    )
    if r2.returncode == 0 and os.path.exists(out_cp) and os.path.getsize(out_cp) > 300:
        return out_cp
    raise RuntimeError((r.stderr or r2.stderr or "seek failed")[-200:])


def make_audio_stream(path: str):
    kwargs = {}
    if AudioQuality is not None:
        kwargs["audio_parameters"] = AudioQuality.HIGH
    flags = getattr(MediaStream, "Flags", None)
    if flags is not None and hasattr(flags, "IGNORE"):
        kwargs["video_flags"] = flags.IGNORE
    try:
        return MediaStream(path, **kwargs)
    except TypeError:
        return MediaStream(path)


async def _safe_call(obj, names, *args, **kwargs):
    for name in names:
        fn = getattr(obj, name, None)
        if fn is not None:
            return await fn(*args, **kwargs)
    return None


class VCEngine:
    def __init__(self):
        self.bot = None
        self.clients = {}
        self.calls = {}
        self.roles = {}
        self.labels = {}
        self.acc_owner = {}
        self.client_user_id = {}
        self.current_chat = {}
        self.in_vc = {}
        self.playing = {}
        self.is_muted = {}
        self.is_paused = {}
        self.stopped = {}
        self.loop_mode = {}
        self.current_vid = {}
        self.current_vdoc = {}
        self.duration = {}
        self.base_offset = {}
        self.started_at = {}
        self.paused_pos = {}
        self.ignore_end_until = {}
        self._prev_seek = {}
        self.dur_cache = {}
        self.on_track_change = None
        self.on_track_end = None
        self.call_to_chat = {}
        self.chat_id_map = {}
        self.last_follow_ts = {}
        self.last_join_ts = {}
        self.last_left_ts = {}
        self.manual_leave_ts = {}
        self._locks = {}
        self._last_group_scan = {}
        self._last_dialog_scan = {}

    def _get_lock(self, uid: int):
        uid = int(uid)
        if uid not in self._locks:
            self._locks[uid] = asyncio.Lock()
        return self._locks[uid]

    def set_bot(self, bot_client):
        self.bot = bot_client

    def _notify_ui(self, uid: int):
        cb = self.on_track_change
        if cb and uid:
            try:
                cb(int(uid))
            except Exception:
                pass

    def _cleanup_seek_file(self, aid: str, keep_path: str = None):
        old = self._prev_seek.get(aid)
        if old and old != keep_path and os.path.exists(old):
            try:
                os.remove(old)
            except Exception:
                pass
        if keep_path and os.path.basename(keep_path).startswith(f"seek_{aid}_"):
            self._prev_seek[aid] = keep_path
        else:
            self._prev_seek.pop(aid, None)

    def _register_chat_id(self, cid: int):
        cid = int(cid)
        s = str(cid)
        self.chat_id_map[abs(cid)] = cid
        if s.startswith("-100"):
            self.chat_id_map[int(s[4:])] = cid

    async def refresh_group_map(self):
        for g in await db.db().groups.find().to_list(length=500):
            if g.get("chat_id"):
                self._register_chat_id(g["chat_id"])

    async def load_all_accounts(self):
        await self.refresh_group_map()
        for acc in await db.list_accounts():
            owner_id = acc.get("owner_id")
            if owner_id is None or not db.is_allowed_cached(owner_id):
                continue
            try:
                await self.start_account(acc)
            except Exception as e:
                print(f"[Account {acc.get('label')}] load error: {_fmt_err(e)}")

    async def start_account(self, acc_doc):
        aid = acc_doc["_id"]
        if aid in self.clients:
            return
        uid = int(acc_doc["owner_id"])
        session_str = db.decrypt_str(acc_doc["session_enc"])
        client = Client(
            name=f"acc_{aid}",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=session_str,
            in_memory=True,
        )
        await client.start()
        me_id = int(acc_doc.get("user_id") or 0)
        try:
            me = await client.get_me()
            me_id = me.id
        except Exception:
            pass

        async def _raw_handler(c, u, us, ch, _a=aid):
            await self._on_raw_update(c, u, _a)

        client.add_handler(RawUpdateHandler(_raw_handler))

        self.clients[aid] = client
        self.roles[aid] = acc_doc["role"]
        self.labels[aid] = acc_doc["label"]
        self.acc_owner[aid] = uid
        self.client_user_id[aid] = me_id
        self.in_vc[aid] = False
        self.playing[aid] = False
        self.is_muted[aid] = True
        self.is_paused[aid] = False
        self.stopped[aid] = False
        self.loop_mode[aid] = False

        if acc_doc["role"] == "player":
            call = PyTgCalls(client)

            @call.on_update()
            async def _on_update(_cl, update, _a=aid):
                if isinstance(update, StreamEnded):
                    await self._on_stream_end(_a, getattr(update, "chat_id", None))

            await call.start()
            self.calls[aid] = call

    async def stop_account(self, aid):
        if aid in self.calls:
            cid = self.current_chat.get(aid)
            if cid and self.in_vc.get(aid):
                try:
                    await _safe_call(self.calls[aid], ["leave_call", "leave_group_call"], cid)
                except Exception:
                    pass
            self.calls.pop(aid, None)
        cl = self.clients.pop(aid, None)
        if cl:
            try:
                await cl.stop()
            except Exception:
                pass
        self._cleanup_seek_file(aid)
        for d in (
            self.roles, self.labels, self.acc_owner, self.client_user_id,
            self.current_chat, self.in_vc, self.playing, self.is_muted,
            self.is_paused, self.stopped, self.loop_mode, self.current_vid,
            self.current_vdoc, self.duration, self.base_offset, self.started_at,
            self.paused_pos, self.ignore_end_until,
        ):
            d.pop(aid, None)

    async def stop_user_accounts(self, uid: int):
        uid = int(uid)
        aids = [aid for aid, owner in list(self.acc_owner.items()) if owner == uid]
        for aid in aids:
            await self.stop_account(aid)

    async def stop_all(self):
        for aid in list(self.clients.keys()):
            await self.stop_account(aid)

    def _extract_chat_id(self, update):
        peer = getattr(update, "peer", None)
        if peer is not None:
            if getattr(peer, "channel_id", None):
                cid = int(f"-100{peer.channel_id}")
                self._register_chat_id(cid)
                return cid
            if getattr(peer, "chat_id", None):
                cid = -int(peer.chat_id)
                self._register_chat_id(cid)
                return cid
        raw_cid = getattr(update, "chat_id", None)
        if raw_cid:
            if raw_cid in self.chat_id_map:
                return self.chat_id_map[raw_cid]
            return self.chat_id_map.get(abs(raw_cid))
        return None

    async def _on_raw_update(self, client, update, aid):
        tname = type(update).__name__
        uid = self.acc_owner.get(aid)
        if not uid or not db.is_allowed_cached(uid):
            return
        try:
            if tname == "UpdateGroupCall":
                call = getattr(update, "call", None)
                cid = self._extract_chat_id(update)
                if call and cid:
                    if type(call).__name__ == "GroupCallDiscarded":
                        self.call_to_chat.pop(getattr(call, "id", None), None)
                        asyncio.create_task(self.handle_user_left_vc(uid, cid, instant=True))
                    elif getattr(call, "id", None):
                        self.call_to_chat[call.id] = cid
            elif tname == "UpdateGroupCallParticipants":
                call = getattr(update, "call", None)
                cid = self.call_to_chat.get(getattr(call, "id", None))
                if not cid:
                    return
                for p in getattr(update, "participants", []):
                    p_uid = getattr(getattr(p, "peer", None), "user_id", None)
                    is_self_user = bool(
                        getattr(p, "is_self", False) and self.client_user_id.get(aid) == uid
                    )
                    if p_uid == uid or is_self_user:
                        if getattr(p, "left", False):
                            asyncio.create_task(self.handle_user_left_vc(uid, cid))
                        else:
                            self.last_join_ts[(uid, cid)] = time.time()
                            self.manual_leave_ts.pop((uid, cid), None)
                            asyncio.create_task(self.handle_user_joined_vc(uid, cid))
                        break
        except Exception:
            pass

    async def _is_user_in_vc(self, client, chat_id, uid, scanner_aid=None):
        try:
            peer = await client.resolve_peer(chat_id)
            if isinstance(peer, raw.types.InputPeerChannel):
                full = await client.invoke(raw.functions.channels.GetFullChannel(channel=peer))
            elif isinstance(peer, raw.types.InputPeerChat):
                full = await client.invoke(raw.functions.messages.GetFullChat(chat_id=peer.chat_id))
            else:
                return False
            call = getattr(full.full_chat, "call", None)
            if not call:
                return False
            self.call_to_chat[call.id] = chat_id

            target_peers = []
            try:
                tp = await client.resolve_peer(uid)
                if isinstance(tp, (raw.types.InputPeerUser, raw.types.InputPeerSelf)):
                    target_peers = [tp]
            except Exception:
                pass

            if target_peers:
                try:
                    parts = await client.invoke(
                        raw.functions.phone.GetGroupParticipants(
                            call=call, ids=target_peers, sources=[], offset="", limit=10
                        )
                    )
                    for p in getattr(parts, "participants", []):
                        p_uid = getattr(getattr(p, "peer", None), "user_id", None)
                        is_self_u = bool(
                            getattr(p, "is_self", False)
                            and scanner_aid
                            and self.client_user_id.get(scanner_aid) == uid
                        )
                        if (p_uid == uid or is_self_u) and not getattr(p, "left", False):
                            return True
                    return False
                except FloodWait as fw:
                    await asyncio.sleep(min(fw.value, 30))
                    return None
                except Exception:
                    pass

            parts = await client.invoke(
                raw.functions.phone.GetGroupParticipants(
                    call=call, ids=[], sources=[], offset="", limit=100
                )
            )
            for p in getattr(parts, "participants", []):
                p_uid = getattr(getattr(p, "peer", None), "user_id", None)
                is_self_u = bool(
                    getattr(p, "is_self", False)
                    and scanner_aid
                    and self.client_user_id.get(scanner_aid) == uid
                )
                if (p_uid == uid or is_self_u) and not getattr(p, "left", False):
                    return True
            return False
        except FloodWait as fw:
            await asyncio.sleep(min(fw.value, 30))
            return None
        except Exception as e:
            ename = type(e).__name__
            if "GroupcallInvalid" in ename or "CallNotFound" in ename:
                return False
            return None

    async def _get_scanner(self, uid: int):
        tracker_doc = await db.get_tracker(uid)
        if tracker_doc and tracker_doc["_id"] in self.clients:
            return self.clients[tracker_doc["_id"]], tracker_doc["_id"], True
        pdoc = await db.get_default_player(uid)
        if pdoc and pdoc["_id"] in self.clients:
            return self.clients[pdoc["_id"]], pdoc["_id"], False
        return None, None, False

    async def find_user_vc(self, uid: int, force_dialogs=False):
        scanner, scanner_aid, using_tracker = await self._get_scanner(uid)
        if not scanner:
            return None, None

        for g in await db.list_groups(uid):
            cid = int(g["chat_id"])
            self._register_chat_id(cid)
            if await self._is_user_in_vc(scanner, cid, uid, scanner_aid) is True:
                return cid, g.get("title", str(cid))
            await asyncio.sleep(0.25)

        if using_tracker and force_dialogs:
            checked = 0
            async for dlg in scanner.get_dialogs(limit=60):
                if checked >= 30:
                    break
                chat = dlg.chat
                if chat.type.name not in ("GROUP", "SUPERGROUP"):
                    continue
                checked += 1
                self._register_chat_id(chat.id)
                if await self._is_user_in_vc(scanner, chat.id, uid, scanner_aid) is True:
                    title = chat.title or str(chat.id)
                    existing = await db.get_group(uid, chat.id)
                    inv = (existing.get("invite_link") if existing else "") or (
                        f"https://t.me/{chat.username}" if chat.username else ""
                    )
                    await db.add_group(uid, chat.id, title, inv)
                    return chat.id, title
                await asyncio.sleep(0.25)
        return None, None

    async def auto_follow_loop(self):
        with _vcg.auto_follow_ctx():
            while True:
                try:
                    active_uids = sorted({
                        owner for aid, owner in list(self.acc_owner.items())
                        if aid in self.calls and db.is_allowed_cached(owner)
                    })
                    now = time.time()
                    for uid in active_uids:
                        try:
                            s = await db.get_settings(uid)
                            if not s.get("auto_follow", True):
                                continue
                            pdoc = await db.get_default_player(uid)
                            if not pdoc or pdoc["_id"] not in self.calls:
                                continue
                            aid = pdoc["_id"]

                            if self.in_vc.get(aid) and self.current_chat.get(aid):
                                if self.client_user_id.get(aid) == uid:
                                    continue
                                cid = self.current_chat[aid]
                                scanner, scanner_aid, _ = await self._get_scanner(uid)
                                if scanner:
                                    present = await self._is_user_in_vc(scanner, cid, uid, scanner_aid)
                                    if present is False:
                                        await asyncio.sleep(0.4)
                                        confirm = await self._is_user_in_vc(scanner, cid, uid, scanner_aid)
                                        if confirm is False:
                                            await self.handle_user_left_vc(uid, cid, instant=True)
                                continue

                            if now - self._last_group_scan.get(uid, 0) < 6:
                                continue
                            self._last_group_scan[uid] = now
                            scan_dialogs = (now - self._last_dialog_scan.get(uid, 0)) >= 25
                            if scan_dialogs:
                                self._last_dialog_scan[uid] = now
                            cid, title = await self.find_user_vc(uid, force_dialogs=scan_dialogs)
                            if cid and (now - self.manual_leave_ts.get((uid, cid), 0)) >= 25:
                                await self.handle_user_joined_vc(uid, cid, title)
                        except Exception:
                            pass
                    await asyncio.sleep(1.5)
                except asyncio.CancelledError:
                    break
                except Exception:
                    await asyncio.sleep(3)

    async def handle_user_joined_vc(self, uid: int, chat_id: int, title=None):
        s = await db.get_settings(uid)
        if not s.get("auto_follow", True):
            return
        now = time.time()
        if now - self.manual_leave_ts.get((uid, chat_id), 0) < 25:
            return
        pdoc = await db.get_default_player(uid)
        if not pdoc or pdoc["_id"] not in self.calls:
            return
        aid = pdoc["_id"]
        if self.in_vc.get(aid) and self.current_chat.get(aid) == chat_id:
            return
        if now - self.last_follow_ts.get((uid, chat_id), 0) < 6:
            return
        self.last_follow_ts[(uid, chat_id)] = now

        ok, msg = await self.join_vc_silent(uid, aid, chat_id)
        if ok:
            await db.update_settings(uid, active_group=chat_id)
            if self.bot:
                g = await db.get_group(uid, chat_id)
                gname = title or (g["title"] if g else str(chat_id))
                try:
                    import keyboards as kb
                    await self.bot.send_message(
                        uid,
                        f"Auto-Follow: `{pdoc['label']}` silently VC mein aa gaya hai.\nGroup: **{gname}**",
                        reply_markup=kb.quick_vc_kb(),
                    )
                except Exception:
                    pass
        else:
            print(f"[Auto-Follow failed] uid={uid} chat={chat_id}: {msg}")

    async def handle_user_left_vc(self, uid: int, chat_id: int, instant=False):
        s = await db.get_settings(uid)
        if not s.get("auto_follow", True):
            return
        pdoc = await db.get_default_player(uid)
        if not pdoc or pdoc["_id"] not in self.calls:
            return
        aid = pdoc["_id"]
        if not self.in_vc.get(aid) or self.current_chat.get(aid) != chat_id:
            return
        if self.client_user_id.get(aid) == uid:
            return

        token = time.time()
        self.last_left_ts[(uid, chat_id)] = token
        if not instant:
            await asyncio.sleep(0.8)
            if self.last_left_ts.get((uid, chat_id)) != token:
                return
            if self.last_join_ts.get((uid, chat_id), 0) > token:
                return
            if not self.in_vc.get(aid) or self.current_chat.get(aid) != chat_id:
                return

        self.last_follow_ts.pop((uid, chat_id), None)
        ok, _ = await self.leave_vc(aid, manual=False)
        if ok and self.bot:
            self._notify_ui(uid)
            try:
                await self.bot.send_message(
                    uid,
                    f"Auto-Follow: `{pdoc['label']}` VC se auto-leave kar gaya.",
                )
            except Exception:
                pass

    async def _ensure_joined_chat(self, uid: int, client, chat_id):
        try:
            await client.get_chat(chat_id)
            return True, ""
        except Exception:
            pass
        try:
            async for _ in client.get_dialogs(limit=100):
                pass
            await client.get_chat(chat_id)
            return True, ""
        except Exception:
            pass
        g = await db.get_group(uid, chat_id)
        link = (g.get("invite_link") if g else "") or ""
        if link:
            try:
                await client.join_chat(link)
                await client.get_chat(chat_id)
                return True, ""
            except UserAlreadyParticipant:
                return True, ""
            except Exception as e:
                return False, f"VC Joiner Account group join nahi kar paya: {_fmt_err(e)}"
        return False, (
            "VC Joiner Account is group mein nahi hai ya peer nahi mila. "
            "Pehle VC Joiner Account ko group mein add karo (ya Add Group Link se invite link daalo)."
        )

    async def _call_play(self, call, chat_id, path, already_in=False):
        methods = ["play", "change_stream"] if already_in else ["play", "join_group_call"]
        try:
            await _safe_call(call, methods, chat_id, make_audio_stream(path))
        except (TypeError, AttributeError):
            await _safe_call(call, methods, chat_id, MediaStream(path))

    async def join_vc_silent(self, uid: int, aid: str, chat_id: int):
        async with self._get_lock(uid):
            if aid not in self.calls or self.acc_owner.get(aid) != int(uid):
                return False, "VC Joiner Account online nahi hai."
            try:
                ensure_silence_file()
            except Exception as e:
                return False, _fmt_err(e)

            cl = self.clients[aid]
            call = self.calls[aid]
            ok_chat, chat_err = await self._ensure_joined_chat(uid, cl, chat_id)
            if not ok_chat:
                return False, chat_err

            ok_ff, ff_err = _ffmpeg_ok_or_error()
            if not ok_ff:
                return False, ff_err

            old_cid = self.current_chat.get(aid)
            if old_cid and old_cid != chat_id and self.in_vc.get(aid):
                try:
                    await _safe_call(call, ["leave_call", "leave_group_call"], old_cid)
                except Exception:
                    pass

            try:
                await self._call_play(call, chat_id, SILENCE_FILE, already_in=False)
            except Exception as e:
                traceback.print_exc()
                return False, f"Join error: {_short_tb(e)}"

            self.current_chat[aid] = chat_id
            self.in_vc[aid] = True
            self.playing[aid] = False
            self.is_paused[aid] = False
            self.is_muted[aid] = True
            self.manual_leave_ts.pop((int(uid), chat_id), None)
            try:
                await _safe_call(call, ["mute", "mute_stream"], chat_id)
            except Exception as e:
                print(f"[Mute warn] {_fmt_err(e)}")
            return True, "VC silently join ho gayi."

    async def leave_vc(self, aid: str, manual: bool = False):
        if aid not in self.calls:
            return False, "VC Joiner Account active nahi hai."
        uid = self.acc_owner.get(aid)
        cid = self.current_chat.get(aid)
        if cid:
            if manual and uid:
                self.manual_leave_ts[(int(uid), cid)] = time.time()
            try:
                await _safe_call(self.calls[aid], ["leave_call", "leave_group_call"], cid)
            except Exception:
                pass
        self.in_vc[aid] = False
        self.playing[aid] = False
        self.is_paused[aid] = False
        self.stopped[aid] = True
        self.base_offset[aid] = 0.0
        self.paused_pos[aid] = 0.0
        self.current_chat.pop(aid, None)
        self._cleanup_seek_file(aid)
        return True, "VC leave kar di."

    async def download_voice(self, uid: int, voice_doc):
        path = os.path.join(CACHE_DIR, f"{voice_doc['_id']}.{voice_doc.get('ext', 'ogg')}")
        if os.path.exists(path) and os.path.getsize(path) > 100:
            return path
        log_ch = int(voice_doc.get("stored_chat_id") or await db.get_storage_log_channel(uid))
        if not log_ch:
            raise RuntimeError("Log Channel set nahi hai.")
        msg = await self.bot.get_messages(log_ch, voice_doc["log_msg_id"])
        return await msg.download(file_name=path)

    async def get_voice_duration(self, uid: int, voice_doc) -> float:
        vid = voice_doc["_id"]
        if vid in self.dur_cache and self.dur_cache[vid] > 0:
            return self.dur_cache[vid]
        if float(voice_doc.get("duration") or 0) > 0:
            d = float(voice_doc["duration"])
            self.dur_cache[vid] = d
            return d
        try:
            path = await self.download_voice(uid, voice_doc)
            d = await asyncio.to_thread(_probe_duration_sync, path)
            if d > 0:
                self.dur_cache[vid] = d
                await db.db().voices.update_one({"_id": vid}, {"$set": {"duration": d}})
                return d
        except Exception:
            pass
        return 0.0

    def get_position(self, aid: str) -> float:
        if not aid or not self.playing.get(aid):
            return 0.0
        dur = float(self.duration.get(aid) or 0.0)
        if self.is_paused.get(aid):
            pos = float(self.paused_pos.get(aid) or 0.0)
        else:
            pos = float(self.base_offset.get(aid) or 0.0) + max(
                0.0, time.monotonic() - float(self.started_at.get(aid) or time.monotonic())
            )
        if dur > 0:
            pos = min(pos, dur)
        return max(0.0, pos)

    async def get_player_snapshot(self, uid: int, aid: str, voice_doc):
        vid = voice_doc["_id"]
        is_this = bool(aid and self.current_vid.get(aid) == vid)
        loop_on = bool(aid and self.loop_mode.get(aid, False))
        if is_this and self.playing.get(aid):
            dur = float(self.duration.get(aid) or await self.get_voice_duration(uid, voice_doc))
            pos = self.get_position(aid)
            paused = bool(self.is_paused.get(aid))
            return {
                "pos": pos, "dur": dur, "loop": loop_on,
                "playing": True, "paused": paused,
                "status": "Paused" if paused else "Playing",
            }
        dur = await self.get_voice_duration(uid, voice_doc)
        if is_this and self.stopped.get(aid):
            st = "Stopped"
        else:
            st = "Ready"
        return {"pos": 0.0, "dur": dur, "loop": loop_on, "playing": False, "paused": False, "status": st}

    async def play_voice(self, uid: int, voice_doc, aid=None, chat_id=None, start_sec=0.0):
        if int(voice_doc.get("owner_id", -1)) != int(uid):
            return False, "Clip nahi mili."
        s = await db.get_settings(uid)
        if not aid:
            pdoc = await db.get_default_player(uid)
            if not pdoc:
                return False, "Pehle Add Account mein VC Joiner Account add karo."
            aid = pdoc["_id"]
        if aid not in self.calls or self.acc_owner.get(aid) != int(uid):
            return False, "VC Joiner Account offline hai."
        if not chat_id:
            chat_id = self.current_chat.get(aid) or s.get("active_group")
        if not chat_id:
            cid, _ = await self.find_user_vc(uid, force_dialogs=True)
            chat_id = cid
        if not chat_id:
            return False, "Koi active VC nahi mili. Pehle VC join karke Follow Me dabao."

        ok_chat, chat_err = await self._ensure_joined_chat(uid, self.clients[aid], chat_id)
        if not ok_chat:
            return False, chat_err
        ok_ff, ff_err = _ffmpeg_ok_or_error()
        if not ok_ff:
            return False, ff_err
        try:
            src_path = await self.download_voice(uid, voice_doc)
        except Exception as e:
            return False, f"Clip download error: {_fmt_err(e)}"

        dur = await self.get_voice_duration(uid, voice_doc)
        start_sec = max(0.0, float(start_sec or 0.0))
        stream_path = src_path
        if start_sec >= 0.5:
            try:
                stream_path = await asyncio.to_thread(_build_seek_sync, src_path, start_sec, aid)
            except Exception as e:
                return False, f"Seek error: {_fmt_err(e)}"

        call = self.calls[aid]
        already_in = bool(self.in_vc.get(aid) and self.current_chat.get(aid) == chat_id)
        self.ignore_end_until[aid] = time.monotonic() + 2.0
        try:
            await self._call_play(call, chat_id, stream_path, already_in=already_in)
        except Exception as e:
            self.ignore_end_until[aid] = 0.0
            traceback.print_exc()
            return False, f"Play error: {_short_tb(e)}"

        self.playing[aid] = True
        self.is_paused[aid] = False
        self.stopped[aid] = False
        self.current_chat[aid] = chat_id
        self.in_vc[aid] = True
        self.is_muted[aid] = False
        self.current_vid[aid] = voice_doc["_id"]
        self.current_vdoc[aid] = voice_doc
        self.duration[aid] = dur
        self.base_offset[aid] = start_sec
        self.paused_pos[aid] = start_sec
        self.started_at[aid] = time.monotonic()
        self._cleanup_seek_file(aid, keep_path=stream_path)
        try:
            await _safe_call(call, ["unmute", "unmute_stream"], chat_id)
        except Exception as e:
            print(f"[Unmute warn] {_fmt_err(e)}")
        await db.update_settings(uid, active_group=chat_id)
        return True, f"Playing: {voice_doc['name']}"

    async def pause_audio(self, uid: int, aid: str):
        if aid not in self.calls or self.acc_owner.get(aid) != int(uid):
            return False, "VC Joiner Account online nahi hai."
        if not self.playing.get(aid):
            return False, "Abhi kuch play nahi ho raha."
        if self.is_paused.get(aid):
            return False, "Already paused — ▷ se chalao."
        cid = self.current_chat.get(aid)
        if not cid:
            return False, "Active VC nahi hai."
        try:
            await _safe_call(self.calls[aid], ["pause", "pause_stream"], cid)
        except Exception as e:
            return False, f"Pause error: {_fmt_err(e)}"
        self.paused_pos[aid] = self.get_position(aid)
        self.is_paused[aid] = True
        return True, f"Paused ({int(self.paused_pos[aid])}s)"

    async def resume_audio(self, uid: int, aid: str):
        if aid not in self.calls or self.acc_owner.get(aid) != int(uid):
            return False, "VC Joiner Account online nahi hai."
        if not self.is_paused.get(aid):
            return False, "Audio paused nahi hai."
        cid = self.current_chat.get(aid)
        if not cid:
            return False, "Active VC nahi hai."
        try:
            await _safe_call(self.calls[aid], ["resume", "resume_stream"], cid)
            await _safe_call(self.calls[aid], ["unmute", "unmute_stream"], cid)
        except Exception as e:
            return False, f"Resume error: {_fmt_err(e)}"
        self.base_offset[aid] = float(self.paused_pos.get(aid) or 0.0)
        self.started_at[aid] = time.monotonic()
        self.is_paused[aid] = False
        self.is_muted[aid] = False
        return True, "Resumed"

    async def seek_voice(self, uid: int, aid: str, delta_sec: float, voice_doc=None):
        vdoc = voice_doc or self.current_vdoc.get(aid)
        if not vdoc:
            return False, "Pehle clip select karo."
        dur = await self.get_voice_duration(uid, vdoc)
        same_loaded = self.current_vid.get(aid) == vdoc["_id"] and self.playing.get(aid)
        cur = self.get_position(aid) if same_loaded else 0.0
        target = cur + float(delta_sec)
        if target < 0:
            target = 0.0
        if dur > 2 and target > dur - 1.5:
            if same_loaded and cur >= dur - 2.0 and delta_sec > 0:
                return False, "Clip khatam hone wali hai."
            target = max(0.0, dur - 1.5)
        ok, msg = await self.play_voice(uid, vdoc, aid=aid, start_sec=target)
        if ok:
            return True, f"Seek: {int(target)}s / {int(dur)}s"
        return False, msg

    def toggle_loop(self, uid: int, aid: str) -> bool:
        if aid not in self.acc_owner or self.acc_owner.get(aid) != int(uid):
            return False
        nxt = not self.loop_mode.get(aid, False)
        self.loop_mode[aid] = nxt
        return nxt

    def _make_media_stream(self, path: str, is_video: bool = False):
        if not is_video:
            return make_audio_stream(path)
        kwargs = {}
        if AudioQuality is not None:
            kwargs["audio_parameters"] = AudioQuality.HIGH
        try:
            return MediaStream(path, **kwargs)
        except TypeError:
            return MediaStream(path)

    async def play_yt_track(self, uid: int, track: dict, aid=None, chat_id=None, on_progress=None):
        s = await db.get_settings(uid)
        if not aid:
            pdoc = await db.get_default_player(uid)
            if not pdoc:
                return False, "Pehle Add Account mein VC Joiner Account add karo."
            aid = pdoc["_id"]
        if aid not in self.calls or self.acc_owner.get(aid) != int(uid):
            return False, "VC Joiner Account offline hai."
        if not chat_id:
            chat_id = self.current_chat.get(aid) or s.get("active_group")
        if not chat_id:
            cid, _ = await self.find_user_vc(uid, force_dialogs=True)
            chat_id = cid
        if not chat_id:
            return False, "Koi active VC nahi mili. Pehle VC join karke Follow Me dabao."

        ok_chat, chat_err = await self._ensure_joined_chat(uid, self.clients[aid], chat_id)
        if not ok_chat:
            return False, chat_err
        ok_ff, ff_err = _ffmpeg_ok_or_error()
        if not ok_ff:
            return False, ff_err

        mtype = "video" if track.get("mode") == "video" else "audio"
        from yt_helper import download_shruti_media
        path, err = await download_shruti_media(
            track.get("vid") or track.get("url") or "",
            media_type=mtype,
            on_progress=on_progress,
        )
        if not path:
            return False, f"YT download error: {err}"

        dur = await asyncio.to_thread(_probe_duration_sync, path)
        call = self.calls[aid]
        already_in = bool(self.in_vc.get(aid) and self.current_chat.get(aid) == chat_id)
        methods = ["play", "change_stream"] if already_in else ["play", "join_group_call"]
        stream = self._make_media_stream(path, is_video=(mtype == "video"))
        self.ignore_end_until[aid] = time.monotonic() + 2.0
        try:
            await _safe_call(call, methods, chat_id, stream)
        except Exception as e:
            self.ignore_end_until[aid] = 0.0
            traceback.print_exc()
            return False, f"YT Play error: {_short_tb(e)}"

        self.playing[aid] = True
        self.is_paused[aid] = False
        self.stopped[aid] = False
        self.current_chat[aid] = chat_id
        self.in_vc[aid] = True
        self.is_muted[aid] = False
        self.current_vid[aid] = f"yt:{mtype}:{track.get('vid')}"
        self.current_vdoc[aid] = None
        self.duration[aid] = dur
        self.base_offset[aid] = 0.0
        self.paused_pos[aid] = 0.0
        self.started_at[aid] = time.monotonic()
        self._cleanup_seek_file(aid)
        try:
            await _safe_call(call, ["unmute", "unmute_stream"], chat_id)
        except Exception:
            pass
        await db.update_settings(uid, active_group=chat_id)
        if on_progress:
            await on_progress(100, "Playing on VC")
        return True, f"Playing ({mtype}): {track.get('title')}"
    async def stop_audio(self, uid: int, aid: str):
        if aid not in self.calls or self.acc_owner.get(aid) != int(uid):
            return False, "VC Joiner Account online nahi hai."
        cid = self.current_chat.get(aid)
        self.playing[aid] = False
        self.is_paused[aid] = False
        self.stopped[aid] = True
        self.base_offset[aid] = 0.0
        self.paused_pos[aid] = 0.0
        self._cleanup_seek_file(aid)
        if not cid or not self.in_vc.get(aid):
            return True, "Stopped."
        self.ignore_end_until[aid] = time.monotonic() + 1.5
        try:
            ensure_silence_file()
            await self._call_play(self.calls[aid], cid, SILENCE_FILE, already_in=True)
            await _safe_call(self.calls[aid], ["mute", "mute_stream"], cid)
            self.is_muted[aid] = True
        except Exception as e:
            print(f"[Stop warn] {_fmt_err(e)}")
        return True, "Stopped."

    async def _on_stream_end(self, aid, chat_id):
        if aid not in self.calls or not self.in_vc.get(aid):
            return
        if chat_id and self.current_chat.get(aid) != chat_id:
            return
        if time.monotonic() < self.ignore_end_until.get(aid, 0.0):
            return
        if self.is_paused.get(aid):
            return
        uid = self.acc_owner.get(aid)
        if self.playing.get(aid) and uid:
            if self.loop_mode.get(aid) and self.current_vdoc.get(aid):
                await self.play_voice(uid, self.current_vdoc[aid], aid=aid, start_sec=0.0)
                self._notify_ui(uid)
                return
            if self.loop_mode.get(aid) and str(self.current_vid.get(aid, "")).startswith("yt:") and self.current_yt_track.get(aid):
                await self.play_yt_track(uid, self.current_yt_track[aid], aid=aid)
                self._notify_ui(uid)
                return
            prev_vid = self.current_vid.get(aid)
            self.playing[aid] = False
            self.is_paused[aid] = False
            if self.on_track_end:
                asyncio.create_task(self.on_track_end(uid, aid, prev_vid))
                return
            await self.stop_audio(uid, aid)
            self._notify_ui(uid)
        elif self.current_chat.get(aid):
            try:
                ensure_silence_file()
                await self._call_play(self.calls[aid], self.current_chat[aid], SILENCE_FILE, already_in=True)
                await _safe_call(self.calls[aid], ["mute", "mute_stream"], self.current_chat[aid])
            except Exception:
                pass
