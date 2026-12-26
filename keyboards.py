import inspect
import re
import string
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

try:
    from pyrogram.enums import ButtonStyle as _BTN_STYLE
except Exception:
    _BTN_STYLE = None

_BTN_PARAMS = set(inspect.signature(InlineKeyboardButton.__init__).parameters.keys())

_SMALL_CAPS = "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ"
_SC_MAP = str.maketrans(
    string.ascii_lowercase + string.ascii_uppercase,
    _SMALL_CAPS + _SMALL_CAPS,
)
_HTML_SKIP_RE = re.compile(
    r"(<code\b[^>]*>.*?</code>|<[^>]+>|&[A-Za-z0-9#]+;|https?://\S+)",
    flags=re.S | re.I,
)


def _sc(text) -> str:
    return str(text or "").translate(_SC_MAP)


def small_caps(text) -> str:
    return _sc(text)


def small_caps_html(text) -> str:
    if not text:
        return ""
    parts = _HTML_SKIP_RE.split(str(text))
    return "".join(p if (i % 2 == 1) else _sc(p) for i, p in enumerate(parts))


def clean_no_autoplay_text(text: str) -> str:
    if not text:
        return ""
    text = re.sub(
        r"<blockquote>[^<]*(?:autoplay|ᴀᴜᴛᴏᴘʟᴀʏ|auto-play|ᴀᴜᴛᴏ-ᴘʟᴀʏ)[^<]*</blockquote>\s*",
        "",
        str(text),
        flags=re.I,
    )
    out = []
    for ln in text.splitlines():
        ln = re.sub(
            r"\s*\|\s*(?:✨\s*)?(?:<b>)?(?:autoplay|ᴀᴜᴛᴏᴘʟᴀʏ|auto-play|ᴀᴜᴛᴏ-ᴘʟᴀʏ)\s*:?(?:</b>)?\s*(?:<code>)?(?:on|off|ᴏɴ|ᴏꜰꜰ)(?:</code>)?",
            "",
            ln,
            flags=re.I,
        )
        low = ln.lower()
        if "autoplay" in low or "ᴀᴜᴛᴏᴘʟᴀʏ" in ln or "auto-play" in low:
            opens = len(re.findall(r"<blockquote\b[^>]*>", ln, flags=re.I))
            closes = len(re.findall(r"</blockquote>", ln, flags=re.I))
            if opens == closes:
                continue
            if closes > opens and out:
                out[-1] = out[-1] + ("</blockquote>" * (closes - opens))
                continue
            if opens > closes:
                out.append("<blockquote>" * (opens - closes))
                continue
        out.append(ln)
    return "\n".join(out)


def btn(text, data=None, url=None, style=None):
    kw = {}
    if data is not None:
        kw["callback_data"] = data
    if url is not None:
        kw["url"] = url
    if style and "style" in _BTN_PARAMS:
        mapped = getattr(_BTN_STYLE, str(style).upper(), None) if _BTN_STYLE is not None else None
        kw["style"] = mapped if mapped is not None else style
    label = _sc(text)
    try:
        return InlineKeyboardButton(label, **kw)
    except TypeError:
        kw.pop("style", None)
        return InlineKeyboardButton(label, **kw)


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
        [btn("▸ play voice", "nav:voices", style="success")],
        [btn("＋ add voice", "nav:add_v")],
        [
            btn("◎ follow me", "vc:follow", style="success"),
            btn("⚙ my acc", "nav:acc", style="primary"),
        ],
        [
            btn("＋ account", "nav:add_acc", style="primary"),
            btn("■ stop", "vc:stop", style="danger"),
        ],
        [
            btn(f"⇄ auto-flw: {'on' if af else 'off'}", "vc:auto", style="success" if af else "danger"),
            btn("× leave vc", "vc:leave"),
        ],
        [
            btn("🔗 add group", "vc:add_g", style="primary"),
            btn("📁 log ch", "set:log"),
        ],
    ]
    if is_owner:
        rows.append([btn("👑 admins", "nav:admins")])
    return InlineKeyboardMarkup(rows)


def quick_vc_kb():
    return InlineKeyboardMarkup([
        [btn("▸ play voice", "nav:voices", style="success"), btn("■ stop", "vc:stop", style="danger")],
        [btn("× leave vc", "vc:leave"), btn("⌂ menu", "nav:main", style="primary")],
    ])


def cancel_kb(back_data="nav:main"):
    return InlineKeyboardMarkup([[btn("× cancel", back_data, style="danger")]])


def player_kb(vid, pos=0, dur=0, loop_on=False, autoplay_on=False):
    bar = make_progress_bar(pos, dur, width=9)
    return InlineKeyboardMarkup([
        [btn(bar, f"p:bar:{vid}", style="danger")],
        [
            btn("⇄", f"p:replay:{vid}", style="success"),
            btn("⏸", f"p:pause:{vid}"),
            btn("▶", f"p:play:{vid}", style="primary"),
        ],
        [
            btn("■ stop", f"p:stop:{vid}", style="danger"),
            btn(f"↻ ({'on' if loop_on else 'off'})", f"p:loop:{vid}", style="primary"),
        ],
    ])


def voice_saved_kb(vid):
    return player_kb(vid, 0, 0, False, False)


def yt_kb(running=False, paused=False, pos=0, dur=0, loop_on=False, autoplay_on=True, yt_url="", has_queue=False, stay_vc_on=False):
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
            ],
            [
                btn(f"✨ auto ({'on' if autoplay_on else 'off'})", "yt:autoplay", style="success" if autoplay_on else None),
                btn(f"📌 stay vc ({'on' if stay_vc_on else 'off'})", "yt:stay", style="success" if stay_vc_on else None),
            ],
        ])
    return InlineKeyboardMarkup([
        [
            btn("⏭", "yt:skip"),
            btn("⛔ ×", "yt:stop"),
        ],
        [
            btn(f"✨ auto ({'on' if autoplay_on else 'off'})", "yt:autoplay", style="success" if autoplay_on else None),
            btn(f"📌 stay vc ({'on' if stay_vc_on else 'off'})", "yt:stay", style="success" if stay_vc_on else None),
        ],
    ])

def yt_queue_kb(has_current=False, has_queue=False, queue=None, autoplay_on=True, stay_vc_on=False):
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
    rows.append([
        btn(f"✨ auto ({'on' if autoplay_on else 'off'})", "yt:autoplay", style="success" if autoplay_on else None),
        btn(f"📌 stay vc ({'on' if stay_vc_on else 'off'})", "yt:stay", style="success" if stay_vc_on else None),
    ])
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
