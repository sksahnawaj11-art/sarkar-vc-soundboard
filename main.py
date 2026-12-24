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
UI = {"page": 0, "del_mode": False}
OWNER_DM = filters.private & filters.user(OWNER_ID)


async def _edit(cb, text, markup=None):
    try:
        await cb.message.edit_text(text, reply_markup=markup)
    except Exception:
        await cb.message.reply_text(text, reply_markup=markup)


async def _status_text():
    s = await db.get_settings()
    pdoc = await db.get_default_player()
    tdoc = await db.get_tracker()
    p_name = pdoc["label"] if pdoc else "None"
    t_name = tdoc["label"] if tdoc else "None"
    in_vc = engine.in_vc.get(pdoc["_id"], False) if pdoc else False
    g_name = "None"
    if s.get("active_group"):
        g = await db.get_group(s["active_group"])
        g_name = g["title"] if g else str(s["active_group"])
    return (
        "**Private VC Soundboard**\n\n"
        f"VC Account: `{p_name}` ({'In VC' if in_vc else 'Idle'})\n"
        f"Main Account: `{t_name}`\n"
        f"Active Group: **{g_name}**\n"
        f"Auto-Follow: `{'ON' if s.get('auto_follow') else 'OFF'}`"
    )


async def _render_voices(cb, edit=True):
    voices = await db.list_voices("All")
    mode = "Delete mode ON (jis clip par tap karoge delete ho jayegi)" if UI["del_mode"] else "Clip par tap karte hi VC mein play hogi."
    text = f"**My Voices** ({len(voices)} saved)\n{mode}"
    mk = kb.voices_kb(voices, UI["page"], 10, delete_mode=UI["del_mode"])
    if edit:
        await _edit(cb, text, mk)
    else:
        await cb.message.reply_text(text, reply_markup=mk)


@bot.on_message(OWNER_DM & filters.command(["start", "panel", "menu"]))
async def cmd_start(_, msg):
    STATE.pop(OWNER_ID, None)
    UI["del_mode"] = False
    await msg.reply_text(await _status_text(), reply_markup=kb.main_kb())


@bot.on_message(OWNER_DM & filters.command("cancel"))
async def cmd_cancel(_, msg):
    STATE.pop(OWNER_ID, None)
    await msg.reply_text("Cancel ho gaya.", reply_markup=kb.main_kb())


@bot.on_callback_query()
async def on_cb(_, cb):
    if not cb.from_user or cb.from_user.id != OWNER_ID:
        return

    data = cb.data or ""
    if data == "noop":
        await cb.answer()
        return

    if data == "nav:main":
        STATE.pop(OWNER_ID, None)
        UI["del_mode"] = False
        await _edit(cb, await _status_text(), kb.main_kb())
    elif data == "nav:voices":
        STATE.pop(OWNER_ID, None)
        await _render_voices(cb, edit=True)
    elif data == "nav:add_v":
        log_ch = await db.get_log_channel()
        if not log_ch:
            await cb.answer("Pehle Settings mein Log Channel set karo!", show_alert=True)
            return
        STATE[OWNER_ID] = {"step": "add_voice_file"}
        await _edit(cb, "Koi bhi voice, comedy clip ya music file bhejo.", kb.cancel_kb("nav:voices"))
    elif data == "nav:acc":
        STATE.pop(OWNER_ID, None)
        accs = await db.list_accounts()
        await _edit(cb, f"**Accounts** ({len(accs)})\n`[VC*]` = Active VC player | `[Main]` = Tracker", kb.accounts_kb(accs))
    elif data == "nav:set":
        s = await db.get_settings()
        log_ch = await db.get_log_channel()
        await _edit(cb, f"**Settings**\nLog Channel: `{log_ch or 'Not Set'}`", kb.settings_kb(s))

    # --- Voices ---
    elif data == "v:delmode":
        UI["del_mode"] = not UI["del_mode"]
        await _render_voices(cb, edit=True)
    elif data.startswith("v:pg:"):
        UI["page"] = int(data.split(":")[2])
        await _render_voices(cb, edit=True)
    elif data.startswith("v:play:"):
        vid = data.split(":")[2]
        v = await db.get_voice(vid)
        if not v:
            await cb.answer("Clip nahi mili.", show_alert=True)
            return
        await cb.answer(f"Playing: {v['name']}")
        ok, m = await engine.play_voice(v)
        if not ok:
            await cb.message.reply_text(m)
    elif data.startswith("v:del:"):
        vid = data.split(":")[2]
        await db.delete_voice(vid)
        await cb.answer("Deleted!")
        await _render_voices(cb, edit=True)

    # --- Accounts ---
    elif data in ("acc:add_pl", "acc:add_tr"):
        role = "player" if data == "acc:add_pl" else "tracker"
        lbl = "VC Account" if role == "player" else "Main Account"
        STATE[OWNER_ID] = {"step": "acc_str", "role": role}
        await _edit(cb, f"**{lbl}** ka String Session paste karo.\n(Save hote hi message delete ho jayega.)", kb.cancel_kb("nav:acc"))
    elif data.startswith("acc:v:"):
        aid = data.split(":")[2]
        acc = await db.get_account(aid)
        if not acc:
            await cb.answer("Account nahi mila.", show_alert=True)
            return
        online = aid in engine.clients
        in_vc = engine.in_vc.get(aid, False)
        role_txt = "VC Account" if acc["role"] == "player" else "Main Account"
        await _edit(
            cb,
            f"**{acc['label']}**\nType: `{role_txt}` | Status: `{'Online' if online else 'Offline'}` | VC: `{'Joined' if in_vc else 'Idle'}`",
            kb.account_detail_kb(acc),
        )
    elif data.startswith("acc:def:"):
        aid = data.split(":")[2]
        await db.set_default_player(aid)
        await cb.answer("Default VC Account set!")
        acc = await db.get_account(aid)
        if acc:
            await _edit(cb, f"**{acc['label']}** ab active VC Account hai.", kb.account_detail_kb(acc))
    elif data.startswith("acc:del:"):
        aid = data.split(":")[2]
        await _edit(cb, "Pakka is session ko delete karna hai?", kb.account_del_confirm_kb(aid))
    elif data.startswith("acc:delc:"):
        aid = data.split(":")[2]
        await engine.stop_account(aid)
        await db.delete_account(aid)
        await cb.answer("Deleted!")
        accs = await db.list_accounts()
        await _edit(cb, f"**Accounts** ({len(accs)})", kb.accounts_kb(accs))

    # --- VC & Settings ---
    elif data == "vc:follow":
        await cb.answer("VC dhoondh rahe hain...")
        pdoc = await db.get_default_player()
        if not pdoc:
            await cb.message.reply_text("Pehle Accounts mein VC Account add karo.")
            return
        cid, title = await engine.find_owner_vc()
        if not cid:
            await cb.message.reply_text("Aap kisi group ki VC mein nahi mile. Group ki VC join karke dobara dabao (ya Settings -> Add Group Link se link add karo).")
            return
        ok, m = await engine.join_vc_silent(pdoc["_id"], cid)
        if ok:
            await db.update_settings(active_group=cid)
            await cb.message.reply_text(f"`{pdoc['label']}` silently **{title}** ki VC mein aa gaya hai.", reply_markup=kb.quick_vc_kb())
        else:
            await cb.message.reply_text(f"**Group:** {title}\n{m}")
    elif data == "vc:stop":
        pdoc = await db.get_default_player()
        if pdoc:
            _, m = await engine.stop_audio(pdoc["_id"])
            await cb.answer(m, show_alert=True)
        else:
            await cb.answer("Koi VC Account nahi hai.", show_alert=True)
    elif data == "vc:leave":
        pdoc = await db.get_default_player()
        if pdoc:
            _, m = await engine.leave_vc(pdoc["_id"])
            await cb.answer(m, show_alert=True)
        else:
            await cb.answer("Koi VC Account nahi hai.", show_alert=True)
    elif data == "vc:auto":
        s = await db.get_settings()
        await db.update_settings(auto_follow=not s.get("auto_follow", True))
        await _edit(cb, f"**Settings**\nLog Channel: `{await db.get_log_channel() or 'Not Set'}`", kb.settings_kb(await db.get_settings()))
    elif data == "vc:add_g":
        STATE[OWNER_ID] = {"step": "add_group"}
        await _edit(cb, "Group ka `@username`, `t.me/...` invite link, ya `-100...` chat ID bhejo:", kb.cancel_kb("nav:set"))
    elif data == "set:log":
        STATE[OWNER_ID] = {"step": "set_log_ch"}
        await _edit(cb, "Apne Private Log Channel ki ID (`-100...`) bhejo ya wahan se koi message forward karo.\n(Bot ko us channel mein admin rakhna.)", kb.cancel_kb("nav:set"))

    try:
        await cb.answer()
    except Exception:
        pass


@bot.on_message(OWNER_DM & (filters.voice | filters.audio | filters.document | filters.video_note))
async def on_media(_, msg):
    st = STATE.get(OWNER_ID, {})
    if st.get("step") in ("acc_str", "set_log_ch"):
        return
    log_ch = await db.get_log_channel()
    if not log_ch:
        await msg.reply_text("Pehle Settings mein Log Channel set karo.", reply_markup=kb.main_kb())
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
    STATE[OWNER_ID] = {
        "step": "add_voice_name",
        "pending_voice": {"log_msg_id": saved_msg.id, "file_id": media.file_id, "ext": ext},
    }
    await msg.reply_text("Audio mil gayi! Ab iska **naam** likhkar bhejo (direct save ho jayegi):", reply_markup=kb.cancel_kb("nav:voices"))


@bot.on_message(OWNER_DM & ~filters.command(["start", "panel", "menu", "cancel"]))
async def on_text(_, msg):
    st = STATE.get(OWNER_ID)
    if not st:
        return
    step = st.get("step")
    text = (msg.text or "").strip()

    if step == "set_log_ch":
        cid = None
        if msg.forward_from_chat:
            cid = msg.forward_from_chat.id
        elif text.lstrip("-").isdigit():
            cid = int(text)
        if not cid:
            await msg.reply_text("Valid `-100...` ID bhejo ya channel se message forward karo.")
            return
        await db.update_settings(log_channel=cid)
        STATE.pop(OWNER_ID, None)
        await msg.reply_text(f"Log Channel set: `{cid}`", reply_markup=kb.main_kb())

    elif step == "add_voice_name":
        if not text:
            return
        pv = st["pending_voice"]
        v = await db.add_voice(text, "Voice", pv["log_msg_id"], pv["file_id"], pv["ext"])
        STATE.pop(OWNER_ID, None)
        await msg.reply_text(f"Saved: **{v['name']}**", reply_markup=kb.voice_saved_kb(v["_id"]))

    elif step == "add_group":
        if not text:
            return
        invite = text if ("t.me/" in text or text.startswith("@")) else ""
        resolved_cl = None
        tdoc = await db.get_tracker()
        if tdoc and tdoc["_id"] in engine.clients:
            resolved_cl = engine.clients[tdoc["_id"]]
        else:
            pdoc = await db.get_default_player()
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
            await db.add_group(cid, title, invite)
            await db.update_settings(active_group=cid)
            engine._register_chat_id(cid)
            STATE.pop(OWNER_ID, None)
            await msg.reply_text(f"Group saved: **{title}** (`{cid}`)", reply_markup=kb.main_kb())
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
        tmp = Client("tmp_verify", api_id=API_ID, api_hash=API_HASH, session_string=text, in_memory=True)
        try:
            await tmp.start()
            me = await tmp.get_me()
            await tmp.stop()
            acc = await db.add_account(me.first_name or "Account", role, text, me.id, me.username or "")
            await engine.start_account(acc)
            STATE.pop(OWNER_ID, None)
            await wait.edit_text(f"**{acc['label']}** save aur online ho gaya!", reply_markup=kb.main_kb())
        except Exception as e:
            try:
                await tmp.stop()
            except Exception:
                pass
            await wait.edit_text(f"Session error: {type(e).__name__}: {e}", reply_markup=kb.cancel_kb("nav:acc"))


async def main():
    validate_config()
    ensure_silence_file()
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
