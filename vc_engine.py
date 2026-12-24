import asyncio
import os
import shutil
import subprocess
import time
import traceback
from pyrogram import Client, raw
from pyrogram.errors import FloodWait, UserAlreadyParticipant
from pyrogram.handlers import RawUpdateHandler
from pytgcalls import PyTgCalls

try:
    from pytgcalls.types import MediaStream, AudioQuality, StreamEnded
except Exception:
    from pytgcalls.types import MediaStream, StreamEnded
    AudioQuality = None

import wave
from config import API_ID, API_HASH, OWNER_ID, CACHE_DIR

SILENCE_FILE = os.path.join(CACHE_DIR, "silence.wav")


def _fix_ld_library_path():
    extra = []
    skip = {"python", "python3", "perl", "gcc", "pkgconfig", "gconv", "dri", "locale"}
    for base in ("/app/.apt/usr/lib", "/app/.apt/lib", "/usr/lib/x86_64-linux-gnu/pulseaudio", "/usr/lib/x86_64-linux-gnu/blas"):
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
import database as db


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
        self.current_chat = {}
        self.in_vc = {}
        self.playing = {}
        self.is_muted = {}
        self.call_to_chat = {}
        self.chat_id_map = {}
        self.last_follow_ts = {}
        self._lock = asyncio.Lock()

    def set_bot(self, bot_client):
        self.bot = bot_client

    def _register_chat_id(self, cid: int):
        cid = int(cid)
        s = str(cid)
        self.chat_id_map[abs(cid)] = cid
        if s.startswith("-100"):
            self.chat_id_map[int(s[4:])] = cid

    async def refresh_group_map(self):
        for g in await db.list_groups():
            self._register_chat_id(g["chat_id"])

    async def load_all_accounts(self):
        await self.refresh_group_map()
        for acc in await db.list_accounts():
            try:
                await self.start_account(acc)
            except Exception as e:
                print(f"[Account {acc['label']}] load error: {_fmt_err(e)}")

    async def start_account(self, acc_doc):
        aid = acc_doc["_id"]
        if aid in self.clients:
            return
        session_str = db.decrypt_str(acc_doc["session_enc"])
        client = Client(
            name=f"acc_{aid}",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=session_str,
            in_memory=True,
        )
        await client.start()
        async def _raw_handler(c, u, us, ch, _a=aid):
            await self._on_raw_update(c, u, _a)

        client.add_handler(RawUpdateHandler(_raw_handler))

        self.clients[aid] = client
        self.roles[aid] = acc_doc["role"]
        self.labels[aid] = acc_doc["label"]
        self.in_vc[aid] = False
        self.playing[aid] = False
        self.is_muted[aid] = True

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
        for d in (self.roles, self.labels, self.current_chat, self.in_vc, self.playing, self.is_muted):
            d.pop(aid, None)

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
        try:
            if tname == "UpdateGroupCall":
                call = getattr(update, "call", None)
                cid = self._extract_chat_id(update)
                if call and getattr(call, "id", None) and cid:
                    self.call_to_chat[call.id] = cid
            elif tname == "UpdateGroupCallParticipants":
                call = getattr(update, "call", None)
                cid = self.call_to_chat.get(getattr(call, "id", None))
                if not cid:
                    return
                for p in getattr(update, "participants", []):
                    uid = getattr(getattr(p, "peer", None), "user_id", None)
                    if uid == OWNER_ID and not getattr(p, "left", False):
                        asyncio.create_task(self.handle_owner_joined_vc(cid))
                        break
        except Exception:
            pass

    async def _is_owner_in_vc(self, client, chat_id):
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
            parts = await client.invoke(
                raw.functions.phone.GetGroupParticipants(
                    call=call, ids=[], sources=[], offset="", limit=100
                )
            )
            for p in getattr(parts, "participants", []):
                uid = getattr(getattr(p, "peer", None), "user_id", None)
                if uid == OWNER_ID and not getattr(p, "left", False):
                    return True
        except FloodWait as fw:
            await asyncio.sleep(min(fw.value, 45))
        except Exception:
            pass
        return False

    async def find_owner_vc(self):
        tracker_doc = await db.get_tracker()
        scanner = None
        using_tracker = False
        if tracker_doc and tracker_doc["_id"] in self.clients:
            scanner = self.clients[tracker_doc["_id"]]
            using_tracker = True
        else:
            pdoc = await db.get_default_player()
            if pdoc and pdoc["_id"] in self.clients:
                scanner = self.clients[pdoc["_id"]]
        if not scanner:
            return None, None

        for g in await db.list_groups():
            cid = int(g["chat_id"])
            self._register_chat_id(cid)
            if await self._is_owner_in_vc(scanner, cid):
                return cid, g.get("title", str(cid))
            await asyncio.sleep(0.4)

        if using_tracker:
            checked = 0
            async for dlg in scanner.get_dialogs(limit=60):
                if checked >= 30:
                    break
                chat = dlg.chat
                if chat.type.name not in ("GROUP", "SUPERGROUP"):
                    continue
                checked += 1
                self._register_chat_id(chat.id)
                if await self._is_owner_in_vc(scanner, chat.id):
                    title = chat.title or str(chat.id)
                    existing = await db.get_group(chat.id)
                    inv = (existing.get("invite_link") if existing else "") or (
                        f"https://t.me/{chat.username}" if chat.username else ""
                    )
                    await db.add_group(chat.id, title, inv)
                    return chat.id, title
                await asyncio.sleep(0.4)
        return None, None

    async def auto_follow_loop(self):
        while True:
            try:
                s = await db.get_settings()
                interval = max(8, int(s.get("follow_interval", 10)))
                if s.get("auto_follow"):
                    pdoc = await db.get_default_player()
                    if pdoc and pdoc["_id"] in self.calls:
                        aid = pdoc["_id"]
                        cid, title = await self.find_owner_vc()
                        if cid and (not self.in_vc.get(aid) or self.current_chat.get(aid) != cid):
                            await self.handle_owner_joined_vc(cid, title)
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(10)

    async def handle_owner_joined_vc(self, chat_id, title=None):
        s = await db.get_settings()
        if not s.get("auto_follow"):
            return
        now = time.time()
        if now - self.last_follow_ts.get(chat_id, 0) < 20:
            return
        self.last_follow_ts[chat_id] = now

        pdoc = await db.get_default_player()
        if not pdoc or pdoc["_id"] not in self.calls:
            return
        aid = pdoc["_id"]
        if self.in_vc.get(aid) and self.current_chat.get(aid) == chat_id:
            return

        ok, msg = await self.join_vc_silent(aid, chat_id)
        if ok:
            await db.update_settings(active_group=chat_id)
            if self.bot:
                g = await db.get_group(chat_id)
                gname = title or (g["title"] if g else str(chat_id))
                try:
                    import keyboards as kb
                    await self.bot.send_message(
                        OWNER_ID,
                        f"Auto-Follow: `{pdoc['label']}` silently VC mein aa gaya hai.\nGroup: **{gname}**",
                        reply_markup=kb.quick_vc_kb(),
                    )
                except Exception:
                    pass
        else:
            print(f"[Auto-Follow failed] {chat_id}: {msg}")

    async def _ensure_joined_chat(self, client, chat_id):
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
        g = await db.get_group(chat_id)
        link = (g.get("invite_link") if g else "") or ""
        if link:
            try:
                await client.join_chat(link)
                await client.get_chat(chat_id)
                return True, ""
            except UserAlreadyParticipant:
                return True, ""
            except Exception as e:
                return False, f"VC Account group join nahi kar paya: {_fmt_err(e)}"
        return False, (
            "VC Account is group mein nahi hai ya peer nahi mila. "
            "Pehle VC Account ko is group mein add karo (ya Settings -> Add Group Link se invite link daalo)."
        )

    async def _call_play(self, call, chat_id, path, already_in=False):
        methods = ["play", "change_stream"] if already_in else ["play", "join_group_call"]
        try:
            await _safe_call(call, methods, chat_id, make_audio_stream(path))
        except (TypeError, AttributeError):
            await _safe_call(call, methods, chat_id, MediaStream(path))

    async def join_vc_silent(self, aid, chat_id):
        async with self._lock:
            if aid not in self.calls:
                return False, "VC Account online nahi hai."
            try:
                ensure_silence_file()
            except Exception as e:
                return False, _fmt_err(e)

            cl = self.clients[aid]
            call = self.calls[aid]
            ok_chat, chat_err = await self._ensure_joined_chat(cl, chat_id)
            if not ok_chat:
                return False, chat_err

            old_cid = self.current_chat.get(aid)
            if old_cid and old_cid != chat_id and self.in_vc.get(aid):
                try:
                    await _safe_call(call, ["leave_call", "leave_group_call"], old_cid)
                except Exception:
                    pass

            ok_ff, ff_err = _ffmpeg_ok_or_error()
            if not ok_ff:
                return False, ff_err
            try:
                await self._call_play(call, chat_id, SILENCE_FILE, already_in=False)
            except Exception as e:
                traceback.print_exc()
                return False, f"Join error: {_short_tb(e)}"

            self.current_chat[aid] = chat_id
            self.in_vc[aid] = True
            self.playing[aid] = False
            self.is_muted[aid] = True
            try:
                await _safe_call(call, ["mute", "mute_stream"], chat_id)
            except Exception as e:
                print(f"[Mute warn] {_fmt_err(e)}")
            return True, "VC silently join ho gayi."

    async def leave_vc(self, aid):
        if aid not in self.calls:
            return False, "Account active nahi hai."
        cid = self.current_chat.get(aid)
        if cid:
            try:
                await _safe_call(self.calls[aid], ["leave_call", "leave_group_call"], cid)
            except Exception:
                pass
        self.in_vc[aid] = False
        self.playing[aid] = False
        self.current_chat.pop(aid, None)
        return True, "VC leave kar di."

    async def download_voice(self, voice_doc):
        path = os.path.join(CACHE_DIR, f"{voice_doc['_id']}.{voice_doc.get('ext', 'ogg')}")
        if os.path.exists(path) and os.path.getsize(path) > 100:
            return path
        log_ch = await db.get_log_channel()
        if not log_ch:
            raise RuntimeError("LOG_CHANNEL set nahi hai.")
        msg = await self.bot.get_messages(log_ch, voice_doc["log_msg_id"])
        dl = await msg.download(file_name=path)
        return dl

    async def play_voice(self, voice_doc, aid=None, chat_id=None):
        s = await db.get_settings()
        if not aid:
            pdoc = await db.get_default_player()
            if not pdoc:
                return False, "Pehle Accounts mein VC Account add karo."
            aid = pdoc["_id"]
        if aid not in self.calls:
            return False, "VC Account offline hai."
        if not chat_id:
            chat_id = self.current_chat.get(aid) or s.get("active_group")
        if not chat_id:
            cid, _ = await self.find_owner_vc()
            chat_id = cid
        if not chat_id:
            return False, "Koi active VC nahi mili. Pehle VC join karke Follow Me dabao."

        ok_chat, chat_err = await self._ensure_joined_chat(self.clients[aid], chat_id)
        if not ok_chat:
            return False, chat_err

        try:
            path = await self.download_voice(voice_doc)
        except Exception as e:
            return False, f"Clip download error: {_fmt_err(e)}"

        call = self.calls[aid]
        already_in = bool(self.in_vc.get(aid) and self.current_chat.get(aid) == chat_id)
        ok_ff, ff_err = _ffmpeg_ok_or_error()
        if not ok_ff:
            return False, ff_err
        try:
            await self._call_play(call, chat_id, path, already_in=already_in)
        except Exception as e:
            self.playing[aid] = False
            traceback.print_exc()
            return False, f"Play error: {_short_tb(e)}"

        self.playing[aid] = True
        self.current_chat[aid] = chat_id
        self.in_vc[aid] = True
        self.is_muted[aid] = False
        try:
            await _safe_call(call, ["unmute", "unmute_stream"], chat_id)
        except Exception as e:
            print(f"[Unmute warn] {_fmt_err(e)}")
        await db.update_settings(active_group=chat_id)
        return True, f"Playing: {voice_doc['name']}"

    async def stop_audio(self, aid):
        if aid not in self.calls:
            return False, "VC Account online nahi hai."
        cid = self.current_chat.get(aid)
        self.playing[aid] = False
        if not cid or not self.in_vc.get(aid):
            return True, "Abhi kuch play nahi ho raha."
        try:
            ensure_silence_file()
            await self._call_play(self.calls[aid], cid, SILENCE_FILE, already_in=True)
            await _safe_call(self.calls[aid], ["mute", "mute_stream"], cid)
            self.is_muted[aid] = True
        except Exception as e:
            print(f"[Stop warn] {_fmt_err(e)}")
        return True, "Audio stop ho gayi."

    async def stop_all(self):
        for aid in list(self.calls.keys()):
            await self.stop_audio(aid)

    async def _on_stream_end(self, aid, chat_id):
        if aid not in self.calls or not self.in_vc.get(aid):
            return
        if chat_id and self.current_chat.get(aid) != chat_id:
            return
        if self.playing.get(aid):
            await self.stop_audio(aid)
        elif self.current_chat.get(aid):
            try:
                ensure_silence_file()
                await self._call_play(self.calls[aid], self.current_chat[aid], SILENCE_FILE, already_in=True)
                await _safe_call(self.calls[aid], ["mute", "mute_stream"], self.current_chat[aid])
            except Exception:
                pass
