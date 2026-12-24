import inspect
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

_BTN_PARAMS = set(inspect.signature(InlineKeyboardButton.__init__).parameters.keys())


def btn(text, data=None, url=None, style=None):
    kw = {}
    if data is not None:
        kw["callback_data"] = data
    if url is not None:
        kw["url"] = url
    if style and "style" in _BTN_PARAMS:
        kw["style"] = style
    return InlineKeyboardButton(text, **kw)


def main_kb():
    return InlineKeyboardMarkup([
        [btn("My Voices", "nav:voices", style="success"), btn("Add Voice", "nav:add_v", style="primary")],
        [btn("Follow Me", "vc:follow", style="success"), btn("Active VC", "nav:vc", style="primary")],
        [btn("Accounts", "nav:acc", style="primary"), btn("Settings", "nav:set", style="primary")],
        [btn("Stop All", "vc:stop_all", style="danger")],
    ])


def quick_vc_kb():
    return InlineKeyboardMarkup([
        [btn("My Voices", "nav:voices", style="success"), btn("Stop", "vc:stop", style="danger")],
        [btn("Leave VC", "vc:leave", style="danger"), btn("Menu", "nav:main", style="primary")],
    ])


def cancel_kb(back_data="nav:main"):
    return InlineKeyboardMarkup([[btn("Cancel", back_data, style="danger")]])


def accounts_kb(accounts):
    rows = [[btn("Add Account", "acc:add", style="success")]]
    buf = []
    for a in accounts:
        tag = "P" if a["role"] == "player" else "T"
        star = "*" if a.get("is_default") else ""
        buf.append(btn(f"[{tag}{star}] {a['label'][:14]}", f"acc:v:{a['_id']}"))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)
    rows.append([btn("Back", "nav:main")])
    return InlineKeyboardMarkup(rows)


def add_account_type_kb():
    return InlineKeyboardMarkup([
        [btn("Player (String Session)", "acc:add_pl_str", style="success")],
        [btn("Player (Phone + OTP)", "acc:add_pl_ph", style="primary")],
        [btn("Tracker Main (String)", "acc:add_tr_str", style="primary")],
        [btn("Tracker Main (Phone)", "acc:add_tr_ph", style="primary")],
        [btn("Back", "nav:acc")],
    ])


def account_detail_kb(acc):
    aid = acc["_id"]
    rows = []
    if acc["role"] == "player":
        rows.append([btn("Join VC", f"acc:join:{aid}", style="success"), btn("Leave VC", f"acc:leave:{aid}", style="danger")])
        rows.append([btn("Set Default", f"acc:def:{aid}", style="primary"), btn("Check Status", f"acc:stat:{aid}")])
    else:
        rows.append([btn("Check Status", f"acc:stat:{aid}", style="primary")])
    rows.append([btn("Delete Session", f"acc:del:{aid}", style="danger")])
    rows.append([btn("Back", "nav:acc")])
    return InlineKeyboardMarkup(rows)


def account_del_confirm_kb(aid):
    return InlineKeyboardMarkup([
        [btn("Confirm Delete", f"acc:delc:{aid}", style="danger"), btn("Cancel", f"acc:v:{aid}")],
    ])


def voice_category_kb(categories, vid=None):
    rows = []
    buf = []
    for idx, c in enumerate(categories):
        cb = f"v:sc:{vid}:{idx}" if vid else f"v:nc:{idx}"
        buf.append(btn(c, cb))
        if len(buf) == 2:
            rows.append(buf)
            buf = []
    if buf:
        rows.append(buf)
    rows.append([btn("New Category", "v:newcat", style="primary"), btn("Cancel", "nav:voices", style="danger")])
    return InlineKeyboardMarkup(rows)


def voice_saved_kb(vid):
    return InlineKeyboardMarkup([
        [btn("Play Now", f"v:play:{vid}", style="success"), btn("Rename", f"v:ren:{vid}", style="primary")],
        [btn("Delete", f"v:del:{vid}", style="danger"), btn("My Voices", "nav:voices")],
    ])


def voices_kb(voices, categories, active_cat_idx, page, per_page, is_paused, loop_on, is_playing):
    all_cats = ["All"] + categories
    rows = []
    cat_row = []
    for idx, c in enumerate(all_cats[:4]):
        label = f"• {c}" if idx == active_cat_idx else c
        cat_row.append(btn(label, f"v:f:{idx}"))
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
            btn("Prev", f"v:pg:{max(0, page - 1)}"),
            btn(f"{page + 1}/{max_page}", "noop"),
            btn("Next", f"v:pg:{min(max_page - 1, page + 1)}"),
        ])

    p_label = "Resume" if is_paused else "Pause"
    l_label = "Loop: ON" if loop_on else "Loop: OFF"
    rows.append([
        btn(p_label, "vc:pause", style="primary"),
        btn("Stop", "vc:stop", style="danger"),
        btn(l_label, "vc:loop"),
    ])
    rows.append([btn("Add Voice", "nav:add_v", style="primary"), btn("Back", "nav:main")])
    return InlineKeyboardMarkup(rows)


def voice_action_kb(vid):
    return InlineKeyboardMarkup([
        [btn("Play", f"v:play:{vid}", style="success"), btn("Rename", f"v:ren:{vid}", style="primary")],
        [btn("Delete", f"v:del:{vid}", style="danger"), btn("Back", "nav:voices")],
    ])


def active_vc_kb(settings, is_muted):
    stay = "ON" if settings.get("stay_mode", True) else "OFF"
    auto = "ON" if settings.get("auto_follow", True) else "OFF"
    mute_lbl = "Unmute" if is_muted else "Mute"
    return InlineKeyboardMarkup([
        [btn("Select Group", "vc:groups", style="primary"), btn("Add Group Link", "vc:add_g", style="primary")],
        [btn("Select Player", "vc:players"), btn("Follow Me", "vc:follow", style="success")],
        [btn(f"Auto-Follow: {auto}", "vc:auto"), btn(f"Stay Mode: {stay}", "vc:stay")],
        [btn(mute_lbl, "vc:mute"), btn("Stop", "vc:stop", style="danger"), btn("Leave VC", "vc:leave", style="danger")],
        [btn("Back", "nav:main")],
    ])


def groups_kb(groups, active_cid):
    rows = []
    for g in groups[:20]:
        mark = "• " if int(g["chat_id"]) == active_cid else ""
        rows.append([
            btn(f"{mark}{g['title'][:22]}", f"vc:sg:{g['chat_id']}"),
            btn("Del", f"vc:dg:{g['chat_id']}", style="danger"),
        ])
    rows.append([btn("Add Group Link", "vc:add_g", style="success"), btn("Back", "nav:vc")])
    return InlineKeyboardMarkup(rows)


def pick_player_kb(players, active_aid):
    rows = []
    for p in players:
        mark = "• " if p["_id"] == active_aid else ""
        rows.append([btn(f"{mark}{p['label']}", f"vc:sp:{p['_id']}", style="success" if mark else None)])
    rows.append([btn("Back", "nav:vc")])
    return InlineKeyboardMarkup(rows)


def settings_kb(s):
    ot = "ON" if s.get("one_tap", True) else "OFF"
    af = "ON" if s.get("auto_follow", True) else "OFF"
    it = "ON" if s.get("interrupt", True) else "OFF"
    vol = s.get("volume", 100)
    return InlineKeyboardMarkup([
        [btn(f"One-Tap Play: {ot}", "set:onetap"), btn(f"Auto-Follow: {af}", "set:auto")],
        [btn(f"Interrupt: {it}", "set:int"), btn(f"Volume: {vol}%", "set:vol")],
        [btn("Log Channel", "set:log", style="primary"), btn("Clear Cache", "set:clear", style="danger")],
        [btn("Back", "nav:main")],
    ])
