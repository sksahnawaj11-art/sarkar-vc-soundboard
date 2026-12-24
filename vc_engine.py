import asyncio
import os
import subprocess
import time
from pyrogram import Client, raw
from pyrogram.errors import FloodWait, UserAlreadyParticipant, RPCError
from pyrogram.handlers import RawUpdateHandler
from pytgcalls import PyTgCalls

try:
    from pytgcalls.types import MediaStream, AudioQuality, StreamEnded
except Exception:
    from pytgcalls.types import MediaStream, StreamEnded
    AudioQuality = None

from config import API_ID, API_HASH, OWNER_ID, CACHE_DIR, SILENCE_FILE
import database as db


def ensure_silence_file():
    if os.path.exists(SILENCE_FILE) and os.path.getsize(SILENCE_FILE) > 500:
        return
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "anullsrc=r=48000:cl=mono",
            "-t", "3", "-codec:a", "libmp3lame", "-b:a", "32k",
            SILENCE_FILE,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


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
        self.clients = {}       # aid -> Client
        self.calls = {}         # aid -> PyTgCalls
        self.roles = {}         # aid -> "player" | "tracker"
        self.labels = {}        # aid -> label
        self.current_chat = {}  # aid -> chat_id
        self.in_vc = {}         # aid -> bool
        self.playing = {}       # aid -> bool (True = user clip, False = silence)
        self.is_paused = {}     # aid -> bool
        self.is_muted = {}      # aid -> bool
        self.loop_vid = {}      # aid -> vid | None
        self.current_vid = {}   # aid -> vid | None
        self.call_to_chat = {}  # call.id -> full chat_id
        self.chat_id_map = {}   # abs/raw id -> full chat_id
        self.last_follow_ts = {}  # chat_id -> timestamp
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
                print(f"[Account {acc['label']}] load error: {e}")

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
        client.add_handler(RawUpdateHandler(lambda c, u, us, ch, _a=aid: self._on_raw_update(c, u, _a)))

        self.clients[aid] = client
        self.roles[aid] = acc_doc["role"]
        self.labels[aid] = acc_doc["label"]
        self.in_vc[aid] = False
        self.playing[aid] = False
        self.is_paused[aid] = False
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
        for d in (self.roles, self.labels, self.current_chat, self.in_vc,
                  self.playing, self.is_paused, self.is_muted, self.loop_vid, self.current_vid):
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
                    p_peer = getattr(p, "peer", None)
                    uid = getattr(p_peer, "user_id", None)
                    left = getattr(p, "left", False)
                    if uid == OWNER_ID and not left:
                        asyncio.create_task(self.handle_owner_joined_vc(cid, "live"))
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
            async for dlg in scanner.get_dialogs(limit=40):
                if checked >= 20:
                    break
                chat = dlg.chat
                if chat.type.name not in ("GROUP", "SUPERGROUP"):
                    continue
                checked += 1
                self._register_chat_id(chat.id)
                if await self._is_owner_in_vc(scanner, chat.id):
                    title = chat.title or str(chat.id)
                    await db.add_group(chat.id, title, f"https://t.me/{chat.username}" if chat.username else "")
                    return chat.id, title
                await asyncio.sleep(0.5)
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
                        if cid and self.current_chat.get(aid) != cid:
                            await self.handle_owner_joined_vc(cid, "watcher", title)
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(10)

    async def handle_owner_joined_vc(self, chat_id, source="auto", title=None):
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

    async def _ensure_joined_chat(self, client, chat_id):
        g = await db.get_group(chat_id)
        link = g.get("invite_link") if g else ""
        if not link:
            return
        try:
            await client.get_chat(chat_id)
        except Exception:
            try:
                await client.join_chat(link)
            except UserAlreadyParticipant:
                pass
            except Exception:
                pass

    async def join_vc_silent(self, aid, chat_id):
        async with self._lock:
            if aid not in self.calls:
                return False, "Player account online nahi hai."
            ensure_silence_file()
            cl = self.clients[aid]
            call = self.calls[aid]
            await self._ensure_joined_chat(cl, chat_id)
            old_cid = self.current_chat.get(aid)
            if old_cid and old_cid != chat_id and self.in_vc.get(aid):
                try:
                    await _safe_call(call, ["leave_call", "leave_group_call"], old_cid)
                except Exception:
                    pass
            try:
                await _safe_call(call, ["play", "join_group_call"], chat_id, make_audio_stream(SILENCE_FILE))
                await _safe_call(call, ["mute", "mute_stream"], chat_id)
                self.current_chat[aid] = chat_id
                self.in_vc[aid] = True
                self.playing[aid] = False
                self.is_paused[aid] = False
                self.is_muted[aid] = True
                return True, "VC silently join ho gayi."
            except Exception as e:
                return False, f"Join error: {e}"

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
        self.is_paused[aid] = False
        self.loop_vid[aid] = None
        self.current_vid[aid] = None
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
                return False, "Pehle Accounts mein ek Player account add karo."
            aid = pdoc["_id"]
        if aid not in self.calls:
            return False, "Selected player account offline hai."
        if not chat_id:
            chat_id = self.current_chat.get(aid) or s.get("active_group")
        if not chat_id:
            cid, _ = await self.find_owner_vc()
            chat_id = cid
        if not chat_id:
            return False, "Koi active VC nahi mili. Active VC ya Follow Me use karo."
        if self.playing.get(aid) and not s.get("interrupt", True):
            return False, "Ek audio chal rahi hai (Interrupt OFF hai)."

        try:
            path = await self.download_voice(voice_doc)
        except Exception as e:
            return False, f"Clip download failed: {e}"

        call = self.calls[aid]
        await self._ensure_joined_chat(self.clients[aid], chat_id)
        try:
            self.playing[aid] = True
            self.current_vid[aid] = voice_doc["_id"]
            self.is_paused[aid] = False
            await _safe_call(call, ["play", "change_stream"], chat_id, make_audio_stream(path))
            await _safe_call(call, ["unmute", "unmute_stream"], chat_id)
            vol = int(s.get("volume", 100))
            if vol != 100:
                try:
                    await _safe_call(call, ["change_volume_call", "change_volume"], chat_id, vol)
                except Exception:
                    pass
            self.current_chat[aid] = chat_id
            self.in_vc[aid] = True
            self.is_muted[aid] = False
            await db.update_settings(active_group=chat_id)
            return True, f"Playing: {voice_doc['name']}"
        except Exception as e:
            self.playing[aid] = False
            return False, f"Play error: {e}"

    async def stop_audio(self, aid):
        if aid not in self.calls:
            return False, "Player online nahi hai."
        cid = self.current_chat.get(aid)
        self.playing[aid] = False
        self.loop_vid[aid] = None
        self.current_vid[aid] = None
        self.is_paused[aid] = False
        if not cid or not self.in_vc.get(aid):
            return True, "Nothing playing."
        s = await db.get_settings()
        if s.get("stay_mode", True):
            ensure_silence_file()
            try:
                await _safe_call(self.calls[aid], ["play", "change_stream"], cid, make_audio_stream(SILENCE_FILE))
                await _safe_call(self.calls[aid], ["mute", "mute_stream"], cid)
                self.is_muted[aid] = True
            except Exception:
                pass
            return True, "Stopped (VC mein silently baithe hain)."
        await self.leave_vc(aid)
        return True, "Stopped & VC leave kar di."

    async def stop_all(self):
        for aid in list(self.calls.keys()):
            await self.stop_audio(aid)

    async def toggle_pause(self, aid):
        cid = self.current_chat.get(aid)
        if not cid or aid not in self.calls:
            return False, "Active call nahi hai."
        if self.is_paused.get(aid):
            await _safe_call(self.calls[aid], ["resume", "resume_stream"], cid)
            self.is_paused[aid] = False
            return True, "Resumed"
        await _safe_call(self.calls[aid], ["pause", "pause_stream"], cid)
        self.is_paused[aid] = True
        return True, "Paused"

    async def toggle_mute(self, aid):
        cid = self.current_chat.get(aid)
        if not cid or aid not in self.calls:
            return False, "Active call nahi hai."
        if self.is_muted.get(aid):
            await _safe_call(self.calls[aid], ["unmute", "unmute_stream"], cid)
            self.is_muted[aid] = False
            return True, "Unmuted"
        await _safe_call(self.calls[aid], ["mute", "mute_stream"], cid)
        self.is_muted[aid] = True
        return True, "Muted"

    async def _on_stream_end(self, aid, chat_id):
        if aid not in self.calls or not self.in_vc.get(aid):
            return
        if chat_id and self.current_chat.get(aid) != chat_id:
            return
        if self.playing.get(aid):
            lvid = self.loop_vid.get(aid)
            if lvid:
                vdoc = await db.get_voice(lvid)
                if vdoc:
                    await self.play_voice(vdoc, aid=aid, chat_id=self.current_chat.get(aid))
                    return
            await self.stop_audio(aid)
        else:
            s = await db.get_settings()
            if s.get("stay_mode", True) and self.current_chat.get(aid):
                ensure_silence_file()
                try:
                    await _safe_call(
                        self.calls[aid],
                        ["play", "change_stream"],
                        self.current_chat[aid],
                        make_audio_stream(SILENCE_FILE),
                    )
                    await _safe_call(self.calls[aid], ["mute", "mute_stream"], self.current_chat[aid])
                except Exception:
                    pass
