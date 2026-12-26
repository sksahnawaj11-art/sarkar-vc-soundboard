import urllib.error
import urllib.request
import json
import functools
import sys
import asyncio
import html
import inspect
import os
import random
import re
import signal
import time
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait, MessageNotModified
from pyrogram.types import BotCommand, InputMediaPhoto
from config import API_ID, API_HASH, BOT_TOKEN, OWNER_ID, CACHE_DIR, validate_config
import database as db
import keyboards as kb
import thumb
from vc_engine import VCEngine, ensure_silence_file

if os.path.exists("yt_helper.py"):
    from yt_helper import YTQueueManager, search_yt
else:
    from youtube import YTQueueManager, search_yt

bot = Client("sarkar_vc_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN, in_memory=True)
engine = VCEngine()
yt_mgr = YTQueueManager()

STATE = {}
UI = {}
LIVE_MSG = {}
LIVE_TASKS = {}
DP_CACHE = {}
CMD_LIST = [
    "start", "panel", "menu", "play", "vplay", "pause", "resume",
    "skip", "next", "stop", "end", "loop", "autoplay", "replay",
    "seek", "queue", "follow", "leave", "cancel",
]
FALLBACK_AUTOPLAY_QUERIES = [
    "hindi romantic song",
    "latest bollywood song",
    "lofi chill hindi song",
    "punjabi hit song",
    "arijit singh hits",
    "90s hindi hit song",
    "hindi sad song",
    "hindi party song",
]
_AUTO_LOCKS = {}
_AUTO_GEN = {}
_LAST_ENDED_SIG = {}
_RECENT_YT = {}
_RECENT_VOICES = {}


def _esc(s) -> str:
    return html.escape(str(s or ""))


async def _is_allowed_filter(_, __, msg):
    return bool(msg.from_user and db.is_allowed_cached(msg.from_user.id))


ALLOWED_DM = filters.private & filters.create(_is_allowed_filter)


def _ui(uid: int):
    if uid not in UI:
        UI[uid] = {"page": 0, "del_mode": False}
    return UI[uid]


async def _toast(cb, text: str):
    try:
        await cb.answer(str(text)[:180], show_alert=False)
    except Exception:
        pass


def _stop_live(uid: int):
    LIVE_MSG.pop(uid, None)
    t = LIVE_TASKS.pop(uid, None)
    if t and not t.done():
        t.cancel()


async def _get_user_dp(uid: int) -> str:
    now = time.time()
    cached = DP_CACHE.get(uid)
    if cached and (now - cached[1]) < 300 and cached[0] and os.path.exists(cached[0]):
        return cached[0]
    out = os.path.join(CACHE_DIR, f"dp_{uid}.jpg")
    try:
        u = await bot.get_users(uid)
        if u and u.photo and u.photo.big_file_id:
            p = await bot.download_media(u.photo.big_file_id, file_name=out)
            if p and os.path.exists(p):
                DP_CACHE[uid] = (p, now)
                return p
    except Exception:
        pass
    DP_CACHE[uid] = ("", now)
    return ""


async def _get_user_name(uid: int, fallback: str = "") -> str:
    if fallback:
        return fallback
    try:
        u = await bot.get_users(uid)
        if u and (u.first_name or u.username):
            return u.first_name or u.username
    except Exception:
        pass
    return str(uid)


async def _make_player_thumb(uid: int, kind: str, title: str, subtitle: str, dur_str: str, by_name: str, vid: str = "", pos_str: str = "00:00", progress: float = 0.08, badge: str = "STREAMING"):
    os.makedirs(CACHE_DIR, exist_ok=True)
    track_img = ""
    if kind == "yt" and vid:
        yt_p = os.path.join(CACHE_DIR, f"yt_{vid}.jpg")
        if os.path.exists(yt_p) and os.path.getsize(yt_p) > 800:
            track_img = yt_p
        else:
            for qname in ("hqdefault", "mqdefault"):
                got = await thumb.download_image(f"https://i.ytimg.com/vi/{vid}/{qname}.jpg", yt_p)
                if got:
                    track_img = got
                    break
    user_dp = await _get_user_dp(uid)
    out = os.path.join(CACHE_DIR, f"card_{uid}.jpg")
    return await asyncio.to_thread(
        thumb.render_player_card,
        out, title, subtitle, dur_str, by_name,
        track_img, user_dp, badge, pos_str, progress,
    )


async def _make_welcome_thumb(uid: int, name: str):
    os.makedirs(CACHE_DIR, exist_ok=True)
    user_dp = await _get_user_dp(uid)
    out = os.path.join(CACHE_DIR, f"welcome_{uid}.jpg")
    return await asyncio.to_thread(thumb.render_welcome_card, out, name, user_dp)


def _streaming_caption(title: str, dur_str: str, by_name: str, yt_url: str = "", header: str = "STREAMING", status_tag: str = "") -> str:
    safe_t = _esc(title or "Track")
    title_html = f'<a href="{html.escape(yt_url, quote=True)}">&quot;{safe_t}&quot;</a>' if yt_url else f'&quot;{safe_t}&quot;'
    head = f"🏠 <b>{_esc(header)}</b>" + (f"  <code>{_esc(status_tag)}</code>" if status_tag else "")
    return (
        f"{head}\n\n"
        f"<blockquote>🏠 <b>TITLE :</b> {title_html}</blockquote>\n\n"
        f"<blockquote>⌛ <b>DURATION :</b> <code>{_esc(dur_str or '--:--')}</code></blockquote>\n\n"
        f"<blockquote>👤 <b>BY :</b> {_esc(by_name or 'Sarkar')}</blockquote>"
    )


async def _welcome_caption(uid: int, first_name: str = ""):
    s = await db.get_settings(uid)
    pdoc = await db.get_default_player(uid)
    tdoc = await db.get_tracker(uid)
    voices_n = len(await db.list_voices(uid))
    p_name = pdoc["label"] if pdoc else "None"
    t_name = tdoc["label"] if tdoc else "None"
    in_vc = engine.in_vc.get(pdoc["_id"], False) if pdoc else False
    g_name = "None"
    if s.get("active_group"):
        g = await db.get_group(uid, s["active_group"])
        g_name = g["title"] if g else str(s["active_group"])
    log_lbl = str(await db.get_log_channel_label(uid)).replace("`", "").strip()
    nm = _esc(first_name or await _get_user_name(uid, "User"))
    return (
        f"🎧 <b>ᴡᴇʟᴄᴏᴍᴇ ᴛᴏ ꜱᴀʀᴋᴀʀ ᴍᴜꜱɪᴄ</b>\n\n"
        f"<blockquote>✨ <b>ʜᴇʏ, {nm}!</b> ᴘʀɪᴠᴀᴛᴇ ᴠᴄ ꜱᴏᴜɴᴅʙᴏᴀʀᴅ &amp; ʏᴏᴜᴛᴜʙᴇ ᴘʟᴀʏᴇʀ</blockquote>\n\n"
        f"<blockquote>"
        f"▸ <b>ᴠᴄ ᴊᴏɪɴᴇʀ:</b> <code>{_esc(p_name)}</code> ({'In VC' if in_vc else 'Idle'})\n"
        f"▸ <b>ᴍᴀɪɴ ᴛʀᴀᴄᴋᴇʀ:</b> <code>{_esc(t_name)}</code>\n"
        f"▸ <b>ᴀᴄᴛɪᴠᴇ ɢʀᴏᴜᴘ:</b> <b>{_esc(g_name)}</b>\n"
        f"▸ <b>ꜱᴀᴠᴇᴅ ᴠᴏɪᴄᴇꜱ:</b> <code>{voices_n}</code> | <b>ʟᴏɢ:</b> <code>{_esc(log_lbl)}</code>\n"
        f"▸ <b>ᴀᴜᴛᴏ-ꜰᴏʟʟᴏᴡ:</b> <code>{'ON' if s.get('auto_follow', True) else 'OFF'}</code> | "
        f"<b>ᴀᴜᴛᴏᴘʟᴀʏ:</b> <code>{'ON' if s.get('autoplay', False) else 'OFF'}</code>"
        f"</blockquote>"
    )


async def _send_card(chat_id: int, text: str, markup=None, photo_path: str = None):
    if photo_path and os.path.exists(photo_path):
        try:
            return await bot.send_photo(chat_id, photo=photo_path, caption=text, reply_markup=markup, parse_mode=ParseMode.HTML)
        except Exception:
            pass
    return await bot.send_message(chat_id, text, reply_markup=markup, parse_mode=ParseMode.HTML, disable_web_page_preview=True)


async def _edit_card_cb(cb, text: str, markup=None, photo_path: str = None, replace_photo: bool = False):
    msg = cb.message
    has_photo = bool(msg.photo)
    if photo_path and os.path.exists(photo_path):
        if has_photo:
            if replace_photo:
                try:
                    await msg.edit_media(InputMediaPhoto(photo_path, caption=text, parse_mode=ParseMode.HTML), reply_markup=markup)
                    return msg
                except MessageNotModified:
                    return msg
                except Exception:
                    pass
            try:
                await msg.edit_caption(caption=text, reply_markup=markup, parse_mode=ParseMode.HTML)
                return msg
            except MessageNotModified:
                return msg
            except Exception:
                pass
        sent = await _send_card(msg.chat.id, text, markup, photo_path)
        try:
            await msg.delete()
        except Exception:
            pass
        return sent
    else:
        if has_photo:
            sent = await _send_card(msg.chat.id, text, markup, None)
            try:
                await msg.delete()
            except Exception:
                pass
            return sent
        try:
            await msg.edit_text(text, reply_markup=markup, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
            return msg
        except MessageNotModified:
            return msg
        except Exception:
            return await _send_card(msg.chat.id, text, markup, None)


async def _edit_existing_msg(msg, text: str, markup=None, photo_path: str = None):
    if msg is None:
        return None
    if photo_path and os.path.exists(photo_path):
        if msg.photo:
            try:
                await msg.edit_media(InputMediaPhoto(photo_path, caption=text, parse_mode=ParseMode.HTML), reply_markup=markup)
                return msg
            except MessageNotModified:
                return msg
            except Exception:
                pass
        sent = await _send_card(msg.chat.id, text, markup, photo_path)
        try:
            await msg.delete()
        except Exception:
            pass
        return sent
    if msg.photo:
        try:
            await msg.edit_caption(caption=text, reply_markup=markup, parse_mode=ParseMode.HTML)
            return msg
        except Exception:
            return await _send_card(msg.chat.id, text, markup, None)
    try:
        await msg.edit_text(text, reply_markup=markup, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        return msg
    except MessageNotModified:
        return msg
    except Exception:
        return await _send_card(msg.chat.id, text, markup, None)


async def _build_yt_view(uid: int, track: dict, status_tag: str = "", by_name: str = ""):
    s = await db.get_settings(uid)
    pdoc = await db.get_default_player(uid)
    aid = pdoc["_id"] if pdoc else None
    running = bool(aid and engine.playing.get(aid) and str(engine.current_vid.get(aid, "")).startswith("yt:"))
    paused = bool(aid and engine.is_paused.get(aid))
    loop_on = bool(aid and engine.loop_mode.get(aid, False))
    ap_on = bool((await _is_yt_autoplay(uid)))
    pos = engine.get_position(aid) if (aid and running) else 0.0
    dur = float(engine.duration.get(aid) or 0.0) if (aid and running) else 0.0
    if not track:
        cap = (
            "🎧 <b>ʏᴛ ᴘʟᴀʏ</b>\n\n"
            "<blockquote>ɢᴀᴀɴᴇ ᴋᴀ ɴᴀᴀᴍ ʏᴀ ʟɪɴᴋ ʙʜᴇᴊᴏ (<code>/play</code> ʏᴀ <code>/vplay</code>).\n"
            "ᴀᴜᴛᴏᴘʟᴀʏ ᴏɴ ʀᴀᴋʜɴᴇ ᴘᴀʀ ʀᴀɴᴅᴏᴍ ꜱᴀᴠᴇᴅ ᴠᴏɪᴄᴇ ᴄʟɪᴘ ʙʜɪ ᴄʜᴀʟᴇɢɪ!</blockquote>"
        )
        return cap, kb.yt_kb(False, autoplay_on=ap_on, stay_vc_on=(await _is_stay_vc(uid))), None
    vid = str(track.get("vid") or "")
    yt_url = track.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
    dur_str = kb.fmt_time(dur) if dur > 0 else (track.get("duration") or "--:--")
    by_lbl = by_name or track.get("by") or await _get_user_name(uid, "Sarkar")
    st_lbl = status_tag or ("PAUSED" if paused else ("LIVE" if running else "QUEUED"))
    header = "STREAMING VIDEO" if track.get("mode") == "video" else "STREAMING"
    cap = _streaming_caption(track.get("title"), dur_str, by_lbl, yt_url=yt_url, header=header, status_tag=st_lbl)
    mk = kb.yt_kb(running=running, paused=paused, pos=pos, dur=dur, loop_on=loop_on, autoplay_on=ap_on, yt_url=yt_url, has_queue=bool(yt_mgr.get_queue(uid)), stay_vc_on=(await _is_stay_vc(uid)))
    return cap, mk, {"pos": pos, "dur": dur, "paused": paused, "loop": loop_on, "ap": ap_on, "running": running, "vid": f"yt:{track.get('mode','audio')}:{vid}"}


async def _build_voice_view(uid: int, vdoc: dict, status_tag: str = "", by_name: str = ""):
    s = await db.get_settings(uid)
    pdoc = await db.get_default_player(uid)
    aid = pdoc["_id"] if pdoc else None
    snap = await engine.get_player_snapshot(uid, aid, vdoc)
    ap_on = bool(s.get("autoplay", False))
    dur_str = kb.fmt_time(snap["dur"]) if snap["dur"] > 0 else "--:--"
    by_lbl = by_name or await _get_user_name(uid, "Sarkar")
    st_lbl = status_tag or snap["status"].upper()
    cap = _streaming_caption(vdoc["name"], dur_str, by_lbl, yt_url="", header="VOICE STREAM", status_tag=st_lbl)
    mk = kb.player_kb(vdoc["_id"], snap["pos"], snap["dur"], snap["loop"], ap_on)
    return kb.small_caps_html(kb.clean_no_autoplay_text(cap)), mk, {"pos": snap["pos"], "dur": snap["dur"], "paused": snap["paused"], "loop": snap["loop"], "ap": ap_on, "running": snap["playing"], "vid": vdoc["_id"]}


async def _refresh_live_once(uid: int):
    info = LIVE_MSG.get(uid)
    if not info:
        return False
    if info["kind"] == "yt":
        track = yt_mgr.get_current(uid)
        if not track:
            _stop_live(uid)
            return False
        cap, mk, snap = await _build_yt_view(uid, track)
        keep = bool(snap and snap["running"] and not snap["paused"])
    else:
        vdoc = await db.get_voice(uid, info["vid"])
        if not vdoc:
            _stop_live(uid)
            return False
        cap, mk, snap = await _build_voice_view(uid, vdoc)
        keep = bool(snap and snap["running"] and not snap["paused"])

    bar_sig = (int(snap["pos"]), int(snap["dur"]), snap["paused"], snap["loop"], snap["ap"], snap["running"])
    cap_changed = info.get("cap_sig") != cap
    bar_changed = info.get("bar_sig") != bar_sig
    if not cap_changed and not bar_changed:
        return keep

    try:
        if cap_changed:
            if info.get("is_photo"):
                await bot.edit_message_caption(info["chat_id"], info["msg_id"], caption=cap, reply_markup=mk, parse_mode=ParseMode.HTML)
            else:
                await bot.edit_message_text(info["chat_id"], info["msg_id"], cap, reply_markup=mk, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        else:
            await bot.edit_message_reply_markup(info["chat_id"], info["msg_id"], reply_markup=mk)
        info["cap_sig"] = cap
        info["bar_sig"] = bar_sig
    except MessageNotModified:
        info["cap_sig"] = cap
        info["bar_sig"] = bar_sig
    except FloodWait as fw:
        await asyncio.sleep(min(fw.value + 1, 15))
    except Exception:
        _stop_live(uid)
        return False
    return keep


async def _live_loop(uid: int, chat_id: int, msg_id: int):
    try:
        while True:
            await asyncio.sleep(3)
            cur = LIVE_MSG.get(uid)
            if not cur or cur["chat_id"] != chat_id or cur["msg_id"] != msg_id:
                break
            keep = await _refresh_live_once(uid)
            if not keep:
                break
    except asyncio.CancelledError:
        pass


def _start_live(uid: int, msg, kind: str, vid: str, cap_sig: str = "", bar_sig=None):
    old = LIVE_TASKS.pop(uid, None)
    if old and not old.done():
        old.cancel()
    LIVE_MSG[uid] = {
        "chat_id": msg.chat.id,
        "msg_id": msg.id,
        "kind": kind,
        "vid": vid,
        "is_photo": bool(msg.photo),
        "cap_sig": cap_sig,
        "bar_sig": bar_sig,
    }
    LIVE_TASKS[uid] = asyncio.create_task(_live_loop(uid, msg.chat.id, msg.id))


async def _present_yt_card(uid: int, track: dict, chat_id: int = None, edit_msg=None, status_tag: str = "", by_name: str = "", force_thumb: bool = True, start_ticker: bool = True):
    await _mark_yt_active(uid, track, chat_id)
    cap, mk, snap = await _build_yt_view(uid, track, status_tag=status_tag, by_name=by_name)
    th = None
    if force_thumb and track:
        dur_str = kb.fmt_time(snap["dur"]) if (snap and snap["dur"] > 0) else (track.get("duration") or "--:--")
        pos_str = kb.fmt_time(snap["pos"]) if snap else "00:00"
        prog = (snap["pos"] / snap["dur"]) if (snap and snap["dur"] > 0) else 0.08
        th = await _make_player_thumb(
            uid, "yt", track.get("title", "Track"),
            "YouTube Video" if track.get("mode") == "video" else "YouTube Audio",
            dur_str, by_name or track.get("by") or await _get_user_name(uid, "Sarkar"),
            vid=str(track.get("vid") or ""), pos_str=pos_str, progress=prog,
            badge="AUTOPLAY" if by_name == "AUTOPLAY" else "STREAMING",
        )
    if edit_msg is not None:
        sent = await _edit_existing_msg(edit_msg, cap, mk, photo_path=th)
    else:
        sent = await _send_card(chat_id, cap, mk, photo_path=th)
    if sent and start_ticker and snap and snap["running"] and not snap["paused"]:
        _start_live(uid, sent, "yt", snap["vid"], cap_sig=cap)
    return sent


async def _present_voice_card(uid: int, vdoc: dict, chat_id: int = None, edit_msg=None, status_tag: str = "", by_name: str = "", force_thumb: bool = True, start_ticker: bool = True):
    await _clear_yt_active(uid)
    cap, mk, snap = await _build_voice_view(uid, vdoc, status_tag=status_tag, by_name=by_name)
    th = None
    if force_thumb:
        dur_str = kb.fmt_time(snap["dur"]) if snap["dur"] > 0 else "--:--"
        pos_str = kb.fmt_time(snap["pos"])
        prog = (snap["pos"] / snap["dur"]) if snap["dur"] > 0 else 0.08
        th = await _make_player_thumb(
            uid, "voice", vdoc["name"], "Sarkar Voice Soundboard", dur_str,
            by_name or await _get_user_name(uid, "Sarkar"),
            pos_str=pos_str, progress=prog,
            badge="AUTOPLAY" if by_name == "AUTOPLAY" else "VOICE PLAY",
        )
    if edit_msg is not None:
        sent = await _edit_existing_msg(edit_msg, cap, mk, photo_path=th)
    else:
        sent = await _send_card(chat_id, cap, mk, photo_path=th)
    if sent and start_ticker and snap["running"] and not snap["paused"]:
        _start_live(uid, sent, "voice", vdoc["_id"], cap_sig=cap)
    return sent


_YT_AUTO_PREF = {}
_LAST_YT_SEED = {}


async def _is_yt_autoplay(uid: int) -> bool:
    uid = int(uid)
    if uid in _YT_AUTO_PREF:
        return bool(_YT_AUTO_PREF[uid])
    s = await db.get_settings(uid)
    if "yt_autoplay" in s:
        val = bool(s["yt_autoplay"])
    else:
        val = True
    _YT_AUTO_PREF[uid] = val
    return val


async def _set_yt_autoplay(uid: int, val: bool):
    uid = int(uid)
    b = bool(val)
    _YT_AUTO_PREF[uid] = b
    try:
        await db.update_settings(uid, yt_autoplay=b, autoplay=b)
    except Exception:
        try:
            await db.update_settings(uid, autoplay=b)
        except Exception:
            pass



# === STAY VC TOGGLE & AUTO-FOLLOW GUARD ===
_STAY_VC_PREF = {}


def _is_stay_vc_sync(uid: int) -> bool:
    return bool(_STAY_VC_PREF.get(int(uid), False))


async def _is_stay_vc(uid: int) -> bool:
    uid = int(uid)
    if uid in _STAY_VC_PREF:
        return bool(_STAY_VC_PREF[uid])
    try:
        s = await db.get_settings(uid)
        val = bool(s.get("stay_vc", False))
    except Exception:
        val = False
    _STAY_VC_PREF[uid] = val
    return val


async def _set_stay_vc(uid: int, val: bool):
    uid = int(uid)
    b = bool(val)
    _STAY_VC_PREF[uid] = b
    try:
        await db.update_settings(uid, stay_vc=b)
    except Exception as e:
        print(f"[STAY_VC] db save err: {e}")


def _caller_is_autofollow() -> bool:
    try:
        f = sys._getframe(2)
        for _ in range(10):
            if f is None:
                break
            nm = str(f.f_code.co_name or "").lower()
            if "auto_follow" in nm:
                return True
            f = f.f_back
    except Exception:
        pass
    return False


def _extract_uid_for_guard(args, kwargs):
    for k in ("uid", "owner_id", "user_id"):
        if kwargs.get(k) is not None:
            try:
                return int(kwargs[k])
            except Exception:
                pass
    aid = kwargs.get("aid")
    if aid and aid in getattr(engine, "acc_owner", {}):
        return int(engine.acc_owner[aid])
    for a in args:
        if isinstance(a, int) and a > 10000:
            return a
        if isinstance(a, str) and a in getattr(engine, "acc_owner", {}):
            return int(engine.acc_owner[a])
    return None


def _is_player_active_for_uid(uid: int, aid=None) -> bool:
    try:
        if aid:
            if getattr(engine, "playing", {}).get(aid):
                return True
            if aid in globals().get("_ACTIVE_YT_TRACK", {}):
                return True
        for a, ow in list(getattr(engine, "acc_owner", {}).items()):
            if int(ow) == int(uid):
                if getattr(engine, "playing", {}).get(a) or a in globals().get("_ACTIVE_YT_TRACK", {}):
                    return True
        if yt_mgr.get_current(int(uid)):
            return True
    except Exception:
        pass
    return False




# === SARKAR SEARCH STICKER & VC GUARD START ===
SEARCH_STICKER_SET = "HANGSEED_Puffy_Bear"
SEARCH_STICKER_UNIQUE_ID = "AgADKgoAAstdWVM"
SEARCH_STICKER_EMOJI = "💃"
SEARCH_STICKER_RAW_ID = "CAACAgQAAxkBAAFZxlVrL3whj3YhxKZOQd0mqrnMS5QVRwACKgoAAstdWVOKNrld6x-Wgz0E"
_SEARCH_STICKER_CACHE = {"file_id": None}


def _get_bot_token_raw() -> str:
    for val in (
        getattr(bot, "bot_token", None) if "bot" in globals() else None,
        os.environ.get("BOT_TOKEN"),
    ):
        if val:
            return str(val).strip()
    try:
        import config
        t = getattr(config, "BOT_TOKEN", None)
        if t:
            return str(t).strip()
    except Exception:
        pass
    return ""


def _bot_api_json(method: str, payload: dict, timeout: int = 15) -> dict:
    token = _get_bot_token_raw()
    if not token:
        return {"ok": False, "description": "BOT_TOKEN missing"}
    url = f"https://api.telegram.org/bot{token}/{method}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return json.loads(raw)
        except Exception:
            return {"ok": False, "error_code": e.code, "description": raw}
    except Exception as e:
        return {"ok": False, "description": str(e)}


async def _resolve_search_sticker(force: bool = False) -> str:
    if not force and _SEARCH_STICKER_CACHE.get("file_id"):
        return _SEARCH_STICKER_CACHE["file_id"]
    res = await asyncio.to_thread(_bot_api_json, "getStickerSet", {"name": SEARCH_STICKER_SET})
    if res.get("ok"):
        stickers = (res.get("result") or {}).get("stickers") or []
        picked = None
        for st in stickers:
            if st.get("file_unique_id") == SEARCH_STICKER_UNIQUE_ID:
                picked = st
                break
        if not picked:
            for st in stickers:
                if st.get("emoji") == SEARCH_STICKER_EMOJI:
                    picked = st
                    break
        if not picked and stickers:
            picked = stickers[0]
        if picked and picked.get("file_id"):
            _SEARCH_STICKER_CACHE["file_id"] = str(picked["file_id"])
            print(f"[STICKER] resolved from {SEARCH_STICKER_SET}: {picked.get('file_unique_id')}")
            return _SEARCH_STICKER_CACHE["file_id"]
    else:
        print(f"[STICKER] getStickerSet failed: {res.get('description')}")
    return ""


class _StickerWait:
    def __init__(self, chat_id: int, msg_id: int):
        self.chat = type("_C", (), {"id": int(chat_id)})()
        self.id = int(msg_id)
        self.message_id = int(msg_id)
        self.is_sticker = True

    async def edit_text(self, *args, **kwargs):
        return self

    async def delete(self):
        await asyncio.to_thread(
            _bot_api_json,
            "deleteMessage",
            {"chat_id": self.chat.id, "message_id": self.id},
        )


async def _send_search_sticker(chat_id):
    cid = int(chat_id)
    for attempt in range(2):
        fid = await _resolve_search_sticker(force=(attempt == 1))
        if not fid:
            break
        res = await asyncio.to_thread(
            _bot_api_json,
            "sendSticker",
            {"chat_id": cid, "sticker": fid, "disable_notification": True},
        )
        if res.get("ok"):
            mid = (res.get("result") or {}).get("message_id")
            if mid:
                return _StickerWait(cid, mid)
        desc = str(res.get("description", "")).lower()
        print(f"[STICKER] sendSticker failed ({attempt}): {desc}")
        if any(k in desc for k in ("file", "sticker", "wrong", "invalid")):
            _SEARCH_STICKER_CACHE["file_id"] = None
            continue
        break
    try:
        return await bot.send_message(cid, "<b>ꜱᴇᴀʀᴄʜɪɴɢ...</b>", parse_mode=ParseMode.HTML)
    except Exception as e:
        print(f"[STICKER] fallback msg failed: {e}")
        return None


async def _delete_wait(wait):
    if wait is None:
        return
    try:
        if getattr(wait, "is_sticker", False):
            await wait.delete()
        else:
            await _safe_del(wait)
    except Exception:
        pass


def _is_yt_autoplay_sync(uid: int) -> bool:
    return bool(globals().get("_YT_AUTO_PREF", {}).get(int(uid), True))


def _is_yt_active_for_uid(uid: int, aid=None) -> bool:
    uid = int(uid)
    active = globals().get("_ACTIVE_YT_TRACK", {})
    if aid and aid in active:
        return True
    for rec in list(active.values()):
        if int(rec.get("uid", -1)) == uid:
            return True
    playing = getattr(engine, "playing", {})
    if aid and playing.get(aid) and _is_aid_yt(uid, aid):
        return True
    for a, ow in list(getattr(engine, "acc_owner", {}).items()):
        if int(ow) == uid and playing.get(a) and _is_aid_yt(uid, a):
            return True
    return False


def _should_keep_vc_for_uid(uid: int, aid=None) -> bool:
    if _is_stay_vc_sync(uid):
        return True
    if _is_yt_autoplay_sync(uid) and _is_yt_active_for_uid(uid, aid):
        return True
    return False


def _clear_yt_state_sync(uid: int, aid=None):
    uid = int(uid)
    ag = globals().get("_AUTO_GEN")
    if isinstance(ag, dict):
        ag[uid] = ag.get(uid, 0) + 1
    active = globals().get("_ACTIVE_YT_TRACK")
    if isinstance(active, dict):
        if aid:
            active.pop(aid, None)
        for a, rec in list(active.items()):
            if int(rec.get("uid", -1)) == uid:
                active.pop(a, None)
    try:
        yt_mgr.current.pop(uid, None)
    except Exception:
        pass
    ls = globals().get("_LAST_ENDED_SIG")
    if isinstance(ls, dict):
        ls.pop(uid, None)


def _find_uid_from_chat(chat_id):
    try:
        cid = int(chat_id)
    except Exception:
        return None
    for a, rec in list(globals().get("_ACTIVE_YT_TRACK", {}).items()):
        if int(rec.get("chat_id", 0) or 0) == cid:
            return int(rec["uid"]), a
    for uid, ch in list(globals().get("_LAST_YT_CHAT", {}).items()):
        if int(ch or 0) == cid:
            return int(uid), None
    return None


def _install_stay_vc_guard():
    if not getattr(engine, "_stay_vc_guarded", False):
        wrapped = []
        skip_names = {"auto_follow_loop", "play_yt_track", "play_voice", "toggle_loop", "get_position"}
        for name in dir(engine):
            if name.startswith("__") or name in skip_names:
                continue
            low = name.lower()
            is_stop_leave = (name in ("stop_audio", "_stop_audio")) or ("leave" in low) or ("disconnect" in low) or ("stop" in low and "loop" not in low)
            is_switch = ("join" in low) or ("follow" in low) or ("switch" in low) or ("move" in low)
            if not (is_stop_leave or is_switch):
                continue
            attr = getattr(engine, name, None)
            if not callable(attr) or not inspect.iscoroutinefunction(attr):
                continue

            def _make_wrap(fn, fn_name, stop_leave_flag):
                @functools.wraps(fn)
                async def _guarded(*args, **kwargs):
                    if _caller_is_autofollow():
                        uid = _extract_uid_for_guard(args, kwargs)
                        aid = kwargs.get("aid") or (args[1] if len(args) > 1 and isinstance(args[1], str) else None)
                        if uid is None:
                            for a in args:
                                if isinstance(a, int) and a < 0:
                                    hit = _find_uid_from_chat(a)
                                    if hit:
                                        uid, aid = hit[0], (aid or hit[1])
                                        break
                        if uid is not None:
                            if _should_keep_vc_for_uid(uid, aid):
                                if stop_leave_flag or _is_player_active_for_uid(uid, aid):
                                    print(f"[STAY_VC] blocked auto_follow -> {fn_name}(uid={uid}, aid={aid})")
                                    return None if (fn_name == "stop_audio" or "leave_call" in fn_name) else (True, "stay_vc_on")
                            elif stop_leave_flag:
                                print(f"[STAY_VC] clearing YT state before auto_follow -> {fn_name}(uid={uid}, aid={aid})")
                                _clear_yt_state_sync(uid, aid)
                    return await fn(*args, **kwargs)
                return _guarded

            setattr(engine, name, _make_wrap(attr, name, is_stop_leave))
            wrapped.append(name)
        engine._stay_vc_guarded = True
        print(f"[STAY_VC] engine guard installed on: {wrapped}")

    # PyTgCalls client leave_call / leave_group_call bhi guard karo
    acc_owner = getattr(engine, "acc_owner", {})
    for attr_nm, val in list(getattr(engine, "__dict__", {}).items()):
        if attr_nm.startswith("__") or not isinstance(val, dict):
            continue
        for k, obj in list(val.items()):
            if k not in acc_owner:
                continue
            for mname in ("leave_call", "leave_group_call"):
                flag = f"_sarkar_g_{mname}"
                if getattr(obj, flag, False):
                    continue
                orig = getattr(obj, mname, None)
                if not callable(orig) or not inspect.iscoroutinefunction(orig):
                    continue

                def _make_client_wrap(fn, bound_aid, mn):
                    @functools.wraps(fn)
                    async def _c_guarded(*args, **kwargs):
                        if _caller_is_autofollow():
                            uid = getattr(engine, "acc_owner", {}).get(bound_aid)
                            if uid is not None:
                                if _should_keep_vc_for_uid(uid, bound_aid):
                                    print(f"[STAY_VC] blocked client.{mn}(uid={uid}, aid={bound_aid})")
                                    return None
                                print(f"[STAY_VC] clearing YT before client.{mn}(uid={uid}, aid={bound_aid})")
                                _clear_yt_state_sync(uid, bound_aid)
                        return await fn(*args, **kwargs)
                    return _c_guarded

                try:
                    setattr(obj, mname, _make_client_wrap(orig, k, mname))
                    setattr(obj, flag, True)
                    print(f"[STAY_VC] client.{mname} guarded for aid={k}")
                except Exception:
                    pass
# === SARKAR SEARCH STICKER & VC GUARD END ===


def _dur_to_sec(dur_str) -> float:
    s = str(dur_str or "").strip()
    if not s or "-" in s:
        return 0.0
    try:
        parts = [int(p) for p in s.split(":") if p.strip().isdigit()]
        if not parts:
            return 0.0
        total = 0
        for p in parts:
            total = total * 60 + p
        return float(total)
    except Exception:
        return 0.0


def _push_recent(store: dict, uid: int, item: str, limit: int = 15):
    if not item:
        return
    arr = store.setdefault(int(uid), [])
    if item in arr:
        arr.remove(item)
    arr.append(item)
    if len(arr) > limit:
        del arr[:-limit]


def _bar_txt(pct: int) -> str:
    p = max(0, min(100, int(pct)))
    filled = p // 10
    return ("▰" * filled) + ("▱" * (10 - filled))


async def _update_markup_keep_media(msg, markup, caption: str = None):
    try:
        if caption is not None:
            if msg.photo:
                await bot.edit_message_caption(msg.chat.id, msg.id, caption=caption, reply_markup=markup, parse_mode=ParseMode.HTML)
            else:
                await bot.edit_message_text(msg.chat.id, msg.id, caption, reply_markup=markup, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        else:
            await bot.edit_message_reply_markup(msg.chat.id, msg.id, reply_markup=markup)
    except MessageNotModified:
        pass
    except Exception:
        try:
            await bot.edit_message_reply_markup(msg.chat.id, msg.id, reply_markup=markup)
        except Exception:
            pass


_MOOD_KEYWORDS = {
    "punjabi": ("punjabi", "sidhu", "moose wala", "karan aujla", "diljit", "ap dhillon", "jatt", "sohnea", "millind", "bhangra", "shubh", "ammy virk", "babbu maan", "parmish", "gippy"),
    "sad": ("sad", "dard", "bewafa", "breakup", "alone", "cry", "tanhai", "judai", "alvida", "heartbreak", "dhoka", "aansu", "yaad", "channa mereya", "bekhayali", "agar tum saath"),
    "lofi": ("lofi", "lo-fi", "slowed", "reverb", "chill", "night drive", "study beat", "acoustic"),
    "romantic": ("romantic", "love", "ishq", "pyaar", "pyar", "mohabbat", "dil", "teri", "tum", "raabta", "kesariya", "tum hi ho", "sanam"),
    "party": ("party", "dj", "remix", "dance", "club", "bass", "mashup", "yo yo", "honey singh", "badshah"),
    "bhakti": ("bhajan", "aarti", "mantra", "shiv", "krishna", "hanuman", "mata", "bhakti", "chalisa", "mahadev"),
    "bhojpuri": ("bhojpuri", "pawan singh", "khesari", "nirahua", "raja", "neelkamal", "shilpi raj"),
    "haryanvi": ("haryanvi", "sapna", "khasa", "renuka", "masoom", "gulzaar"),
    "rap": ("rap", "hip hop", "emiway", "raftaar", "krsna", "mc stan", "divine", "seedhe maut"),
    "sufi": ("sufi", "qawwali", "nusrat", "rahat fateh", "kailash kher", "maula"),
    "90s": ("90s", "old hindi", "kumar sanu", "udit narayan", "alka yagnik", "kishore", "rafi", "lata", "evergreen"),
}

_MOOD_QUERIES = {
    "punjabi": ["latest punjabi hit song", "new punjabi romantic song", "punjabi viral song"],
    "sad": ["hindi sad song", "arijit singh sad song", "heartbreak hindi song"],
    "lofi": ["hindi lofi slowed reverb", "chill lofi hindi song", "late night lofi bollywood"],
    "romantic": ["hindi romantic hit song", "latest bollywood love song", "arijit singh romantic song"],
    "party": ["hindi party dj song", "bollywood dance remix", "latest club hindi song"],
    "bhakti": ["hindi bhajan peaceful", "shiv bhajan", "krishna bhajan"],
    "bhojpuri": ["latest bhojpuri hit song", "bhojpuri trending song"],
    "haryanvi": ["latest haryanvi hit song", "haryanvi trending song"],
    "rap": ["desi hip hop rap song", "indian rap hit song"],
    "sufi": ["sufi hindi song", "rahat fateh ali khan hit song"],
    "90s": ["90s bollywood hit songs", "evergreen hindi romantic song"],
}

_SKIP_TITLE_WORDS = ("jukebox", "non stop", "nonstop", "full album", "1 hour", "audio jukebox", "#shorts")


def _bad_related_title(t: str) -> bool:
    tl = str(t or "").lower()
    return any(w in tl for w in _SKIP_TITLE_WORDS)


def _detect_mood_queries(base_title: str):
    low = str(base_title or "").lower()
    clean = re.sub(r"[\(\)\[\]\|].*?$", "", str(base_title or "")).strip()
    clean = re.sub(r"(official|video|audio|lyrical|lyrics|full|hd|4k|song|feat\.?|ft\.?)", " ", clean, flags=re.I)
    clean = " ".join(clean.split()[:4]).strip()

    queries = []
    matched = [m for m, kws in _MOOD_KEYWORDS.items() if any(k in low for k in kws)]
    for mood in matched:
        pool = list(_MOOD_QUERIES.get(mood, []))
        random.shuffle(pool)
        queries.extend(pool[:2])

    if len(clean) >= 3:
        queries.append(f"{clean} mix")
        queries.append(f"{clean} similar song")

    if not queries:
        pool = list(FALLBACK_AUTOPLAY_QUERIES)
        random.shuffle(pool)
        queries.extend(pool[:3])
    return queries


async def _search_fresh_yt(uid: int, base_title: str = "", base_vid: str = "", on_progress=None):
    recent = set(_RECENT_YT.get(int(uid), []))
    svid = str(base_vid or "").strip()
    if not re.match(r"^[A-Za-z0-9_-]{11}$", svid):
        svid = ""
    if svid:
        recent.add(svid)

    if on_progress:
        await on_progress(15, "ꜱᴇᴀʀᴄʜɪɴɢ ʀᴇʟᴀᴛᴇᴅ ᴍᴜꜱɪᴄ...")

    # 1) YouTube Radio Mix (exact mood, singer aur language match)
    if svid:
        try:
            def _rd_mix(v_id):
                import yt_dlp
                opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "skip_download": True,
                    "extract_flat": "in_playlist",
                    "playlistend": 20,
                    "socket_timeout": 8,
                }
                with yt_dlp.YoutubeDL(opts) as ydl:
                    return ydl.extract_info(f"https://www.youtube.com/watch?v={v_id}&list=RD{v_id}", download=False)

            info = await asyncio.wait_for(asyncio.to_thread(_rd_mix, svid), timeout=12)
            cands = []
            for e in (info.get("entries") or []):
                if not e:
                    continue
                vid = str(e.get("id") or "").strip()
                title = str(e.get("title") or "").strip()
                ds = float(e.get("duration") or 0)
                if not re.match(r"^[A-Za-z0-9_-]{11}$", vid) or vid in recent:
                    continue
                if _bad_related_title(title):
                    continue
                if ds > 0 and (ds < 45 or ds > 600):
                    continue
                cands.append({
                    "vid": vid,
                    "title": (title or "Related Song")[:80],
                    "duration": kb.fmt_time(ds) if ds > 0 else "--:--",
                    "url": f"https://www.youtube.com/watch?v={vid}",
                })
            if cands:
                pick = random.choice(cands[:8])
                if on_progress:
                    await on_progress(38, "ᴀᴛᴛᴀᴄʜɪɴɢ...", pick["title"])
                return pick, ""
        except Exception:
            pass

    # 2) Fallback: detected mood / language queries
    queries = _detect_mood_queries(base_title)
    for q in queries:
        try:
            from youtubesearchpython.__future__ import VideosSearch
            res = await asyncio.wait_for(VideosSearch(q, limit=12).next(), timeout=10)
            cands = []
            for item in (res.get("result") or []):
                vid = str(item.get("id") or "").strip()
                title = str(item.get("title") or q).strip()
                ds = _dur_to_sec(item.get("duration"))
                if not vid or vid in recent or _bad_related_title(title) or (ds > 0 and (ds < 45 or ds > 600)):
                    continue
                cands.append({
                    "vid": vid,
                    "title": title[:80],
                    "duration": item.get("duration") or "--:--",
                    "url": item.get("link") or f"https://www.youtube.com/watch?v={vid}",
                })
            if cands:
                pick = random.choice(cands[:6])
                if on_progress:
                    await on_progress(38, "ᴀᴛᴛᴀᴄʜɪɴɢ...", pick["title"])
                return pick, ""
        except Exception:
            pass

        try:
            def _multi(qq):
                import yt_dlp
                opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": True, "socket_timeout": 8}
                with yt_dlp.YoutubeDL(opts) as ydl:
                    return ydl.extract_info(f"ytsearch10:{qq}", download=False)

            info = await asyncio.wait_for(asyncio.to_thread(_multi, q), timeout=12)
            cands = []
            for e in (info.get("entries") or []):
                if not e:
                    continue
                vid = str(e.get("id") or "").strip()
                title = str(e.get("title") or q).strip()
                ds = float(e.get("duration") or 0)
                if not vid or vid in recent or _bad_related_title(title) or (ds > 0 and (ds < 45 or ds > 600)):
                    continue
                cands.append({
                    "vid": vid,
                    "title": title[:80],
                    "duration": kb.fmt_time(ds) if ds > 0 else "--:--",
                    "url": f"https://www.youtube.com/watch?v={vid}",
                })
            if cands:
                pick = random.choice(cands[:6])
                if on_progress:
                    await on_progress(38, "ᴀᴛᴛᴀᴄʜɪɴɢ...", pick["title"])
                return pick, ""
        except Exception:
            pass

    res = await search_yt(queries[0] if queries else random.choice(FALLBACK_AUTOPLAY_QUERIES))
    track = res[0] if isinstance(res, tuple) else res
    if track:
        if on_progress:
            await on_progress(38, "ᴀᴛᴛᴀᴄʜɪɴɢ...", track["title"])
        return track, ""
    return None, "Related track nahi mila."

async def _make_status_cb(wait, header: str):
    async def _prog(pct: int, label: str, title: str = ""):
        return
    return _prog


async def _play_yt_now_with_status(uid: int, aid: str, track: dict, chat_id: int, header: str = "", by_name: str = ""):
    uid = int(uid)
    gen = _AUTO_GEN.get(uid, 0)
    await _is_yt_autoplay(uid)
    await _is_stay_vc(uid)
    wait = await _send_search_sticker(chat_id)
    if _AUTO_GEN.get(uid, 0) != gen:
        await _delete_wait(wait)
        return False, "Cancelled"
    ok, m = await engine.play_yt_track(uid, track, aid=aid)
    if _AUTO_GEN.get(uid, 0) != gen:
        await _delete_wait(wait)
        return False, "Cancelled"
    await _delete_wait(wait)
    if not ok:
        yt_mgr.current.pop(uid, None)
        try:
            await bot.send_message(chat_id, f"✖ <b>ᴇʀʀᴏʀ:</b> <code>{_esc(m)}</code>", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return False, m
    _push_recent(_RECENT_YT, uid, track.get("vid", ""), limit=30)
    _LAST_YT_SEED[uid] = {"vid": str(track.get("vid") or ""), "title": str(track.get("title") or "")}
    yt_mgr.current[uid] = track
    await _present_yt_card(uid, track, chat_id=chat_id, edit_msg=None, by_name=by_name or track.get("by", ""))
    return True, f"Playing: {track['title']}"



# === ROBUST YT AUTOPLAY TRACKER ===
_ACTIVE_YT_TRACK = {}
_LAST_YT_CHAT = {}


def _is_end_ignored(aid: str) -> bool:
    try:
        ig = float(getattr(engine, "ignore_end_until", {}).get(aid, 0.0) or 0.0)
    except Exception:
        return False
    if ig <= 0:
        return False
    now_cmp = time.time() if ig > 1_000_000_000 else time.monotonic()
    return now_cmp < ig


def _is_aid_yt(uid: int, aid: str) -> bool:
    try:
        cv = str(getattr(engine, "current_vid", {}).get(aid, "") or "")
    except Exception:
        cv = ""
    if cv.startswith("yt:"):
        return True
    if cv.startswith(("v_", "voice:")):
        return False
    if getattr(engine, "current_vdoc", {}).get(aid):
        return False
    if getattr(engine, "current_yt_track", {}).get(aid):
        return True
    if yt_mgr.get_current(uid):
        return True
    return aid in _ACTIVE_YT_TRACK


async def _mark_yt_active(uid: int, track: dict, chat_id=None):
    await _is_yt_autoplay(uid)
    await _is_stay_vc(uid)
    uid = int(uid)
    if chat_id is not None:
        _LAST_YT_CHAT[uid] = int(chat_id)
    _LAST_ENDED_SIG.pop(uid, None)
    try:
        pdoc = await db.get_default_player(uid)
        aid = pdoc["_id"] if pdoc else None
    except Exception:
        aid = None
    if not aid:
        return
    t = dict(track or {})
    vid = str(t.get("vid") or "")
    title = str(t.get("title") or "")
    if vid or title:
        _LAST_YT_SEED[uid] = {"vid": vid, "title": title}
    dur = _dur_to_sec(t.get("duration"))
    if dur <= 0:
        try:
            dur = float(getattr(engine, "duration", {}).get(aid) or 0.0)
        except Exception:
            dur = 0.0
    now_m = time.monotonic()
    _ACTIVE_YT_TRACK[aid] = {
        "uid": uid,
        "vid": vid,
        "title": title,
        "dur": dur,
        "chat_id": int(chat_id or _LAST_YT_CHAT.get(uid) or uid),
        "gen": _AUTO_GEN.get(uid, 0),
        "mono_start": now_m,
        "last_poll": now_m,
        "active_sec": 0.0,
        "last_pos": 0.0,
        "stuck_ticks": 0,
        "stopped_ticks": 0,
        "prev_sig": f"yt:{vid}",
    }
    print(f"[AUTO] active YT aid={aid} uid={uid} vid={vid} dur={dur:.1f}s chat={_ACTIVE_YT_TRACK[aid]['chat_id']}")


async def _clear_yt_active(uid: int):
    uid = int(uid)
    for aid, rec in list(_ACTIVE_YT_TRACK.items()):
        if int(rec.get("uid", -1)) == uid:
            _ACTIVE_YT_TRACK.pop(aid, None)
    try:
        pdoc = await db.get_default_player(uid)
        if pdoc:
            _ACTIVE_YT_TRACK.pop(pdoc["_id"], None)
    except Exception:
        pass


async def _play_next_or_autoplay(uid: int, aid: str, prev_vid: str = "", chat_id: int = None, edit_msg=None, is_auto_event: bool = False):
    uid = int(uid)
    gen = _AUTO_GEN.get(uid, 0)
    rec = _ACTIVE_YT_TRACK.get(aid) or {}
    target_chat = int(chat_id or rec.get("chat_id") or _LAST_YT_CHAT.get(uid) or uid)

    was_yt = (
        str(prev_vid or "").startswith("yt:")
        or bool(rec)
        or (bool(yt_mgr.get_current(uid) or getattr(engine, "current_yt_track", {}).get(aid)) and not str(prev_vid or "").startswith(("v_", "voice:")))
    )
    yt_ap = await _is_yt_autoplay(uid)
    await _is_stay_vc(uid)
    print(f"[AUTO] next check uid={uid} aid={aid} prev={prev_vid!r} was_yt={was_yt} yt_ap={yt_ap} chat={target_chat}")

    nxt_yt = yt_mgr.pop_next(uid) if was_yt else None
    if nxt_yt:
        _ACTIVE_YT_TRACK.pop(aid, None)
        _stop_live(uid)
        return await _play_yt_now_with_status(uid, aid, nxt_yt, target_chat, header="", by_name=nxt_yt.get("by", ""))

    if was_yt and yt_ap:
        seed_t = yt_mgr.get_current(uid) or getattr(engine, "current_yt_track", {}).get(aid) or rec or _LAST_YT_SEED.get(uid) or {}
        base_title = str(seed_t.get("title") or "")
        raw_vid = str(seed_t.get("vid") or "")
        if not raw_vid and ":" in str(prev_vid or ""):
            raw_vid = str(prev_vid).split(":")[-1]
        base_vid = raw_vid.strip()

        _ACTIVE_YT_TRACK.pop(aid, None)
        _stop_live(uid)
        wait = await _send_search_sticker(target_chat)
        if wait is None and target_chat != uid:
            target_chat = uid
            wait = await _send_search_sticker(uid)

        track, s_err = await _search_fresh_yt(uid, base_title=base_title, base_vid=base_vid, on_progress=None)
        if _AUTO_GEN.get(uid, 0) != gen:
            await _delete_wait(wait)
            return False, "Cancelled"
        if track:
            track["mode"] = "audio"
            track["by"] = "AUTOPLAY"
            ok, m = await _play_yt_with_auto_ctx(uid, track, aid=aid, is_auto_event=is_auto_event)
            if _AUTO_GEN.get(uid, 0) != gen:
                await _delete_wait(wait)
                return False, "Cancelled"
            await _delete_wait(wait)
            if ok:
                _push_recent(_RECENT_YT, uid, track.get("vid", ""), limit=30)
                _LAST_YT_SEED[uid] = {"vid": str(track.get("vid") or ""), "title": str(track.get("title") or "")}
                yt_mgr.current[uid] = track
                await _present_yt_card(uid, track, chat_id=target_chat, edit_msg=None, by_name="AUTOPLAY")
                return True, f"Autoplay: {track['title']}"
            print(f"[AUTO] play err: {m}")
            try:
                await bot.send_message(target_chat, f"✖ <b>ᴇʀʀᴏʀ:</b> <code>{_esc(m)}</code>", parse_mode=ParseMode.HTML)
            except Exception:
                pass
            return False, m
        await _delete_wait(wait)
        print(f"[AUTO] search err: {s_err}")

    _ACTIVE_YT_TRACK.pop(aid, None)
    yt_mgr.current.pop(uid, None)
    await engine.stop_audio(uid, aid)
    _stop_live(uid)
    if edit_msg is not None and not is_auto_event and was_yt:
        cap, mk, _ = await _build_yt_view(uid, None)
        await _edit_existing_msg(edit_msg, cap, mk, photo_path=None)
    return False, "Stopped."


async def _handle_track_end(uid: int, aid: str, prev_vid: str = ""):
    uid = int(uid)
    if uid != int(OWNER_ID) and not db.is_allowed_cached(uid):
        return
    in_vc = bool(getattr(engine, "in_vc", {}).get(aid, False))
    if not in_vc and not _should_keep_vc_for_uid(uid, aid):
        print(f"[AUTO] ignore end after VC leave uid={uid} aid={aid}")
        _ACTIVE_YT_TRACK.pop(aid, None)
        yt_mgr.current.pop(uid, None)
        return
    lock = _AUTO_LOCKS.setdefault(uid, asyncio.Lock())
    if lock.locked():
        return
    rec = _ACTIVE_YT_TRACK.get(aid) or {}
    eff_prev = str(prev_vid or rec.get("prev_sig") or "")
    if rec and not eff_prev.startswith("yt:"):
        eff_prev = rec.get("prev_sig") or f"yt:{rec.get('vid') or ''}"
    sig = (aid, eff_prev, _AUTO_GEN.get(uid, 0), int(rec.get("mono_start", 0)))
    if _LAST_ENDED_SIG.get(uid) == sig:
        return
    async with lock:
        _LAST_ENDED_SIG[uid] = sig
        try:
            info = LIVE_MSG.get(uid)
            target_chat = int(
                (rec.get("chat_id") if rec else None)
                or (info["chat_id"] if info else None)
                or _LAST_YT_CHAT.get(uid)
                or uid
            )
            print(f"[AUTO] firing end uid={uid} aid={aid} prev={eff_prev!r} chat={target_chat}")
            await _play_next_or_autoplay(uid, aid, eff_prev, chat_id=target_chat, edit_msg=None, is_auto_event=True)
        except Exception as e:
            print(f"[AUTO] handle err {type(e).__name__}: {e}")


async def _track_end_watcher():
    print("[AUTO] _track_end_watcher started")
    tick = 0
    while True:
        await asyncio.sleep(1.5)
        tick += 1
        try:
            if tick % 7 == 0:
                try:
                    await _is_yt_autoplay(int(OWNER_ID))
                except Exception:
                    pass
                _install_stay_vc_guard()
            now_m = time.monotonic()

            for aid, is_pl in list(getattr(engine, "playing", {}).items()):
                if not is_pl or not getattr(engine, "in_vc", {}).get(aid, False):
                    continue
                uid = getattr(engine, "acc_owner", {}).get(aid)
                if not uid:
                    continue
                uid = int(uid)
                if not _is_aid_yt(uid, aid):
                    _ACTIVE_YT_TRACK.pop(aid, None)
                    continue
                ct = yt_mgr.get_current(uid) or getattr(engine, "current_yt_track", {}).get(aid) or {}
                vid = str(ct.get("vid") or "")
                dur = _dur_to_sec(ct.get("duration")) or float(getattr(engine, "duration", {}).get(aid) or 0.0)
                rec = _ACTIVE_YT_TRACK.get(aid)
                if not rec or (vid and rec.get("vid") and rec.get("vid") != vid):
                    info = LIVE_MSG.get(uid)
                    ch = (info["chat_id"] if info else None) or _LAST_YT_CHAT.get(uid) or uid
                    _ACTIVE_YT_TRACK[aid] = {
                        "uid": uid,
                        "vid": vid,
                        "title": str(ct.get("title") or ""),
                        "dur": dur,
                        "chat_id": int(ch),
                        "gen": _AUTO_GEN.get(uid, 0),
                        "mono_start": now_m,
                        "last_poll": now_m,
                        "active_sec": 0.0,
                        "last_pos": 0.0,
                        "stuck_ticks": 0,
                        "stopped_ticks": 0,
                        "left_vc_ticks": 0,
                        "prev_sig": f"yt:{vid}",
                    }
                    print(f"[AUTO] synced YT aid={aid} uid={uid} vid={vid} dur={dur:.1f}s")
                elif dur > 0 and rec.get("dur", 0) <= 0:
                    rec["dur"] = dur

            for aid, rec in list(_ACTIVE_YT_TRACK.items()):
                uid = int(rec["uid"])
                if uid != int(OWNER_ID) and not db.is_allowed_cached(uid):
                    _ACTIVE_YT_TRACK.pop(aid, None)
                    continue
                if rec.get("gen") != _AUTO_GEN.get(uid, 0):
                    _ACTIVE_YT_TRACK.pop(aid, None)
                    continue
                if _is_end_ignored(aid):
                    rec["last_poll"] = now_m
                    continue
                if getattr(engine, "is_paused", {}).get(aid):
                    rec["last_poll"] = now_m
                    continue

                is_pl = bool(getattr(engine, "playing", {}).get(aid))
                in_vc = bool(getattr(engine, "in_vc", {}).get(aid))
                dur = float(rec.get("dur") or getattr(engine, "duration", {}).get(aid) or 0.0)
                if dur > 0:
                    rec["dur"] = dur
                try:
                    pos = float(engine.get_position(aid) or 0.0)
                except Exception:
                    pos = 0.0

                elapsed_start = now_m - float(rec.get("mono_start") or now_m)

                # Agar assistant VC se nikal gaya to kabhi Searching/Autoplay mat chalao
                if not in_vc and elapsed_start >= 5.0:
                    rec["left_vc_ticks"] = int(rec.get("left_vc_ticks") or 0) + 1
                    if (not is_pl) or rec["left_vc_ticks"] >= 2:
                        print(f"[AUTO] cleared on VC leave aid={aid} uid={uid}")
                        _ACTIVE_YT_TRACK.pop(aid, None)
                        yt_mgr.current.pop(uid, None)
                    continue
                rec["left_vc_ticks"] = 0

                dt = max(0.0, min(10.0, now_m - float(rec.get("last_poll") or now_m)))
                rec["last_poll"] = now_m
                if is_pl:
                    rec["active_sec"] = float(rec.get("active_sec") or 0.0) + dt
                    rec["stopped_ticks"] = 0
                    if abs(pos - float(rec.get("last_pos") or 0.0)) < 0.05:
                        rec["stuck_ticks"] = int(rec.get("stuck_ticks") or 0) + 1
                    else:
                        rec["stuck_ticks"] = 0
                    rec["last_pos"] = pos
                else:
                    rec["stopped_ticks"] = int(rec.get("stopped_ticks") or 0) + 1

                ended = False
                reason = ""

                if (not is_pl) and in_vc and elapsed_start >= 6.0 and rec["active_sec"] >= 3.0 and rec["stopped_ticks"] >= 1:
                    if dur <= 0 or pos >= max(0.0, dur - 12.0) or rec["active_sec"] >= max(0.0, dur - 12.0):
                        ended, reason = True, "playing_flipped_false"
                    else:
                        print(f"[AUTO] mid-track stop ignored aid={aid} pos={pos:.1f}/{dur:.1f}")
                        _ACTIVE_YT_TRACK.pop(aid, None)
                        yt_mgr.current.pop(uid, None)
                        continue
                elif is_pl and in_vc and dur >= 3.0 and pos >= dur - 0.5:
                    ended, reason = True, f"pos_end({pos:.1f}/{dur:.1f})"
                elif is_pl and in_vc and dur >= 10.0 and pos >= dur - 10.0 and rec["stuck_ticks"] >= 2:
                    ended, reason = True, f"pos_stuck({pos:.1f}/{dur:.1f})"
                elif is_pl and in_vc and dur >= 5.0 and rec["active_sec"] >= dur + 1.5:
                    ended, reason = True, f"wall_end({rec['active_sec']:.1f}/{dur:.1f})"

                if not ended:
                    continue

                prev_vid = rec.get("prev_sig") or f"yt:{rec.get('vid') or ''}"
                if getattr(engine, "loop_mode", {}).get(aid):
                    ct = yt_mgr.get_current(uid) or getattr(engine, "current_yt_track", {}).get(aid)
                    if ct:
                        print(f"[AUTO] looping YT aid={aid} reason={reason}")
                        await engine.play_yt_track(uid, ct, aid=aid)
                        rec["mono_start"] = time.monotonic()
                        rec["last_poll"] = rec["mono_start"]
                        rec["active_sec"] = 0.0
                        rec["last_pos"] = 0.0
                        rec["stuck_ticks"] = 0
                        rec["stopped_ticks"] = 0
                        rec["left_vc_ticks"] = 0
                    continue

                print(f"[AUTO] detected end aid={aid} uid={uid} reason={reason}")
                if aid in getattr(engine, "playing", {}):
                    engine.playing[aid] = False
                if aid in getattr(engine, "is_paused", {}):
                    engine.is_paused[aid] = False
                asyncio.create_task(_handle_track_end(uid, aid, prev_vid))
        except asyncio.CancelledError:
            break
        except Exception as e:
            print(f"[AUTO] watcher err {type(e).__name__}: {e}")

async def _start_yt_track(uid: int, query: str, mode: str = "audio", chat_id: int = None, by_name: str = ""):
    _ok_vc, _vc_cid, _vc_err = await _require_user_in_vc(uid, hint_chat_id=chat_id)
    if not _ok_vc:
        await bot.send_message(chat_id, _fmt_vc_html(_vc_err), parse_mode=ParseMode.HTML)
        return
    await _sync_target_group(uid, _vc_cid)
    uid = int(uid)
    await _is_yt_autoplay(uid)
    await _is_stay_vc(uid)
    wait = await _send_search_sticker(chat_id)
    res = await search_yt(query)
    track, s_err = res if isinstance(res, tuple) else (res, "Not found")

    if not track:
        await _delete_wait(wait)
        await bot.send_message(
            chat_id,
            f"✖ <b>ɢᴀᴀɴᴀ ɴᴀʜɪ ᴍɪʟᴀ</b>\n<code>{_esc(s_err)}</code>",
            reply_markup=kb.yt_kb(False, autoplay_on=(await _is_yt_autoplay(uid)), stay_vc_on=(await _is_stay_vc(uid))),
            parse_mode=ParseMode.HTML,
        )
        return

    track["mode"] = mode
    track["by"] = by_name or await _get_user_name(uid, "Sarkar")

    pdoc = await db.get_default_player(uid)
    aid = pdoc["_id"] if pdoc else None
    is_busy = bool(aid and engine.playing.get(aid))
    if not is_busy:
        _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
        yt_mgr.current[uid] = track
        first, qpos = True, 0
    else:
        q = yt_mgr.queues.setdefault(uid, [])
        q.append(track)
        first, qpos = False, len(q)

    if not first:
        await _delete_wait(wait)
        q = yt_mgr.get_queue(uid)
        cap = (
            f"📋 <b>ǫᴜᴇᴜᴇᴅ #{qpos}</b>\n\n"
            f"<blockquote>♪ <b>{_esc(track['title'])}</b>\n"
            f"▸ <b>ᴅᴜʀᴀᴛɪᴏɴ:</b> <code>{_esc(track.get('duration', '--:--'))}</code>\n"
            f"▸ <i>ᴘᴇʜʟᴀ ᴛʀᴀᴄᴋ ᴋʜᴀᴛᴀᴍ ʜᴏɴᴇ ᴘᴀʀ ᴀᴜᴛᴏ-ᴘʟᴀʏ ʜᴏɢᴀ.</i></blockquote>"
        )
        await bot.send_message(
            chat_id,
            kb.small_caps_html(cap),
            reply_markup=kb.yt_queue_kb(
                True, bool(q), queue=q,
                autoplay_on=(await _is_yt_autoplay(uid)),
                stay_vc_on=(await _is_stay_vc(uid)),
            ),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return

    gen = _AUTO_GEN.get(uid, 0)
    ok, m = await engine.play_yt_track(uid, track)
    if _AUTO_GEN.get(uid, 0) != gen:
        await _delete_wait(wait)
        return
    await _delete_wait(wait)
    if not ok:
        yt_mgr.current.pop(uid, None)
        await bot.send_message(
            chat_id,
            f"✖ <b>ᴇʀʀᴏʀ:</b> <code>{_esc(m)}</code>",
            reply_markup=kb.yt_kb(False, autoplay_on=(await _is_yt_autoplay(uid)), stay_vc_on=(await _is_stay_vc(uid))),
            parse_mode=ParseMode.HTML,
        )
        return
    _push_recent(_RECENT_YT, uid, track.get("vid", ""), limit=30)
    _LAST_YT_SEED[uid] = {"vid": str(track.get("vid") or ""), "title": str(track.get("title") or "")}
    await _present_yt_card(uid, track, chat_id=chat_id, edit_msg=None, by_name=track["by"])


# === ULTRA-FAST /START CACHE ===
_WELCOME_IMG_CACHE = {}
_WELCOME_FID_CACHE = {}


async def _fast_welcome_media(uid: int, fn: str):
    key = (int(uid), str(fn or "User")[:24])
    fid = _WELCOME_FID_CACHE.get(key)
    if fid:
        return fid, True
    path = _WELCOME_IMG_CACHE.get(key)
    if path and os.path.isfile(path):
        return path, False
    path = await _make_welcome_thumb(uid, fn)
    if path:
        _WELCOME_IMG_CACHE[key] = path
    return path, False


async def _send_start_fast(chat_id: int, uid: int, fn: str, is_owner: bool):
    s, cap, media_info = await asyncio.gather(
        db.get_settings(uid),
        _welcome_caption(uid, fn),
        _fast_welcome_media(uid, fn),
    )
    media, is_fid = media_info
    mk = kb.main_kb(s, is_owner=is_owner)
    if media:
        sent = await bot.send_photo(
            chat_id,
            media,
            caption=cap,
            reply_markup=mk,
            parse_mode=ParseMode.HTML,
        )
        if not is_fid and getattr(sent, "photo", None) and getattr(sent.photo, "file_id", None):
            _WELCOME_FID_CACHE[(int(uid), str(fn or "User")[:24])] = sent.photo.file_id
        return sent
    return await bot.send_message(
        chat_id,
        cap,
        reply_markup=mk,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def _render_main(cb, uid: int):
    _stop_live(uid)
    fn = cb.from_user.first_name or "User"
    s, cap, media_info = await asyncio.gather(
        db.get_settings(uid),
        _welcome_caption(uid, fn),
        _fast_welcome_media(uid, fn),
    )
    media, is_fid = media_info
    mk = kb.main_kb(s, is_owner=(uid == int(OWNER_ID)))
    if is_fid:
        try:
            await cb.message.delete()
        except Exception:
            pass
        await bot.send_photo(cb.message.chat.id, media, caption=cap, reply_markup=mk, parse_mode=ParseMode.HTML)
        return
    await _edit_card_cb(cb, cap, mk, photo_path=media, replace_photo=True)


async def _render_voices(cb, uid: int):
    _stop_live(uid)
    u = _ui(uid)
    voices = await db.list_voices(uid)
    mode = "ᴅᴇʟᴇᴛᴇ ᴍᴏᴅᴇ ᴏɴ — ᴊɪꜱ ᴄʟɪᴘ ᴘᴀʀ ᴛᴀᴘ ᴋᴀʀᴏɢᴇ ᴅᴇʟᴇᴛᴇ ʜᴏ ᴊᴀʏᴇɢɪ." if u["del_mode"] else "ᴄʟɪᴘ ᴘᴀʀ ᴛᴀᴘ ᴋᴀʀᴏ — ᴘʟᴀʏᴇʀ ᴄᴀʀᴅ ᴋʜᴜʟᴇɢᴀ."
    txt = f"▶ <b>ᴘʟᴀʏ ᴠᴏɪᴄᴇ</b> (<code>{len(voices)}</code> saved)\n<blockquote>{mode}</blockquote>"
    await _edit_card_cb(cb, txt, kb.voices_kb(voices, u["page"], 12, u["del_mode"]))


async def _render_add_account(cb):
    txt = (
        "＋ <b>ᴀᴄᴄᴏᴜɴᴛ ᴀᴅᴅ ᴋᴀʀᴏ</b>\n\n"
        "<blockquote>• <b>VC Joiner Account (Alt):</b> Aapka doosra account jo silently VC join karega aur audio bajayega.\n\n"
        "• <b>Mera Main Account (Track):</b> Aapka main account jisse aap VC mein baithte ho — sirf join/leave detect karega.</blockquote>"
    )
    await _edit_card_cb(cb, txt, kb.add_account_kb())


async def _render_admins(cb):
    admins = await db.list_admins()
    txt = f"👑 <b>ᴀᴅᴍɪɴꜱ</b> (<code>{len(admins)}</code>)\n<blockquote>Yahan add kiye gaye users ko bilkul alag private panel milta hai (aapka data unhe nahi dikhta).</blockquote>"
    await _edit_card_cb(cb, txt, kb.admins_kb(admins))


async def _safe_del(msg):
    try:
        await msg.delete()
    except Exception:
        pass


@bot.on_message(ALLOWED_DM & filters.command(["start", "panel", "menu"]))
async def cmd_start(_, msg):
    uid = msg.from_user.id
    fn = msg.from_user.first_name or "User"
    is_owner = (uid == int(OWNER_ID))
    asyncio.create_task(_safe_del(msg))
    STATE.pop(uid, None)
    _stop_live(uid)
    await _send_start_fast(msg.chat.id, uid, fn, is_owner)

@bot.on_message(ALLOWED_DM & filters.command(["play", "vplay"]))
async def cmd_yt_play(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    by = msg.from_user.first_name or "User"
    mode = "video" if (msg.command and msg.command[0].lower() == "vplay") else "audio"
    parts = (msg.text or "").split(None, 1)
    query = parts[1].strip() if len(parts) >= 2 else ""
    await _safe_del(msg)
    if not query:
        await bot.send_message(chat_id, f"Usage: <code>/{mode} &lt;song name or link&gt;</code>", parse_mode=ParseMode.HTML)
        return
    await _start_yt_track(uid, query, mode=mode, chat_id=chat_id, by_name=by)


@bot.on_message(ALLOWED_DM & filters.command(["pause"]))
async def cmd_pause(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    pdoc = await db.get_default_player(uid)
    if not pdoc:
        await bot.send_message(chat_id, "Pehle VC Joiner Account add karo.")
        return
    _, m = await engine.pause_audio(uid, pdoc["_id"])
    await _refresh_live_once(uid)
    await bot.send_message(chat_id, f"<blockquote>⏸ <b>{_esc(m)}</b></blockquote>", parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command(["resume"]))
async def cmd_resume(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    pdoc = await db.get_default_player(uid)
    if not pdoc:
        await bot.send_message(chat_id, "Pehle VC Joiner Account add karo.")
        return
    ok, m = await engine.resume_audio(uid, pdoc["_id"])
    await _refresh_live_once(uid)
    if ok and uid in LIVE_MSG:
        info = LIVE_MSG[uid]
        LIVE_TASKS[uid] = asyncio.create_task(_live_loop(uid, info["chat_id"], info["msg_id"]))
    await bot.send_message(chat_id, f"<blockquote>▶ <b>{_esc(m)}</b></blockquote>", parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command(["skip", "next"]))
async def cmd_yt_skip(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    pdoc = await db.get_default_player(uid)
    if not pdoc:
        await bot.send_message(chat_id, "Pehle VC Joiner Account add karo.")
        return
    prev = engine.current_vid.get(pdoc["_id"], "")
    ok, m = await _play_next_or_autoplay(uid, pdoc["_id"], prev, chat_id=chat_id)
    if not ok:
        await bot.send_message(chat_id, f"<blockquote>⏭ <b>{_esc(m)}</b></blockquote>", parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command(["stop", "end"]))
async def cmd_stop(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
    yt_mgr.clear(uid)
    _stop_live(uid)
    pdoc = await db.get_default_player(uid)
    if pdoc:
        _, m = await engine.stop_audio(uid, pdoc["_id"])
    else:
        m = "VC Joiner Account nahi hai."
    await bot.send_message(chat_id, f"<blockquote>✕ <b>{_esc(m)}</b></blockquote>", parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command(["loop"]))
async def cmd_loop(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    pdoc = await db.get_default_player(uid)
    if not pdoc:
        await bot.send_message(chat_id, "Pehle VC Joiner Account add karo.")
        return
    on = engine.toggle_loop(uid, pdoc["_id"])
    await _refresh_live_once(uid)
    await bot.send_message(chat_id, f"<blockquote>↻ <b>Loop:</b> <code>{'ON' if on else 'OFF'}</code></blockquote>", parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command(["autoplay"]))
async def cmd_autoplay(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    s = await db.get_settings(uid)
    nxt = not s.get("autoplay", False)
    await _set_yt_autoplay(uid, nxt)
    if uid in LIVE_MSG:
        LIVE_MSG[uid]["cap_sig"] = ""
        LIVE_MSG[uid]["bar_sig"] = None
    await _refresh_live_once(uid)
    await bot.send_message(chat_id, f"<blockquote>✨ <b>Autoplay:</b> <code>{'ON' if nxt else 'OFF'}</code></blockquote>", parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command(["replay"]))
async def cmd_replay(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    pdoc = await db.get_default_player(uid)
    if not pdoc:
        return
    aid = pdoc["_id"]
    if str(engine.current_vid.get(aid, "")).startswith("yt:"):
        ok, m = await engine.replay_yt(uid, aid)
        if ok and yt_mgr.get_current(uid):
            await _present_yt_card(uid, yt_mgr.get_current(uid), chat_id=chat_id)
            return
    elif engine.current_vdoc.get(aid):
        ok, m = await engine.play_voice(uid, engine.current_vdoc[aid], aid=aid, start_sec=0.0)
        if ok:
            await _present_voice_card(uid, engine.current_vdoc[aid], chat_id=chat_id)
            return
    else:
        m = "Koi active track nahi hai."
    await bot.send_message(chat_id, f"<blockquote>⇄ <b>{_esc(m)}</b></blockquote>", parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command(["seek"]))
async def cmd_seek(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    parts = (msg.text or "").split(None, 1)
    await _safe_del(msg)
    if len(parts) < 2:
        await bot.send_message(chat_id, "Usage: <code>/seek 20</code> or <code>/seek -20</code>", parse_mode=ParseMode.HTML)
        return
    try:
        delta = float(parts[1].strip())
    except ValueError:
        await bot.send_message(chat_id, "Valid seconds likho (jaise <code>20</code> ya <code>-20</code>).", parse_mode=ParseMode.HTML)
        return
    pdoc = await db.get_default_player(uid)
    if not pdoc:
        return
    aid = pdoc["_id"]
    if str(engine.current_vid.get(aid, "")).startswith("yt:"):
        _, m = await engine.seek_yt(uid, aid, delta)
    elif engine.current_vdoc.get(aid):
        _, m = await engine.seek_voice(uid, aid, delta, voice_doc=engine.current_vdoc[aid])
    else:
        m = "Abhi kuch play nahi ho raha."
    await _refresh_live_once(uid)
    await bot.send_message(chat_id, f"<blockquote>▸ <b>{_esc(m)}</b></blockquote>", parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command(["queue"]))
async def cmd_queue(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    cur = yt_mgr.get_current(uid)
    q = yt_mgr.get_queue(uid)
    lines = [f"<b>Now:</b> {_esc(cur['title'])} (<code>{_esc(cur['duration'])}</code>)" if cur else "<b>Now:</b> None"]
    for i, t in enumerate(q[:12], 1):
        lines.append(f"{i}. {_esc(t['title'])} (<code>{_esc(t['duration'])}</code>)")
    await bot.send_message(chat_id, "📋 <b>ǫᴜᴇᴜᴇ</b>\n<blockquote>" + "\n".join(lines) + "</blockquote>", reply_markup=kb.yt_queue_kb(bool(cur), bool(q), queue=q, autoplay_on=(await _is_yt_autoplay(uid)), stay_vc_on=(await _is_stay_vc(uid))), parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command(["follow"]))
async def cmd_follow(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    pdoc = await db.get_default_player(uid)
    if not pdoc:
        await bot.send_message(chat_id, "Pehle VC Joiner Account add karo.")
        return
    cid, title = await engine.find_user_vc(uid, force_dialogs=True)
    if not cid:
        await bot.send_message(chat_id, "Aap kisi group ki VC mein nahi mile.")
        return
    ok, m = await engine.join_vc_silent(uid, pdoc["_id"], cid)
    if ok:
        await db.update_settings(uid, active_group=cid)
        await bot.send_message(chat_id, f"<blockquote><code>{_esc(pdoc['label'])}</code> silently <b>{_esc(title)}</b> ki VC mein aa gaya.</blockquote>", reply_markup=kb.quick_vc_kb(), parse_mode=ParseMode.HTML)
    else:
        await bot.send_message(chat_id, _esc(m))


@bot.on_message(ALLOWED_DM & filters.command(["leave"]))
async def cmd_leave(_, msg):
    uid, chat_id = msg.from_user.id, msg.chat.id
    await _safe_del(msg)
    pdoc = await db.get_default_player(uid)
    if pdoc:
        _, m = await engine.leave_vc(pdoc["_id"], manual=True)
    else:
        m = "Koi VC Joiner Account nahi hai."
    await bot.send_message(chat_id, f"<blockquote>✖ <b>{_esc(m)}</b></blockquote>", parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & filters.command("cancel"))
async def cmd_cancel(_, msg):
    uid = msg.from_user.id
    _stop_live(uid)
    STATE.pop(uid, None)
    s = await db.get_settings(uid)
    await bot.send_message(msg.chat.id, "Cancel ho gaya.", reply_markup=kb.main_kb(s, is_owner=(uid == int(OWNER_ID))))


@bot.on_callback_query()
async def on_cb(_, cb):
    if not cb.from_user or not db.is_allowed_cached(cb.from_user.id):
        return
    uid = cb.from_user.id
    is_owner = (uid == int(OWNER_ID))
    data = cb.data or ""
    if not await _guard_play_cb(cb, uid, data):
        return
    if data == "noop":
        await cb.answer()
        return

    if data == "nav:main":
        STATE.pop(uid, None)
        _ui(uid)["del_mode"] = False
        await _render_main(cb, uid)
    elif data == "nav:voices":
        STATE.pop(uid, None)
        await _render_voices(cb, uid)
    elif data == "set:autoplay":
        s = await db.get_settings(uid)
        nxt = not s.get("autoplay", False)
        await db.update_settings(uid, autoplay=nxt)
        await _toast(cb, f"Autoplay: {'ON' if nxt else 'OFF'}")
        await _render_main(cb, uid)
    elif data == "nav:yt":
        _stop_live(uid)
        STATE[uid] = {"step": "yt_query"}
        cur = yt_mgr.get_current(uid)
        if cur:
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message)
        else:
            cap, mk, _ = await _build_yt_view(uid, None)
            await _edit_card_cb(cb, cap, mk)
    elif data == "nav:add_v":
        _stop_live(uid)
        if not await db.get_storage_log_channel(uid):
            await _toast(cb, "Pehle Log Channel set karo!")
            return
        STATE[uid] = {"step": "add_voice_file"}
        await _edit_card_cb(cb, "<blockquote>Koi bhi voice, comedy clip ya music file bhejo.</blockquote>", kb.cancel_kb("nav:voices"))
    elif data == "nav:add_acc":
        _stop_live(uid)
        STATE.pop(uid, None)
        await _render_add_account(cb)
    elif data == "nav:acc":
        _stop_live(uid)
        STATE.pop(uid, None)
        accs = await db.list_accounts(uid)
        await _edit_card_cb(cb, f"⚙ <b>ᴍʏ ᴀᴄᴄᴏᴜɴᴛꜱ</b> (<code>{len(accs)}</code>)\n<blockquote><code>[VC*]</code> = Active Joiner | <code>[Main]</code> = Tracker</blockquote>", kb.accounts_kb(accs))

    # --- Owner-only Admins ---
    elif data == "nav:admins" and is_owner:
        _stop_live(uid)
        STATE.pop(uid, None)
        await _render_admins(cb)
    elif data == "adm:add" and is_owner:
        STATE[uid] = {"step": "add_admin"}
        await _edit_card_cb(cb, "<blockquote>Jise admin dena hai uska Telegram numeric <b>User ID</b> bhejo (ya message forward karo).</blockquote>", kb.cancel_kb("nav:admins"))
    elif data.startswith("adm:del:") and is_owner:
        tid = int(data.split(":")[2])
        if await db.remove_admin(tid):
            await engine.stop_user_accounts(tid)
            STATE.pop(tid, None)
            _stop_live(tid)
            await _toast(cb, "Admin hata diya gaya!")
        await _render_admins(cb)

    # --- Voices List ---
    elif data == "v:delmode":
        _ui(uid)["del_mode"] = not _ui(uid)["del_mode"]
        await _render_voices(cb, uid)
    elif data.startswith("v:pg:"):
        _ui(uid)["page"] = int(data.split(":")[2])
        await _render_voices(cb, uid)
    elif data.startswith("v:del:"):
        await db.delete_voice(uid, data.split(":")[2])
        await _toast(cb, "Deleted!")
        await _render_voices(cb, uid)
    elif data.startswith("v:open:"):
        v = await db.get_voice(uid, data.split(":")[2])
        if not v:
            await _toast(cb, "Clip nahi mili.")
            return
        await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, by_name=cb.from_user.first_name or "Sarkar")

    # --- Voice Player Controls (51105.jpg layout) ---
    elif data.startswith("p:bar:"):
        v = await db.get_voice(uid, data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        if v:
            snap = await engine.get_player_snapshot(uid, pdoc["_id"] if pdoc else None, v)
            await _toast(cb, f"{kb.fmt_time(snap['pos'])} / {kb.fmt_time(snap['dur'])} ({int(snap['pos'])}s / {int(snap['dur'])}s)")
    elif data.startswith("p:play:"):
        vid = data.split(":")[2]
        v = await db.get_voice(uid, vid)
        if not v:
            await _toast(cb, "Clip nahi mili.")
            return
        pdoc = await db.get_default_player(uid)
        aid = pdoc["_id"] if pdoc else None
        if aid and engine.current_vid.get(aid) == vid and engine.playing.get(aid) and engine.is_paused.get(aid):
            ok, m = await engine.resume_audio(uid, aid)
        else:
            _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
            yt_mgr.current.pop(int(uid), None)
            ok, m = await engine.play_voice(uid, v, start_sec=0.0)
        await _toast(cb, m.splitlines()[0])
        await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False, status_tag="" if ok else "ERROR")
    elif data.startswith("p:pause:"):
        v = await db.get_voice(uid, data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await _toast(cb, "Pehle VC Joiner Account add karo.")
            return
        _, m = await engine.pause_audio(uid, pdoc["_id"])
        await _toast(cb, m)
        if v:
            await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data.startswith("p:replay:"):
        v = await db.get_voice(uid, data.split(":")[2])
        if v:
            _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
            yt_mgr.current.pop(int(uid), None)
            ok, m = await engine.play_voice(uid, v, start_sec=0.0)
            await _toast(cb, "Replaying..." if ok else m.splitlines()[0])
            await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data.startswith("p:skip:"):
        vid = data.split(":")[2]
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await _toast(cb, "Pehle VC Joiner Account add karo.")
            return
        _, m = await _play_next_or_autoplay(uid, pdoc["_id"], vid, chat_id=cb.message.chat.id, edit_msg=cb.message)
        await _toast(cb, m)
    elif data.startswith("p:loop:"):
        v = await db.get_voice(uid, data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        if pdoc:
            on = engine.toggle_loop(uid, pdoc["_id"])
            await _toast(cb, f"Loop: {'ON' if on else 'OFF'}")
        if v:
            cap, mk, _ = await _build_voice_view(uid, v)
            await _update_markup_keep_media(cb.message, mk, caption=cap)
            if uid in LIVE_MSG and LIVE_MSG[uid]["msg_id"] == cb.message.id:
                LIVE_MSG[uid]["cap_sig"] = cap
                LIVE_MSG[uid]["bar_sig"] = None
    elif data.startswith("p:autoplay:"):
        parts = data.split(":")
        v = await db.get_voice(uid, parts[2]) if len(parts) > 2 else None
        if v:
            cap, mk, _ = await _build_voice_view(uid, v)
            if "_update_markup_keep_media" in globals():
                await _update_markup_keep_media(cb.message, mk, caption=cap)
            else:
                try:
                    await bot.edit_message_reply_markup(cb.message.chat.id, cb.message.id, reply_markup=mk)
                except Exception:
                    pass
        await _toast(cb, "Saved voice par autoplay band hai.")
    elif data.startswith("p:stop:"):
        _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
        await _clear_yt_active(uid)
        v = await db.get_voice(uid, data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        m = (await engine.stop_audio(uid, pdoc["_id"]))[1] if pdoc else "VC Joiner Account nahi hai."
        _stop_live(uid)
        await _toast(cb, m)
        if v:
            await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False, start_ticker=False, status_tag="STOPPED")

    # --- YT Player Controls (51105.jpg layout) ---
    elif data == "yt:bar":
        pdoc = await db.get_default_player(uid)
        pos = engine.get_position(pdoc["_id"]) if pdoc else 0.0
        dur = float(engine.duration.get(pdoc["_id"]) or 0.0) if pdoc else 0.0
        await _toast(cb, f"{kb.fmt_time(pos)} / {kb.fmt_time(dur)} ({int(pos)}s / {int(dur)}s)")
    elif data == "yt:pause":
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await _toast(cb, "VC Joiner Account nahi hai.")
            return
        _, m = await engine.pause_audio(uid, pdoc["_id"])
        await _toast(cb, m)
        await _refresh_live_once(uid)
    elif data == "yt:play":
        pdoc = await db.get_default_player(uid)
        cur = yt_mgr.get_current(uid)
        if not pdoc or not cur:
            await _toast(cb, "Pehle /play se gaana chalao.")
            return
        aid = pdoc["_id"]
        if engine.is_paused.get(aid):
            ok, m = await engine.resume_audio(uid, aid)
        elif engine.playing.get(aid) and str(engine.current_vid.get(aid, "")).startswith("yt:"):
            ok, m = True, "Already playing!"
        else:
            ok, m = await engine.play_yt_track(uid, cur, aid=aid)
        await _toast(cb, m)
        if ok:
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data == "yt:replay":
        pdoc = await db.get_default_player(uid)
        cur = yt_mgr.get_current(uid)
        if pdoc and cur:
            ok, m = await engine.replay_yt(uid, pdoc["_id"])
            await _toast(cb, "Replaying from 0:00" if ok else m)
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data.startswith("yt:seek:"):
        delta = int(data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        cur = yt_mgr.get_current(uid)
        if pdoc and cur:
            ok, m = await engine.seek_yt(uid, pdoc["_id"], delta)
            await _toast(cb, m)
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data == "yt:loop":
        pdoc = await db.get_default_player(uid)
        if pdoc:
            on = engine.toggle_loop(uid, pdoc["_id"])
            await _toast(cb, f"Loop: {'ON' if on else 'OFF'}")
        cur = yt_mgr.get_current(uid)
        if cur:
            cap, mk, _ = await _build_yt_view(uid, cur)
            await _update_markup_keep_media(cb.message, mk, caption=cap)
            if uid in LIVE_MSG and LIVE_MSG[uid]["msg_id"] == cb.message.id:
                LIVE_MSG[uid]["cap_sig"] = cap
                LIVE_MSG[uid]["bar_sig"] = None
    elif data == "yt:stay":
        nxt = not (await _is_stay_vc(uid))
        await _set_stay_vc(uid, nxt)
        print(f"[STAY_VC] button tap uid={uid} -> {nxt}")
        await _toast(cb, "Stay VC: ON — VC leave par bhi play rahega" if nxt else "Stay VC: OFF — VC leave par band hoga")
        cur = yt_mgr.get_current(uid)
        q = yt_mgr.get_queue(uid)
        msg_txt = (cb.message.text or cb.message.caption or "").lower()
        is_q_msg = ("ǫᴜᴇᴜᴇ" in msg_txt) or ("queue" in msg_txt)
        if not is_q_msg and getattr(cb.message, "reply_markup", None):
            for row in (cb.message.reply_markup.inline_keyboard or []):
                for btn_obj in row:
                    cd = str(getattr(btn_obj, "callback_data", "") or "")
                    if cd in ("yt:clear_q", "yt:back_player") or cd.startswith("yt:qplay:"):
                        is_q_msg = True
                        break
                if is_q_msg:
                    break
        if is_q_msg:
            await _update_markup_keep_media(
                cb.message,
                kb.yt_queue_kb(bool(cur), bool(q), queue=q, autoplay_on=(await _is_yt_autoplay(uid)), stay_vc_on=nxt),
            )
        elif cur:
            cap, mk, _ = await _build_yt_view(uid, cur)
            await _update_markup_keep_media(cb.message, mk, caption=cap)
            if uid in LIVE_MSG and LIVE_MSG[uid]["msg_id"] == cb.message.id:
                LIVE_MSG[uid]["cap_sig"] = cap
                LIVE_MSG[uid]["bar_sig"] = None
        else:
            cap, mk, _ = await _build_yt_view(uid, None)
            await _edit_card_cb(cb, cap, mk)
    elif data == "yt:autoplay":
        nxt = not (await _is_yt_autoplay(uid))
        await _set_yt_autoplay(uid, nxt)
        await _toast(cb, f"YT Autoplay: {'ON' if nxt else 'OFF'}")
        cur = yt_mgr.get_current(uid)
        q = yt_mgr.get_queue(uid)

        msg_txt = (cb.message.text or cb.message.caption or "").lower()
        is_q_msg = ("ǫᴜᴇᴜᴇ" in msg_txt) or ("queue" in msg_txt)
        if not is_q_msg and getattr(cb.message, "reply_markup", None):
            for row in (cb.message.reply_markup.inline_keyboard or []):
                for btn_obj in row:
                    cd = str(getattr(btn_obj, "callback_data", "") or "")
                    if cd in ("yt:clear_q", "yt:back_player") or cd.startswith("yt:qplay:"):
                        is_q_msg = True
                        break
                if is_q_msg:
                    break

        if is_q_msg:
            await _update_markup_keep_media(
                cb.message,
                kb.yt_queue_kb(bool(cur), bool(q), queue=q, autoplay_on=nxt, stay_vc_on=(await _is_stay_vc(uid))),
            )
        elif cur:
            cap, mk, _ = await _build_yt_view(uid, cur)
            await _update_markup_keep_media(cb.message, mk, caption=cap)
            if uid in LIVE_MSG and LIVE_MSG[uid]["msg_id"] == cb.message.id:
                LIVE_MSG[uid]["cap_sig"] = cap
                LIVE_MSG[uid]["bar_sig"] = None
        else:
            cap, mk, _ = await _build_yt_view(uid, None)
            await _edit_card_cb(cb, cap, mk)

        if not nxt:
            _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
        else:
            pdoc = await db.get_default_player(uid)
            aid = pdoc["_id"] if pdoc else None
            seed = _LAST_YT_SEED.get(int(uid)) or cur or {}
            if aid and not engine.playing.get(aid) and (q or seed.get("vid") or seed.get("title")):
                _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
                prev_vid = f"yt:{seed.get('vid', '')}"
                asyncio.create_task(
                    _play_next_or_autoplay(
                        uid, aid, prev_vid,
                        chat_id=cb.message.chat.id,
                        edit_msg=None,
                        is_auto_event=True,
                    )
                )
    elif data == "yt:skip":
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await _toast(cb, "VC Joiner Account nahi hai.")
            return
        prev = engine.current_vid.get(pdoc["_id"], "")
        _, m = await _play_next_or_autoplay(uid, pdoc["_id"], prev, chat_id=cb.message.chat.id, edit_msg=cb.message)
        await _toast(cb, m)
    elif data == "yt:stop":
        _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
        await _clear_yt_active(uid)
        pdoc = await db.get_default_player(uid)
        yt_mgr.clear(uid)
        _stop_live(uid)
        if pdoc:
            await engine.stop_audio(uid, pdoc["_id"])
        await _toast(cb, "Stopped & queue cleared.")
        cap, mk, _ = await _build_yt_view(uid, None)
        await _edit_card_cb(cb, cap, mk)
    elif data == "yt:clear_q":
        yt_mgr.queues.pop(int(uid), None)
        await _toast(cb, "Queue cleared!")
        cur = yt_mgr.get_current(uid)
        now_txt = f"Now: {_esc(cur['title'])}" if cur else "Now: None"
        await _edit_card_cb(cb, f"📋 <b>ǫᴜᴇᴜᴇ</b>\n<blockquote>{now_txt}\nQueue khali hai.</blockquote>", kb.yt_queue_kb(bool(cur), False, autoplay_on=(await _is_yt_autoplay(uid)), stay_vc_on=(await _is_stay_vc(uid))))
    elif data == "yt:back_player":
        cur = yt_mgr.get_current(uid)
        if cur:
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message)
        else:
            cap, mk, _ = await _build_yt_view(uid, None)
            await _edit_card_cb(cb, cap, mk)
    elif data.startswith("yt:qplay:"):
        idx = int(data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        q = yt_mgr.queues.get(int(uid)) or []
        if not pdoc or idx < 0 or idx >= len(q):
            await _toast(cb, "Track nahi mila.")
            return
        _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
        pick = q.pop(idx)
        _stop_live(uid)
        await _toast(cb, f"Playing: {pick['title'][:30]}")
        await _play_yt_now_with_status(uid, pdoc["_id"], pick, cb.message.chat.id, header="ǫᴜᴇᴜᴇ ᴘʟᴀʏ", by_name=pick.get("by", ""))
    elif data == "yt:queue":
        _stop_live(uid)
        cur = yt_mgr.get_current(uid)
        q = yt_mgr.get_queue(uid)
        lines = [f"<b>Now:</b> {_esc(cur['title'])} (<code>{_esc(cur['duration'])}</code>)" if cur else "<b>Now:</b> None"]
        for i, t in enumerate(q[:12], 1):
            lines.append(f"{i}. {_esc(t['title'])} (<code>{_esc(t['duration'])}</code>)")
        await _edit_card_cb(cb, "📋 <b>ǫᴜᴇᴜᴇ</b>\n<blockquote>" + "\n".join(lines) + "</blockquote>", kb.yt_queue_kb(bool(cur), bool(q), queue=q, autoplay_on=(await _is_yt_autoplay(uid)), stay_vc_on=(await _is_stay_vc(uid))))

    # --- Accounts & Settings ---
    elif data in ("acc:add_pl", "acc:add_tr"):
        role = "player" if data == "acc:add_pl" else "tracker"
        p_txt = (
            "<blockquote><b>VC Joiner Account (Alt)</b> ka String Session paste karo. Paste karte hi delete ho jayega.</blockquote>"
            if role == "player"
            else "<blockquote><b>Mera Main Account (Track)</b> ka String Session paste karo. Paste karte hi delete ho jayega.</blockquote>"
        )
        STATE[uid] = {"step": "acc_str", "role": role}
        await _edit_card_cb(cb, p_txt, kb.cancel_kb("nav:add_acc"))
    elif data.startswith("acc:v:"):
        acc = await db.get_account(uid, data.split(":")[2])
        if not acc:
            await _toast(cb, "Account nahi mila.")
            return
        online = acc["_id"] in engine.clients
        in_vc = engine.in_vc.get(acc["_id"], False)
        role_txt = "VC Joiner (Alt)" if acc["role"] == "player" else "Main Tracker"
        await _edit_card_cb(cb, f"⚙ <b>{_esc(acc['label'])}</b>\n<blockquote>Role: <code>{role_txt}</code>\nStatus: <code>{'Online' if online else 'Offline'}</code> | VC: <code>{'Joined' if in_vc else 'Idle'}</code></blockquote>", kb.account_detail_kb(acc))
    elif data.startswith("acc:def:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if acc and acc["role"] == "player":
            await db.set_default_player(uid, aid)
            await _toast(cb, "Default VC Joiner set!")
            await _edit_card_cb(cb, f"<blockquote><b>{_esc(acc['label'])}</b> ab aapka active VC Joiner Account hai.</blockquote>", kb.account_detail_kb(acc))
    elif data.startswith("acc:del:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if acc:
            await _edit_card_cb(cb, f"<blockquote>Pakka <b>{_esc(acc['label'])}</b> ko delete karna hai?</blockquote>", kb.account_del_confirm_kb(aid))
    elif data.startswith("acc:delc:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if acc:
            await engine.stop_account(aid)
            await db.delete_account(uid, aid)
        await _toast(cb, "Deleted!")
        accs = await db.list_accounts(uid)
        await _edit_card_cb(cb, f"⚙ <b>ᴍʏ ᴀᴄᴄᴏᴜɴᴛꜱ</b> (<code>{len(accs)}</code>)", kb.accounts_kb(accs))
    elif data == "vc:follow":
        await _toast(cb, "VC dhoondh rahe hain...")
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await bot.send_message(cb.message.chat.id, "Pehle VC Joiner Account add karo.")
            return
        cid, title = await engine.find_user_vc(uid, force_dialogs=True)
        if not cid:
            await bot.send_message(cb.message.chat.id, "Aap kisi group ki VC mein nahi mile.")
            return
        ok, m = await engine.join_vc_silent(uid, pdoc["_id"], cid)
        if ok:
            await db.update_settings(uid, active_group=cid)
            await bot.send_message(cb.message.chat.id, f"<blockquote><code>{_esc(pdoc['label'])}</code> silently <b>{_esc(title)}</b> ki VC mein aa gaya.</blockquote>", reply_markup=kb.quick_vc_kb(), parse_mode=ParseMode.HTML)
        else:
            await bot.send_message(cb.message.chat.id, _esc(m))
    elif data == "vc:stop":
        _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
        await _clear_yt_active(uid)
        yt_mgr.clear(uid)
        _stop_live(uid)
        pdoc = await db.get_default_player(uid)
        m = (await engine.stop_audio(uid, pdoc["_id"]))[1] if pdoc else "VC Joiner Account nahi hai."
        await _toast(cb, m)
    elif data == "vc:leave":
        _AUTO_GEN[uid] = _AUTO_GEN.get(uid, 0) + 1
        await _clear_yt_active(uid)
        _stop_live(uid)
        pdoc = await db.get_default_player(uid)
        m = (await engine.leave_vc(pdoc["_id"], manual=True))[1] if pdoc else "VC Joiner Account nahi hai."
        await _toast(cb, m)
    elif data == "vc:auto":
        s = await db.get_settings(uid)
        await db.update_settings(uid, auto_follow=not s.get("auto_follow", True))
        await _render_main(cb, uid)
    elif data == "vc:add_g":
        _stop_live(uid)
        STATE[uid] = {"step": "add_group"}
        await _edit_card_cb(cb, "<blockquote>Group ka <code>@username</code>, <code>t.me/...</code> link, ya <code>-100...</code> chat ID bhejo.</blockquote>", kb.cancel_kb("nav:main"))
    elif data == "set:log":
        _stop_live(uid)
        STATE[uid] = {"step": "set_log_ch"}
        await _edit_card_cb(cb, "<blockquote>Private Log Channel ID (<code>-100...</code>) bhejo ya wahan se message forward karo.</blockquote>", kb.cancel_kb("nav:main"))

    try:
        await cb.answer()
    except Exception:
        pass


@bot.on_message(ALLOWED_DM & (filters.voice | filters.audio | filters.document | filters.video_note))
async def on_media(_, msg):
    uid = msg.from_user.id
    if STATE.get(uid, {}).get("step") in ("acc_str", "set_log_ch", "add_admin"):
        return
    log_ch = await db.get_storage_log_channel(uid)
    if not log_ch:
        await msg.reply_text("Pehle Log Channel set karo.")
        return
    media = msg.voice or msg.audio or msg.video_note or msg.document
    if msg.document and not (msg.document.mime_type or "").startswith(("audio/", "video/")):
        return
    ext = "ogg"
    if msg.audio and msg.audio.file_name and "." in msg.audio.file_name:
        ext = msg.audio.file_name.rsplit(".", 1)[-1].lower()
    elif msg.document and msg.document.file_name and "." in msg.document.file_name:
        ext = msg.document.file_name.rsplit(".", 1)[-1].lower()
    elif msg.video_note:
        ext = "mp4"
    dur = float(getattr(media, "duration", 0) or 0)
    try:
        saved_msg = await msg.copy(log_ch)
    except Exception as e:
        await msg.reply_text(f"Log channel error: {e}")
        return
    STATE[uid] = {"step": "add_voice_name", "pending_voice": {"log_msg_id": saved_msg.id, "stored_chat_id": log_ch, "file_id": media.file_id, "ext": ext, "duration": dur}}
    await msg.reply_text("<blockquote>Audio mil gayi! Ab iska <b>naam</b> likhkar bhejo:</blockquote>", reply_markup=kb.cancel_kb("nav:voices"), parse_mode=ParseMode.HTML)


async def _handle_reply_btn(msg, uid: int, is_owner: bool, text: str) -> bool:
    low = text.strip().lower()
    chat_id = msg.chat.id
    if low == "▶ voices":
        await _safe_del(msg)
        STATE.pop(uid, None)
        _stop_live(uid)
        u = _ui(uid)
        u["del_mode"] = False
        voices = await db.list_voices(uid)
        txt = f"▶ <b>ᴘʟᴀʏ ᴠᴏɪᴄᴇ</b> (<code>{len(voices)}</code> saved)\n<blockquote>ᴄʟɪᴘ ᴘᴀʀ ᴛᴀᴘ ᴋᴀʀᴏ — ᴘʟᴀʏᴇʀ ᴄᴀʀᴅ ᴋʜᴜʟᴇɢᴀ.</blockquote>"
        await bot.send_message(chat_id, txt, reply_markup=kb.voices_kb(voices, u["page"], 12, False), parse_mode=ParseMode.HTML)
        return True
    if low == "＋ add voice":
        await _safe_del(msg)
        _stop_live(uid)
        if not await db.get_storage_log_channel(uid):
            await bot.send_message(chat_id, "Pehle Log Channel set karo.")
            return True
        STATE[uid] = {"step": "add_voice_file"}
        await bot.send_message(chat_id, "<blockquote>Koi bhi voice, comedy clip ya music file bhejo.</blockquote>", reply_markup=kb.cancel_kb("nav:voices"), parse_mode=ParseMode.HTML)
        return True
    if low == "◎ follow":
        STATE.pop(uid, None)
        await cmd_follow(None, msg)
        return True
    if low == "■ stop":
        STATE.pop(uid, None)
        await cmd_stop(None, msg)
        return True
    if low.startswith("⇄ auto"):
        await _safe_del(msg)
        STATE.pop(uid, None)
        s = await db.get_settings(uid)
        nxt = not s.get("auto_follow", True)
        await db.update_settings(uid, auto_follow=nxt)
        s["auto_follow"] = nxt
        await bot.send_message(chat_id, f"<blockquote>⇄ <b>Auto-Follow:</b> <code>{'ON' if nxt else 'OFF'}</code></blockquote>", reply_markup=kb.main_kb(s, is_owner=is_owner), parse_mode=ParseMode.HTML)
        return True
    if low == "✖ leave vc":
        STATE.pop(uid, None)
        await cmd_leave(None, msg)
        return True
    if low == "＋ account":
        await _safe_del(msg)
        _stop_live(uid)
        STATE.pop(uid, None)
        txt = "＋ <b>ᴀᴄᴄᴏᴜɴᴛ ᴀᴅᴅ ᴋᴀʀᴏ</b>\n<blockquote>• <b>VC Joiner (Alt):</b> Silently VC join karke audio bajayega.\n• <b>Main Tracker:</b> Aapka main account track karega.</blockquote>"
        await bot.send_message(chat_id, txt, reply_markup=kb.add_account_kb(), parse_mode=ParseMode.HTML)
        return True
    if low == "⚙ accounts":
        await _safe_del(msg)
        _stop_live(uid)
        STATE.pop(uid, None)
        accs = await db.list_accounts(uid)
        await bot.send_message(chat_id, f"⚙ <b>ᴍʏ ᴀᴄᴄᴏᴜɴᴛꜱ</b> (<code>{len(accs)}</code>)\n<blockquote><code>[VC*]</code> = Active Joiner | <code>[Main]</code> = Tracker</blockquote>", reply_markup=kb.accounts_kb(accs), parse_mode=ParseMode.HTML)
        return True
    if low == "🔗 group":
        await _safe_del(msg)
        _stop_live(uid)
        STATE[uid] = {"step": "add_group"}
        await bot.send_message(chat_id, "<blockquote>Group ka <code>@username</code>, <code>t.me/...</code> link, ya <code>-100...</code> chat ID bhejo.</blockquote>", reply_markup=kb.cancel_kb("nav:main"), parse_mode=ParseMode.HTML)
        return True
    if low == "📁 log":
        await _safe_del(msg)
        _stop_live(uid)
        STATE[uid] = {"step": "set_log_ch"}
        await bot.send_message(chat_id, "<blockquote>Private Log Channel ID (<code>-100...</code>) bhejo ya wahan se message forward karo.</blockquote>", reply_markup=kb.cancel_kb("nav:main"), parse_mode=ParseMode.HTML)
        return True
    if low == "👑 admins" and is_owner:
        await _safe_del(msg)
        _stop_live(uid)
        STATE.pop(uid, None)
        admins = await db.list_admins()
        await bot.send_message(chat_id, f"👑 <b>ᴀᴅᴍɪɴꜱ</b> (<code>{len(admins)}</code>)", reply_markup=kb.admins_kb(admins), parse_mode=ParseMode.HTML)
        return True
    return False


@bot.on_message(ALLOWED_DM & ~filters.command(CMD_LIST))
async def on_text(_, msg):
    uid = msg.from_user.id
    is_owner = (uid == int(OWNER_ID))
    st = STATE.get(uid)
    text = (msg.text or "").strip()
    if not text:
        return

    if not st:
        low = text.lower()
        if low.startswith(("play ", "vplay ", "yt ", "song ")):
            mode = "video" if low.startswith("vplay ") else "audio"
            query = text.split(None, 1)[1].strip()
            await _safe_del(msg)
            await _start_yt_track(uid, query, mode=mode, chat_id=msg.chat.id, by_name=msg.from_user.first_name or "User")
        elif low in ("skip", "next"):
            await cmd_yt_skip(_, msg)
        elif low == "pause":
            await cmd_pause(_, msg)
        elif low == "resume":
            await cmd_resume(_, msg)
        elif low in ("stop", "end"):
            await cmd_stop(_, msg)
        return

    step = st.get("step")
    if step == "add_admin" and is_owner:
        tid, name, uname = None, "", ""
        if msg.forward_from:
            tid, name, uname = msg.forward_from.id, msg.forward_from.first_name or "", msg.forward_from.username or ""
        elif text.isdigit():
            tid = int(text)
            try:
                uobj = await bot.get_users(tid)
                name, uname = uobj.first_name or "", uobj.username or ""
            except Exception:
                name = str(tid)
        if not tid:
            await msg.reply_text("Valid numeric Telegram User ID bhejo.")
            return
        if tid == int(OWNER_ID):
            STATE.pop(uid, None)
            await msg.reply_text("Aap pehle se Owner ho.", reply_markup=kb.admins_kb(await db.list_admins()))
            return
        doc = await db.add_admin(tid, name, uname)
        STATE.pop(uid, None)
        await msg.reply_text(f"Admin added: <b>{_esc(doc['name'])}</b> (<code>{tid}</code>)", reply_markup=kb.admins_kb(await db.list_admins()), parse_mode=ParseMode.HTML)
    elif step == "set_log_ch":
        cid = msg.forward_from_chat.id if msg.forward_from_chat else (int(text) if text.lstrip("-").isdigit() else None)
        if not cid:
            await msg.reply_text("Valid -100... ID bhejo ya message forward karo.")
            return
        await db.update_settings(uid, log_channel=cid)
        STATE.pop(uid, None)
        s = await db.get_settings(uid)
        await msg.reply_text(f"Log Channel set: <code>{cid}</code>", reply_markup=kb.main_kb(s, is_owner=is_owner), parse_mode=ParseMode.HTML)
    elif step == "add_voice_name":
        pv = st["pending_voice"]
        v = await db.add_voice(uid, text, pv["log_msg_id"], pv["file_id"], pv["ext"], pv["stored_chat_id"])
        if pv.get("duration"):
            await db.db().voices.update_one({"_id": v["_id"]}, {"$set": {"duration": float(pv["duration"])}})
            v["duration"] = float(pv["duration"])
        STATE.pop(uid, None)
        await _present_voice_card(uid, v, chat_id=msg.chat.id, by_name=msg.from_user.first_name or "Sarkar")
    elif step == "yt_query":
        STATE.pop(uid, None)
        await _safe_del(msg)
        await _start_yt_track(uid, text, mode="audio", chat_id=msg.chat.id, by_name=msg.from_user.first_name or "User")
    elif step == "add_group":
        invite = text if ("t.me/" in text or text.startswith("@")) else ""
        tdoc, pdoc = await db.get_tracker(uid), await db.get_default_player(uid)
        cl = (engine.clients.get(tdoc["_id"]) if tdoc else None) or (engine.clients.get(pdoc["_id"]) if pdoc else None)
        try:
            cid, title = (int(text) if text.lstrip("-").isdigit() else None), text
            if cl:
                try:
                    chat = await cl.get_chat(cid if cid else text)
                except Exception:
                    chat = await cl.join_chat(text)
                cid, title = chat.id, chat.title or str(chat.id)
                if getattr(chat, "username", None) and not invite:
                    invite = f"https://t.me/{chat.username}"
            if not cid:
                await msg.reply_text("Group resolve nahi hua.")
                return
            await db.add_group(uid, cid, title, invite)
            await db.update_settings(uid, active_group=cid)
            engine._register_chat_id(cid)
            STATE.pop(uid, None)
            s = await db.get_settings(uid)
            await msg.reply_text(f"Group saved: <b>{_esc(title)}</b> (<code>{cid}</code>)", reply_markup=kb.main_kb(s, is_owner=is_owner), parse_mode=ParseMode.HTML)
        except Exception as e:
            await msg.reply_text(f"Group error: {type(e).__name__}: {e}")
    elif step == "acc_str":
        role = st["role"]
        await _safe_del(msg)
        if len(text) < 50:
            await msg.reply_text("String session valid nahi lag raha.")
            return
        wait = await msg.reply_text("Session verify ho raha hai...")
        tmp = Client(f"tmp_v_{uid}", api_id=API_ID, api_hash=API_HASH, session_string=text, in_memory=True)
        try:
            await tmp.start()
            me = await tmp.get_me()
            await tmp.stop()
            acc = await db.add_account(uid, me.first_name or "Account", role, text, me.id, me.username or "")
            await engine.start_account(acc)
            STATE.pop(uid, None)
            s = await db.get_settings(uid)
            try:
                await wait.delete()
            except Exception:
                pass
            await bot.send_message(msg.chat.id, f"<b>{_esc(acc['label'])}</b> save aur online ho gaya!", reply_markup=kb.main_kb(s, is_owner=is_owner), parse_mode=ParseMode.HTML)
        except Exception as e:
            try:
                await tmp.stop()
            except Exception:
                pass
            await wait.edit_text(f"Session error: {type(e).__name__}: {e}", reply_markup=kb.cancel_kb("nav:add_acc"))


async def _setup_bot_menu():
    try:
        await bot.set_bot_commands([
            BotCommand("start", "Open Music & Soundboard Panel"),
            BotCommand("play", "Play YouTube Audio in VC"),
            BotCommand("vplay", "Play YouTube Video in VC"),
            BotCommand("pause", "Pause Current Track"),
            BotCommand("resume", "Resume Paused Track"),
            BotCommand("skip", "Skip / Random Autoplay"),
            BotCommand("stop", "Stop Playback & Clear Queue"),
            BotCommand("loop", "Toggle Loop ON/OFF"),
            BotCommand("autoplay", "Toggle Random Autoplay ON/OFF"),
            BotCommand("replay", "Restart Current Track"),
            BotCommand("seek", "Seek Seconds (-20 / 20)"),
            BotCommand("queue", "Show Current Queue"),
            BotCommand("follow", "Follow Me Into Active VC"),
            BotCommand("leave", "Leave Voice Chat"),
            BotCommand("cancel", "Cancel Current Input"),
        ])
    except Exception as e:
        print(f"[set_bot_commands warn] {e}")


# === SARKAR STAY_VC V2 GUARD START ===
import contextvars
import functools
import inspect
import sys
from types import SimpleNamespace

_IN_AUTO_FOLLOW = contextvars.ContextVar("_IN_AUTO_FOLLOW", default=False)
_LAST_GS_LOG = {}

if "_STAY_VC_PREF" not in globals():
    _STAY_VC_PREF = {}
if "_YT_AUTO_PREF" not in globals():
    _YT_AUTO_PREF = {}


def _is_stay_vc_sync(uid: int) -> bool:
    return bool(_STAY_VC_PREF.get(int(uid), False))


def _is_yt_autoplay_sync(uid: int) -> bool:
    return bool(_YT_AUTO_PREF.get(int(uid), True))


def _is_yt_active_for_uid(uid: int, aid=None) -> bool:
    uid = int(uid)
    active = globals().get("_ACTIVE_YT_TRACK", {})
    if aid and aid in active:
        return True
    for rec in list(active.values()):
        if int(rec.get("uid", -1)) == uid:
            return True
    playing = getattr(engine, "playing", {})
    aid_yt = globals().get("_is_aid_yt")
    if callable(aid_yt):
        if aid and playing.get(aid) and aid_yt(uid, aid):
            return True
        for a, ow in list(getattr(engine, "acc_owner", {}).items()):
            if int(ow) == uid and playing.get(a) and aid_yt(uid, a):
                return True
    return False


def _should_keep_vc_for_uid(uid: int, aid=None) -> bool:
    if _is_stay_vc_sync(uid):
        return True
    if _is_yt_autoplay_sync(uid) and _is_yt_active_for_uid(uid, aid):
        return True
    return False


def _clear_yt_state_sync(uid: int, aid=None):
    uid = int(uid)
    ag = globals().get("_AUTO_GEN")
    if isinstance(ag, dict):
        ag[uid] = ag.get(uid, 0) + 1
    active = globals().get("_ACTIVE_YT_TRACK")
    if isinstance(active, dict):
        if aid:
            active.pop(aid, None)
        for a, rec in list(active.items()):
            if int(rec.get("uid", -1)) == uid:
                active.pop(a, None)
    try:
        yt_mgr.current.pop(uid, None)
    except Exception:
        pass
    ls = globals().get("_LAST_ENDED_SIG")
    if isinstance(ls, dict):
        ls.pop(uid, None)


def _caller_is_autofollow() -> bool:
    if _IN_AUTO_FOLLOW.get():
        return True
    try:
        f = sys._getframe(1)
        for _ in range(30):
            if f is None:
                break
            nm = str(f.f_code.co_name or "").lower()
            if any(k in nm for k in ("auto_follow", "autofollow", "follow_loop", "follow_tick", "check_follow")):
                return True
            f = f.f_back
    except Exception:
        pass
    return False


async def _set_stay_vc(uid: int, val: bool):
    uid = int(uid)
    b = bool(val)
    _STAY_VC_PREF[uid] = b
    try:
        await db.update_settings(uid, stay_vc=b)
        print(f"[STAY_VC] saved uid={uid} stay_vc={b}")
    except Exception as e:
        print(f"[STAY_VC] db save err uid={uid}: {e}")


def _find_uid_from_args_or_chat(args, kwargs, bound_aid=None):
    acc_owner = getattr(engine, "acc_owner", {})
    if bound_aid and bound_aid in acc_owner:
        return int(acc_owner[bound_aid]), bound_aid
    for k in ("uid", "owner_id", "user_id"):
        v = kwargs.get(k)
        if v is not None and not isinstance(v, bool):
            try:
                return int(v), bound_aid or kwargs.get("aid")
            except Exception:
                pass
    aid = kwargs.get("aid")
    if aid and aid in acc_owner:
        return int(acc_owner[aid]), aid
    for a in args:
        if isinstance(a, str) and a in acc_owner:
            return int(acc_owner[a]), a
        if isinstance(a, int) and not isinstance(a, bool) and a > 10000:
            return a, aid or bound_aid

    # Negative group chat_id se owner dhoondo
    chat_ids = []
    cid_kw = kwargs.get("chat_id")
    if isinstance(cid_kw, int) and not isinstance(cid_kw, bool) and cid_kw < 0:
        chat_ids.append(cid_kw)
    for a in args:
        if isinstance(a, int) and not isinstance(a, bool) and a < 0:
            chat_ids.append(a)

    for cid in chat_ids:
        for a, rec in list(globals().get("_ACTIVE_YT_TRACK", {}).items()):
            if int(rec.get("chat_id", 0) or 0) == cid:
                return int(rec["uid"]), a
        for attr_nm, val in list(getattr(engine, "__dict__", {}).items()):
            if isinstance(val, dict) and any(t in attr_nm.lower() for t in ("chat", "vc", "group")):
                for k, v in list(val.items()):
                    if k in acc_owner and v == cid:
                        return int(acc_owner[k]), k

    owners = {int(u) for u in acc_owner.values()}
    if len(owners) == 1:
        return next(iter(owners)), aid or bound_aid
    return None, aid or bound_aid


def _wrap_get_settings_obj(db_obj, label: str):
    if db_obj is None or not hasattr(db_obj, "get_settings"):
        return
    if getattr(db_obj, "_sarkar_gs_v2", False):
        return
    orig_gs = db_obj.get_settings
    if not inspect.iscoroutinefunction(orig_gs):
        return

    @functools.wraps(orig_gs)
    async def _gs_v2(uid, *args, **kwargs):
        res = await orig_gs(uid, *args, **kwargs)
        if isinstance(res, dict):
            try:
                u_int = int(uid)
                if "stay_vc" in res and u_int not in _STAY_VC_PREF:
                    _STAY_VC_PREF[u_int] = bool(res["stay_vc"])
                if _caller_is_autofollow() and _should_keep_vc_for_uid(u_int):
                    out = dict(res)
                    out["auto_follow"] = False
                    cnt = _LAST_GS_LOG.get(u_int, 0)
                    if cnt % 20 == 0:
                        print(f"[STAY_VC] {label}.get_settings -> auto_follow=False (uid={u_int})")
                    _LAST_GS_LOG[u_int] = cnt + 1
                    return out
            except Exception:
                pass
        return res

    db_obj.get_settings = _gs_v2
    db_obj._sarkar_gs_v2 = True
    print(f"[STAY_VC] {label}.get_settings guarded")


def _wrap_client_leaves(obj, bound_aid, wrapped_clients: list):
    acc_owner = getattr(engine, "acc_owner", {})
    for mname in ("leave_call", "leave_group_call"):
        flag = f"_sarkar_v2_{mname}"
        if getattr(obj, flag, False):
            continue
        orig = getattr(obj, mname, None)
        if not callable(orig) or not inspect.iscoroutinefunction(orig):
            continue
        while hasattr(orig, "__wrapped__"):
            orig = orig.__wrapped__

        def _mk(fn, b_aid, mn):
            @functools.wraps(fn)
            async def _c_v2(*args, **kwargs):
                if _caller_is_autofollow():
                    uid, eff_aid = _find_uid_from_args_or_chat(args, kwargs, b_aid)
                    if uid is not None:
                        if _should_keep_vc_for_uid(uid, eff_aid):
                            print(f"[STAY_VC] blocked client.{mn}(uid={uid}, aid={eff_aid})")
                            return None
                        _clear_yt_state_sync(uid, eff_aid)
                return await fn(*args, **kwargs)
            return _c_v2

        try:
            setattr(obj, mname, _mk(orig, bound_aid, mname))
            setattr(obj, flag, True)
            wrapped_clients.append(f"{type(obj).__name__}.{mname}({bound_aid})")
        except Exception:
            pass


def _walk_guard(obj, seen: set, depth: int, bound_aid, wrapped_clients: list):
    if obj is None or depth > 4 or id(obj) in seen:
        return
    if isinstance(obj, (int, float, str, bytes, bool, range, type)):
        return
    if inspect.ismodule(obj) or inspect.isfunction(obj) or inspect.ismethod(obj):
        return
    if obj is bot or obj is db or obj is yt_mgr:
        return
    seen.add(id(obj))
    acc_owner = getattr(engine, "acc_owner", {})

    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            nxt_aid = k if (isinstance(k, str) and k in acc_owner) else bound_aid
            _walk_guard(v, seen, depth + 1, nxt_aid, wrapped_clients)
        return
    if isinstance(obj, (list, tuple, set)):
        for v in list(obj):
            _walk_guard(v, seen, depth + 1, bound_aid, wrapped_clients)
        return

    cls_mod = str(getattr(type(obj), "__module__", "") or "")
    if cls_mod.startswith(("pyrogram", "pymongo", "motor", "PIL", "urllib", "aiohttp", "asyncio", "json", "re")):
        return
    if hasattr(obj, "leave_call") or hasattr(obj, "leave_group_call"):
        _wrap_client_leaves(obj, bound_aid, wrapped_clients)
    if cls_mod.startswith("pytgcalls"):
        return
    d = getattr(obj, "__dict__", None)
    if isinstance(d, dict):
        for k, v in list(d.items()):
            if k.startswith("__"):
                continue
            _walk_guard(v, seen, depth + 1, bound_aid, wrapped_clients)


def _install_stay_vc_guard():
    # 1) auto_follow_loop ko ContextVar se wrap karo
    if hasattr(engine, "auto_follow_loop") and not getattr(engine, "_sarkar_loop_v2", False):
        orig_loop = engine.auto_follow_loop
        if inspect.iscoroutinefunction(orig_loop):
            @functools.wraps(orig_loop)
            async def _loop_v2(*args, **kwargs):
                tok = _IN_AUTO_FOLLOW.set(True)
                try:
                    return await orig_loop(*args, **kwargs)
                finally:
                    _IN_AUTO_FOLLOW.reset(tok)
            engine.auto_follow_loop = _loop_v2
            engine._sarkar_loop_v2 = True
            print("[STAY_VC] auto_follow_loop ContextVar guarded")

    # 2) db.get_settings mask (auto-follow ko auto_follow=False dikhao jab Stay VC ON ho)
    _wrap_get_settings_obj(db, "db")
    eng_db = getattr(engine, "db", None)
    if eng_db is not None and eng_db is not db:
        _wrap_get_settings_obj(eng_db, "engine.db")

    # 3) engine methods guard
    if not getattr(engine, "_sarkar_eng_v2", False):
        wrapped = []
        skip = {"auto_follow_loop", "play_yt_track", "play_voice", "toggle_loop", "get_position", "start", "stop", "close", "shutdown"}
        for name in dir(engine):
            if name.startswith("__") or name in skip:
                continue
            low = name.lower()
            is_stop_leave = (name in ("stop_audio", "_stop_audio")) or ("leave" in low) or ("disconnect" in low) or ("stop" in low and "loop" not in low)
            is_switch = ("join" in low) or ("follow" in low) or ("switch" in low) or ("move" in low)
            if not (is_stop_leave or is_switch):
                continue
            attr = getattr(engine, name, None)
            if not callable(attr) or not inspect.iscoroutinefunction(attr):
                continue
            while hasattr(attr, "__wrapped__"):
                attr = attr.__wrapped__

            def _mk_eng(fn, fn_name, stop_leave_flag):
                @functools.wraps(fn)
                async def _e_v2(*args, **kwargs):
                    if _caller_is_autofollow():
                        uid, aid = _find_uid_from_args_or_chat(args, kwargs, None)
                        if uid is not None:
                            if _should_keep_vc_for_uid(uid, aid):
                                if stop_leave_flag or _is_player_active_for_uid(uid, aid):
                                    print(f"[STAY_VC] blocked engine.{fn_name}(uid={uid}, aid={aid})")
                                    return None if (fn_name == "stop_audio" or "leave_call" in fn_name) else (False, "stay_vc_on")
                            elif stop_leave_flag:
                                _clear_yt_state_sync(uid, aid)
                    return await fn(*args, **kwargs)
                _e_v2._sarkar_v2_wrapped = True
                return _e_v2

            setattr(engine, name, _mk_eng(attr, name, is_stop_leave))
            wrapped.append(name)
        engine._sarkar_eng_v2 = True
        print(f"[STAY_VC] engine V2 guard: {wrapped}")

    # 4) Recursive PyTgCalls client leave_call guard
    wc = []
    _walk_guard(engine, set(), 0, None, wc)
    if wc:
        print(f"[STAY_VC] client V2 guard: {wc}")

    # 5) auto_follow leave notification spam rokna jab Stay VC ON ho
    if hasattr(bot, "send_message") and not getattr(bot, "_sarkar_send_v2", False):
        orig_send = bot.send_message
        if inspect.iscoroutinefunction(orig_send):
            @functools.wraps(orig_send)
            async def _send_v2(*args, **kwargs):
                if _caller_is_autofollow():
                    txt = str(kwargs.get("text", args[1] if len(args) > 1 else "") or "").lower()
                    cid = kwargs.get("chat_id", args[0] if len(args) > 0 else None)
                    has_af = any(k in txt for k in ("auto-follow", "auto follow", "ᴀᴜᴛᴏ-ꜰᴏʟʟᴏᴡ", "ᴀᴜᴛᴏ ꜰᴏʟʟᴏᴡ"))
                    has_lv = any(k in txt for k in ("leave", "left", "nikal", "chhod", "disconnect", "ʟᴇᴀᴠᴇ", "ʟᴇꜰᴛ"))
                    if has_af and has_lv:
                        t_uid = None
                        try:
                            c_int = int(cid)
                            t_uid = c_int if c_int > 0 else None
                        except Exception:
                            t_uid = None
                        if t_uid is None:
                            owners = [int(u) for u in set(getattr(engine, "acc_owner", {}).values()) if _should_keep_vc_for_uid(u)]
                            t_uid = owners[0] if len(owners) == 1 else None
                        if t_uid is not None and _should_keep_vc_for_uid(t_uid):
                            print(f"[STAY_VC] suppressed auto_follow msg uid={t_uid}: {txt[:70]!r}")
                            return SimpleNamespace(id=0, message_id=0, chat=SimpleNamespace(id=cid))
                return await orig_send(*args, **kwargs)
            bot.send_message = _send_v2
            bot._sarkar_send_v2 = True
            print("[STAY_VC] auto_follow notify guard active")
# === SARKAR STAY_VC V2 GUARD END ===


# === SARKAR USER VC TARGET GUARD START ===
import asyncio
import contextvars
import functools
import inspect
import time
from pyrogram import raw

_IN_AUTO_NEXT = contextvars.ContextVar("_IN_AUTO_NEXT", default=False)
_PLAY_EXACT_CBS = {"yt:play", "yt:replay", "yt:skip"}
_PLAY_PREFIX_CBS = ("v:open:", "p:play:", "p:replay:", "yt:qplay:")
_GROUP_SETTING_KEYS = (
    "active_group", "active_chat", "group_id", "chat_id",
    "target_chat", "target_group", "vc_chat", "vc_group",
)


def _fmt_vc_html(text: str) -> str:
    if "kb" in globals() and hasattr(kb, "small_caps_html"):
        try:
            return kb.small_caps_html(text)
        except Exception:
            pass
    return text


def _to_neg_chat_id(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        n = int(str(val).strip())
        return n if n < 0 else None
    except Exception:
        return None


def _to_pos_user_id(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        n = int(str(val).strip())
        return n if n > 0 else None
    except Exception:
        return None


def _collect_userbot_clients(uid: int, accs: list):
    tracker_aids = {str(a.get("_id")) for a in accs if a.get("role") == "tracker" and a.get("_id") is not None}
    player_aids = {str(a.get("_id")) for a in accs if a.get("role") == "player" and a.get("_id") is not None}
    acc_owner = {str(k): int(v) for k, v in dict(getattr(engine, "acc_owner", {})).items() if v is not None}
    uid_int = int(uid)

    found = []
    seen_obj = set()
    seen_cli = set()

    def _is_pyro_userbot(obj):
        if obj is None or obj is bot:
            return False
        if not (callable(getattr(obj, "invoke", None)) and callable(getattr(obj, "resolve_peer", None))):
            return False
        if not getattr(obj, "is_connected", False):
            return False
        if getattr(obj, "bot_token", None):
            return False
        me = getattr(obj, "me", None)
        if me is not None and getattr(me, "is_bot", False):
            return False
        return True

    def _walk(obj, depth: int, bound_aid):
        if obj is None or depth > 3 or id(obj) in seen_obj:
            return
        if obj is bot or obj is db or obj is yt_mgr:
            return
        if isinstance(obj, (int, float, str, bytes, bool, range, type)):
            return
        if inspect.ismodule(obj) or inspect.isfunction(obj) or inspect.ismethod(obj):
            return
        seen_obj.add(id(obj))

        # Pehle Pyrogram Client check karo (cls_mod filter se pehle)
        if _is_pyro_userbot(obj):
            if id(obj) not in seen_cli:
                seen_cli.add(id(obj))
                aid_s = str(bound_aid) if bound_aid is not None else ""
                owner = acc_owner.get(aid_s)
                if owner is None or owner == uid_int:
                    prio = 0 if aid_s in tracker_aids else (1 if aid_s in player_aids else 2)
                    found.append((prio, aid_s, obj))
            return

        if isinstance(obj, dict):
            for k, v in list(obj.items()):
                ks = str(k)
                nxt_aid = ks if (ks in acc_owner or ks in tracker_aids or ks in player_aids) else bound_aid
                _walk(v, depth + 1, nxt_aid)
            return
        if isinstance(obj, (list, tuple, set)):
            for v in list(obj):
                _walk(v, depth + 1, bound_aid)
            return

        cls_mod = str(getattr(type(obj), "__module__", "") or "")
        if cls_mod.startswith(("pyrogram", "pymongo", "motor", "PIL", "urllib", "aiohttp", "asyncio", "json", "re")):
            return
        d = getattr(obj, "__dict__", None)
        if isinstance(d, dict):
            for k, v in list(d.items()):
                if str(k).startswith("__"):
                    continue
                _walk(v, depth + 1, bound_aid)

    _walk(engine, 0, None)
    found.sort(key=lambda x: x[0])
    return found, tracker_aids, player_aids


async def _collect_candidate_chats(uid: int, settings: dict, hint_chat_id, tracker_aids: set, player_aids: set):
    chats = []
    seen = set()

    def _add(val):
        cid = _to_neg_chat_id(val)
        if cid is not None and cid not in seen:
            seen.add(cid)
            chats.append(cid)

    _add(hint_chat_id)

    for k, v in (settings or {}).items():
        kl = str(k).lower()
        if any(skip in kl for skip in ("log", "channel", "dump", "storage")):
            continue
        if any(tok in kl for tok in ("group", "chat", "vc")):
            _add(v)

    for mname in ("list_groups", "get_groups"):
        fn = getattr(db, mname, None)
        if callable(fn):
            try:
                res = fn(uid)
                if inspect.isawaitable(res):
                    res = await res
                for item in (res or []):
                    if isinstance(item, dict):
                        for gk in ("chat_id", "group_id", "_id", "id"):
                            _add(item.get(gk))
                    else:
                        _add(item)
            except Exception:
                pass

    all_aids = tracker_aids | player_aids
    for attr_nm, val in list(getattr(engine, "__dict__", {}).items()):
        if not isinstance(val, dict):
            continue
        al = str(attr_nm).lower()
        if any(t in al for t in ("chat", "group", "vc")) and "log" not in al:
            for k, v in list(val.items()):
                if str(k) in all_aids:
                    _add(v)

    last_ch = globals().get("_LAST_YT_CHAT", {}).get(int(uid))
    _add(last_ch)
    return chats


async def _check_user_in_call(client, chat_id: int, target_ids: set) -> str:
    try:
        peer = await client.resolve_peer(int(chat_id))
        if isinstance(peer, raw.types.InputPeerChannel):
            in_ch = raw.types.InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)
            full = await client.invoke(raw.functions.channels.GetFullChannel(channel=in_ch))
        elif isinstance(peer, raw.types.InputChannel):
            full = await client.invoke(raw.functions.channels.GetFullChannel(channel=peer))
        elif isinstance(peer, raw.types.InputPeerChat):
            full = await client.invoke(raw.functions.messages.GetFullChat(chat_id=peer.chat_id))
        else:
            return "no_call"

        call = getattr(getattr(full, "full_chat", None), "call", None)
        if call is None:
            return "no_call"

        offset = ""
        for _ in range(3):
            res = await client.invoke(
                raw.functions.phone.GetGroupParticipants(
                    call=call,
                    ids=[],
                    sources=[],
                    offset=offset,
                    limit=100,
                )
            )
            parts = getattr(res, "participants", None) or []
            for p in parts:
                if getattr(p, "left", False):
                    continue
                p_uid = getattr(getattr(p, "peer", None), "user_id", None)
                if p_uid is not None and int(p_uid) in target_ids:
                    return "in_vc"
            nxt = getattr(res, "next_offset", "") or ""
            if not nxt or nxt == offset or len(parts) < 100:
                break
            offset = nxt
        return "call_without_user"
    except Exception as e:
        el = f"{type(e).__name__}: {e}".lower()
        if any(k in el for k in ("groupcall_invalid", "call_not_found")):
            return "no_call"
        return "error"


async def _find_user_active_vc(uid: int, hint_chat_id=None):
    uid_int = int(uid)
    try:
        accs = await db.list_accounts(uid_int)
    except Exception:
        accs = []
    try:
        settings = await db.get_settings(uid_int)
    except Exception:
        settings = {}

    clients_info, tracker_aids, player_aids = _collect_userbot_clients(uid_int, accs)
    if not clients_info:
        return None, "no_client"

    # Target sirf user ki apni ID / Main Tracker ID — Assistant ID kabhi nahi
    target_ids = {uid_int}
    for a in accs:
        if a.get("role") == "tracker":
            for fk in ("user_id", "tg_id", "account_id", "peer_id"):
                tid = _to_pos_user_id(a.get(fk))
                if tid:
                    target_ids.add(tid)
    for prio, aid_s, cli in clients_info:
        if prio == 0:
            me = getattr(cli, "me", None)
            if me is None:
                try:
                    me = await cli.get_me()
                except Exception:
                    me = None
            if me is not None and getattr(me, "id", None) and not getattr(me, "is_bot", False):
                target_ids.add(int(me.id))

    candidates = await _collect_candidate_chats(uid_int, settings, hint_chat_id, tracker_aids, player_aids)
    saw_other_call = False
    checked_chats = set()

    for cid in candidates:
        checked_chats.add(cid)
        for prio, aid_s, cli in clients_info:
            st = await _check_user_in_call(cli, cid, target_ids)
            if st == "in_vc":
                print(f"[VC_TARGET] user in VC uid={uid_int} target={sorted(target_ids)} chat={cid} via={aid_s}")
                return cid, "ok"
            if st == "call_without_user":
                saw_other_call = True
                break
            if st == "no_call":
                break

    # Fallback: tracker/player dialogs scan (agar group saved list se alag ho)
    async def _scan_dialogs():
        nonlocal saw_other_call
        scanned = 0
        for prio, aid_s, cli in clients_info[:2]:
            try:
                async for dlg in cli.get_dialogs(limit=25):
                    ch = getattr(dlg, "chat", None)
                    if not ch:
                        continue
                    ctype = str(getattr(ch, "type", "")).lower()
                    if "group" not in ctype:
                        continue
                    cid = _to_neg_chat_id(getattr(ch, "id", None))
                    if cid is None or cid in checked_chats:
                        continue
                    checked_chats.add(cid)
                    scanned += 1
                    st = await _check_user_in_call(cli, cid, target_ids)
                    if st == "in_vc":
                        print(f"[VC_TARGET] dialog match uid={uid_int} chat={cid} via={aid_s}")
                        return cid
                    if st == "call_without_user":
                        saw_other_call = True
                    if scanned >= 15:
                        return None
            except Exception:
                continue
        return None

    try:
        found = await asyncio.wait_for(_scan_dialogs(), timeout=8.0)
        if found is not None:
            return found, "ok"
    except Exception:
        pass

    print(f"[VC_TARGET] NOT in VC uid={uid_int} target={sorted(target_ids)} saw_other={saw_other_call} checked={len(checked_chats)}")
    return None, ("user_not_in_vc" if saw_other_call else "no_vc")


async def _sync_target_group(uid: int, chat_id: int):
    uid_int = int(uid)
    cid = _to_neg_chat_id(chat_id)
    if cid is None:
        return
    if "_LAST_YT_CHAT" in globals():
        globals()["_LAST_YT_CHAT"][uid_int] = cid
    try:
        s = await db.get_settings(uid_int)
        updates = {}
        for k in _GROUP_SETTING_KEYS:
            if k in s and _to_neg_chat_id(s.get(k)) != cid:
                updates[k] = cid
        if updates:
            await db.update_settings(uid_int, **updates)
            print(f"[VC_TARGET] synced target group uid={uid_int} -> {updates}")
    except Exception as e:
        print(f"[VC_TARGET] sync err: {e}")


async def _require_user_in_vc(uid: int, hint_chat_id=None):
    found_cid, reason = await _find_user_active_vc(uid, hint_chat_id=hint_chat_id)
    if found_cid is not None:
        return True, found_cid, ""

    # Stale state saaf karo agar assistant bhi VC mein nahi hai
    try:
        any_in_vc = False
        for a, ow in list(getattr(engine, "acc_owner", {}).items()):
            if int(ow) == int(uid) and getattr(engine, "in_vc", {}).get(a):
                any_in_vc = True
                break
        if not any_in_vc and "_clear_yt_state_sync" in globals():
            _clear_yt_state_sync(int(uid))
    except Exception:
        pass

    if reason == "no_client":
        return False, None, (
            "✖ <b>ᴋᴏɪ ᴀᴄᴄᴏᴜɴᴛ ᴏɴʟɪɴᴇ ɴᴀʜɪ ʜᴀɪ</b>\n"
            "<blockquote>▸ ᴘᴇʜʟᴇ ᴀᴘɴᴀ ᴍᴀɪɴ ᴛʀᴀᴄᴋᴇʀ / ᴠᴄ ᴊᴏɪɴᴇʀ ᴀᴄᴄᴏᴜɴᴛ ᴀᴅᴅ ᴋᴀʀᴏ.</blockquote>"
        )
    if reason == "user_not_in_vc":
        return False, None, (
            "✖ <b>ᴀᴀᴘᴋɪ ɪᴅ ɪꜱ ᴠᴄ ᴍᴇɪɴ ᴀᴄᴛɪᴠᴇ ɴᴀʜɪ ʜᴀɪ</b>\n"
            "<blockquote>▸ ᴘᴇʜʟᴇ ᴀᴘɴɪ ɪᴅ ꜱᴇ ɢʀᴏᴜᴘ ᴠᴄ ᴊᴏɪɴ ᴋᴀʀᴏ, ᴛᴀʙʜɪ ᴘʟᴀʏ ʜᴏɢᴀ.</blockquote>"
        )
    return False, None, (
        "✖ <b>ᴋᴏɪ ᴠᴄ ᴀᴄᴛɪᴠᴇ ɴᴀʜɪ ʜᴀɪ</b>\n"
        "<blockquote>▸ ᴘᴇʜʟᴇ ᴀᴘɴɪ ɪᴅ ꜱᴇ ᴋɪꜱɪ ɢʀᴏᴜᴘ ᴠᴄ ᴍᴇɪɴ ᴊᴀᴏ, ᴛᴀʙʜɪ ᴘʟᴀʏ ʜᴏɢᴀ.</blockquote>"
    )


async def _guard_play_cb(cb, uid: int, data: str) -> bool:
    d = str(data or "")
    if d not in _PLAY_EXACT_CBS and not d.startswith(_PLAY_PREFIX_CBS):
        return True
    chat_id = getattr(getattr(cb, "message", None), "chat", None)
    hint = getattr(chat_id, "id", None)
    ok_vc, found_cid, err_html = await _require_user_in_vc(uid, hint_chat_id=hint)
    if ok_vc:
        await _sync_target_group(uid, found_cid)
        return True
    try:
        await cb.answer("VC mein aapki ID active nahi hai! Pehle VC join karo.", show_alert=True)
    except Exception:
        try:
            await _toast(cb, "Pehle VC join karo!")
        except Exception:
            pass
    if hint is not None:
        try:
            await bot.send_message(hint, _fmt_vc_html(err_html), parse_mode=ParseMode.HTML)
        except Exception:
            pass
    return False


async def _play_yt_with_auto_ctx(uid: int, track: dict, aid=None, is_auto_event: bool = False, **kwargs):
    allow_auto = False
    if is_auto_event and aid:
        in_vc = bool(getattr(engine, "in_vc", {}).get(aid, False))
        keep_fn = globals().get("_should_keep_vc_for_uid")
        if in_vc and callable(keep_fn) and keep_fn(int(uid), aid):
            allow_auto = True
    if allow_auto:
        tok = _IN_AUTO_NEXT.set(True)
        try:
            return await engine.play_yt_track(uid, track, aid=aid, **kwargs)
        finally:
            _IN_AUTO_NEXT.reset(tok)
    return await engine.play_yt_track(uid, track, aid=aid, **kwargs)


def _install_vc_target_guard():
    if getattr(engine, "_sarkar_vc_target_v1", False):
        return
    wrapped = []
    for mname in ("play_yt_track", "play_voice"):
        orig = getattr(engine, mname, None)
        if not callable(orig) or not inspect.iscoroutinefunction(orig):
            continue
        if getattr(orig, "_sarkar_vc_target_guarded", False):
            continue

        def _mk_pg(fn, fn_name):
            @functools.wraps(fn)
            async def _pg(*args, **kwargs):
                if _IN_AUTO_NEXT.get():
                    return await fn(*args, **kwargs)
                uid_val = kwargs.get("uid")
                if uid_val is None and args and isinstance(args[0], int) and args[0] > 0:
                    uid_val = args[0]
                if uid_val is not None:
                    ok_vc, found_cid, _ = await _require_user_in_vc(int(uid_val))
                    if not ok_vc:
                        print(f"[VC_TARGET] blocked engine.{fn_name}(uid={uid_val})")
                        return False, "Aapki ID kisi VC mein active nahi hai — pehle VC join karo."
                    if found_cid is not None:
                        await _sync_target_group(int(uid_val), found_cid)
                return await fn(*args, **kwargs)
            _pg._sarkar_vc_target_guarded = True
            return _pg

        setattr(engine, mname, _mk_pg(orig, mname))
        wrapped.append(mname)
    engine._sarkar_vc_target_v1 = True
    print(f"[VC_TARGET] guard installed on: {wrapped}")
# === SARKAR USER VC TARGET GUARD END ===


async def main():
    validate_config()
    ensure_silence_file()
    await db.migrate_legacy_to_owner()
    await db.load_admins_cache()
    await bot.start()
    import bot_api_ui
    bot_api_ui.enable_raw_bot_api(bot)
    await _setup_bot_menu()
    engine.set_bot(bot)
    engine.on_track_change = lambda u: asyncio.create_task(_refresh_live_once(u))
    engine.on_track_end = _handle_track_end
    await engine.load_all_accounts()
    _install_stay_vc_guard()
    watcher = asyncio.create_task(engine.auto_follow_loop())
    end_watcher = asyncio.create_task(_track_end_watcher())

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    print("Sarkar Music & Private VC Soundboard started!")
    try:
        await stop_event.wait()
    finally:
        for t in list(LIVE_TASKS.values()):
            t.cancel()
        watcher.cancel()
        end_watcher.cancel()
        await engine.stop_all()
        await bot.stop()


if __name__ == "__main__":
    asyncio.run(main())


@bot.on_callback_query()
async def on_cb(_, cb):
    if not cb.from_user or not db.is_allowed_cached(cb.from_user.id):
        return
    uid = cb.from_user.id
    is_owner = (uid == int(OWNER_ID))
    data = cb.data or ""
    if data == "noop":
        await cb.answer()
        return

    if data == "nav:main":
        STATE.pop(uid, None)
        _ui(uid)["del_mode"] = False
        await _render_main(cb, uid)
    elif data == "nav:voices":
        STATE.pop(uid, None)
        await _render_voices(cb, uid)
    elif data == "set:autoplay":
        s = await db.get_settings(uid)
        nxt = not s.get("autoplay", False)
        await db.update_settings(uid, autoplay=nxt)
        await _toast(cb, f"Autoplay: {'ON' if nxt else 'OFF'}")
        await _render_main(cb, uid)
    elif data == "nav:yt":
        _stop_live(uid)
        STATE[uid] = {"step": "yt_query"}
        cur = yt_mgr.get_current(uid)
        if cur:
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message)
        else:
            cap, mk, _ = await _build_yt_view(uid, None)
            await _edit_card_cb(cb, cap, mk)
    elif data == "nav:add_v":
        _stop_live(uid)
        if not await db.get_storage_log_channel(uid):
            await _toast(cb, "Pehle Log Channel set karo!")
            return
        STATE[uid] = {"step": "add_voice_file"}
        await _edit_card_cb(cb, "<blockquote>Koi bhi voice, comedy clip ya music file bhejo.</blockquote>", kb.cancel_kb("nav:voices"))
    elif data == "nav:add_acc":
        _stop_live(uid)
        STATE.pop(uid, None)
        await _render_add_account(cb)
    elif data == "nav:acc":
        _stop_live(uid)
        STATE.pop(uid, None)
        accs = await db.list_accounts(uid)
        await _edit_card_cb(cb, f"⚙ <b>ᴍʏ ᴀᴄᴄᴏᴜɴᴛꜱ</b> (<code>{len(accs)}</code>)\n<blockquote><code>[VC*]</code> = Active Joiner | <code>[Main]</code> = Tracker</blockquote>", kb.accounts_kb(accs))

    # --- Owner-only Admins ---
    elif data == "nav:admins" and is_owner:
        _stop_live(uid)
        STATE.pop(uid, None)
        await _render_admins(cb)
    elif data == "adm:add" and is_owner:
        STATE[uid] = {"step": "add_admin"}
        await _edit_card_cb(cb, "<blockquote>Jise admin dena hai uska Telegram numeric <b>User ID</b> bhejo (ya message forward karo).</blockquote>", kb.cancel_kb("nav:admins"))
    elif data.startswith("adm:del:") and is_owner:
        tid = int(data.split(":")[2])
        if await db.remove_admin(tid):
            await engine.stop_user_accounts(tid)
            STATE.pop(tid, None)
            _stop_live(tid)
            await _toast(cb, "Admin hata diya gaya!")
        await _render_admins(cb)

    # --- Voices List ---
    elif data == "v:delmode":
        _ui(uid)["del_mode"] = not _ui(uid)["del_mode"]
        await _render_voices(cb, uid)
    elif data.startswith("v:pg:"):
        _ui(uid)["page"] = int(data.split(":")[2])
        await _render_voices(cb, uid)
    elif data.startswith("v:del:"):
        await db.delete_voice(uid, data.split(":")[2])
        await _toast(cb, "Deleted!")
        await _render_voices(cb, uid)
    elif data.startswith("v:open:"):
        v = await db.get_voice(uid, data.split(":")[2])
        if not v:
            await _toast(cb, "Clip nahi mili.")
            return
        await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, by_name=cb.from_user.first_name or "Sarkar")

    # --- Voice Player Controls (51105.jpg layout) ---
    elif data.startswith("p:bar:"):
        v = await db.get_voice(uid, data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        if v:
            snap = await engine.get_player_snapshot(uid, pdoc["_id"] if pdoc else None, v)
            await _toast(cb, f"{kb.fmt_time(snap['pos'])} / {kb.fmt_time(snap['dur'])} ({int(snap['pos'])}s / {int(snap['dur'])}s)")
    elif data.startswith("p:play:"):
        vid = data.split(":")[2]
        v = await db.get_voice(uid, vid)
        if not v:
            await _toast(cb, "Clip nahi mili.")
            return
        pdoc = await db.get_default_player(uid)
        aid = pdoc["_id"] if pdoc else None
        if aid and engine.current_vid.get(aid) == vid and engine.playing.get(aid) and engine.is_paused.get(aid):
            ok, m = await engine.resume_audio(uid, aid)
        else:
            ok, m = await engine.play_voice(uid, v, start_sec=0.0)
        await _toast(cb, m.splitlines()[0])
        await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False, status_tag="" if ok else "ERROR")
    elif data.startswith("p:pause:"):
        v = await db.get_voice(uid, data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await _toast(cb, "Pehle VC Joiner Account add karo.")
            return
        _, m = await engine.pause_audio(uid, pdoc["_id"])
        await _toast(cb, m)
        if v:
            await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data.startswith("p:replay:"):
        v = await db.get_voice(uid, data.split(":")[2])
        if v:
            ok, m = await engine.play_voice(uid, v, start_sec=0.0)
            await _toast(cb, "Replaying..." if ok else m.splitlines()[0])
            await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data.startswith("p:skip:"):
        vid = data.split(":")[2]
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await _toast(cb, "Pehle VC Joiner Account add karo.")
            return
        _, m = await _play_next_or_autoplay(uid, pdoc["_id"], vid, chat_id=cb.message.chat.id, edit_msg=cb.message)
        await _toast(cb, m)
    elif data.startswith("p:loop:"):
        v = await db.get_voice(uid, data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        if pdoc:
            on = engine.toggle_loop(uid, pdoc["_id"])
            await _toast(cb, f"Loop: {'ON' if on else 'OFF'}")
        if v:
            await _refresh_live_once(uid)
    elif data.startswith("p:autoplay:"):
        v = await db.get_voice(uid, data.split(":")[2])
        s = await db.get_settings(uid)
        nxt = not s.get("autoplay", False)
        await db.update_settings(uid, autoplay=nxt)
        await _toast(cb, f"Autoplay: {'ON' if nxt else 'OFF'}")
        if v:
            await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False, start_ticker=False)
            await _refresh_live_once(uid)
    elif data.startswith("p:stop:"):
        v = await db.get_voice(uid, data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        m = (await engine.stop_audio(uid, pdoc["_id"]))[1] if pdoc else "VC Joiner Account nahi hai."
        _stop_live(uid)
        await _toast(cb, m)
        if v:
            await _present_voice_card(uid, v, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False, start_ticker=False, status_tag="STOPPED")

    # --- YT Player Controls (51105.jpg layout) ---
    elif data == "yt:bar":
        pdoc = await db.get_default_player(uid)
        pos = engine.get_position(pdoc["_id"]) if pdoc else 0.0
        dur = float(engine.duration.get(pdoc["_id"]) or 0.0) if pdoc else 0.0
        await _toast(cb, f"{kb.fmt_time(pos)} / {kb.fmt_time(dur)} ({int(pos)}s / {int(dur)}s)")
    elif data == "yt:pause":
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await _toast(cb, "VC Joiner Account nahi hai.")
            return
        _, m = await engine.pause_audio(uid, pdoc["_id"])
        await _toast(cb, m)
        await _refresh_live_once(uid)
    elif data == "yt:play":
        pdoc = await db.get_default_player(uid)
        cur = yt_mgr.get_current(uid)
        if not pdoc or not cur:
            await _toast(cb, "Pehle /play se gaana chalao.")
            return
        aid = pdoc["_id"]
        if engine.is_paused.get(aid):
            ok, m = await engine.resume_audio(uid, aid)
        elif engine.playing.get(aid) and str(engine.current_vid.get(aid, "")).startswith("yt:"):
            ok, m = True, "Already playing!"
        else:
            ok, m = await engine.play_yt_track(uid, cur, aid=aid)
        await _toast(cb, m)
        if ok:
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data == "yt:replay":
        pdoc = await db.get_default_player(uid)
        cur = yt_mgr.get_current(uid)
        if pdoc and cur:
            ok, m = await engine.replay_yt(uid, pdoc["_id"])
            await _toast(cb, "Replaying from 0:00" if ok else m)
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data.startswith("yt:seek:"):
        delta = int(data.split(":")[2])
        pdoc = await db.get_default_player(uid)
        cur = yt_mgr.get_current(uid)
        if pdoc and cur:
            ok, m = await engine.seek_yt(uid, pdoc["_id"], delta)
            await _toast(cb, m)
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message, force_thumb=False)
    elif data == "yt:loop":
        pdoc = await db.get_default_player(uid)
        if pdoc:
            on = engine.toggle_loop(uid, pdoc["_id"])
            await _toast(cb, f"Loop: {'ON' if on else 'OFF'}")
        await _refresh_live_once(uid)
    elif data == "yt:autoplay":
        s = await db.get_settings(uid)
        nxt = not s.get("autoplay", False)
        await db.update_settings(uid, autoplay=nxt)
        await _toast(cb, f"Autoplay: {'ON' if nxt else 'OFF'}")
        await _refresh_live_once(uid)
        cur = yt_mgr.get_current(uid)
        if not cur:
            cap, mk, _ = await _build_yt_view(uid, None)
            await _edit_card_cb(cb, cap, mk)
    elif data == "yt:skip":
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await _toast(cb, "VC Joiner Account nahi hai.")
            return
        prev = engine.current_vid.get(pdoc["_id"], "")
        _, m = await _play_next_or_autoplay(uid, pdoc["_id"], prev, chat_id=cb.message.chat.id, edit_msg=cb.message)
        await _toast(cb, m)
    elif data == "yt:stop":
        pdoc = await db.get_default_player(uid)
        yt_mgr.clear(uid)
        _stop_live(uid)
        if pdoc:
            await engine.stop_audio(uid, pdoc["_id"])
        await _toast(cb, "Stopped & queue cleared.")
        cap, mk, _ = await _build_yt_view(uid, None)
        await _edit_card_cb(cb, cap, mk)
    elif data == "yt:clear_q":
        yt_mgr.queues.pop(int(uid), None)
        await _toast(cb, "Queue cleared!")
        cur = yt_mgr.get_current(uid)
        now_txt = f"Now: {_esc(cur['title'])}" if cur else "Now: None"
        await _edit_card_cb(cb, f"📋 <b>ǫᴜᴇᴜᴇ</b>\n<blockquote>{now_txt}\nQueue khali hai.</blockquote>", kb.yt_queue_kb(bool(cur), False, autoplay_on=(await _is_yt_autoplay(uid)), stay_vc_on=(await _is_stay_vc(uid))))
    elif data == "yt:back_player":
        cur = yt_mgr.get_current(uid)
        if cur:
            await _present_yt_card(uid, cur, chat_id=cb.message.chat.id, edit_msg=cb.message)
        else:
            cap, mk, _ = await _build_yt_view(uid, None)
            await _edit_card_cb(cb, cap, mk)
    elif data == "yt:queue":
        _stop_live(uid)
        cur = yt_mgr.get_current(uid)
        q = yt_mgr.get_queue(uid)
        lines = [f"<b>Now:</b> {_esc(cur['title'])} (<code>{_esc(cur['duration'])}</code>)" if cur else "<b>Now:</b> None"]
        for i, t in enumerate(q[:12], 1):
            lines.append(f"{i}. {_esc(t['title'])} (<code>{_esc(t['duration'])}</code>)")
        await _edit_card_cb(cb, "📋 <b>ǫᴜᴇᴜᴇ</b>\n<blockquote>" + "\n".join(lines) + "</blockquote>", kb.yt_queue_kb(bool(cur), bool(q), queue=q, autoplay_on=(await _is_yt_autoplay(uid)), stay_vc_on=(await _is_stay_vc(uid))))

    # --- Accounts & Settings ---
    elif data in ("acc:add_pl", "acc:add_tr"):
        role = "player" if data == "acc:add_pl" else "tracker"
        p_txt = (
            "<blockquote><b>VC Joiner Account (Alt)</b> ka String Session paste karo. Paste karte hi delete ho jayega.</blockquote>"
            if role == "player"
            else "<blockquote><b>Mera Main Account (Track)</b> ka String Session paste karo. Paste karte hi delete ho jayega.</blockquote>"
        )
        STATE[uid] = {"step": "acc_str", "role": role}
        await _edit_card_cb(cb, p_txt, kb.cancel_kb("nav:add_acc"))
    elif data.startswith("acc:v:"):
        acc = await db.get_account(uid, data.split(":")[2])
        if not acc:
            await _toast(cb, "Account nahi mila.")
            return
        online = acc["_id"] in engine.clients
        in_vc = engine.in_vc.get(acc["_id"], False)
        role_txt = "VC Joiner (Alt)" if acc["role"] == "player" else "Main Tracker"
        await _edit_card_cb(cb, f"⚙ <b>{_esc(acc['label'])}</b>\n<blockquote>Role: <code>{role_txt}</code>\nStatus: <code>{'Online' if online else 'Offline'}</code> | VC: <code>{'Joined' if in_vc else 'Idle'}</code></blockquote>", kb.account_detail_kb(acc))
    elif data.startswith("acc:def:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if acc and acc["role"] == "player":
            await db.set_default_player(uid, aid)
            await _toast(cb, "Default VC Joiner set!")
            await _edit_card_cb(cb, f"<blockquote><b>{_esc(acc['label'])}</b> ab aapka active VC Joiner Account hai.</blockquote>", kb.account_detail_kb(acc))
    elif data.startswith("acc:del:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if acc:
            await _edit_card_cb(cb, f"<blockquote>Pakka <b>{_esc(acc['label'])}</b> ko delete karna hai?</blockquote>", kb.account_del_confirm_kb(aid))
    elif data.startswith("acc:delc:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if acc:
            await engine.stop_account(aid)
            await db.delete_account(uid, aid)
        await _toast(cb, "Deleted!")
        accs = await db.list_accounts(uid)
        await _edit_card_cb(cb, f"⚙ <b>ᴍʏ ᴀᴄᴄᴏᴜɴᴛꜱ</b> (<code>{len(accs)}</code>)", kb.accounts_kb(accs))
    elif data == "vc:follow":
        await _toast(cb, "VC dhoondh rahe hain...")
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await bot.send_message(cb.message.chat.id, "Pehle VC Joiner Account add karo.")
            return
        cid, title = await engine.find_user_vc(uid, force_dialogs=True)
        if not cid:
            await bot.send_message(cb.message.chat.id, "Aap kisi group ki VC mein nahi mile.")
            return
        ok, m = await engine.join_vc_silent(uid, pdoc["_id"], cid)
        if ok:
            await db.update_settings(uid, active_group=cid)
            await bot.send_message(cb.message.chat.id, f"<blockquote><code>{_esc(pdoc['label'])}</code> silently <b>{_esc(title)}</b> ki VC mein aa gaya.</blockquote>", reply_markup=kb.quick_vc_kb(), parse_mode=ParseMode.HTML)
        else:
            await bot.send_message(cb.message.chat.id, _esc(m))
    elif data == "vc:stop":
        yt_mgr.clear(uid)
        _stop_live(uid)
        pdoc = await db.get_default_player(uid)
        m = (await engine.stop_audio(uid, pdoc["_id"]))[1] if pdoc else "VC Joiner Account nahi hai."
        await _toast(cb, m)
    elif data == "vc:leave":
        _stop_live(uid)
        pdoc = await db.get_default_player(uid)
        m = (await engine.leave_vc(pdoc["_id"], manual=True))[1] if pdoc else "VC Joiner Account nahi hai."
        await _toast(cb, m)
    elif data == "vc:auto":
        s = await db.get_settings(uid)
        await db.update_settings(uid, auto_follow=not s.get("auto_follow", True))
        await _render_main(cb, uid)
    elif data == "vc:add_g":
        _stop_live(uid)
        STATE[uid] = {"step": "add_group"}
        await _edit_card_cb(cb, "<blockquote>Group ka <code>@username</code>, <code>t.me/...</code> link, ya <code>-100...</code> chat ID bhejo.</blockquote>", kb.cancel_kb("nav:main"))
    elif data == "set:log":
        _stop_live(uid)
        STATE[uid] = {"step": "set_log_ch"}
        await _edit_card_cb(cb, "<blockquote>Private Log Channel ID (<code>-100...</code>) bhejo ya wahan se message forward karo.</blockquote>", kb.cancel_kb("nav:main"))

    try:
        await cb.answer()
    except Exception:
        pass


@bot.on_message(ALLOWED_DM & (filters.voice | filters.audio | filters.document | filters.video_note))
async def on_media(_, msg):
    uid = msg.from_user.id
    if STATE.get(uid, {}).get("step") in ("acc_str", "set_log_ch", "add_admin"):
        return
    log_ch = await db.get_storage_log_channel(uid)
    if not log_ch:
        await msg.reply_text("Pehle Log Channel set karo.")
        return
    media = msg.voice or msg.audio or msg.video_note or msg.document
    if msg.document and not (msg.document.mime_type or "").startswith(("audio/", "video/")):
        return
    ext = "ogg"
    if msg.audio and msg.audio.file_name and "." in msg.audio.file_name:
        ext = msg.audio.file_name.rsplit(".", 1)[-1].lower()
    elif msg.document and msg.document.file_name and "." in msg.document.file_name:
        ext = msg.document.file_name.rsplit(".", 1)[-1].lower()
    elif msg.video_note:
        ext = "mp4"
    dur = float(getattr(media, "duration", 0) or 0)
    try:
        saved_msg = await msg.copy(log_ch)
    except Exception as e:
        await msg.reply_text(f"Log channel error: {e}")
        return
    STATE[uid] = {"step": "add_voice_name", "pending_voice": {"log_msg_id": saved_msg.id, "stored_chat_id": log_ch, "file_id": media.file_id, "ext": ext, "duration": dur}}
    await msg.reply_text("<blockquote>Audio mil gayi! Ab iska <b>naam</b> likhkar bhejo:</blockquote>", reply_markup=kb.cancel_kb("nav:voices"), parse_mode=ParseMode.HTML)


@bot.on_message(ALLOWED_DM & ~filters.command(CMD_LIST))
async def on_text(_, msg):
    uid = msg.from_user.id
    is_owner = (uid == int(OWNER_ID))
    st = STATE.get(uid)
    text = (msg.text or "").strip()
    if not text:
        return

    if not st:
        low = text.lower()
        if low.startswith(("play ", "vplay ", "yt ", "song ")):
            mode = "video" if low.startswith("vplay ") else "audio"
            query = text.split(None, 1)[1].strip()
            await _safe_del(msg)
            await _start_yt_track(uid, query, mode=mode, chat_id=msg.chat.id, by_name=msg.from_user.first_name or "User")
        elif low in ("skip", "next"):
            await cmd_yt_skip(_, msg)
        elif low == "pause":
            await cmd_pause(_, msg)
        elif low == "resume":
            await cmd_resume(_, msg)
        elif low in ("stop", "end"):
            await cmd_stop(_, msg)
        return

    step = st.get("step")
    if step == "add_admin" and is_owner:
        tid, name, uname = None, "", ""
        if msg.forward_from:
            tid, name, uname = msg.forward_from.id, msg.forward_from.first_name or "", msg.forward_from.username or ""
        elif text.isdigit():
            tid = int(text)
            try:
                uobj = await bot.get_users(tid)
                name, uname = uobj.first_name or "", uobj.username or ""
            except Exception:
                name = str(tid)
        if not tid:
            await msg.reply_text("Valid numeric Telegram User ID bhejo.")
            return
        if tid == int(OWNER_ID):
            STATE.pop(uid, None)
            await msg.reply_text("Aap pehle se Owner ho.", reply_markup=kb.admins_kb(await db.list_admins()))
            return
        doc = await db.add_admin(tid, name, uname)
        STATE.pop(uid, None)
        await msg.reply_text(f"Admin added: <b>{_esc(doc['name'])}</b> (<code>{tid}</code>)", reply_markup=kb.admins_kb(await db.list_admins()), parse_mode=ParseMode.HTML)
    elif step == "set_log_ch":
        cid = msg.forward_from_chat.id if msg.forward_from_chat else (int(text) if text.lstrip("-").isdigit() else None)
        if not cid:
            await msg.reply_text("Valid -100... ID bhejo ya message forward karo.")
            return
        await db.update_settings(uid, log_channel=cid)
        STATE.pop(uid, None)
        s = await db.get_settings(uid)
        await msg.reply_text(f"Log Channel set: <code>{cid}</code>", reply_markup=kb.main_kb(s, is_owner=is_owner), parse_mode=ParseMode.HTML)
    elif step == "add_voice_name":
        pv = st["pending_voice"]
        v = await db.add_voice(uid, text, pv["log_msg_id"], pv["file_id"], pv["ext"], pv["stored_chat_id"])
        if pv.get("duration"):
            await db.db().voices.update_one({"_id": v["_id"]}, {"$set": {"duration": float(pv["duration"])}})
            v["duration"] = float(pv["duration"])
        STATE.pop(uid, None)
        await _present_voice_card(uid, v, chat_id=msg.chat.id, by_name=msg.from_user.first_name or "Sarkar")
    elif step == "yt_query":
        STATE.pop(uid, None)
        await _safe_del(msg)
        await _start_yt_track(uid, text, mode="audio", chat_id=msg.chat.id, by_name=msg.from_user.first_name or "User")
    elif step == "add_group":
        invite = text if ("t.me/" in text or text.startswith("@")) else ""
        tdoc, pdoc = await db.get_tracker(uid), await db.get_default_player(uid)
        cl = (engine.clients.get(tdoc["_id"]) if tdoc else None) or (engine.clients.get(pdoc["_id"]) if pdoc else None)
        try:
            cid, title = (int(text) if text.lstrip("-").isdigit() else None), text
            if cl:
                try:
                    chat = await cl.get_chat(cid if cid else text)
                except Exception:
                    chat = await cl.join_chat(text)
                cid, title = chat.id, chat.title or str(chat.id)
                if getattr(chat, "username", None) and not invite:
                    invite = f"https://t.me/{chat.username}"
            if not cid:
                await msg.reply_text("Group resolve nahi hua.")
                return
            await db.add_group(uid, cid, title, invite)
            await db.update_settings(uid, active_group=cid)
            engine._register_chat_id(cid)
            STATE.pop(uid, None)
            s = await db.get_settings(uid)
            await msg.reply_text(f"Group saved: <b>{_esc(title)}</b> (<code>{cid}</code>)", reply_markup=kb.main_kb(s, is_owner=is_owner), parse_mode=ParseMode.HTML)
        except Exception as e:
            await msg.reply_text(f"Group error: {type(e).__name__}: {e}")
    elif step == "acc_str":
        role = st["role"]
        await _safe_del(msg)
        if len(text) < 50:
            await msg.reply_text("String session valid nahi lag raha.")
            return
        wait = await msg.reply_text("Session verify ho raha hai...")
        tmp = Client(f"tmp_v_{uid}", api_id=API_ID, api_hash=API_HASH, session_string=text, in_memory=True)
        try:
            await tmp.start()
            me = await tmp.get_me()
            await tmp.stop()
            acc = await db.add_account(uid, me.first_name or "Account", role, text, me.id, me.username or "")
            await engine.start_account(acc)
            STATE.pop(uid, None)
            s = await db.get_settings(uid)
            await wait.edit_text(f"<b>{_esc(acc['label'])}</b> save aur online ho gaya!", reply_markup=kb.main_kb(s, is_owner=is_owner), parse_mode=ParseMode.HTML)
        except Exception as e:
            try:
                await tmp.stop()
            except Exception:
                pass
            await wait.edit_text(f"Session error: {type(e).__name__}: {e}", reply_markup=kb.cancel_kb("nav:add_acc"))


async def _setup_bot_menu():
    try:
        await bot.set_bot_commands([
            BotCommand("start", "Open Music & Soundboard Panel"),
            BotCommand("play", "Play YouTube Audio in VC"),
            BotCommand("vplay", "Play YouTube Video in VC"),
            BotCommand("pause", "Pause Current Track"),
            BotCommand("resume", "Resume Paused Track"),
            BotCommand("skip", "Skip / Random Autoplay"),
            BotCommand("stop", "Stop Playback & Clear Queue"),
            BotCommand("loop", "Toggle Loop ON/OFF"),
            BotCommand("autoplay", "Toggle Random Autoplay ON/OFF"),
            BotCommand("replay", "Restart Current Track"),
            BotCommand("seek", "Seek Seconds (-20 / 20)"),
            BotCommand("queue", "Show Current Queue"),
            BotCommand("follow", "Follow Me Into Active VC"),
            BotCommand("leave", "Leave Voice Chat"),
            BotCommand("cancel", "Cancel Current Input"),
        ])
    except Exception as e:
        print(f"[set_bot_commands warn] {e}")


async def main():
    validate_config()
    ensure_silence_file()
    await db.migrate_legacy_to_owner()
    await db.load_admins_cache()
    await bot.start()
    await _setup_bot_menu()
    engine.set_bot(bot)
    engine.on_track_change = lambda u: asyncio.create_task(_refresh_live_once(u))
    engine.on_track_end = _handle_track_end
    await engine.load_all_accounts()
    watcher = asyncio.create_task(engine.auto_follow_loop())

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    print("Sarkar Music & Private VC Soundboard started!")
    try:
        await stop_event.wait()
    finally:
        for t in list(LIVE_TASKS.values()):
            t.cancel()
        watcher.cancel()
        await engine.stop_all()
        await bot.stop()


if __name__ == "__main__":
    asyncio.run(main())
