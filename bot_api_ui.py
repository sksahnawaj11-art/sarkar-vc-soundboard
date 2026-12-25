import asyncio
import json
import mimetypes
import os
import urllib.error
import urllib.request
import uuid
from types import SimpleNamespace
from pyrogram.types import InlineKeyboardMarkup

_VALID_STYLES = {"primary", "success", "danger"}


def _resolve_token(bot=None) -> str:
    for val in (
        getattr(bot, "bot_token", None) if bot is not None else None,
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


def _parse_mode_str(pm):
    if not pm:
        return None
    s = str(getattr(pm, "value", pm)).lower()
    if "html" in s:
        return "HTML"
    if "markdown" in s:
        return "Markdown"
    return None


def _extract_style(st):
    if not st:
        return None
    val = getattr(st, "value", None)
    if isinstance(val, str) and val.lower() in _VALID_STYLES:
        return val.lower()
    name = getattr(st, "name", None)
    if isinstance(name, str) and name.lower() in _VALID_STYLES:
        return name.lower()
    raw = str(st).split(".")[-1].strip().lower()
    return raw if raw in _VALID_STYLES else None


def markup_to_bot_api_dict(markup):
    if isinstance(markup, dict) and "inline_keyboard" in markup:
        return markup
    rows_out = []
    for row in getattr(markup, "inline_keyboard", []) or []:
        r = []
        for b in row:
            item = {"text": str(getattr(b, "text", ""))}
            if getattr(b, "url", None):
                item["url"] = str(b.url)
            elif getattr(b, "callback_data", None) is not None:
                item["callback_data"] = str(b.callback_data)
            st = _extract_style(getattr(b, "style", None))
            if st:
                item["style"] = st
            eid = getattr(b, "icon_custom_emoji_id", None)
            if eid:
                item["icon_custom_emoji_id"] = str(eid)
            r.append(item)
        if r:
            rows_out.append(r)
    return {"inline_keyboard": rows_out}


def _strip_btn_field(rm, field: str):
    if not isinstance(rm, dict) or "inline_keyboard" not in rm:
        return rm, False
    changed = False
    new_rows = []
    for row in rm["inline_keyboard"]:
        nr = []
        for b in row:
            nb = dict(b)
            if field in nb:
                nb.pop(field, None)
                changed = True
            nr.append(nb)
        new_rows.append(nr)
    return {"inline_keyboard": new_rows}, changed


def _multipart_body(fields: dict, file_field: str, filename: str, file_bytes: bytes, content_type: str):
    boundary = f"----SarkarUI{uuid.uuid4().hex}"
    chunks = []
    for k, v in fields.items():
        if v is None:
            continue
        val = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{val}\r\n".encode("utf-8")
        )
    chunks.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _api_post_sync(token: str, method: str, payload: dict, photo_bytes=None, photo_name="photo.jpg", photo_ct="image/jpeg"):
    url = f"https://api.telegram.org/bot{token}/{method}"
    if photo_bytes is not None:
        body, ctype = _multipart_body(payload, "photo", photo_name, photo_bytes, photo_ct)
    else:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        ctype = "application/json"
    req = urllib.request.Request(url, data=body, headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return json.loads(raw)
        except Exception:
            return {"ok": False, "error_code": e.code, "description": raw}
    except Exception as e:
        return {"ok": False, "description": str(e)}


async def _call_with_fallback(token: str, method: str, payload: dict, photo_bytes=None, photo_name="photo.jpg", photo_ct="image/jpeg"):
    cur = dict(payload)
    res = await asyncio.to_thread(_api_post_sync, token, method, cur, photo_bytes, photo_name, photo_ct)
    if res.get("ok"):
        return res
    desc = str(res.get("description", "")).lower()
    if "not modified" in desc:
        return res
    for field in ("icon_custom_emoji_id", "style"):
        rm = cur.get("reply_markup")
        if rm:
            new_rm, changed = _strip_btn_field(rm, field)
            if changed:
                cur["reply_markup"] = new_rm
                res = await asyncio.to_thread(_api_post_sync, token, method, cur, photo_bytes, photo_name, photo_ct)
                if res.get("ok") or "not modified" in str(res.get("description", "")).lower():
                    return res
    return res


def _read_photo(photo):
    if isinstance(photo, str) and os.path.isfile(photo):
        with open(photo, "rb") as f:
            data = f.read()
        ct = mimetypes.guess_type(photo)[0] or "image/jpeg"
        return data, os.path.basename(photo), ct
    if hasattr(photo, "read"):
        pos = photo.tell() if hasattr(photo, "tell") else None
        data = photo.read()
        if pos is not None and hasattr(photo, "seek"):
            try:
                photo.seek(pos)
            except Exception:
                pass
        name = os.path.basename(getattr(photo, "name", "photo.jpg") or "photo.jpg")
        ct = mimetypes.guess_type(name)[0] or "image/jpeg"
        return data, name, ct
    return None, "photo.jpg", "image/jpeg"


class BotApiMessage:
    def __init__(self, bot, data: dict, fallback_chat_id=None, fallback_msg_id=None):
        self._client = bot
        self.id = data.get("message_id", fallback_msg_id)
        self.message_id = self.id
        ch = data.get("chat") or {}
        cid = ch.get("id", fallback_chat_id)
        self.chat = SimpleNamespace(id=cid)
        self.text = data.get("text")
        self.caption = data.get("caption")
        photos = data.get("photo") or []
        self.photo = SimpleNamespace(file_id=photos[-1].get("file_id")) if photos else None

    async def edit_text(self, text, **kwargs):
        return await self._client.edit_message_text(self.chat.id, self.id, text, **kwargs)

    async def edit_caption(self, caption="", **kwargs):
        return await self._client.edit_message_caption(self.chat.id, self.id, caption, **kwargs)

    async def edit_reply_markup(self, reply_markup=None, **kwargs):
        return await self._client.edit_message_reply_markup(self.chat.id, self.id, reply_markup=reply_markup, **kwargs)

    async def delete(self):
        return await self._client.delete_messages(self.chat.id, self.id)

    async def reply_text(self, text, **kwargs):
        return await self._client.send_message(self.chat.id, text, reply_to_message_id=self.id, **kwargs)


def _is_inline_mk(mk) -> bool:
    return isinstance(mk, InlineKeyboardMarkup) or (isinstance(mk, dict) and "inline_keyboard" in mk)


def enable_raw_bot_api(bot):
    if getattr(bot, "_raw_api_hooked", False):
        return
    token = _resolve_token(bot)
    if not token:
        print("[bot_api_ui] BOT_TOKEN nahi mila, Pyrogram default active.")
        return

    orig_send_msg = bot.send_message
    orig_send_photo = bot.send_photo
    orig_edit_text = bot.edit_message_text
    orig_edit_cap = bot.edit_message_caption
    orig_edit_rm = bot.edit_message_reply_markup

    async def send_message_raw(*args, **kwargs):
        rm = kwargs.get("reply_markup")
        if not _is_inline_mk(rm):
            return await orig_send_msg(*args, **kwargs)
        chat_id = kwargs.get("chat_id", args[0] if len(args) > 0 else None)
        text = kwargs.get("text", args[1] if len(args) > 1 else "")
        payload = {
            "chat_id": chat_id,
            "text": str(text),
            "reply_markup": markup_to_bot_api_dict(rm),
            "protect_content": True,
        }
        pm = _parse_mode_str(kwargs.get("parse_mode"))
        if pm:
            payload["parse_mode"] = pm
        if kwargs.get("disable_web_page_preview"):
            payload["disable_web_page_preview"] = True
        if kwargs.get("reply_to_message_id"):
            payload["reply_to_message_id"] = int(kwargs["reply_to_message_id"])
        res = await _call_with_fallback(token, "sendMessage", payload)
        if res.get("ok"):
            return BotApiMessage(bot, res.get("result") or {}, chat_id)
        return await orig_send_msg(*args, **kwargs)

    async def send_photo_raw(*args, **kwargs):
        rm = kwargs.get("reply_markup")
        if not _is_inline_mk(rm):
            return await orig_send_photo(*args, **kwargs)
        chat_id = kwargs.get("chat_id", args[0] if len(args) > 0 else None)
        photo = kwargs.get("photo", args[1] if len(args) > 1 else None)
        caption = kwargs.get("caption", args[2] if len(args) > 2 else "")
        payload = {
            "chat_id": chat_id,
            "caption": str(caption or ""),
            "reply_markup": markup_to_bot_api_dict(rm),
            "protect_content": True,
        }
        pm = _parse_mode_str(kwargs.get("parse_mode"))
        if pm:
            payload["parse_mode"] = pm
        if kwargs.get("reply_to_message_id"):
            payload["reply_to_message_id"] = int(kwargs["reply_to_message_id"])
        pbytes, pname, pct = await asyncio.to_thread(_read_photo, photo)
        if pbytes is None and isinstance(photo, str):
            payload["photo"] = photo
        res = await _call_with_fallback(token, "sendPhoto", payload, pbytes, pname, pct)
        if res.get("ok"):
            return BotApiMessage(bot, res.get("result") or {}, chat_id)
        return await orig_send_photo(*args, **kwargs)

    async def edit_text_raw(*args, **kwargs):
        rm = kwargs.get("reply_markup")
        if not _is_inline_mk(rm):
            return await orig_edit_text(*args, **kwargs)
        chat_id = kwargs.get("chat_id", args[0] if len(args) > 0 else None)
        msg_id = kwargs.get("message_id", args[1] if len(args) > 1 else None)
        text = kwargs.get("text", args[2] if len(args) > 2 else "")
        payload = {
            "chat_id": chat_id,
            "message_id": msg_id,
            "text": str(text),
            "reply_markup": markup_to_bot_api_dict(rm),
        }
        pm = _parse_mode_str(kwargs.get("parse_mode"))
        if pm:
            payload["parse_mode"] = pm
        res = await _call_with_fallback(token, "editMessageText", payload)
        if res.get("ok") or "not modified" in str(res.get("description", "")).lower():
            return BotApiMessage(bot, res.get("result") or {}, chat_id, msg_id)
        return await orig_edit_text(*args, **kwargs)

    async def edit_cap_raw(*args, **kwargs):
        rm = kwargs.get("reply_markup")
        if not _is_inline_mk(rm):
            return await orig_edit_cap(*args, **kwargs)
        chat_id = kwargs.get("chat_id", args[0] if len(args) > 0 else None)
        msg_id = kwargs.get("message_id", args[1] if len(args) > 1 else None)
        caption = kwargs.get("caption", args[2] if len(args) > 2 else "")
        payload = {
            "chat_id": chat_id,
            "message_id": msg_id,
            "caption": str(caption or ""),
            "reply_markup": markup_to_bot_api_dict(rm),
        }
        pm = _parse_mode_str(kwargs.get("parse_mode"))
        if pm:
            payload["parse_mode"] = pm
        res = await _call_with_fallback(token, "editMessageCaption", payload)
        if res.get("ok") or "not modified" in str(res.get("description", "")).lower():
            return BotApiMessage(bot, res.get("result") or {}, chat_id, msg_id)
        return await orig_edit_cap(*args, **kwargs)

    async def edit_rm_raw(*args, **kwargs):
        rm = kwargs.get("reply_markup", args[2] if len(args) > 2 else None)
        if not _is_inline_mk(rm):
            return await orig_edit_rm(*args, **kwargs)
        chat_id = kwargs.get("chat_id", args[0] if len(args) > 0 else None)
        msg_id = kwargs.get("message_id", args[1] if len(args) > 1 else None)
        payload = {
            "chat_id": chat_id,
            "message_id": msg_id,
            "reply_markup": markup_to_bot_api_dict(rm),
        }
        res = await _call_with_fallback(token, "editMessageReplyMarkup", payload)
        if res.get("ok") or "not modified" in str(res.get("description", "")).lower():
            return BotApiMessage(bot, res.get("result") or {}, chat_id, msg_id)
        return await orig_edit_rm(*args, **kwargs)

    bot.send_message = send_message_raw
    bot.send_photo = send_photo_raw
    bot.edit_message_text = edit_text_raw
    bot.edit_message_caption = edit_cap_raw
    bot.edit_message_reply_markup = edit_rm_raw
    bot._raw_api_hooked = True
    print("[bot_api_ui] Raw Telegram Bot API active!")
