import asyncio, contextvars, functools, inspect, sys
from types import SimpleNamespace
from pyrogram import raw
import vc_guard as _vcg

_IN_AUTO_NEXT = contextvars.ContextVar("_IN_AUTO_NEXT", default=False)
_PLAY_EXACT_CBS = {"yt:play", "yt:replay", "yt:skip"}
_PLAY_PREFIX_CBS = ("v:open:", "p:play:", "p:replay:", "yt:qplay:")
_GROUP_KEYS = (
    "active_group", "active_chat", "group_id", "chat_id",
    "target_chat", "target_group", "vc_chat", "vc_group",
)
_LAST_LOG = {}
_R = {
    "bot": None, "db": None, "engine": None, "yt_mgr": None,
    "kb": None, "ParseMode": None, "last_yt_chat": {},
    "stay_pref": {}, "active_yt": {}, "clear_yt": None,
}

def init_refs(**kwargs):
    for k, v in kwargs.items():
        if v is not None:
            _R[k] = v

def _fmt_html(text):
    kb = _R.get("kb")
    if kb is not None and hasattr(kb, "small_caps_html"):
        try:
            return kb.small_caps_html(text)
        except Exception:
            pass
    return text

def _neg_cid(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        n = int(str(val).strip())
        return n if n < 0 else None
    except Exception:
        return None

def _pos_uid(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        n = int(str(val).strip())
        return n if n > 0 else None
    except Exception:
        return None

def should_block_af(uid=None):
    if _vcg.is_manual_leave():
        return False
    if not (_vcg.in_auto_follow() or _vcg.is_auto_caller()):
        return False
    return _vcg.is_stay(uid, allow_single_fallback=(uid is None))

def collect_clients(uid, accs):
    eng, bot, db, yt_mgr = _R["engine"], _R["bot"], _R["db"], _R["yt_mgr"]
    accs = accs or []
    tr = {str(a.get("_id")) for a in accs if a.get("role") == "tracker" and a.get("_id") is not None}
    pl = {str(a.get("_id")) for a in accs if a.get("role") == "player" and a.get("_id") is not None}
    ao = {str(k): int(v) for k, v in dict(getattr(eng, "acc_owner", None) or {}).items() if v is not None}
    uid_i, found, seen_o, seen_c = int(uid), [], set(), set()

    def _is_ub(o):
        if o is None or o is bot:
            return False
        if not (callable(getattr(o, "invoke", None)) and callable(getattr(o, "resolve_peer", None))):
            return False
        if not getattr(o, "is_connected", False) or getattr(o, "bot_token", None):
            return False
        me = getattr(o, "me", None)
        return not (me is not None and getattr(me, "is_bot", False))

    def _walk(o, depth, b_aid):
        if o is None or depth > 3 or id(o) in seen_o or o in (bot, db, yt_mgr):
            return
        if isinstance(o, (int, float, str, bytes, bool, range, type)):
            return
        if inspect.ismodule(o) or inspect.isfunction(o) or inspect.ismethod(o):
            return
        seen_o.add(id(o))
        if _is_ub(o):
            if id(o) not in seen_c:
                seen_c.add(id(o))
                as_ = str(b_aid) if b_aid is not None else ""
                ow = ao.get(as_)
                if ow is None or ow == uid_i:
                    prio = 0 if as_ in tr else (1 if as_ in pl else 2)
                    found.append((prio, as_, o))
            return
        if isinstance(o, dict):
            for k, v in list(o.items()):
                ks = str(k)
                _walk(v, depth + 1, ks if (ks in ao or ks in tr or ks in pl) else b_aid)
            return
        if isinstance(o, (list, tuple, set)):
            for v in list(o):
                _walk(v, depth + 1, b_aid)
            return
        mod = str(getattr(type(o), "__module__", "") or "")
        if mod.startswith(("pyrogram", "pymongo", "motor", "PIL", "urllib", "aiohttp", "asyncio", "json", "re")):
            return
        d = getattr(o, "__dict__", None)
        if isinstance(d, dict):
            for k, v in list(d.items()):
                if not str(k).startswith("__"):
                    _walk(v, depth + 1, b_aid)

    _walk(eng, 0, None)
    found.sort(key=lambda x: x[0])
    return found, tr, pl

async def sync_aliases(uid):
    u, db, eng = int(uid), _R["db"], _R["engine"]
    try:
        accs = await db.list_accounts(u) if db is not None else []
    except Exception:
        accs = []
    for a in accs:
        _vcg.register_alias(a.get("_id"), u)
        for fk in ("user_id", "tg_id", "account_id", "peer_id"):
            tid = _pos_uid(a.get(fk))
            if tid:
                _vcg.register_alias(tid, u)
    for aid, ow in list(dict(getattr(eng, "acc_owner", None) or {}).items()):
        if int(ow) == u:
            _vcg.register_alias(aid, u)
    lch = _R["last_yt_chat"].get(u)
    if lch:
        _vcg.register_alias(lch, u)
    for _, aid_s, cli in collect_clients(u, accs)[0]:
        if aid_s:
            _vcg.register_alias(aid_s, u)
        me = getattr(cli, "me", None)
        if me is not None and getattr(me, "id", None):
            _vcg.register_alias(int(me.id), u)

async def is_stay_vc(uid):
    u, sp, db = int(uid), _R["stay_pref"], _R["db"]
    if u in sp:
        val = bool(sp[u])
        _vcg.set_stay(u, val)
        return val
    try:
        s = await db.get_settings(u)
        val = bool(s.get("stay_vc", False))
    except Exception:
        val = _vcg.is_stay(u, allow_single_fallback=False)
    sp[u] = val
    _vcg.set_stay(u, val)
    return val

async def set_stay_vc(uid, val):
    u, b = int(uid), bool(val)
    _R["stay_pref"][u] = b
    _vcg.set_stay(u, b)
    await sync_aliases(u)
    try:
        await _R["db"].update_settings(u, stay_vc=b)
    except Exception as e:
        print(f"[STAY_VC] db save err: {e}")
    print(f"[STAY_VC] SET uid={u} stay_vc={b}")

def mask_settings_fn(orig_fn, label):
    while hasattr(orig_fn, "__wrapped__"):
        orig_fn = orig_fn.__wrapped__
    @functools.wraps(orig_fn)
    async def _gs_v3(uid, *args, **kwargs):
        res = await orig_fn(uid, *args, **kwargs)
        if isinstance(res, dict):
            try:
                ui = _vcg.resolve_uid(uid)
                if ui is not None:
                    sp = _R["stay_pref"]
                    if "stay_vc" in res and ui not in sp:
                        sp[ui] = bool(res["stay_vc"])
                        _vcg.set_stay(ui, bool(res["stay_vc"]))
                    if should_block_af(ui):
                        out = dict(res)
                        out["auto_follow"] = False
                        c = _LAST_LOG.get(ui, 0)
                        if c % 15 == 0:
                            print(f"[STAY_VC] {label}.get_settings -> auto_follow=False uid={ui}")
                        _LAST_LOG[ui] = c + 1
                        return out
            except Exception:
                pass
        return res
    _gs_v3._sarkar_gs_v3 = True
    return _gs_v3


def install_stay_vc_guard():
    eng, bot, db = _R["engine"], _R["bot"], _R["db"]
    if eng is None:
        print("[STAY_VC] engine ref missing")
        return

    # 1) auto_follow_loop ko _vcg.auto_follow_ctx() se wrap karo
    if hasattr(eng, "auto_follow_loop") and not getattr(eng, "_sarkar_loop_v3", False):
        orig_loop = eng.auto_follow_loop
        while hasattr(orig_loop, "__wrapped__"):
            orig_loop = orig_loop.__wrapped__
        if inspect.iscoroutinefunction(orig_loop):
            @functools.wraps(orig_loop)
            async def _loop_v3(*args, **kwargs):
                with _vcg.auto_follow_ctx():
                    return await orig_loop(*args, **kwargs)
            eng.auto_follow_loop = _loop_v3
            eng._sarkar_loop_v3 = True
            print("[STAY_VC] auto_follow_loop wrapped V3")

    # 2) db / engine.db / engine module get_settings mask
    targets = []
    if db is not None:
        targets.append((db, "db"))
    eng_db = getattr(eng, "db", None)
    if eng_db is not None and eng_db is not db:
        targets.append((eng_db, "engine.db"))
    if "db" in sys.modules and sys.modules["db"] is not db:
        targets.append((sys.modules["db"], "sys.db"))
    for obj, lbl in targets:
        gs = getattr(obj, "get_settings", None)
        if callable(gs) and inspect.iscoroutinefunction(gs) and not getattr(gs, "_sarkar_gs_v3", False):
            obj.get_settings = mask_settings_fn(gs, lbl)
            print(f"[STAY_VC] {lbl}.get_settings masked V3")
    eng_mod = sys.modules.get(type(eng).__module__)
    if eng_mod is not None:
        mgs = getattr(eng_mod, "get_settings", None)
        if callable(mgs) and inspect.iscoroutinefunction(mgs) and not getattr(mgs, "_sarkar_gs_v3", False):
            eng_mod.get_settings = mask_settings_fn(mgs, "eng_mod")
            print("[STAY_VC] eng_mod.get_settings masked V3")

    # 3) Class-level PyTgCalls leave_call / leave_group_call guard
    try:
        from pytgcalls import PyTgCalls as _PTG
        for mn in ("leave_call", "leave_group_call"):
            orig_m = getattr(_PTG, mn, None)
            if callable(orig_m) and inspect.iscoroutinefunction(orig_m) and not getattr(orig_m, "_sarkar_ptg_v3", False):
                def _mk_ptg(fn, mname):
                    @functools.wraps(fn)
                    async def _ptg_v3(*args, **kwargs):
                        cid = kwargs.get("chat_id")
                        if cid is None and len(args) > 1:
                            cid = args[1]
                        uid = _vcg.resolve_uid(cid)
                        if should_block_af(uid):
                            print(f"[STAY_VC] BLOCKED PyTgCalls.{mname}(cid={cid}, uid={uid})")
                            return None
                        return await fn(*args, **kwargs)
                    _ptg_v3._sarkar_ptg_v3 = True
                    return _ptg_v3
                setattr(_PTG, mn, _mk_ptg(orig_m, mn))
                print(f"[STAY_VC] PyTgCalls.{mn} guarded V3")
    except Exception as e:
        print(f"[STAY_VC] PyTgCalls hook skip: {e}")

    # 4) Class-level Pyrogram raw LeaveGroupCall guard
    try:
        from pyrogram import Client as _PClient
        orig_inv = getattr(_PClient, "invoke", None)
        if callable(orig_inv) and inspect.iscoroutinefunction(orig_inv) and not getattr(orig_inv, "_sarkar_inv_v3", False):
            @functools.wraps(orig_inv)
            async def _inv_v3(*args, **kwargs):
                q = args[1] if len(args) > 1 else kwargs.get("query")
                if q is not None and type(q).__name__ == "LeaveGroupCall":
                    cli = args[0] if args else None
                    me_id = getattr(getattr(cli, "me", None), "id", None)
                    uid = _vcg.resolve_uid(me_id)
                    if should_block_af(uid):
                        print(f"[STAY_VC] BLOCKED raw LeaveGroupCall(me={me_id}, uid={uid})")
                        return None
                return await orig_inv(*args, **kwargs)
            _inv_v3._sarkar_inv_v3 = True
            _PClient.invoke = _inv_v3
            print("[STAY_VC] Pyrogram LeaveGroupCall guarded V3")
    except Exception as e:
        print(f"[STAY_VC] Client.invoke hook skip: {e}")

    # 5) Engine stop/leave/follow/join methods guard
    if not getattr(eng, "_sarkar_eng_v3", False):
        skip = {
            "auto_follow_loop", "play_yt_track", "play_voice",
            "toggle_loop", "get_position", "start", "stop", "close", "shutdown",
        }
        wrapped = []
        for name in dir(eng):
            if name.startswith("__") or name in skip:
                continue
            low = name.lower()
            is_sl = (name in ("stop_audio", "_stop_audio")) or ("leave" in low) or ("disconnect" in low) or ("stop" in low and "loop" not in low)
            is_sw = ("join" in low) or ("follow" in low) or ("switch" in low) or ("move" in low)
            if not (is_sl or is_sw):
                continue
            attr = getattr(eng, name, None)
            if not callable(attr) or not inspect.iscoroutinefunction(attr):
                continue
            while hasattr(attr, "__wrapped__"):
                attr = attr.__wrapped__

            def _mk_eng(fn, fn_name, sl_flag):
                @functools.wraps(fn)
                async def _ev3(*args, **kwargs):
                    uid = None
                    for k in ("uid", "owner_id", "user_id", "aid"):
                        if kwargs.get(k) is not None:
                            uid = _vcg.resolve_uid(kwargs[k])
                            if uid is not None:
                                break
                    if uid is None:
                        for a in args:
                            uid = _vcg.resolve_uid(a)
                            if uid is not None:
                                break
                    if should_block_af(uid):
                        print(f"[STAY_VC] BLOCKED engine.{fn_name}(uid={uid})")
                        return None if (fn_name == "stop_audio" or "leave" in fn_name) else (False, "stay_vc_on")
                    if sl_flag and not _vcg.is_manual_leave() and (_vcg.in_auto_follow() or _vcg.is_auto_caller()):
                        clr = _R.get("clear_yt")
                        if uid is not None and callable(clr):
                            clr(uid)
                    return await fn(*args, **kwargs)
                return _ev3

            setattr(eng, name, _mk_eng(attr, name, is_sl))
            wrapped.append(name)
        eng._sarkar_eng_v3 = True
        print(f"[STAY_VC] engine V3 guard: {wrapped}")

    # 6) auto_follow leave notification suppress
    orig_send = getattr(bot, "send_message", None) if bot is not None else None
    if callable(orig_send) and inspect.iscoroutinefunction(orig_send) and not getattr(orig_send, "_sarkar_send_v3", False):
        @functools.wraps(orig_send)
        async def _send_v3(*args, **kwargs):
            if not _vcg.is_manual_leave() and (_vcg.in_auto_follow() or _vcg.is_auto_caller()):
                txt = str(kwargs.get("text", args[1] if len(args) > 1 else "") or "").lower()
                cid = kwargs.get("chat_id", args[0] if len(args) > 0 else None)
                has_af = any(k in txt for k in ("auto-follow", "auto follow", "ᴀᴜᴛᴏ-ꜰᴏʟʟᴏᴡ", "ᴀᴜᴛᴏ ꜰᴏʟʟᴏᴡ"))
                has_lv = any(k in txt for k in ("leave", "left", "nikal", "chhod", "disconnect", "band", "ʟᴇᴀᴠᴇ", "ʟᴇꜰᴛ"))
                if has_af and has_lv and _vcg.is_stay(_vcg.resolve_uid(cid), allow_single_fallback=True):
                    print(f"[STAY_VC] suppressed notify: {txt[:60]!r}")
                    return SimpleNamespace(id=0, message_id=0, chat=SimpleNamespace(id=cid))
            return await orig_send(*args, **kwargs)
        _send_v3._sarkar_send_v3 = True
        bot.send_message = _send_v3


async def _collect_chats(uid, settings, hint_cid, tr, pl):
    chats, seen = [], set()
    def _add(v):
        c = _neg_cid(v)
        if c is not None and c not in seen:
            seen.add(c)
            chats.append(c)
    _add(hint_cid)
    for k, v in (settings or {}).items():
        kl = str(k).lower()
        if any(x in kl for x in ("log", "channel", "dump", "storage")):
            continue
        if any(x in kl for x in ("group", "chat", "vc")):
            _add(v)
    db, eng = _R["db"], _R["engine"]
    for mn in ("list_groups", "get_groups"):
        fn = getattr(db, mn, None)
        if callable(fn):
            try:
                res = fn(uid)
                if inspect.isawaitable(res):
                    res = await res
                for it in (res or []):
                    if isinstance(it, dict):
                        for gk in ("chat_id", "group_id", "_id", "id"):
                            _add(it.get(gk))
                    else:
                        _add(it)
            except Exception:
                pass
    all_a = tr | pl
    for an, val in list(getattr(eng, "__dict__", {}).items()):
        al = str(an).lower()
        if isinstance(val, dict) and any(t in al for t in ("chat", "group", "vc")) and "log" not in al:
            for k, v in list(val.items()):
                if str(k) in all_a:
                    _add(v)
    _add(_R["last_yt_chat"].get(int(uid)))
    return chats


async def _check_call_members(cli, cid, user_ids, asst_ids):
    try:
        peer = await cli.resolve_peer(int(cid))
        if isinstance(peer, raw.types.InputPeerChannel):
            ch = raw.types.InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)
            full = await cli.invoke(raw.functions.channels.GetFullChannel(channel=ch))
        elif isinstance(peer, raw.types.InputChannel):
            full = await cli.invoke(raw.functions.channels.GetFullChannel(channel=peer))
        elif isinstance(peer, raw.types.InputPeerChat):
            full = await cli.invoke(raw.functions.messages.GetFullChat(chat_id=peer.chat_id))
        else:
            return "no_call"
        call = getattr(getattr(full, "full_chat", None), "call", None)
        if call is None:
            return "no_call"
        off, saw_a = "", False
        for _ in range(3):
            res = await cli.invoke(raw.functions.phone.GetGroupParticipants(
                call=call, ids=[], sources=[], offset=off, limit=100
            ))
            parts = getattr(res, "participants", None) or []
            for p in parts:
                if getattr(p, "left", False):
                    continue
                pu = getattr(getattr(p, "peer", None), "user_id", None)
                if pu is not None:
                    pi = int(pu)
                    if pi in user_ids:
                        return "user_in_vc"
                    if pi in asst_ids:
                        saw_a = True
            nxt = getattr(res, "next_offset", "") or ""
            if not nxt or nxt == off or len(parts) < 100:
                break
            off = nxt
        return "assistant_in_vc" if saw_a else "call_without_us"
    except Exception as e:
        el = f"{type(e).__name__}: {e}".lower()
        return "no_call" if any(k in el for k in ("groupcall_invalid", "call_not_found")) else "error"


async def find_any_active_vc(uid, hint_cid=None):
    u, db, eng = int(uid), _R["db"], _R["engine"]
    try:
        accs = await db.list_accounts(u) if db is not None else []
    except Exception:
        accs = []
    try:
        settings = await db.get_settings(u) if db is not None else {}
    except Exception:
        settings = {}
    clients, tr, pl = collect_clients(u, accs)
    if not clients:
        return None, "no_client"
    user_ids, asst_ids = {u}, set()
    for a in accs:
        tgt = user_ids if a.get("role") == "tracker" else asst_ids
        for fk in ("user_id", "tg_id", "account_id", "peer_id"):
            tid = _pos_uid(a.get(fk))
            if tid:
                tgt.add(tid)
                _vcg.register_alias(tid, u)
    for prio, _, cli in clients:
        me = getattr(cli, "me", None)
        if me is None:
            try:
                me = await cli.get_me()
            except Exception:
                me = None
        if me is not None and getattr(me, "id", None) and not getattr(me, "is_bot", False):
            mid = int(me.id)
            (user_ids if prio == 0 else asst_ids).add(mid)
            _vcg.register_alias(mid, u)
    cands = await _collect_chats(u, settings, hint_cid, tr, pl)
    checked, saw_ok = set(), False
    for cid in cands:
        checked.add(cid)
        for _, _, cli in clients:
            st = await _check_call_members(cli, cid, user_ids, asst_ids)
            if st in ("user_in_vc", "assistant_in_vc"):
                _vcg.register_alias(cid, u)
                return cid, st
            if st in ("call_without_us", "no_call"):
                saw_ok = True
                break
    async def _scan():
        nonlocal saw_ok
        n = 0
        for _, _, cli in clients[:2]:
            try:
                async for dlg in cli.get_dialogs(limit=25):
                    ch = getattr(dlg, "chat", None)
                    if not ch or "group" not in str(getattr(ch, "type", "")).lower():
                        continue
                    cid = _neg_cid(getattr(ch, "id", None))
                    if cid is None or cid in checked:
                        continue
                    checked.add(cid)
                    n += 1
                    st = await _check_call_members(cli, cid, user_ids, asst_ids)
                    if st in ("user_in_vc", "assistant_in_vc"):
                        _vcg.register_alias(cid, u)
                        return cid, st
                    if st in ("call_without_us", "no_call"):
                        saw_ok = True
                    if n >= 15:
                        return None, None
            except Exception:
                continue
        return None, None
    try:
        fc, fst = await asyncio.wait_for(_scan(), timeout=8.0)
        if fc is not None:
            return fc, fst
    except Exception:
        pass
    if not saw_ok:
        for aid in pl:
            if getattr(eng, "in_vc", {}).get(aid) and getattr(eng, "playing", {}).get(aid):
                return _neg_cid(hint_cid), "active_fallback"
    return None, "none_in_vc"


async def sync_target_group(uid, chat_id):
    cid = _neg_cid(chat_id)
    if cid is None:
        return
    u = int(uid)
    _vcg.register_alias(cid, u)
    _R["last_yt_chat"][u] = cid
    try:
        s = await _R["db"].get_settings(u)
        upd = {k: cid for k in _GROUP_KEYS if k in s and _neg_cid(s.get(k)) != cid}
        if upd:
            await _R["db"].update_settings(u, **upd)
    except Exception:
        pass


async def require_user_in_vc(uid, hint_cid=None):
    found_cid, reason = await find_any_active_vc(uid, hint_cid=hint_cid)
    if reason in ("user_in_vc", "assistant_in_vc", "active_fallback"):
        return True, found_cid, ""
    if reason == "no_client":
        return False, None, (
            "✖ <b>ᴋᴏɪ ᴀᴄᴄᴏᴜɴᴛ ᴏɴʟɪɴᴇ ɴᴀʜɪ ʜᴀɪ</b>\n"
            "<blockquote>▸ ᴘᴇʜʟᴇ ᴀᴘɴᴀ ᴀᴄᴄᴏᴜɴᴛ ᴀᴅᴅ ᴋᴀʀᴏ.</blockquote>"
        )
    clr = _R.get("clear_yt")
    if callable(clr):
        clr(int(uid))
    return False, None, (
        "✖ <b>ᴋᴏɪ ᴀᴄᴄᴏᴜɴᴛ ᴠᴄ ᴘᴀʀ ɴᴀʜɪ ʜᴀɪ</b>\n"
        "<blockquote>▸ ᴀᴀᴘ ᴀᴜʀ ᴀꜱꜱɪꜱᴛᴀɴᴛ ᴅᴏɴᴏ ᴠᴄ ꜱᴇ ʙᴀʜᴀʀ ʜᴀɪɴ.\n"
        "▸ ᴘᴇʜʟᴇ ᴋɪꜱɪ ɢʀᴏᴜᴘ ᴠᴄ ᴍᴇɪɴ ᴊᴀᴏ, ᴛᴀʙʜɪ ᴘʟᴀʏ ʜᴏɢᴀ.</blockquote>"
    )


async def guard_play_cb(cb, uid, data):
    d = str(data or "")
    if d not in _PLAY_EXACT_CBS and not d.startswith(_PLAY_PREFIX_CBS):
        return True
    chat_obj = getattr(getattr(cb, "message", None), "chat", None)
    hint = getattr(chat_obj, "id", None)
    ok_vc, found_cid, err_html = await require_user_in_vc(uid, hint_cid=hint)
    if ok_vc:
        if found_cid is not None:
            await sync_target_group(uid, found_cid)
        return True
    try:
        await cb.answer("✖ Koi account VC par nahi hai! Pehle VC join karo.", show_alert=True)
    except Exception:
        pass
    if hint is not None:
        try:
            await _R["bot"].send_message(hint, _fmt_html(err_html), parse_mode=_R["ParseMode"].HTML)
        except Exception:
            pass
    return False


async def play_yt_with_auto_ctx(uid, track, aid=None, is_auto_event=False, **kwargs):
    eng = _R["engine"]
    if is_auto_event and aid and getattr(eng, "in_vc", {}).get(aid, False):
        tok = _IN_AUTO_NEXT.set(True)
        try:
            return await eng.play_yt_track(uid, track, aid=aid, **kwargs)
        finally:
            _IN_AUTO_NEXT.reset(tok)
    return await eng.play_yt_track(uid, track, aid=aid, **kwargs)


def install_vc_target_guard():
    eng = _R["engine"]
    if eng is None or getattr(eng, "_sarkar_vct_v3", False):
        return
    for mn in ("play_yt_track", "play_voice"):
        orig = getattr(eng, mn, None)
        if not callable(orig) or not inspect.iscoroutinefunction(orig):
            continue
        while hasattr(orig, "__wrapped__"):
            orig = orig.__wrapped__

        def _mk_pg(fn, fn_name):
            @functools.wraps(fn)
            async def _pg(*args, **kwargs):
                if _IN_AUTO_NEXT.get():
                    return await fn(*args, **kwargs)
                uid_val = kwargs.get("uid")
                if uid_val is None and args and isinstance(args[0], int) and args[0] > 0:
                    uid_val = args[0]
                if uid_val is not None:
                    ok_vc, found_cid, _ = await require_user_in_vc(int(uid_val))
                    if not ok_vc:
                        print(f"[VC_TARGET] blocked engine.{fn_name}(uid={uid_val})")
                        return False, "Koi account VC par nahi hai — pehle VC join karo."
                    if found_cid is not None:
                        await sync_target_group(int(uid_val), found_cid)
                return await fn(*args, **kwargs)
            return _pg

        setattr(eng, mn, _mk_pg(orig, mn))
    eng._sarkar_vct_v3 = True
    print("[VC_TARGET] V3 guard installed")
