import inspect
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

try:
    from pyrogram.enums import ButtonStyle as _BTN_STYLE
except Exception:
    _BTN_STYLE = None

_BTN_PARAMS = set(inspect.signature(InlineKeyboardButton.__init__).parameters.keys())

# Agar custom premium emoji IDs lagani hon to None ki jagah string ID daal do, e.g. "5116..."
EMOJI_IDS = {
    "voices": None,
    "add_v": None,
    "follow": None,
    "vc": None,
    "acc": None,
    "set": None,
    "stop": None,
    "back": None,
}


def btn(text, data=None, url=None, style=None, emoji_id=None):
    kw = {}
    if data is not None:
        kw["callback_data"] = data
    if url is not None:
        kw["url"] = url
    if style and "style" in _BTN_PARAMS:
        mapped = getattr(_BTN_STYLE, style.upper(), None) if _BTN_STYLE is not None else None
        kw["style"] = mapped if mapped is not None else style
    if emoji_id and "icon_custom_emoji_id" in _BTN_PARAMS:
        kw["icon_custom_emoji_id"] = str(emoji_id)
    try:
        return InlineKeyboardButton(text, **kw)
    except TypeError:
        kw.pop("style", None)
        kw.pop("icon_custom_emoji_id", None)
        return InlineKeyboardButton(text, **kw)


def main_kb():
    return InlineKeyboardMarkup([
        [
            btn("My Voices", "nav:voices", style="success", emoji_id=EMOJI_IDS["voices"]),
            btn("Add Voice", "nav:add_v", style="primary", emoji_id=EMOJI_IDS["add_v"]),
        ],
        [
            btn("Follow Me", "vc:follow", style="success", emoji_id=EMOJI_IDS["follow"]),
            btn("Active VC", "nav:vc", style="primary", emoji_id=EMOJI_IDS["vc"]),
        ],
        [
            btn("Accounts", "nav:acc", style="primary", emoji_id=EMOJI_IDS["acc"]),
            btn("Settings", "nav:set", style="primary", emoji_id=EMOJI_IDS["set"]),
        ],
        [btn("Stop All", "vc:stop_all", style="danger", emoji_id=EMOJI_IDS["stop"])],
    ])


def quick_vc_kb():
    return InlineKeyboardMarkup([
        [
            btn("My Voices", "nav:voices", style="success", emoji_id=EMOJI_IDS["voices"]),
            btn("Stop", "vc:stop", style="danger", emoji_id=EMOJI_IDS["stop"]),
        ],
        [
            btn("Leave VC", "vc:leave", style="danger"),
            btn("Menu", "nav:main", style="primary"),
        ],
    ])


def cancel_kb(back_data="nav:main"):
    return InlineKeyboardMarkup([[btn("Cancel", back_data, style="danger")]])


def accounts_kb(accounts):
    rows = [[btn("Add Account", "acc:add", style="success")]]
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
    rows.append([btn("Back", "nav:main", style="primary", emoji_id=EMOJI_IDS["back"])])
    return InlineKeyboardMarkup(rows)


def add_account_type_kb():
    return InlineKeyboardMarkup([
        [btn("Dusra VC Account (String)", "acc:add_pl_str", style="success")],
        [btn("Dusra VC Account (OTP)", "acc:add_pl_ph", style="primary")],
        [btn("Mera Main Account (String)", "acc:add_tr_str", style="primary")],
        [btn("Mera Main Account (OTP)", "acc:add_tr_ph", style="primary")],
        [btn("Back", "nav:acc", style="primary", emoji_id=EMOJI_IDS["back"])],
    ])


def account_detail_kb(acc):
    aid = acc["_id"]
    rows = []
    if acc["role"] == "player":
        rows.append([
            btn("Join VC", f"acc:join:{aid}", style="success"),
            btn("Leave VC", f"acc:leave:{aid}", style="danger"),
        ])
        rows.append([
            btn("Set Default", f"acc:def:{aid}", style="primary"),
            btn("Check Status", f"acc:stat:{aid}", style="primary"),
        ])
    else:
        rows.append([btn("Check Status", f"acc:stat:{aid}", style="primary")])
    rows.append([btn("Delete Session", f"acc:del:{aid}", style="danger")])
    rows.append([btn("Back", "nav:acc", style="primary", emoji_id=EMOJI_IDS["back"])])
    return InlineKeyboardMarkup(rows)


def account_del_confirm_kb(aid):
    return InlineKeyboardMarkup([
        [btn("Confirm Delete", f"acc:delc:{aid}", style="danger"), btn("Cancel", f"acc:v:{aid}", style="primary")],
    ])


def voice_category_kb(categories, vid=None):
    rows = []
    buf = []
    for idx, c in enumerate(categories):
        cb = f"v:sc:{vid}:{idx}" if vid else f"v:nc:{idx}"
        buf.append(btn(c, cb, style="primary"))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)
    rows.append([btn("New Category", "v:newcat", style="success"), btn("Cancel", "nav:voices", style="danger")])
    return InlineKeyboardMarkup(rows)


def voice_saved_kb(vid):
    return InlineKeyboardMarkup([
        [btn("Play Now", f"v:play:{vid}", style="success"), btn("Rename", f"v:ren:{vid}", style="primary")],
        [btn("Delete", f"v:del:{vid}", style="danger"), btn("My Voices", "nav:voices", style="primary")],
    ])


def voices_kb(voices, categories, active_cat_idx, page, per_page, is_paused, loop_on, is_playing):
    all_cats = ["All"] + categories
    rows = []
    cat_row = []
    for idx, c in enumerate(all_cats[:4]):
        label = f"• {c}" if idx == active_cat_idx else c
        st = "success" if idx == active_cat_idx else "primary"
        cat_row.append(btn(label, f"v:f:{idx}", style=st))
    rows.append(cat_row)

    total = len(voices)
    max_page = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, max_page - 1))
    chunk = voices[page * per_page : (page + 1) * per_page]

    buf = []
    for v in chunk:
        buf.append(btn(v["name"][:16], f"v:tap:{v['_id']}", style="success"))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)

    if max_page > 1:
        rows.append([
            btn("Prev", f"v:pg:{max(0, page - 1)}", style="primary"),
            btn(f"{page + 1}/{max_page}", "noop"),
            btn("Next", f"v:pg:{min(max_page - 1, page + 1)}", style="primary"),
        ])

    p_label = "Resume" if is_paused else "Pause"
    p_style = "success" if is_paused else "primary"
    l_label = "Loop: ON" if loop_on else "Loop: OFF"
    l_style = "success" if loop_on else "danger"
    rows.append([
        btn(p_label, "vc:pause", style=p_style),
        btn("Stop", "vc:stop", style="danger", emoji_id=EMOJI_IDS["stop"]),
        btn(l_label, "vc:loop", style=l_style),
    ])
    rows.append([
        btn("Add Voice", "nav:add_v", style="primary", emoji_id=EMOJI_IDS["add_v"]),
        btn("Back", "nav:main", style="primary", emoji_id=EMOJI_IDS["back"]),
    ])
    return InlineKeyboardMarkup(rows)


def voice_action_kb(vid):
    return InlineKeyboardMarkup([
        [btn("Play", f"v:play:{vid}", style="success"), btn("Rename", f"v:ren:{vid}", style="primary")],
        [btn("Delete", f"v:del:{vid}", style="danger"), btn("Back", "nav:voices", style="primary")],
    ])


def active_vc_kb(settings, is_muted):
    stay_on = settings.get("stay_mode", True)
    auto_on = settings.get("auto_follow", True)
    mute_lbl = "Unmute" if is_muted else "Mute"
    return InlineKeyboardMarkup([
        [btn("Select Group", "vc:groups", style="primary"), btn("Add Group Link", "vc:add_g", style="primary")],
        [btn("Select VC Acc", "vc:players", style="primary"), btn("Follow Me", "vc:follow", style="success")],
        [
            btn(f"Auto-Follow: {'ON' if auto_on else 'OFF'}", "vc:auto", style="success" if auto_on else "danger"),
            btn(f"Stay Mode: {'ON' if stay_on else 'OFF'}", "vc:stay", style="success" if stay_on else "danger"),
        ],
        [
            btn(mute_lbl, "vc:mute", style="success" if is_muted else "primary"),
            btn("Stop", "vc:stop", style="danger"),
            btn("Leave VC", "vc:leave", style="danger"),
        ],
        [btn("Back", "nav:main", style="primary", emoji_id=EMOJI_IDS["back"])],
    ])


def groups_kb(groups, active_cid):
    rows = []
    for g in groups[:20]:
        active = int(g["chat_id"]) == active_cid
        mark = "• " if active else ""
        rows.append([
            btn(f"{mark}{g['title'][:22]}", f"vc:sg:{g['chat_id']}", style="success" if active else "primary"),
            btn("Del", f"vc:dg:{g['chat_id']}", style="danger"),
        ])
    rows.append([btn("Add Group Link", "vc:add_g", style="success"), btn("Back", "nav:vc", style="primary")])
    return InlineKeyboardMarkup(rows)


def pick_player_kb(players, active_aid):
    rows = []
    for p in players:
        active = p["_id"] == active_aid
        mark = "• " if active else ""
        rows.append([btn(f"{mark}{p['label']}", f"vc:sp:{p['_id']}", style="success" if active else "primary")])
    rows.append([btn("Back", "nav:vc", style="primary")])
    return InlineKeyboardMarkup(rows)


def settings_kb(s):
    ot = s.get("one_tap", True)
    af = s.get("auto_follow", True)
    it = s.get("interrupt", True)
    vol = s.get("volume", 100)
    return InlineKeyboardMarkup([
        [
            btn(f"One-Tap Play: {'ON' if ot else 'OFF'}", "set:onetap", style="success" if ot else "danger"),
            btn(f"Auto-Follow: {'ON' if af else 'OFF'}", "set:auto", style="success" if af else "danger"),
        ],
        [
            btn(f"Interrupt: {'ON' if it else 'OFF'}", "set:int", style="success" if it else "danger"),
            btn(f"Volume: {vol}%", "set:vol", style="primary"),
        ],
        [
            btn("Log Channel", "set:log", style="primary"),
            btn("Clear Cache", "set:clear", style="danger"),
        ],
        [btn("Back", "nav:main", style="primary", emoji_id=EMOJI_IDS["back"])],
    ])
