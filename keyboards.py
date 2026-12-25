import inspect
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

try:
    from pyrogram.enums import ButtonStyle as _BTN_STYLE
except Exception:
    _BTN_STYLE = None

_BTN_PARAMS = set(inspect.signature(InlineKeyboardButton.__init__).parameters.keys())


def btn(text, data=None, url=None, style=None):
    kw = {}
    if data is not None:
        kw["callback_data"] = data
    if url is not None:
        kw["url"] = url
    if style and "style" in _BTN_PARAMS:
        mapped = getattr(_BTN_STYLE, style.upper(), None) if _BTN_STYLE is not None else None
        kw["style"] = mapped if mapped is not None else style
    try:
        return InlineKeyboardButton(text, **kw)
    except TypeError:
        kw.pop("style", None)
        return InlineKeyboardButton(text, **kw)


def fmt_time(sec):
    s = max(0, int(sec or 0))
    m, r = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}:{m:02d}:{r:02d}"
    return f"{m:02d}:{r:02d}"


def make_progress_bar(pos, dur, width=9):
    d = float(dur or 0)
    p = max(0.0, float(pos or 0))
    if d <= 0:
        return f"{fmt_time(p)} ○{'·' * width} --:--"
    p = min(p, d)
    filled = max(0, min(width, int(round((p / d) * width))))
    bar = ("─" * filled) + "○" + ("·" * (width - filled))
    return f"{fmt_time(p)} {bar} {fmt_time(d)}"


def main_kb(settings, is_owner=False):
    af = settings.get("auto_follow", True)
    ap = settings.get("autoplay", False)
    rows = [
        [btn("▶ ᴘʟᴀʏ ᴠᴏɪᴄᴇ", "nav:voices", style="success"), btn("＋ ᴀᴅᴅ ᴠᴏɪᴄᴇ", "nav:add_v", style="primary")],
        [btn("🎧 ʏᴛ ᴘʟᴀʏ", "nav:yt", style="success"), btn(f"✨ ᴀᴜᴛᴏᴘʟᴀʏ: {'ᴏɴ' if ap else 'ᴏꜰꜰ'}", "set:autoplay", style="success" if ap else "danger")],
        [btn("◎ ꜰᴏʟʟᴏᴡ ᴍᴇ", "vc:follow", style="success"), btn("■ ꜱᴛᴏᴘ", "vc:stop", style="danger")],
        [btn(f"⇄ ᴀᴜᴛᴏ-ꜰᴏʟʟᴏᴡ: {'ᴏɴ' if af else 'ᴏꜰꜰ'}", "vc:auto", style="success" if af else "danger"), btn("✖ ʟᴇᴀᴠᴇ ᴠᴄ", "vc:leave", style="danger")],
        [btn("＋ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ", "nav:add_acc", style="success"), btn("⚙ ᴍʏ ᴀᴄᴄᴏᴜɴᴛꜱ", "nav:acc", style="primary")],
        [btn("🔗 ᴀᴅᴅ ɢʀᴏᴜᴘ", "vc:add_g", style="primary"), btn("📁 ʟᴏɢ ᴄʜᴀɴɴᴇʟ", "set:log", style="primary")],
    ]
    if is_owner:
        rows.append([btn("👑 ᴀᴅᴍɪɴꜱ", "nav:admins", style="primary")])
    return InlineKeyboardMarkup(rows)


def quick_vc_kb():
    return InlineKeyboardMarkup([
        [btn("▶ ᴘʟᴀʏ ᴠᴏɪᴄᴇ", "nav:voices", style="success"), btn("🎧 ʏᴛ ᴘʟᴀʏ", "nav:yt", style="primary")],
        [btn("■ ꜱᴛᴏᴘ", "vc:stop", style="danger"), btn("✖ ʟᴇᴀᴠᴇ ᴠᴄ", "vc:leave", style="danger")],
        [btn("⌂ ᴍᴇɴᴜ", "nav:main", style="primary")],
    ])


def cancel_kb(back_data="nav:main"):
    return InlineKeyboardMarkup([[btn("✖ ᴄᴀɴᴄᴇʟ", back_data, style="danger")]])


def player_kb(vid, pos=0, dur=0, loop_on=False, autoplay_on=False):
    bar = make_progress_bar(pos, dur, width=9)
    return InlineKeyboardMarkup([
        [btn(bar, f"p:bar:{vid}", style="danger")],
        [
            btn("⇄", f"p:replay:{vid}", style="success"),
            btn("⏸", f"p:pause:{vid}", style="danger"),
            btn("▶", f"p:play:{vid}", style="primary"),
            btn("⏭", f"p:skip:{vid}", style="primary"),
        ],
        [
            btn("✕", f"p:stop:{vid}", style="danger"),
            btn(f"↻ ({'On' if loop_on else 'Off'})", f"p:loop:{vid}", style="primary"),
            btn(f"✨ AUTOPLAY ({'On' if autoplay_on else 'Off'})", f"p:autoplay:{vid}", style="success" if autoplay_on else "danger"),
        ],
        [btn("← ᴠᴏɪᴄᴇꜱ", "nav:voices", style="primary"), btn("⌂ ᴍᴇɴᴜ", "nav:main", style="primary")],
    ])


def voice_saved_kb(vid):
    return player_kb(vid, 0, 0, False, False)


def yt_kb(running=False, paused=False, pos=0, dur=0, loop_on=False, autoplay_on=False, yt_url="", has_queue=False):
    rows = []
    if running:
        bar = make_progress_bar(pos, dur, width=9)
        rows.append([btn(bar, "yt:bar", style="danger")])
        rows.append([
            btn("⇄", "yt:replay", style="success"),
            btn("⏸", "yt:pause", style="danger"),
            btn("▶", "yt:play", style="primary"),
            btn("⏭", "yt:skip", style="primary"),
        ])
        rows.append([
            btn("✕", "yt:stop", style="danger"),
            btn(f"↻ ({'On' if loop_on else 'Off'})", "yt:loop", style="primary"),
            btn(f"✨ AUTOPLAY ({'On' if autoplay_on else 'Off'})", "yt:autoplay", style="success" if autoplay_on else "danger"),
        ])
        rows.append([btn("« -20s", "yt:seek:-20", style="primary"), btn("+20s »", "yt:seek:20", style="success")])
    else:
        rows.append([
            btn("⏭ ꜱᴋɪᴘ", "yt:skip", style="primary"),
            btn("✕ ꜱᴛᴏᴘ", "yt:stop", style="danger"),
            btn(f"✨ AUTOPLAY ({'On' if autoplay_on else 'Off'})", "yt:autoplay", style="success" if autoplay_on else "danger"),
        ])

    bottom = [btn("ǫᴜᴇᴜᴇ", "yt:queue", style="primary")]
    if yt_url:
        bottom.append(btn("▶ ʏᴏᴜᴛᴜʙᴇ", url=yt_url, style="danger"))
    bottom.append(btn("⌂ ᴍᴇɴᴜ", "nav:main", style="primary"))
    rows.append(bottom)
    return InlineKeyboardMarkup(rows)


def yt_queue_kb(has_current=False, has_queue=False):
    rows = []
    if has_queue:
        rows.append([btn("ᴄʟᴇᴀʀ ǫᴜᴇᴜᴇ", "yt:clear_q", style="danger"), btn("⏭ ꜱᴋɪᴘ", "yt:skip", style="success")])
    if has_current:
        rows.append([btn("← ᴘʟᴀʏᴇʀ", "yt:back_player", style="primary")])
    rows.append([btn("⌂ ᴍᴇɴᴜ", "nav:main", style="primary")])
    return InlineKeyboardMarkup(rows)


def voices_kb(voices, page, per_page, delete_mode=False):
    rows = []
    total = len(voices)
    max_page = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, max_page - 1))
    chunk = voices[page * per_page : (page + 1) * per_page]

    buf = []
    for v in chunk:
        if delete_mode:
            buf.append(btn(f"✕ {v['name'][:14]}", f"v:del:{v['_id']}", style="danger"))
        else:
            buf.append(btn(v["name"][:16], f"v:open:{v['_id']}", style="success"))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)

    if max_page > 1:
        rows.append([
            btn("‹ ᴘʀᴇᴠ", f"v:pg:{max(0, page - 1)}", style="primary"),
            btn(f"{page + 1}/{max_page}", "noop"),
            btn("ɴᴇxᴛ ›", f"v:pg:{min(max_page - 1, page + 1)}", style="primary"),
        ])

    del_lbl = "✓ ᴅᴏɴᴇ" if delete_mode else "🗑 ᴅᴇʟᴇᴛᴇ"
    del_st = "success" if delete_mode else "danger"
    rows.append([btn("■ ꜱᴛᴏᴘ", "vc:stop", style="danger"), btn(del_lbl, "v:delmode", style=del_st)])
    rows.append([btn("＋ ᴀᴅᴅ ᴠᴏɪᴄᴇ", "nav:add_v", style="primary"), btn("⌂ ᴍᴇɴᴜ", "nav:main", style="primary")])
    return InlineKeyboardMarkup(rows)


def add_account_kb():
    return InlineKeyboardMarkup([
        [btn("＋ ᴠᴄ ᴊᴏɪɴᴇʀ ᴀᴄᴄᴏᴜɴᴛ (ᴀʟᴛ)", "acc:add_pl", style="success")],
        [btn("＋ ᴍᴇʀᴀ ᴍᴀɪɴ ᴀᴄᴄᴏᴜɴᴛ (ᴛʀᴀᴄᴋ)", "acc:add_tr", style="primary")],
        [btn("⚙ ᴍʏ ᴀᴄᴄᴏᴜɴᴛꜱ", "nav:acc", style="primary"), btn("⌂ ᴍᴇɴᴜ", "nav:main", style="primary")],
    ])


def accounts_kb(accounts):
    rows = [[btn("＋ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ", "nav:add_acc", style="success")]]
    buf = []
    for a in accounts:
        if a["role"] == "player":
            tag = "VC*" if a.get("is_default") else "VC"
            st = "success" if a.get("is_default") else "primary"
        else:
            tag = "Main"
            st = "primary"
        buf.append(btn(f"[{tag}] {a['label'][:12]}", f"acc:v:{a['_id']}", style=st))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)
    rows.append([btn("⌂ ᴍᴇɴᴜ", "nav:main", style="primary")])
    return InlineKeyboardMarkup(rows)


def account_detail_kb(acc):
    aid = acc["_id"]
    rows = []
    if acc["role"] == "player":
        rows.append([btn("★ ꜱᴇᴛ ᴅᴇꜰᴀᴜʟᴛ", f"acc:def:{aid}", style="primary"), btn("🗑 ᴅᴇʟᴇᴛᴇ", f"acc:del:{aid}", style="danger")])
    else:
        rows.append([btn("🗑 ᴅᴇʟᴇᴛᴇ", f"acc:del:{aid}", style="danger")])
    rows.append([btn("← ʙᴀᴄᴋ", "nav:acc", style="primary")])
    return InlineKeyboardMarkup(rows)


def account_del_confirm_kb(aid):
    return InlineKeyboardMarkup([
        [btn("✓ ᴄᴏɴꜰɪʀᴍ ᴅᴇʟᴇᴛᴇ", f"acc:delc:{aid}", style="danger"), btn("✖ ᴄᴀɴᴄᴇʟ", f"acc:v:{aid}", style="primary")],
    ])


def admins_kb(admins):
    rows = [[btn("＋ ᴀᴅᴅ ᴀᴅᴍɪɴ", "adm:add", style="success")]]
    for a in admins:
        nm = (a.get("name") or str(a["user_id"]))[:16]
        rows.append([btn(f"{nm} ({a['user_id']})", "noop"), btn("ʀᴇᴍᴏᴠᴇ", f"adm:del:{a['user_id']}", style="danger")])
    rows.append([btn("⌂ ᴍᴇɴᴜ", "nav:main", style="primary")])
    return InlineKeyboardMarkup(rows)
