import contextvars, functools, inspect, os, re
import voice_ai as _vai

try:
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
except Exception:
    InlineKeyboardButton, InlineKeyboardMarkup = None, None

_INPLACE = contextvars.ContextVar("_SARKAR_INPLACE", default=None)
_BACK_CB_CACHE = {"val": None}
_SKIP_BACK_WORDS = ("back", "ʙᴀᴄᴋ", "⬅", "◀", "🔙", "home")
_SKIP_BACK_CBS = ("back", "home", "menu:home", "main:menu")


def _detect_back_cb(kb=None):
    if _BACK_CB_CACHE["val"]:
        return _BACK_CB_CACHE["val"]
    txt = ""
    try:
        path = inspect.getfile(kb) if kb is not None else "keyboards.py"
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                txt = f.read()
    except Exception:
        pass
    cbs = [c for c in re.findall(r'callback_data\s*=\s*["\']([^"\'{}]+)["\']', txt) if c != "vai:toggle"]
    for pref in ("menu:home", "nav:home", "home", "main", "menu", "back", "start", "v:list", "v:menu", "panel:home"):
        if pref in cbs:
            _BACK_CB_CACHE["val"] = pref
            return pref
    for c in cbs:
        cl = c.lower()
        if any(k in cl for k in ("back", "home", "main", "menu")):
            _BACK_CB_CACHE["val"] = c
            return c
    _BACK_CB_CACHE["val"] = "vai:back"
    return _BACK_CB_CACHE["val"]


def vai_btn_label():
    return "🎙 ᴠᴏɪᴄᴇ ᴀɪ: ᴏɴ" if _vai.is_enabled() else "🎙 ᴠᴏɪᴄᴇ ᴀɪ: ᴏꜰꜰ"


def _btn_data(b):
    if isinstance(b, dict):
        return str(b.get("callback_data") or "")
    return str(getattr(b, "callback_data", None) or "")


def _btn_text(b):
    if isinstance(b, dict):
        return str(b.get("text") or "")
    return str(getattr(b, "text", None) or "")


def _get_rows(markup):
    if isinstance(markup, dict) and isinstance(markup.get("inline_keyboard"), list):
        return [list(r) for r in markup["inline_keyboard"]], "dict"
    ik = getattr(markup, "inline_keyboard", None)
    if isinstance(ik, (list, tuple)):
        return [list(r) for r in ik], "obj"
    return None, None


def _build_markup(rows, kind):
    if kind == "dict":
        return {"inline_keyboard": rows}
    if InlineKeyboardMarkup is not None:
        return InlineKeyboardMarkup(rows)
    return None


def _make_btn(text, cb_data, kind):
    if kind == "dict":
        return {"text": text, "callback_data": cb_data}
    return InlineKeyboardButton(text, callback_data=cb_data)


def _has_back(rows):
    for row in rows:
        for b in row:
            t = _btn_text(b).lower()
            d = _btn_data(b).lower()
            if any(w in t for w in _SKIP_BACK_WORDS) or any(w in d for w in _SKIP_BACK_CBS):
                return True
    return False


def inject_vai_toggle(markup):
    rows, kind = _get_rows(markup)
    if rows is None:
        return markup
    lbl = vai_btn_label()
    found = False
    for row in rows:
        for i, b in enumerate(row):
            if _btn_data(b) == "vai:toggle":
                row[i] = _make_btn(lbl, "vai:toggle", kind)
                found = True
    if not found:
        rows.append([_make_btn(lbl, "vai:toggle", kind)])
    return _build_markup(rows, kind) or markup


def ensure_back_btn(markup, kb=None):
    rows, kind = _get_rows(markup)
    if rows is None or _has_back(rows):
        return markup
    rows.append([_make_btn("⬅ ʙᴀᴄᴋ", _detect_back_cb(kb), kind)])
    return _build_markup(rows, kind) or markup


async def sync_from_db(db, owner_id):
    try:
        s = await db.get_settings(int(owner_id))
        if isinstance(s, dict) and "voice_ai" in s:
            _vai.set_cfg(enabled=bool(s["voice_ai"]))
            print(f"[VAI_UI] synced voice_ai={bool(s['voice_ai'])} from DB")
            return bool(s["voice_ai"])
    except Exception as e:
        print(f"[VAI_UI] db sync skip: {e}")
    return _vai.is_enabled()


async def toggle_vai(db, owner_id):
    nxt = not _vai.is_enabled()
    _vai.set_cfg(enabled=nxt)
    if not nxt:
        try:
            import vc_live_listen as _vcl
            _vcl._BUFS.clear()
        except Exception:
            pass
    try:
        await db.update_settings(int(owner_id), voice_ai=nxt)
    except Exception as e:
        print(f"[VAI_UI] db save skip: {e}")
    print(f"[VAI_UI] Voice AI toggled -> {'ON' if nxt else 'OFF'}")
    return nxt


def _extract_arg(args, kwargs, idx, key, default=None):
    return kwargs[key] if key in kwargs else (args[idx] if len(args) > idx else default)


def _patch_delete(bot):
    try:
        from pyrogram.types import Message as _PMsg
        orig_del = getattr(_PMsg, "delete", None)
        if callable(orig_del) and not getattr(orig_del, "_sarkar_vai_del", False):
            @functools.wraps(orig_del)
            async def _del_w(self, *args, **kwargs):
                st = _INPLACE.get()
                if st and st["mode"] == "next":
                    cid = getattr(getattr(self, "chat", None), "id", None)
                    mid = getattr(self, "id", None)
                    if cid is not None and mid is not None and int(cid) == st["chat_id"] and int(mid) == st["msg_id"]:
                        print(f"[VAI_UI] blocked msg.delete cid={cid} mid={mid}")
                        return True
                return await orig_del(self, *args, **kwargs)
            _del_w._sarkar_vai_del = True
            _PMsg.delete = _del_w
    except Exception as e:
        print(f"[VAI_UI] Message.delete hook skip: {e}")

    orig_dm = getattr(bot, "delete_messages", None)
    if callable(orig_dm) and not getattr(orig_dm, "_sarkar_vai_dm", False):
        @functools.wraps(orig_dm)
        async def _dm_w(*args, **kwargs):
            st = _INPLACE.get()
            if st and st["mode"] == "next":
                cid = _extract_arg(args, kwargs, 0, "chat_id")
                mids = _extract_arg(args, kwargs, 1, "message_ids")
                try:
                    if cid is not None and int(cid) == st["chat_id"]:
                        if isinstance(mids, (list, tuple)):
                            rest = [m for m in mids if int(m) != st["msg_id"]]
                            if not rest:
                                return True
                            if "message_ids" in kwargs:
                                kwargs["message_ids"] = rest
                            else:
                                args = (args[0], rest) + args[2:]
                        elif mids is not None and int(mids) == st["msg_id"]:
                            return True
                except Exception:
                    pass
            return await orig_dm(*args, **kwargs)
        _dm_w._sarkar_vai_dm = True
        bot.delete_messages = _dm_w


def _patch_senders(bot, kb):
    orig_send = getattr(bot, "send_message", None)
    if callable(orig_send) and not getattr(orig_send, "_sarkar_vai_sm", False):
        @functools.wraps(orig_send)
        async def _sm_w(*args, **kwargs):
            st = _INPLACE.get()
            if st:
                cid = _extract_arg(args, kwargs, 0, "chat_id")
                if cid is not None and int(cid) == st["chat_id"]:
                    if kwargs.get("reply_markup") is not None:
                        kwargs["reply_markup"] = ensure_back_btn(kwargs["reply_markup"], kb)
                    if st["mode"] == "next" and not st["card_done"]:
                        txt = str(_extract_arg(args, kwargs, 1, "text", "") or "")
                        ekw = {}
                        for k in ("reply_markup", "parse_mode", "disable_web_page_preview"):
                            if k in kwargs:
                                ekw[k] = kwargs[k]
                        orig_m = st["msg"]
                        has_media = any(getattr(orig_m, a, None) for a in ("photo", "audio", "voice", "video", "document", "animation"))
                        try:
                            if has_media and len(txt) <= 1024:
                                ekw.pop("disable_web_page_preview", None)
                                res = await orig_m.edit_caption(caption=txt, **ekw)
                            elif not has_media:
                                res = await orig_m.edit_text(text=txt, **ekw)
                            else:
                                res = None
                            if res is not None:
                                if kwargs.get("reply_markup") is not None:
                                    st["card_done"] = True
                                return res
                        except Exception as e:
                            if "not modified" in str(e).lower():
                                if kwargs.get("reply_markup") is not None:
                                    st["card_done"] = True
                                return orig_m
                            print(f"[VAI_UI] in-place fallback: {type(e).__name__}: {e}")
            return await orig_send(*args, **kwargs)
        _sm_w._sarkar_vai_sm = True
        bot.send_message = _sm_w

    for mn in ("send_audio", "send_voice", "send_photo"):
        orig_m = getattr(bot, mn, None)
        if not callable(orig_m) or getattr(orig_m, "_sarkar_vai_md", False):
            continue
        def _mk_md(fn, mname):
            @functools.wraps(fn)
            async def _md_w(*args, **kwargs):
                st = _INPLACE.get()
                if st:
                    cid = _extract_arg(args, kwargs, 0, "chat_id")
                    if cid is not None and int(cid) == st["chat_id"]:
                        if kwargs.get("reply_markup") is not None:
                            kwargs["reply_markup"] = ensure_back_btn(kwargs["reply_markup"], kb)
                        if st["mode"] == "next" and not st["card_done"] and mname in ("send_photo", "send_audio"):
                            om = st["msg"]
                            kind = "photo" if mname == "send_photo" else "audio"
                            media = _extract_arg(args, kwargs, 1, kind)
                            if media is not None and getattr(om, kind, None):
                                try:
                                    from pyrogram.types import InputMediaAudio, InputMediaPhoto
                                    cls = InputMediaPhoto if kind == "photo" else InputMediaAudio
                                    cap = kwargs.get("caption")
                                    pm = kwargs.get("parse_mode")
                                    im = cls(media, caption=cap, parse_mode=pm) if pm is not None else cls(media, caption=cap)
                                    res = await om.edit_media(im, reply_markup=kwargs.get("reply_markup"))
                                    st["card_done"] = True
                                    return res
                                except Exception as e:
                                    if "not modified" in str(e).lower():
                                        st["card_done"] = True
                                        return om
                                    print(f"[VAI_UI] media edit fallback: {e}")
                return await fn(*args, **kwargs)
            _md_w._sarkar_vai_md = True
            return _md_w
        setattr(bot, mn, _mk_md(orig_m, mn))

    orig_emt = getattr(bot, "edit_message_text", None)
    if callable(orig_emt) and not getattr(orig_emt, "_sarkar_vai_emt", False):
        @functools.wraps(orig_emt)
        async def _emt_w(*args, **kwargs):
            st = _INPLACE.get()
            if st and kwargs.get("reply_markup") is not None:
                kwargs["reply_markup"] = ensure_back_btn(kwargs["reply_markup"], kb)
            return await orig_emt(*args, **kwargs)
        _emt_w._sarkar_vai_emt = True
        bot.edit_message_text = _emt_w


def _wrap_kb(kb):
    if kb is None:
        return [], []
    tog_hits, back_hits = [], []
    for name in dir(kb):
        if name.startswith("_"):
            continue
        fn = getattr(kb, name, None)
        if not callable(fn) or inspect.isclass(fn) or getattr(fn, "_sarkar_vai_kb", False):
            continue
        nl = name.lower()
        add_tog = any(k in nl for k in ("start_kb", "main_kb", "home_kb", "menu_kb", "setting", "panel_kb", "dash_kb")) and not any(x in nl for x in ("yt_", "queue", "confirm"))
        add_bck = any(k in nl for k in ("rand", "voice_play", "player_kb", "p_kb", "v_play", "vc_play"))
        if not (add_tog or add_bck):
            continue

        def _mk(f, t_flag, b_flag):
            @functools.wraps(f)
            def _kb_w(*args, **kwargs):
                res = f(*args, **kwargs)
                if t_flag:
                    res = inject_vai_toggle(res)
                if b_flag:
                    res = ensure_back_btn(res, kb)
                return res
            _kb_w._sarkar_vai_kb = True
            return _kb_w

        setattr(kb, name, _mk(fn, add_tog, add_bck))
        if add_tog:
            tog_hits.append(name)
        if add_bck:
            back_hits.append(name)
    return tog_hits, back_hits


def _wrap_callbacks(bot):
    groups = getattr(getattr(bot, "dispatcher", None), "groups", None)
    if not isinstance(groups, dict):
        return 0
    cnt = 0
    for grp, handlers in list(groups.items()):
        if int(grp) < 0:
            continue
        for h in list(handlers):
            if "CallbackQuery" not in type(h).__name__:
                continue
            orig = getattr(h, "callback", None)
            if not callable(orig) or getattr(orig, "_sarkar_vai_cb", False):
                continue

            def _mk_cb(fn):
                @functools.wraps(fn)
                async def _cb_w(client, cb):
                    d = str(getattr(cb, "data", "") or "").lower()
                    is_next = any(k in d for k in ("next", "skip")) and not d.startswith("yt:") and "song" not in d and "music" not in d
                    is_rand = any(k in d for k in ("rand", "shuf")) and not d.startswith("yt:")
                    msg = getattr(cb, "message", None)
                    if (is_next or is_rand) and msg is not None and getattr(msg, "chat", None) is not None:
                        st = {
                            "chat_id": int(msg.chat.id),
                            "msg_id": int(msg.id),
                            "msg": msg,
                            "mode": "next" if is_next else "rand",
                            "card_done": False,
                        }
                        tok = _INPLACE.set(st)
                        try:
                            return await fn(client, cb)
                        finally:
                            _INPLACE.reset(tok)
                    return await fn(client, cb)
                _cb_w._sarkar_vai_cb = True
                return _cb_w

            h.callback = _mk_cb(orig)
            cnt += 1
    return cnt


def install_hooks(bot, kb, db=None, owner_id=None):
    b_cb = _detect_back_cb(kb)
    _patch_delete(bot)
    _patch_senders(bot, kb)
    tog_hits, back_hits = _wrap_kb(kb)
    cb_cnt = _wrap_callbacks(bot)
    print(f"[VAI_UI] ready back_cb={b_cb!r} toggle_kb={tog_hits} back_kb={back_hits} cb_wrapped={cb_cnt}")
