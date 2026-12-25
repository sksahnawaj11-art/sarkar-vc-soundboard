import inspect
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

try:
    from pyrogram.enums import ButtonStyle as _BTN_STYLE
except Exception:
    _BTN_STYLE = None

_BTN_PARAMS = set(inspect.signature(InlineKeyboardButton.__init__).parameters.keys())

# Apne custom emoji IDs yahan paste karo (blank "" rehne par normal text/emoji dikhega)
BTN_EMOJI = {
    "play_voice": "",
    "add_voice": "",
    "follow": "",
    "stop": "",
    "auto_follow": "",
    "leave": "",
    "add_acc": "",
    "my_acc": "",
    "add_group": "",
    "log_ch": "",
    "admins": "",
    "replay": "",
    "pause": "",
    "play": "",
    "skip": "",
    "loop": "",
    "autoplay": "",
}


def btn(text, data=None, url=None, style=None, emoji_key=None):
    kw = {}
    if data is not None:
        kw["callback_data"] = data
    if url is not None:
        kw["url"] = url
    if style and "style" in _BTN_PARAMS:
        mapped = getattr(_BTN_STYLE, style.upper(), None) if _BTN_STYLE is not None else None
        kw["style"] = mapped if mapped is not None else style
    eid = BTN_EMOJI.get(emoji_key, "") if emoji_key else ""
    if eid and "icon_custom_emoji_id" in _BTN_PARAMS:
        kw["icon_custom_emoji_id"] = str(eid)
    try:
        return InlineKeyboardButton(text, **kw)
    except TypeError:
        kw.pop("icon_custom_emoji_id", None)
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
    rows = [
        [
            btn("▶ ᴘʟᴀʏ ᴠᴏɪᴄᴇ", "nav:voices", style="success", emoji_key="play_voice"),
            btn("＋ ᴀᴅᴅ ᴠᴏɪᴄᴇ", "nav:add_v", emoji_key="add_voice"),
        ],
        [
            btn("◎ ꜰᴏʟʟᴏᴡ ᴍᴇ", "vc:follow", style="success", emoji_key="follow"),
            btn("■ ꜱᴛᴏᴘ", "vc:stop", style="danger", emoji_key="stop"),
        ],
        [
            btn(f"⇄ ᴀᴜᴛᴏ-ꜰᴏʟʟᴏᴡ: {'ᴏɴ' if af else 'ᴏꜰꜰ'}", "vc:auto", style="success" if af else None, emoji_key="auto_follow"),
            btn("✖ ʟᴇᴀᴠᴇ ᴠᴄ", "vc:leave", emoji_key="leave"),
        ],
        [
            btn("＋ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ", "nav:add_acc", style="primary", emoji_key="add_acc"),
            btn("⚙ ᴍʏ ᴀᴄᴄᴏᴜɴᴛꜱ", "nav:acc", emoji_key="my_acc"),
        ],
        [
            btn("🔗 ᴀᴅᴅ ɢʀᴏᴜᴘ", "vc:add_g", emoji_key="add_group"),
            btn("📁 ʟᴏɢ ᴄʜᴀɴɴᴇʟ", "set:log", style="primary", emoji_key="log_ch"),
        ],
    ]
    if is_owner:
        rows.append([btn("👑 ᴀᴅᴍɪɴꜱ", "nav:admins", emoji_key="admins")])
    return InlineKeyboardMarkup(rows)


def quick_vc_kb():
    return InlineKeyboardMarkup([
        [btn("▶ ᴘʟᴀʏ ᴠᴏɪᴄᴇ", "nav:voices", style="success", emoji_key="play_voice"), btn("■ ꜱᴛᴏᴘ", "vc:stop", style="danger", emoji_key="stop")],
        [btn("✖ ʟᴇᴀᴠᴇ ᴠᴄ", "vc:leave", emoji_key="leave"), btn("⌂ ᴍᴇɴᴜ", "nav:main", style="primary")],
    ])


def cancel_kb(back_data="nav:main"):
    return InlineKeyboardMarkup([[btn("✖ ᴄᴀɴᴄᴇʟ", back_data, style="danger")]])


def player_kb(vid, pos=0, dur=0, loop_on=False, autoplay_on=False):
    bar = make_progress_bar(pos, dur, width=9)
    return InlineKeyboardMarkup([
        [btn(bar, f"p:bar:{vid}", style="danger")],
        [
            btn("⇄", f"p:replay:{vid}", style="success", emoji_key="replay"),
            btn("⏸", f"p:pause:{vid}", emoji_key="pause"),
            btn("▶", f"p:play:{vid}", style="primary", emoji_key="play"),
            btn("⏭", f"p:skip:{vid}", emoji_key="skip"),
        ],
        [
            btn("⛔ ×", f"p:stop:{vid}", emoji_key="stop"),
            btn(f"↻ ({'On' if loop_on else 'Off'})", f"p:loop:{vid}", style="primary", emoji_key="loop"),
            btn(f"✨ AUTO ({'On' if autoplay_on else 'Off'})", f"p:autoplay:{vid}", style="success" if autoplay_on else None, emoji_key="autoplay"),
        ],
    ])


def voice_saved_kb(vid):
    return player_kb(vid, 0, 0, False, False)


def yt_kb(running=False, paused=False, pos=0, dur=0, loop_on=False, autoplay_on=False, yt_url="", has_queue=False):
    if running:
        bar = make_progress_bar(pos, dur, width=9)
        return InlineKeyboardMarkup([
            [btn(bar, "yt:bar", style="danger")],
            [
                btn("⇄", "yt:replay", style="success", emoji_key="replay"),
                btn("⏸", "yt:pause", emoji_key="pause"),
                btn("▶", "yt:play", style="primary", emoji_key="play"),
                btn("⏭", "yt:skip", emoji_key="skip"),
            ],
            [
                btn("⛔ ×", "yt:stop", emoji_key="stop"),
                btn(f"↻ ({'On' if loop_on else 'Off'})", "yt:loop", style="primary", emoji_key="loop"),
                btn(f"✨ AUTO ({'On' if autoplay_on else 'Off'})", "yt:autoplay", style="success" if autoplay_on else None, emoji_key="autoplay"),
            ],
        ])
    return InlineKeyboardMarkup([
        [
            btn("⏭", "yt:skip", emoji_key="skip"),
            btn("⛔ ×", "yt:stop", emoji_key="stop"),
            btn(f"✨ AUTO ({'On' if autoplay_on else 'Off'})", "yt:autoplay", style="success" if autoplay_on else None, emoji_key="autoplay"),
        ],
    ])


def yt_queue_kb(has_current=False, has_queue=False):
    rows = []
    if has_queue:
        rows.append([btn("ᴄʟᴇᴀʀ ǫᴜᴇᴜᴇ", "yt:clear_q", style="danger"), btn("⏭ ꜱᴋɪᴘ", "yt:skip", style="success", emoji_key="skip")])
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
            buf.append(btn(v["name"][:16], f"v:open:{v['_id']}", style="success", emoji_key="play_voice"))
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
    rows.append([btn("■ ꜱᴛᴏᴘ", "vc:stop", style="danger", emoji_key="stop"), btn(del_lbl, "v:delmode", style="success" if delete_mode else None)])
    rows.append([btn("＋ ᴀᴅᴅ ᴠᴏɪᴄᴇ", "nav:add_v", style="primary", emoji_key="add_voice"), btn("⌂ ᴍᴇɴᴜ", "nav:main")])
    return InlineKeyboardMarkup(rows)


def add_account_kb():
    return InlineKeyboardMarkup([
        [btn("＋ ᴠᴄ ᴊᴏɪɴᴇʀ ᴀᴄᴄᴏᴜɴᴛ (ᴀʟᴛ)", "acc:add_pl", style="success", emoji_key="add_acc")],
        [btn("＋ ᴍᴇʀᴀ ᴍᴀɪɴ ᴀᴄᴄᴏᴜɴᴛ (ᴛʀᴀᴄᴋ)", "acc:add_tr", style="primary", emoji_key="add_acc")],
        [btn("⚙ ᴍʏ ᴀᴄᴄᴏᴜɴᴛꜱ", "nav:acc", emoji_key="my_acc"), btn("⌂ ᴍᴇɴᴜ", "nav:main")],
    ])


def accounts_kb(accounts):
    rows = [[btn("＋ ᴀᴅᴅ ᴀᴄᴄᴏᴜɴᴛ", "nav:add_acc", style="success", emoji_key="add_acc")]]
    buf = []
    for a in accounts:
        if a["role"] == "player":
            tag = "VC*" if a.get("is_default") else "VC"
            st = "success" if a.get("is_default") else None
        else:
            tag = "Main"
            st = "primary"
        buf.append(btn(f"[{tag}] {a['label'][:12]}", f"acc:v:{a['_id']}", style=st))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)
    rows.append([btn("⌂ ᴍᴇɴᴜ", "nav:main")])
    return InlineKeyboardMarkup(rows)


def account_detail_kb(acc):
    aid = acc["_id"]
    rows = []
    if acc["role"] == "player":
        rows.append([btn("★ ꜱᴇᴛ ᴅᴇꜰᴀᴜʟᴛ", f"acc:def:{aid}", style="primary"), btn("🗑 ᴅᴇʟᴇᴛᴇ", f"acc:del:{aid}", style="danger")])
    else:
        rows.append([btn("🗑 ᴅᴇʟᴇᴛᴇ", f"acc:del:{aid}", style="danger")])
    rows.append([btn("← ʙᴀᴄᴋ", "nav:acc")])
    return InlineKeyboardMarkup(rows)


def account_del_confirm_kb(aid):
    return InlineKeyboardMarkup([
        [btn("✓ ᴄᴏɴꜰɪʀᴍ ᴅᴇʟᴇᴛᴇ", f"acc:delc:{aid}", style="danger"), btn("✖ ᴄᴀɴᴄᴇʟ", f"acc:v:{aid}")],
    ])


def admins_kb(admins):
    rows = [[btn("＋ ᴀᴅᴅ ᴀᴅᴍɪɴ", "adm:add", style="success")]]
    for a in admins:
        nm = (a.get("name") or str(a["user_id"]))[:16]
        rows.append([btn(f"{nm} ({a['user_id']})", "noop"), btn("ʀᴇᴍᴏᴠᴇ", f"adm:del:{a['user_id']}", style="danger")])
    rows.append([btn("⌂ ᴍᴇɴᴜ", "nav:main")])
    return InlineKeyboardMarkup(rows)
