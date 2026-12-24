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


def main_kb(settings, is_owner=False):
    af = settings.get("auto_follow", True)
    rows = [
        [btn("Play Voice", "nav:voices", style="success"), btn("Add Voice", "nav:add_v", style="primary")],
        [btn("Follow Me", "vc:follow", style="success"), btn("Stop", "vc:stop", style="danger")],
        [
            btn(f"Auto-Follow: {'ON' if af else 'OFF'}", "vc:auto", style="success" if af else "danger"),
            btn("Leave VC", "vc:leave", style="danger"),
        ],
        [btn("Add Account", "nav:add_acc", style="success"), btn("My Accounts", "nav:acc", style="primary")],
        [btn("Add Group Link", "vc:add_g", style="primary"), btn("Log Channel", "set:log", style="primary")],
    ]
    if is_owner:
        rows.append([btn("Admins", "nav:admins", style="primary")])
    return InlineKeyboardMarkup(rows)


def quick_vc_kb():
    return InlineKeyboardMarkup([
        [btn("Play Voice", "nav:voices", style="success"), btn("Stop", "vc:stop", style="danger")],
        [btn("Leave VC", "vc:leave", style="danger"), btn("Menu", "nav:main", style="primary")],
    ])


def cancel_kb(back_data="nav:main"):
    return InlineKeyboardMarkup([[btn("Cancel", back_data, style="danger")]])


def voice_saved_kb(vid):
    return InlineKeyboardMarkup([
        [btn("Play", f"v:play:{vid}", style="success"), btn("Stop", f"v:stop:{vid}", style="danger")],
        [btn("Delete", f"v:del:{vid}", style="danger"), btn("Play Voice", "nav:voices", style="primary")],
        [btn("Menu", "nav:main", style="primary")],
    ])


def voice_ctrl_kb(vid):
    return InlineKeyboardMarkup([
        [btn("Play", f"v:play:{vid}", style="success"), btn("Stop", f"v:stop:{vid}", style="danger")],
        [btn("Delete", f"v:del:{vid}", style="danger"), btn("Back", "nav:voices", style="primary")],
    ])


def voices_kb(voices, page, per_page, delete_mode=False):
    rows = []
    total = len(voices)
    max_page = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, max_page - 1))
    chunk = voices[page * per_page : (page + 1) * per_page]

    buf = []
    for v in chunk:
        if delete_mode:
            buf.append(btn(f"X {v['name'][:14]}", f"v:del:{v['_id']}", style="danger"))
        else:
            buf.append(btn(v["name"][:16], f"v:open:{v['_id']}", style="success"))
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

    del_lbl = "Done" if delete_mode else "Delete Clip"
    del_st = "success" if delete_mode else "danger"
    rows.append([btn("Stop", "vc:stop", style="danger"), btn(del_lbl, "v:delmode", style=del_st)])
    rows.append([btn("Add Voice", "nav:add_v", style="primary"), btn("Back", "nav:main", style="primary")])
    return InlineKeyboardMarkup(rows)


def add_account_kb():
    return InlineKeyboardMarkup([
        [btn("Add VC Joiner Account (Alt)", "acc:add_pl", style="success")],
        [btn("Add Mera Main Account (Track)", "acc:add_tr", style="primary")],
        [btn("My Accounts", "nav:acc", style="primary"), btn("Back", "nav:main", style="primary")],
    ])


def accounts_kb(accounts):
    rows = [[btn("Add Account", "nav:add_acc", style="success")]]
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
    rows.append([btn("Back", "nav:main", style="primary")])
    return InlineKeyboardMarkup(rows)


def account_detail_kb(acc):
    aid = acc["_id"]
    rows = []
    if acc["role"] == "player":
        rows.append([
            btn("Set Default", f"acc:def:{aid}", style="primary"),
            btn("Delete", f"acc:del:{aid}", style="danger"),
        ])
    else:
        rows.append([btn("Delete", f"acc:del:{aid}", style="danger")])
    rows.append([btn("Back", "nav:acc", style="primary")])
    return InlineKeyboardMarkup(rows)


def account_del_confirm_kb(aid):
    return InlineKeyboardMarkup([
        [btn("Confirm Delete", f"acc:delc:{aid}", style="danger"), btn("Cancel", f"acc:v:{aid}", style="primary")],
    ])


def admins_kb(admins):
    rows = [[btn("Add Admin", "adm:add", style="success")]]
    for a in admins:
        nm = (a.get("name") or str(a["user_id"]))[:16]
        rows.append([
            btn(f"{nm} ({a['user_id']})", "noop"),
            btn("Remove", f"adm:del:{a['user_id']}", style="danger"),
        ])
    rows.append([btn("Back", "nav:main", style="primary")])
    return InlineKeyboardMarkup(rows)
