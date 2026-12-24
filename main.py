import asyncio
import os
import shutil
import signal
from pyrogram import Client, filters
from pyrogram.errors import SessionPasswordNeeded, RPCError
from config import API_ID, API_HASH, BOT_TOKEN, OWNER_ID, CACHE_DIR, SILENCE_FILE, validate_config
import database as db
import keyboards as kb
from vc_engine import VCEngine, ensure_silence_file

bot = Client("sarkar_vc_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN, in_memory=True)
engine = VCEngine()

STATE = {}
UI = {"cat_idx": 0, "page": 0}
PENDING_LOGIN = {}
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
        f"Player: `{p_name}` ({'In VC' if in_vc else 'Idle'})\n"
        f"Tracker: `{t_name}`\n"
        f"Active Group: **{g_name}**\n"
        f"Auto-Follow: `{'ON' if s.get('auto_follow') else 'OFF'}` | Stay: `{'ON' if s.get('stay_mode') else 'OFF'}`"
    )


async def _render_voices(cb_or_msg, edit=True):
    cats = await db.list_categories()
    all_cats = ["All"] + cats
    idx = UI["cat_idx"] if UI["cat_idx"] < len(all_cats) else 0
    UI["cat_idx"] = idx
    voices = await db.list_voices(all_cats[idx])
    pdoc = await db.get_default_player()
    aid = pdoc["_id"] if pdoc else None
    is_paused = engine.is_paused.get(aid, False) if aid else False
    loop_on = bool(engine.loop_vid.get(aid)) if aid else False
    is_playing = engine.playing.get(aid, False) if aid else False
    text = f"**My Voices** ({len(voices)} clips) | Filter: `{all_cats[idx]}`"
    mk = kb.voices_kb(voices, cats, idx, UI["page"], 8, is_paused, loop_on, is_playing)
    if edit:
        await _edit(cb_or_msg, text, mk)
    else:
        await cb_or_msg.reply_text(text, reply_markup=mk)


async def _render_active_vc(cb):
    s = await db.get_settings()
    pdoc = await db.get_default_player()
    aid = pdoc["_id"] if pdoc else None
    is_muted = engine.is_muted.get(aid, True) if aid else True
    g_name = "None"
    if s.get("active_group"):
        g = await db.get_group(s["active_group"])
        g_name = g["title"] if g else str(s["active_group"])
    p_name = pdoc["label"] if pdoc else "None"
    text = (
        "**Active VC Control**\n\n"
        f"Target Group: **{g_name}**\n"
        f"Player Account: `{p_name}`\n"
        f"VC Status: `{'Joined' if (aid and engine.in_vc.get(aid)) else 'Idle'}`"
    )
    await _edit(cb, text, kb.active_vc_kb(s, is_muted))


async def _cleanup_pending_login():
    info = PENDING_LOGIN.pop(OWNER_ID, None)
    if info and info.get("client"):
        try:
            await info["client"].disconnect()
        except Exception:
            pass


@bot.on_message(OWNER_DM & filters.command(["start", "panel", "menu"]))
async def cmd_start(_, msg):
    STATE.pop(OWNER_ID, None)
    await _cleanup_pending_login()
    await msg.reply_text(await _status_text(), reply_markup=kb.main_kb())


@bot.on_message(OWNER_DM & filters.command("cancel"))
async def cmd_cancel(_, msg):
    STATE.pop(OWNER_ID, None)
    await _cleanup_pending_login()
    await msg.reply_text("Cancel ho gaya.", reply_markup=kb.main_kb())


@bot.on_callback_query()
async def on_cb(_, cb):
    if not cb.from_user or cb.from_user.id != OWNER_ID:
        return  # Strict private silent ignore

    data = cb.data or ""
    if data == "noop":
        await cb.answer()
        return

    if data == "nav:main":
        STATE.pop(OWNER_ID, None)
        await _cleanup_pending_login()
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
        await _edit(cb, "Koi bhi voice note, MP3 audio ya comedy clip bhejo.", kb.cancel_kb("nav:voices"))
    elif data == "nav:vc":
        await _render_active_vc(cb)
    elif data == "nav:acc":
        STATE.pop(OWNER_ID, None)
        await _cleanup_pending_login()
        accs = await db.list_accounts()
        await _edit(cb, f"**Accounts** ({len(accs)})\n`[P]` = Player Alt, `[T]` = Tracker Main, `*` = Default", kb.accounts_kb(accs))
    elif data == "nav:set":
        s = await db.get_settings()
        log_ch = await db.get_log_channel()
        await _edit(cb, f"**Settings**\nLog Channel: `{log_ch or 'Not Set'}`", kb.settings_kb(s))

    # --- Accounts ---
    elif data == "acc:add":
        await _edit(cb, "Account ka type select karo:\n• **Player:** VC join karke audio bajayega.\n• **Tracker:** Read-only (aapka main account) jo sirf VC join detect karega.", kb.add_account_type_kb())
    elif data in ("acc:add_pl_str", "acc:add_tr_str"):
        role = "player" if "pl" in data else "tracker"
        STATE[OWNER_ID] = {"step": "acc_str", "role": role}
        await _edit(cb, f"**{role.title()}** account ka String Session paste karo.\n(Save hote hi message auto-delete ho jayega.)", kb.cancel_kb("nav:acc"))
    elif data in ("acc:add_pl_ph", "acc:add_tr_ph"):
        role = "player" if "pl" in data else "tracker"
        STATE[OWNER_ID] = {"step": "acc_phone", "role": role}
        await _edit(cb, f"**{role.title()}** account ka phone number country code ke sath bhejo (jaise `+919876543210`).", kb.cancel_kb("nav:acc"))
    elif data.startswith("acc:v:"):
        aid = data.split(":")[2]
        acc = await db.get_account(aid)
        if not acc:
            await cb.answer("Account nahi mila.", show_alert=True)
            return
        online = aid in engine.clients
        in_vc = engine.in_vc.get(aid, False)
        txt = (
            f"**{acc['label']}**\n"
            f"Role: `{acc['role']}` | Default: `{acc.get('is_default', False)}`\n"
            f"Status: `{'Online' if online else 'Offline'}` | VC: `{'Joined' if in_vc else 'Idle'}`"
        )
        await _edit(cb, txt, kb.account_detail_kb(acc))
    elif data.startswith("acc:def:"):
        aid = data.split(":")[2]
        await db.set_default_player(aid)
        await cb.answer("Default player set!")
        acc = await db.get_account(aid)
        if acc:
            await _edit(cb, f"**{acc['label']}** ab Default Player hai.", kb.account_detail_kb(acc))
    elif data.startswith("acc:stat:"):
        aid = data.split(":")[2]
        cl = engine.clients.get(aid)
        if not cl:
            await cb.answer("Offline hai!", show_alert=True)
            return
        try:
            me = await cl.get_me()
            await cb.answer(f"Online: {me.first_name} ({me.id})", show_alert=True)
        except Exception as e:
            await cb.answer(f"Error: {e}", show_alert=True)
    elif data.startswith("acc:join:"):
        aid = data.split(":")[2]
        s = await db.get_settings()
        cid = s.get("active_group")
        if not cid:
            cid, _ = await engine.find_owner_vc()
        if not cid:
            await cb.answer("Active VC nahi mili! Pehle group select karo.", show_alert=True)
            return
        await cb.answer("Joining silently...")
        ok, m = await engine.join_vc_silent(aid, cid)
        await cb.message.reply_text(m, reply_markup=kb.quick_vc_kb())
    elif data.startswith("acc:leave:"):
        aid = data.split(":")[2]
        _, m = await engine.leave_vc(aid)
        await cb.answer(m, show_alert=True)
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

    # --- Voices ---
    elif data.startswith("v:f:"):
        UI["cat_idx"] = int(data.split(":")[2])
        UI["page"] = 0
        await _render_voices(cb, edit=True)
    elif data.startswith("v:pg:"):
        UI["page"] = int(data.split(":")[2])
        await _render_voices(cb, edit=True)
    elif data.startswith("v:tap:"):
        vid = data.split(":")[2]
        v = await db.get_voice(vid)
        if not v:
            await cb.answer("Clip nahi mili.", show_alert=True)
            return
        s = await db.get_settings()
        if s.get("one_tap", True):
            await cb.answer("Playing...")
            ok, m = await engine.play_voice(v)
            if not ok:
                await cb.message.reply_text(m)
        else:
            await _edit(cb, f"**{v['name']}**\nCategory: `{v['category']}`", kb.voice_action_kb(vid))
    elif data.startswith("v:play:"):
        vid = data.split(":")[2]
        v = await db.get_voice(vid)
        if not v:
            await cb.answer("Clip nahi mili.", show_alert=True)
            return
        await cb.answer("Playing...")
        ok, m = await engine.play_voice(v)
        await cb.message.reply_text(m, reply_markup=kb.quick_vc_kb())
    elif data.startswith("v:ren:"):
        vid = data.split(":")[2]
        STATE[OWNER_ID] = {"step": "rename_voice", "vid": vid}
        await _edit(cb, "Is clip ka naya naam bhejo:", kb.cancel_kb("nav:voices"))
    elif data.startswith("v:del:"):
        vid = data.split(":")[2]
        await db.delete_voice(vid)
        await cb.answer("Deleted!")
        await _render_voices(cb, edit=True)
    elif data == "v:newcat":
        prev = STATE.get(OWNER_ID, {})
        STATE[OWNER_ID] = {"step": "add_cat", "pending_voice": prev.get("pending_voice")}
        await _edit(cb, "Nayi category ka naam bhejo:", kb.cancel_kb("nav:voices"))
    elif data.startswith("v:nc:"):
        idx = int(data.split(":")[2])
        st = STATE.get(OWNER_ID, {})
        pv = st.get("pending_voice")
        if not pv:
            await cb.answer("Session expire, clip dobara bhejo.", show_alert=True)
            return
        cats = await db.list_categories()
        cat = cats[idx] if idx < len(cats) else "Other"
        v = await db.add_voice(pv["name"], cat, pv["log_msg_id"], pv["file_id"], pv["ext"])
        STATE.pop(OWNER_ID, None)
        await _edit(cb, f"Saved: **{v['name']}** (`{cat}`)", kb.voice_saved_kb(v["_id"]))

    # --- Active VC & Playback Controls ---
    elif data == "vc:follow":
        await cb.answer("VC dhoondh rahe hain...")
        pdoc = await db.get_default_player()
        if not pdoc:
            await cb.message.reply_text("Pehle Accounts mein ek Player account add karo.")
            return
        cid, title = await engine.find_owner_vc()
        if not cid:
            await cb.message.reply_text("Aap kisi saved group ki VC mein nahi mile. Active VC se group add karo ya Tracker main session jodo.")
            return
        ok, m = await engine.join_vc_silent(pdoc["_id"], cid)
        if ok:
            await db.update_settings(active_group=cid)
            await cb.message.reply_text(f"`{pdoc['label']}` silently **{title}** ki VC mein aa gaya hai.", reply_markup=kb.quick_vc_kb())
        else:
            await cb.message.reply_text(m)
    elif data == "vc:stop_all":
        await engine.stop_all()
        await cb.answer("Sab audio stop!", show_alert=True)
    elif data == "vc:stop":
        pdoc = await db.get_default_player()
        if pdoc:
            _, m = await engine.stop_audio(pdoc["_id"])
            await cb.answer(m, show_alert=True)
        else:
            await cb.answer("No player.")
    elif data == "vc:pause":
        pdoc = await db.get_default_player()
        if pdoc:
            _, m = await engine.toggle_pause(pdoc["_id"])
            await cb.answer(m)
            await _render_voices(cb, edit=True)
    elif data == "vc:loop":
        pdoc = await db.get_default_player()
        if pdoc:
            aid = pdoc["_id"]
            if engine.loop_vid.get(aid):
                engine.loop_vid[aid] = None
                await cb.answer("Loop OFF")
            elif engine.current_vid.get(aid):
                engine.loop_vid[aid] = engine.current_vid[aid]
                await cb.answer("Loop ON")
            else:
                await cb.answer("Koi audio active nahi hai.")
            await _render_voices(cb, edit=True)
    elif data == "vc:mute":
        pdoc = await db.get_default_player()
        if pdoc:
            _, m = await engine.toggle_mute(pdoc["_id"])
            await cb.answer(m)
            await _render_active_vc(cb)
    elif data == "vc:leave":
        pdoc = await db.get_default_player()
        if pdoc:
            _, m = await engine.leave_vc(pdoc["_id"])
            await cb.answer(m, show_alert=True)
            await _render_active_vc(cb)
    elif data == "vc:stay":
        s = await db.get_settings()
        await db.update_settings(stay_mode=not s.get("stay_mode", True))
        await _render_active_vc(cb)
    elif data == "vc:auto":
        s = await db.get_settings()
        await db.update_settings(auto_follow=not s.get("auto_follow", True))
        await _render_active_vc(cb)
    elif data == "vc:groups":
        s = await db.get_settings()
        groups = await db.list_groups()
        await _edit(cb, f"**Saved Groups** ({len(groups)})", kb.groups_kb(groups, s.get("active_group")))
    elif data == "vc:add_g":
        STATE[OWNER_ID] = {"step": "add_group"}
        await _edit(cb, "Group ka `@username`, `t.me/...` link, ya `-100...` chat ID bhejo:", kb.cancel_kb("nav:vc"))
    elif data.startswith("vc:sg:"):
        cid = int(data.split(":")[2])
        await db.update_settings(active_group=cid)
        await cb.answer("Target group selected!")
        await _render_active_vc(cb)
    elif data.startswith("vc:dg:"):
        cid = int(data.split(":")[2])
        await db.delete_group(cid)
        await cb.answer("Group removed!")
        s = await db.get_settings()
        groups = await db.list_groups()
        await _edit(cb, f"**Saved Groups** ({len(groups)})", kb.groups_kb(groups, s.get("active_group")))
    elif data == "vc:players":
        players = await db.list_accounts("player")
        s = await db.get_settings()
        await _edit(cb, "**Select Player Account**", kb.pick_player_kb(players, s.get("active_player")))
    elif data.startswith("vc:sp:"):
        aid = data.split(":")[2]
        await db.set_default_player(aid)
        await cb.answer("Active player updated!")
        await _render_active_vc(cb)

    # --- Settings ---
    elif data == "set:onetap":
        s = await db.get_settings()
        await db.update_settings(one_tap=not s.get("one_tap", True))
        await _edit(cb, "**Settings**", kb.settings_kb(await db.get_settings()))
    elif data == "set:auto":
        s = await db.get_settings()
        await db.update_settings(auto_follow=not s.get("auto_follow", True))
        await _edit(cb, "**Settings**", kb.settings_kb(await db.get_settings()))
    elif data == "set:int":
        s = await db.get_settings()
        await db.update_settings(interrupt=not s.get("interrupt", True))
        await _edit(cb, "**Settings**", kb.settings_kb(await db.get_settings()))
    elif data == "set:vol":
        s = await db.get_settings()
        nxt = {100: 150, 150: 200, 200: 100}.get(s.get("volume", 100), 100)
        await db.update_settings(volume=nxt)
        await _edit(cb, "**Settings**", kb.settings_kb(await db.get_settings()))
    elif data == "set:log":
        STATE[OWNER_ID] = {"step": "set_log_ch"}
        await _edit(cb, "Apne Private Log Channel ki ID (`-100...`) bhejo ya wahan se koi message forward karo.\n(Bot ko us channel mein admin rakhna.)", kb.cancel_kb("nav:set"))
    elif data == "set:clear":
        for f in os.listdir(CACHE_DIR):
            fp = os.path.join(CACHE_DIR, f)
            if fp != SILENCE_FILE and os.path.isfile(fp):
                try:
                    os.remove(fp)
                except Exception:
                    pass
        await cb.answer("Audio cache clear ho gaya!", show_alert=True)

    try:
        await cb.answer()
    except Exception:
        pass


@bot.on_message(OWNER_DM & (filters.voice | filters.audio | filters.document | filters.video_note))
async def on_media(_, msg):
    st = STATE.get(OWNER_ID, {})
    if st.get("step") in ("acc_str", "acc_phone", "acc_otp", "acc_2fa", "set_log_ch"):
        return
    log_ch = await db.get_log_channel()
    if not log_ch:
        await msg.reply_text("Pehle Settings mein Private Log Channel set karo.", reply_markup=kb.main_kb())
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
    await msg.reply_text("Audio mil gayi! Ab is clip ka **naam** likhkar bhejo (jaise `Comedy 1`):", reply_markup=kb.cancel_kb("nav:voices"))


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
        st["pending_voice"]["name"] = text
        STATE[OWNER_ID] = {"step": "pick_cat", "pending_voice": st["pending_voice"]}
        cats = await db.list_categories()
        await msg.reply_text(f"Clip name: **{text}**\nAb category select karo:", reply_markup=kb.voice_category_kb(cats))

    elif step == "rename_voice":
        if not text:
            return
        await db.rename_voice(st["vid"], text)
        STATE.pop(OWNER_ID, None)
        await msg.reply_text(f"Renamed to **{text}**", reply_markup=kb.main_kb())

    elif step == "add_cat":
        if not text:
            return
        await db.add_category(text)
        pv = st.get("pending_voice")
        if pv:
            STATE[OWNER_ID] = {"step": "pick_cat", "pending_voice": pv}
            cats = await db.list_categories()
            await msg.reply_text(f"Category `{text}` add ho gayi. Select karo:", reply_markup=kb.voice_category_kb(cats))
        else:
            STATE.pop(OWNER_ID, None)
            await msg.reply_text(f"Category `{text}` add ho gayi.", reply_markup=kb.main_kb())

    elif step == "add_group":
        if not text:
            return
        target = text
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
                        chat = await resolved_cl.get_chat(target)
                    except Exception:
                        chat = await resolved_cl.join_chat(target)
                cid = chat.id
                title = chat.title or str(cid)
                if getattr(chat, "username", None) and not invite:
                    invite = f"https://t.me/{chat.username}"
            if not cid:
                await msg.reply_text("Group resolve nahi hua. Pehle ek account add karo ya `-100...` ID do.")
                return
            await db.add_group(cid, title, invite)
            await db.update_settings(active_group=cid)
            engine._register_chat_id(cid)
            STATE.pop(OWNER_ID, None)
            await msg.reply_text(f"Group saved & active: **{title}** (`{cid}`)", reply_markup=kb.main_kb())
        except Exception as e:
            await msg.reply_text(f"Group error: {e}")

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
            await wait.edit_text(f"**{acc['label']}** (`{role}`) add aur online ho gaya!", reply_markup=kb.main_kb())
        except Exception as e:
            try:
                await tmp.stop()
            except Exception:
                pass
            await wait.edit_text(f"Session error: {e}", reply_markup=kb.cancel_kb("nav:acc"))

    elif step == "acc_phone":
        role = st["role"]
        phone = text.replace(" ", "")
        tmp = Client("tmp_login", api_id=API_ID, api_hash=API_HASH, in_memory=True)
        try:
            await tmp.connect()
            sent = await tmp.send_code(phone)
            PENDING_LOGIN[OWNER_ID] = {"client": tmp, "phone": phone, "hash": sent.phone_code_hash, "role": role}
            STATE[OWNER_ID] = {"step": "acc_otp"}
            await msg.reply_text("OTP bhejo (spaces ke sath bhi likh sakte ho, jaise `1 2 3 4 5`).", reply_markup=kb.cancel_kb("nav:acc"))
        except Exception as e:
            await tmp.disconnect()
            await msg.reply_text(f"Phone error: {e}", reply_markup=kb.cancel_kb("nav:acc"))

    elif step == "acc_otp":
        try:
            await msg.delete()
        except Exception:
            pass
        code = "".join(ch for ch in text if ch.isdigit())
        info = PENDING_LOGIN.get(OWNER_ID)
        if not info:
            STATE.pop(OWNER_ID, None)
            await msg.reply_text("Login session expire, dobara try karo.")
            return
        tmp = info["client"]
        try:
            await tmp.sign_in(info["phone"], info["hash"], code)
            s_str = await tmp.export_session_string()
            me = await tmp.get_me()
            await tmp.disconnect()
            PENDING_LOGIN.pop(OWNER_ID, None)
            acc = await db.add_account(me.first_name or "Account", info["role"], s_str, me.id, me.username or "", phone_hint=info["phone"][-4:])
            await engine.start_account(acc)
            STATE.pop(OWNER_ID, None)
            await msg.reply_text(f"**{acc['label']}** (`{info['role']}`) login aur online ho gaya!", reply_markup=kb.main_kb())
        except SessionPasswordNeeded:
            STATE[OWNER_ID] = {"step": "acc_2fa"}
            await msg.reply_text("2FA password bhejo (read hote hi message delete ho jayega):", reply_markup=kb.cancel_kb("nav:acc"))
        except Exception as e:
            await _cleanup_pending_login()
            STATE.pop(OWNER_ID, None)
            await msg.reply_text(f"OTP error: {e}", reply_markup=kb.main_kb())

    elif step == "acc_2fa":
        try:
            await msg.delete()
        except Exception:
            pass
        info = PENDING_LOGIN.get(OWNER_ID)
        if not info:
            STATE.pop(OWNER_ID, None)
            return
        tmp = info["client"]
        try:
            await tmp.check_password(text)
            s_str = await tmp.export_session_string()
            me = await tmp.get_me()
            await tmp.disconnect()
            PENDING_LOGIN.pop(OWNER_ID, None)
            acc = await db.add_account(me.first_name or "Account", info["role"], s_str, me.id, me.username or "", phone_hint=info["phone"][-4:])
            await engine.start_account(acc)
            STATE.pop(OWNER_ID, None)
            await msg.reply_text(f"**{acc['label']}** (`{info['role']}`) login aur online ho gaya!", reply_markup=kb.main_kb())
        except Exception as e:
            await _cleanup_pending_login()
            STATE.pop(OWNER_ID, None)
            await msg.reply_text(f"2FA error: {e}", reply_markup=kb.main_kb())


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
