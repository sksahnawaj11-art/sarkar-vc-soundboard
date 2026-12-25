import inspect
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

try:
    from pyrogram.enums import ButtonStyle as _BTN_STYLE
except Exception:
    _BTN_STYLE = None

_BTN_PARAMS = set(inspect.signature(InlineKeyboardButton.__init__).parameters.keys())

# Telegram Bot API button styles
STYLES = {
    "success": "success",
    "primary": "primary",
    "danger": "danger",
}


def btn(text, data=None, url=None, style=None):
    kw = {}
    if data is not None:
        kw["callback_data"] = data
    if url is not None:
        kw["url"] = url
    st_val = STYLES.get(style, style) if style else None
    if st_val and "style" in _BTN_PARAMS:
        mapped = getattr(_BTN_STYLE, str(st_val).upper(), None) if _BTN_STYLE is not None else None
        kw["style"] = mapped if mapped is not None else st_val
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
        [btn("▶️ PLAY VOICE", "nav:voices", style="success")],
        [btn("➕ ADD VOICE", "nav:add_v")],
        [
            btn("🎯 FOLLOW ME", "vc:follow", style="success"),
            btn("⚙️ MY ACCOUNTS", "nav:acc", style="primary"),
        ],
        [
            btn("➕ ADD ACCOUNT", "nav:add_acc", style="primary"),
            btn("⏹️ STOP", "vc:stop", style="danger"),
        ],
        [
            btn(f"🔄 AUTO: {'ON' if af else 'OFF'}", "vc:auto", style="success" if af else "danger"),
            btn("🚪 LEAVE VC", "vc:leave"),
        ],
        [
            btn("🔗 ADD GROUP", "vc:add_g", style="primary"),
            btn("📁 LOG CHANNEL", "set:log"),
        ],
    ]
    if is_owner:
        rows.append([btn("👑 ADMINS", "nav:admins")])
    return InlineKeyboardMarkup(rows)


def quick_vc_kb():
    return InlineKeyboardMarkup([
        [btn("▶️ PLAY VOICE", "nav:voices", style="success"), btn("⏹️ STOP", "vc:stop", style="danger")],
        [btn("🚪 LEAVE VC", "vc:leave"), btn("🏠 MENU", "nav:main", style="primary")],
    ])


def cancel_kb(back_data="nav:main"):
    return InlineKeyboardMarkup([[btn("❌ CANCEL", back_data, style="danger")]])


def player_kb(vid, pos=0, dur=0, loop_on=False, autoplay_on=False):
    bar = make_progress_bar(pos, dur, width=9)
    return InlineKeyboardMarkup([
        [btn(bar, f"p:bar:{vid}", style="danger")],
        [
            btn("🔄", f"p:replay:{vid}", style="success"),
            btn("⏸️", f"p:pause:{vid}"),
            btn("▶️", f"p:play:{vid}", style="primary"),
            btn("⏭️", f"p:skip:{vid}"),
        ],
        [
            btn("⛔ ×", f"p:stop:{vid}"),
            btn(f"🔁 ({'On' if loop_on else 'Off'})", f"p:loop:{vid}", style="primary"),
            btn(f"✨ AUTO ({'On' if autoplay_on else 'Off'})", f"p:autoplay:{vid}", style="success" if autoplay_on else None),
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
                btn("🔄", "yt:replay", style="success"),
                btn("⏸️", "yt:pause"),
                btn("▶️", "yt:play", style="primary"),
                btn("⏭️", "yt:skip"),
            ],
            [
                btn("⛔ ×", "yt:stop"),
                btn(f"🔁 ({'On' if loop_on else 'Off'})", "yt:loop", style="primary"),
                btn(f"✨ AUTO ({'On' if autoplay_on else 'Off'})", "yt:autoplay", style="success" if autoplay_on else None),
            ],
        ])
    return InlineKeyboardMarkup([
        [
            btn("⏭️", "yt:skip"),
            btn("⛔ ×", "yt:stop"),
            btn(f"✨ AUTO ({'On' if autoplay_on else 'Off'})", "yt:autoplay", style="success" if autoplay_on else None),
        ],
    ])


def yt_queue_kb(has_current=False, has_queue=False, queue=None):
    rows = []
    q_list = list(queue or [])
    if q_list:
        buf = []
        for i, t in enumerate(q_list[:9], 1):
            nm = str((t or {}).get("title") or "track")[:8]
            buf.append(btn(f"▸ {i}·{nm}", f"yt:qplay:{i-1}", style="success"))
            if len(buf) == 3:
                rows.append(buf)
                buf = []
        if buf:
            rows.append(buf)
    if has_queue or q_list:
        rows.append([btn("× clear q", "yt:clear_q", style="danger"), btn("⏭ skip", "yt:skip", style="success")])
    nav_row = []
    if has_current:
        nav_row.append(btn("‹ player", "yt:back_player", style="primary"))
    nav_row.append(btn("⌂ menu", "nav:main"))
    rows.append(nav_row)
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
            buf.append(btn(f"❌ {v['name'][:13].upper()}", f"v:del:{v['_id']}", style="danger"))
        else:
            buf.append(btn(f"▶️ {v['name'][:14].upper()}", f"v:open:{v['_id']}", style="success"))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)

    if max_page > 1:
        rows.append([
            btn("◀️ PREV", f"v:pg:{max(0, page - 1)}", style="primary"),
            btn(f"{page + 1}/{max_page}", "noop"),
            btn("NEXT ▶️", f"v:pg:{min(max_page - 1, page + 1)}", style="primary"),
        ])

    del_lbl = "✅ DONE" if delete_mode else "🗑️ DELETE"
    rows.append([btn("⏹️ STOP", "vc:stop", style="danger"), btn(del_lbl, "v:delmode", style="success" if delete_mode else None)])
    rows.append([btn("➕ ADD VOICE", "nav:add_v", style="primary"), btn("🏠 MENU", "nav:main")])
    return InlineKeyboardMarkup(rows)


def add_account_kb():
    return InlineKeyboardMarkup([
        [btn("➕ VC JOINER (ALT)", "acc:add_pl", style="success")],
        [btn("➕ MAIN TRACKER", "acc:add_tr", style="primary")],
        [btn("⚙️ MY ACCOUNTS", "nav:acc"), btn("🏠 MENU", "nav:main")],
    ])


def accounts_kb(accounts):
    rows = [[btn("➕ ADD ACCOUNT", "nav:add_acc", style="success")]]
    buf = []
    for a in accounts:
        if a["role"] == "player":
            tag = "VC*" if a.get("is_default") else "VC"
            st = "success" if a.get("is_default") else None
        else:
            tag = "MAIN"
            st = "primary"
        buf.append(btn(f"[{tag}] {a['label'][:11].upper()}", f"acc:v:{a['_id']}", style=st))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)
    rows.append([btn("🏠 MENU", "nav:main")])
    return InlineKeyboardMarkup(rows)


def account_detail_kb(acc):
    aid = acc["_id"]
    rows = []
    if acc["role"] == "player":
        rows.append([btn("⭐ SET DEFAULT", f"acc:def:{aid}", style="primary"), btn("🗑️ DELETE", f"acc:del:{aid}", style="danger")])
    else:
        rows.append([btn("🗑️ DELETE", f"acc:del:{aid}", style="danger")])
    rows.append([btn("◀️ BACK", "nav:acc")])
    return InlineKeyboardMarkup(rows)


def account_del_confirm_kb(aid):
    return InlineKeyboardMarkup([
        [btn("✅ CONFIRM DELETE", f"acc:delc:{aid}", style="danger"), btn("❌ CANCEL", f"acc:v:{aid}")],
    ])


def admins_kb(admins):
    rows = [[btn("👑 ADD ADMIN", "adm:add", style="success")]]
    for a in admins:
        nm = (a.get("name") or str(a["user_id"]))[:15].upper()
        rows.append([btn(f"👤 {nm} ({a['user_id']})", "noop"), btn("🗑️ REMOVE", f"adm:del:{a['user_id']}", style="danger")])
    rows.append([btn("🏠 MENU", "nav:main")])
    return InlineKeyboardMarkup(rows)


def player_kb(vid, pos=0, dur=0, loop_on=False, autoplay_on=False):
    bar = make_progress_bar(pos, dur, width=9)
    return InlineKeyboardMarkup([
        [btn(bar, f"p:bar:{vid}", style="danger")],
        [
            btn("⇄", f"p:replay:{vid}", style="success"),
            btn("⏸", f"p:pause:{vid}"),
            btn("▶", f"p:play:{vid}", style="primary"),
            btn("⏭", f"p:skip:{vid}"),
        ],
        [
            btn("⛔ ×", f"p:stop:{vid}"),
            btn(f"↻ ({'on' if loop_on else 'off'})", f"p:loop:{vid}", style="primary"),
            btn(f"✨ auto ({'on' if autoplay_on else 'off'})", f"p:autoplay:{vid}", style="success" if autoplay_on else None),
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
                btn("⇄", "yt:replay", style="success"),
                btn("⏸", "yt:pause"),
                btn("▶", "yt:play", style="primary"),
                btn("⏭", "yt:skip"),
            ],
            [
                btn("⛔ ×", "yt:stop"),
                btn(f"↻ ({'on' if loop_on else 'off'})", "yt:loop", style="primary"),
                btn(f"✨ auto ({'on' if autoplay_on else 'off'})", "yt:autoplay", style="success" if autoplay_on else None),
            ],
        ])
    return InlineKeyboardMarkup([
        [
            btn("⏭", "yt:skip"),
            btn("⛔ ×", "yt:stop"),
            btn(f"✨ auto ({'on' if autoplay_on else 'off'})", "yt:autoplay", style="success" if autoplay_on else None),
        ],
    ])


def yt_queue_kb(has_current=False, has_queue=False):
    rows = []
    if has_queue:
        rows.append([btn("clear q", "yt:clear_q", style="danger"), btn("⏭ skip", "yt:skip", style="success")])
    if has_current:
        rows.append([btn("‹ player", "yt:back_player", style="primary")])
    rows.append([btn("⌂ menu", "nav:main", style="primary")])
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
            buf.append(btn(f"× {v['name'][:9]}", f"v:del:{v['_id']}", style="danger"))
        else:
            buf.append(btn(f"▸ {v['name'][:9]}", f"v:open:{v['_id']}", style="success"))
        if len(buf) == 3:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)

    if max_page > 1:
        rows.append([
            btn("‹ prev", f"v:pg:{max(0, page - 1)}", style="primary"),
            btn(f"{page + 1}/{max_page}", "noop"),
            btn("next ›", f"v:pg:{min(max_page - 1, page + 1)}", style="primary"),
        ])

    del_lbl = "✓ done" if delete_mode else "× delete"
    rows.append([btn("■ stop", "vc:stop", style="danger"), btn(del_lbl, "v:delmode", style="success" if delete_mode else None)])
    rows.append([btn("＋ add voice", "nav:add_v", style="primary"), btn("⌂ menu", "nav:main")])
    return InlineKeyboardMarkup(rows)


def add_account_kb():
    return InlineKeyboardMarkup([
        [btn("＋ vc joiner (alt)", "acc:add_pl", style="success")],
        [btn("＋ main tracker", "acc:add_tr", style="primary")],
        [btn("⚙ my acc", "nav:acc"), btn("⌂ menu", "nav:main")],
    ])


def accounts_kb(accounts):
    rows = [[btn("＋ account", "nav:add_acc", style="success")]]
    buf = []
    for a in accounts:
        if a["role"] == "player":
            tag = "vc*" if a.get("is_default") else "vc"
            st = "success" if a.get("is_default") else None
        else:
            tag = "main"
            st = "primary"
        buf.append(btn(f"[{tag}] {a['label'][:10]}", f"acc:v:{a['_id']}", style=st))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)
    rows.append([btn("⌂ menu", "nav:main")])
    return InlineKeyboardMarkup(rows)


def account_detail_kb(acc):
    aid = acc["_id"]
    rows = []
    if acc["role"] == "player":
        rows.append([btn("★ default", f"acc:def:{aid}", style="primary"), btn("× delete", f"acc:del:{aid}", style="danger")])
    else:
        rows.append([btn("× delete", f"acc:del:{aid}", style="danger")])
    rows.append([btn("‹ back", "nav:acc")])
    return InlineKeyboardMarkup(rows)


def account_del_confirm_kb(aid):
    return InlineKeyboardMarkup([
        [btn("✓ delete", f"acc:delc:{aid}", style="danger"), btn("× cancel", f"acc:v:{aid}")],
    ])


def admins_kb(admins):
    rows = [[btn("＋ add admin", "adm:add", style="success")]]
    for a in admins:
        nm = (a.get("name") or str(a["user_id"]))[:12]
        rows.append([btn(f"{nm} ({a['user_id']})", "noop"), btn("× remove", f"adm:del:{a['user_id']}", style="danger")])
    rows.append([btn("⌂ menu", "nav:main")])
    return InlineKeyboardMarkup(rows)
