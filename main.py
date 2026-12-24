import asyncio
import signal
from pyrogram import Client, filters
from config import API_ID, API_HASH, BOT_TOKEN, OWNER_ID, validate_config
import database as db
import keyboards as kb
from vc_engine import VCEngine, ensure_silence_file

bot = Client("sarkar_vc_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN, in_memory=True)
engine = VCEngine()

STATE = {}
UI = {}


async def _is_allowed_filter(_, __, msg):
    return bool(msg.from_user and db.is_allowed_cached(msg.from_user.id))


ALLOWED_DM = filters.private & filters.create(_is_allowed_filter)


def _ui(uid: int):
    if uid not in UI:
        UI[uid] = {"page": 0, "del_mode": False}
    return UI[uid]


async def _edit(cb, text, markup=None):
    try:
        await cb.message.edit_text(text, reply_markup=markup)
    except Exception:
        await cb.message.reply_text(text, reply_markup=markup)


async def _status_text(uid: int):
    s = await db.get_settings(uid)
    pdoc = await db.get_default_player(uid)
    tdoc = await db.get_tracker(uid)
    voices_n = len(await db.list_voices(uid))
    p_name = pdoc["label"] if pdoc else "None"
    t_name = tdoc["label"] if tdoc else "None"
    in_vc = engine.in_vc.get(pdoc["_id"], False) if pdoc else False
    g_name = "None"
    if s.get("active_group"):
        g = await db.get_group(uid, s["active_group"])
        g_name = g["title"] if g else str(s["active_group"])
    log_lbl = await db.get_log_channel_label(uid)
    return (
        "**Private VC Soundboard**\n\n"
        f"VC Joiner Account: `{p_name}` ({'In VC' if in_vc else 'Idle'})\n"
        f"Mera Main Account: `{t_name}`\n"
        f"Active Group: **{g_name}**\n"
        f"Saved Voices: `{voices_n}` | Log: {log_lbl}\n"
        f"Auto-Follow: `{'ON' if s.get('auto_follow', True) else 'OFF'}`"
    )


async def _render_main(cb, uid: int):
    s = await db.get_settings(uid)
    await _edit(cb, await _status_text(uid), kb.main_kb(s, is_owner=(uid == int(OWNER_ID))))


async def _toast(cb, text: str):
    try:
        await cb.answer(str(text)[:180], show_alert=False)
    except Exception:
        pass


async def _render_voices(cb, uid: int):
    u = _ui(uid)
    voices = await db.list_voices(uid)
    mode = (
        "Delete mode ON (jis clip par tap karoge delete ho jayegi)."
        if u["del_mode"]
        else "Clip ke naam par tap karo — andar Play aur Stop button milega."
    )
    await _edit(cb, f"**Play Voice** ({len(voices)} saved)\n{mode}", kb.voices_kb(voices, u["page"], 10, u["del_mode"]))


async def _render_voice_ctrl(cb, uid: int, v, status: str = "Ready"):
    await _edit(cb, f"**{v['name']}**\nStatus: {status}", kb.voice_ctrl_kb(v["_id"]))


async def _render_add_account(cb):
    txt = (
        "**Account Add Karo**\n\n"
        "• **VC Joiner Account (Alt):**\n"
        "Ye aapka **doosra account** hai jo aapke peeche silently VC mein aayega, "
        "comedy/voice bajayega aur aapke leave karte hi 1–2 sec mein auto-leave kar dega.\n\n"
        "• **Mera Main Account (Track):**\n"
        "Ye aapka **khud ka account** hai jisse aap phone par VC mein baithte ho. "
        "Bot isse audio nahi bajayega — sirf ye track karega ki aap kab VC join ya leave kar rahe ho."
    )
    await _edit(cb, txt, kb.add_account_kb())


async def _render_admins(cb):
    admins = await db.list_admins()
    txt = (
        f"**Admins** ({len(admins)})\n"
        "Yahan add kiye gaye users ko bilkul alag private panel milta hai "
        "(zero accounts, zero voices — aapka data unhe nahi dikhta)."
    )
    await _edit(cb, txt, kb.admins_kb(admins))


@bot.on_message(ALLOWED_DM & filters.command(["start", "panel", "menu"]))
async def cmd_start(_, msg):
    uid = msg.from_user.id
    STATE.pop(uid, None)
    _ui(uid)["del_mode"] = False
    s = await db.get_settings(uid)
    await msg.reply_text(await _status_text(uid), reply_markup=kb.main_kb(s, is_owner=(uid == int(OWNER_ID))))


@bot.on_message(ALLOWED_DM & filters.command("cancel"))
async def cmd_cancel(_, msg):
    uid = msg.from_user.id
    STATE.pop(uid, None)
    s = await db.get_settings(uid)
    await msg.reply_text("Cancel ho gaya.", reply_markup=kb.main_kb(s, is_owner=(uid == int(OWNER_ID))))


@bot.on_callback_query()
async def on_cb(_, cb):
    if not cb.from_user or not db.is_allowed_cached(cb.from_user.id):
        return  # Strict private silent ignore

    uid = cb.from_user.id
    is_owner = (uid == int(OWNER_ID))
    data = cb.data or ""
    if data == "noop":
        await cb.answer()
        return

    if data == "nav:main":
        STATE.pop(uid, None)
        _ui(uid)["del_mode"] = False
        await _render_main(cb, uid)
    elif data == "nav:voices":
        STATE.pop(uid, None)
        await _render_voices(cb, uid)
    elif data == "nav:add_v":
        log_ch = await db.get_storage_log_channel(uid)
        if not log_ch:
            await cb.answer("Pehle Log Channel set karo!", show_alert=False)
            return
        STATE[uid] = {"step": "add_voice_file"}
        await _edit(cb, "Koi bhi voice, comedy clip ya music file bhejo.", kb.cancel_kb("nav:voices"))
    elif data == "nav:add_acc":
        STATE.pop(uid, None)
        await _render_add_account(cb)
    elif data == "nav:acc":
        STATE.pop(uid, None)
        accs = await db.list_accounts(uid)
        await _edit(
            cb,
            f"**My Accounts** ({len(accs)})\n`[VC*]` = Active VC Joiner | `[Main]` = Mera Tracker Account",
            kb.accounts_kb(accs),
        )

    # --- Owner-only Admin Panel ---
    elif data == "nav:admins":
        if not is_owner:
            return
        STATE.pop(uid, None)
        await _render_admins(cb)
    elif data == "adm:add":
        if not is_owner:
            return
        STATE[uid] = {"step": "add_admin"}
        await _edit(
            cb,
            "Jise admin dena hai uska **Telegram numeric User ID** bhejo (ya uska koi message forward karo).",
            kb.cancel_kb("nav:admins"),
        )
    elif data.startswith("adm:del:"):
        if not is_owner:
            return
        tid = int(data.split(":")[2])
        ok = await db.remove_admin(tid)
        if ok:
            await engine.stop_user_accounts(tid)
            STATE.pop(tid, None)
            await cb.answer("Admin hata diya gaya!")
        await _render_admins(cb)

    # --- Voices (strictly per user) ---
    elif data == "v:delmode":
        u = _ui(uid)
        u["del_mode"] = not u["del_mode"]
        await _render_voices(cb, uid)
    elif data.startswith("v:pg:"):
        _ui(uid)["page"] = int(data.split(":")[2])
        await _render_voices(cb, uid)
    elif data.startswith("v:open:"):
        vid = data.split(":")[2]
        v = await db.get_voice(uid, vid)
        if not v:
            await _toast(cb, "Clip nahi mili.")
            return
        await _render_voice_ctrl(cb, uid, v, status="Ready")
    elif data.startswith("v:play:"):
        vid = data.split(":")[2]
        v = await db.get_voice(uid, vid)
        if not v:
            await _toast(cb, "Clip nahi mili.")
            return
        ok, m = await engine.play_voice(uid, v)
        if ok:
            await _toast(cb, f"Playing: {v['name']}")
            await _render_voice_ctrl(cb, uid, v, status="Playing...")
        else:
            await _toast(cb, m.splitlines()[0])
            await _render_voice_ctrl(cb, uid, v, status=f"Error: {m[:1200]}")
    elif data.startswith("v:stop:"):
        vid = data.split(":")[2]
        v = await db.get_voice(uid, vid)
        pdoc = await db.get_default_player(uid)
        if pdoc:
            _, m = await engine.stop_audio(uid, pdoc["_id"])
        else:
            m = "Koi VC Joiner Account nahi hai."
        await _toast(cb, m)
        if v:
            await _render_voice_ctrl(cb, uid, v, status=m)
    elif data.startswith("v:del:"):
        vid = data.split(":")[2]
        await db.delete_voice(uid, vid)
        await cb.answer("Deleted!")
        await _render_voices(cb, uid)

    # --- Accounts (strictly per user) ---
    elif data in ("acc:add_pl", "acc:add_tr"):
        role = "player" if data == "acc:add_pl" else "tracker"
        if role == "player":
            prompt = (
                "**VC Joiner Account (Alt)** ka String Session paste karo.\n"
                "(Ye aapke peeche VC mein aayega aur audio bajayega. Paste karte hi message delete ho jayega.)"
            )
        else:
            prompt = (
                "**Mera Main Account (Track)** ka String Session paste karo.\n"
                "(Ye sirf aapki VC join/leave detect karega, audio nahi bajayega. Paste karte hi message delete ho jayega.)"
            )
        STATE[uid] = {"step": "acc_str", "role": role}
        await _edit(cb, prompt, kb.cancel_kb("nav:add_acc"))
    elif data.startswith("acc:v:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if not acc:
            await cb.answer("Account nahi mila.", show_alert=False)
            return
        online = aid in engine.clients
        in_vc = engine.in_vc.get(aid, False)
        role_txt = "VC Joiner Account (Alt)" if acc["role"] == "player" else "Mera Main Account (Track)"
        await _edit(
            cb,
            f"**{acc['label']}**\nRole: `{role_txt}`\nStatus: `{'Online' if online else 'Offline'}` | VC: `{'Joined' if in_vc else 'Idle'}`",
            kb.account_detail_kb(acc),
        )
    elif data.startswith("acc:def:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if not acc or acc["role"] != "player":
            await cb.answer("Account nahi mila.", show_alert=False)
            return
        await db.set_default_player(uid, aid)
        await cb.answer("Default VC Joiner set!")
        await _edit(cb, f"**{acc['label']}** ab aapka active VC Joiner Account hai.", kb.account_detail_kb(acc))
    elif data.startswith("acc:del:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if not acc:
            await cb.answer("Account nahi mila.", show_alert=False)
            return
        await _edit(cb, f"Pakka **{acc['label']}** ko delete karna hai?", kb.account_del_confirm_kb(aid))
    elif data.startswith("acc:delc:"):
        aid = data.split(":")[2]
        acc = await db.get_account(uid, aid)
        if acc:
            await engine.stop_account(aid)
            await db.delete_account(uid, aid)
        await cb.answer("Deleted!")
        accs = await db.list_accounts(uid)
        await _edit(cb, f"**My Accounts** ({len(accs)})", kb.accounts_kb(accs))

    # --- Direct VC & Config Controls ---
    elif data == "vc:follow":
        await cb.answer("VC dhoondh rahe hain...")
        pdoc = await db.get_default_player(uid)
        if not pdoc:
            await cb.message.reply_text("Pehle Add Account mein VC Joiner Account add karo.")
            return
        cid, title = await engine.find_user_vc(uid, force_dialogs=True)
        if not cid:
            await cb.message.reply_text(
                "Aap kisi group ki VC mein nahi mile. VC join karke dobara dabao "
                "(ya Add Group Link se link add karo)."
            )
            return
        ok, m = await engine.join_vc_silent(uid, pdoc["_id"], cid)
        if ok:
            await db.update_settings(uid, active_group=cid)
            await cb.message.reply_text(
                f"`{pdoc['label']}` silently **{title}** ki VC mein aa gaya hai.",
                reply_markup=kb.quick_vc_kb(),
            )
        else:
            await cb.message.reply_text(f"**Group:** {title}\n{m}")
    elif data == "vc:stop":
        pdoc = await db.get_default_player(uid)
        if pdoc:
            _, m = await engine.stop_audio(uid, pdoc["_id"])
            await cb.answer(m, show_alert=False)
        else:
            await cb.answer("Koi VC Joiner Account nahi hai.", show_alert=False)
    elif data == "vc:leave":
        pdoc = await db.get_default_player(uid)
        if pdoc:
            _, m = await engine.leave_vc(pdoc["_id"], manual=True)
            await cb.answer(m, show_alert=False)
        else:
            await cb.answer("Koi VC Joiner Account nahi hai.", show_alert=False)
    elif data == "vc:auto":
        s = await db.get_settings(uid)
        await db.update_settings(uid, auto_follow=not s.get("auto_follow", True))
        await _render_main(cb, uid)
    elif data == "vc:add_g":
        STATE[uid] = {"step": "add_group"}
        await _edit(cb, "Group ka `@username`, `t.me/...` invite link, ya `-100...` chat ID bhejo:", kb.cancel_kb("nav:main"))
    elif data == "set:log":
        STATE[uid] = {"step": "set_log_ch"}
        await _edit(
            cb,
            "Apne Private Log Channel ki ID (`-100...`) bhejo ya wahan se koi message forward karo.\n"
            "(Bot ko us channel mein admin rakhna. Khali chhodna ho to Cancel dabao.)",
            kb.cancel_kb("nav:main"),
        )

    try:
        await cb.answer()
    except Exception:
        pass


@bot.on_message(ALLOWED_DM & (filters.voice | filters.audio | filters.document | filters.video_note))
async def on_media(_, msg):
    uid = msg.from_user.id
    st = STATE.get(uid, {})
    if st.get("step") in ("acc_str", "set_log_ch", "add_admin"):
        return
    log_ch = await db.get_storage_log_channel(uid)
    if not log_ch:
        await msg.reply_text("Pehle Log Channel set karo.")
        return
    media = msg.voice or msg.audio or msg.video_note or msg.document
    if msg.document and not (msg.document.mime_type or "").startswith(("audio/", "video/")):
        return
    ext = "ogg"
    if msg.audio and msg.audio.file_name and "." in msg.audio.file_name:
        ext = msg.audio.file_name.rsplit(".", 1)[-1].lower()
    elif msg.document and msg.document.file_name and "." in msg.document.file_name:
        ext = msg.document.file_name.rsplit(".", 1)[-1].lower()
    elif msg.video_note:
        ext = "mp4"
    try:
        saved_msg = await msg.copy(log_ch)
    except Exception as e:
        await msg.reply_text(f"Log channel error (bot admin hai?): {e}")
        return
    STATE[uid] = {
        "step": "add_voice_name",
        "pending_voice": {
            "log_msg_id": saved_msg.id,
            "stored_chat_id": log_ch,
            "file_id": media.file_id,
            "ext": ext,
        },
    }
    await msg.reply_text("Audio mil gayi! Ab iska **naam** likhkar bhejo (direct save ho jayegi):", reply_markup=kb.cancel_kb("nav:voices"))


@bot.on_message(ALLOWED_DM & ~filters.command(["start", "panel", "menu", "cancel"]))
async def on_text(_, msg):
    uid = msg.from_user.id
    is_owner = (uid == int(OWNER_ID))
    st = STATE.get(uid)
    if not st:
        return
    step = st.get("step")
    text = (msg.text or "").strip()

    if step == "add_admin" and is_owner:
        tid = None
        name = ""
        uname = ""
        if msg.forward_from:
            tid = msg.forward_from.id
            name = msg.forward_from.first_name or ""
            uname = msg.forward_from.username or ""
        elif text.isdigit():
            tid = int(text)
            try:
                uobj = await bot.get_users(tid)
                name = uobj.first_name or ""
                uname = uobj.username or ""
            except Exception:
                name = str(tid)
        if not tid:
            await msg.reply_text("Valid numeric Telegram User ID bhejo (agar forward privacy ON ho to sirf ID likhkar bhejo).")
            return
        if tid == int(OWNER_ID):
            STATE.pop(uid, None)
            await msg.reply_text("Aap pehle se Owner ho.", reply_markup=kb.admins_kb(await db.list_admins()))
            return
        doc = await db.add_admin(tid, name, uname)
        STATE.pop(uid, None)
        await msg.reply_text(
            f"Admin added: **{doc['name']}** (`{tid}`)\n"
            "Jab wo bot `/start` karega, use apna bilkul alag zero panel milega.",
            reply_markup=kb.admins_kb(await db.list_admins()),
        )

    elif step == "set_log_ch":
        cid = None
        if msg.forward_from_chat:
            cid = msg.forward_from_chat.id
        elif text.lstrip("-").isdigit():
            cid = int(text)
        if not cid:
            await msg.reply_text("Valid `-100...` ID bhejo ya channel se message forward karo.")
            return
        await db.update_settings(uid, log_channel=cid)
        STATE.pop(uid, None)
        s = await db.get_settings(uid)
        await msg.reply_text(f"Log Channel set: `{cid}`", reply_markup=kb.main_kb(s, is_owner=is_owner))

    elif step == "add_voice_name":
        if not text:
            return
        pv = st["pending_voice"]
        v = await db.add_voice(uid, text, pv["log_msg_id"], pv["file_id"], pv["ext"], pv["stored_chat_id"])
        STATE.pop(uid, None)
        await msg.reply_text(f"Saved: **{v['name']}**", reply_markup=kb.voice_saved_kb(v["_id"]))

    elif step == "add_group":
        if not text:
            return
        invite = text if ("t.me/" in text or text.startswith("@")) else ""
        resolved_cl = None
        tdoc = await db.get_tracker(uid)
        if tdoc and tdoc["_id"] in engine.clients:
            resolved_cl = engine.clients[tdoc["_id"]]
        else:
            pdoc = await db.get_default_player(uid)
            if pdoc and pdoc["_id"] in engine.clients:
                resolved_cl = engine.clients[pdoc["_id"]]
        try:
            cid = int(text) if text.lstrip("-").isdigit() else None
            title = text
            if resolved_cl:
                if cid:
                    chat = await resolved_cl.get_chat(cid)
                else:
                    try:
                        chat = await resolved_cl.get_chat(text)
                    except Exception:
                        chat = await resolved_cl.join_chat(text)
                cid = chat.id
                title = chat.title or str(cid)
                if getattr(chat, "username", None) and not invite:
                    invite = f"https://t.me/{chat.username}"
            if not cid:
                await msg.reply_text("Group resolve nahi hua. Valid link ya `-100...` ID bhejo.")
                return
            await db.add_group(uid, cid, title, invite)
            await db.update_settings(uid, active_group=cid)
            engine._register_chat_id(cid)
            STATE.pop(uid, None)
            s = await db.get_settings(uid)
            await msg.reply_text(f"Group saved: **{title}** (`{cid}`)", reply_markup=kb.main_kb(s, is_owner=is_owner))
        except Exception as e:
            await msg.reply_text(f"Group error: {type(e).__name__}: {e}")

    elif step == "acc_str":
        role = st["role"]
        try:
            await msg.delete()
        except Exception:
            pass
        if len(text) < 50:
            await msg.reply_text("String session valid nahi lag raha.")
            return
        wait = await msg.reply_text("Session verify ho raha hai...")
        tmp = Client(f"tmp_v_{uid}", api_id=API_ID, api_hash=API_HASH, session_string=text, in_memory=True)
        try:
            await tmp.start()
            me = await tmp.get_me()
            await tmp.stop()
            acc = await db.add_account(uid, me.first_name or "Account", role, text, me.id, me.username or "")
            await engine.start_account(acc)
            STATE.pop(uid, None)
            s = await db.get_settings(uid)
            note = ""
            if role == "tracker" and me.id != uid:
                note = "\n\nNote: Is account ki ID aapke Telegram ID se alag hai — Auto-Follow tabhi track karega jab aap apna khud ka Main Account jodo."
            elif role == "player" and me.id == uid:
                note = "\n\nNote: Aapne apna hi account VC Joiner mein dala hai — smooth audio ke liye alt account better rehta hai."
            await wait.edit_text(
                f"**{acc['label']}** (`{'VC Joiner' if role == 'player' else 'Mera Main'}`) save aur online ho gaya!{note}",
                reply_markup=kb.main_kb(s, is_owner=is_owner),
            )
        except Exception as e:
            try:
                await tmp.stop()
            except Exception:
                pass
            await wait.edit_text(f"Session error: {type(e).__name__}: {e}", reply_markup=kb.cancel_kb("nav:add_acc"))


async def main():
    validate_config()
    ensure_silence_file()
    await db.migrate_legacy_to_owner()
    await db.load_admins_cache()
    await bot.start()
    engine.set_bot(bot)
    await engine.load_all_accounts()
    watcher = asyncio.create_task(engine.auto_follow_loop())

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    print("Private VC Soundboard started!")
    try:
        await stop_event.wait()
    finally:
        watcher.cancel()
        await engine.stop_all()
        await bot.stop()


if __name__ == "__main__":
    asyncio.run(main())
