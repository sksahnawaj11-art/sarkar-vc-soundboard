import asyncio, html, inspect, io, math, re, struct, time, wave
import voice_ai as _vai

_SPEAKING = set()
_BUFS = {}
_CHAT_FMT = {}
_SSRC_CACHE = {}
_LAST_REPLY = {}
_STATUS = {
    "state": "init", "ver": "?", "ntg": "?",
    "detail": "Starting...", "attached": 0, "recording": [],
}

_RMS_THR = 550
_SILENCE_SEC = 0.9
_MIN_SPEECH = 0.55
_MAX_SPEECH = 6.0


def status_text():
    rec = ", ".join(str(x) for x in _STATUS.get("recording", [])) or "none"
    return (
        f"🎧 <b>Live VC Listener</b>\n"
        f"▸ State: <b>{html.escape(str(_STATUS['state']))}</b>\n"
        f"▸ PyTgCalls: <code>{html.escape(str(_STATUS['ver']))}</code> | NTgCalls: <code>{html.escape(str(_STATUS['ntg']))}</code>\n"
        f"▸ Attached: <b>{_STATUS['attached']}</b> | Recording: <code>{html.escape(rec)}</code>\n"
        f"▸ Info: <code>{html.escape(str(_STATUS['detail']))}</code>"
    )


def _pcm_rms(pcm):
    n = len(pcm) // 2
    if n < 16:
        return 0
    step = max(1, n // 200)
    tot, cnt = 0, 0
    for i in range(0, n, step):
        v = struct.unpack_from("<h", pcm, i * 2)[0]
        tot += v * v
        cnt += 1
    return int(math.sqrt(tot / cnt)) if cnt else 0


def _pcm_to_wav(pcm, sr=16000, ch=1):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(2 if int(ch) == 2 else 1)
        wf.setsampwidth(2)
        wf.setframerate(int(sr) if sr else 16000)
        wf.writeframes(pcm)
    return buf.getvalue()


def _clean_user_name(user):
    if user is None:
        return "Dost"
    raw_fn = str(getattr(user, "first_name", "") or "")
    if hasattr(_vai, "_clean_unicode"):
        raw_fn = _vai._clean_unicode(raw_fn)
    fn = re.sub(r"[^A-Za-z0-9\u0900-\u097f ]+", " ", raw_fn)
    fn = re.sub(r"\s+", " ", fn).strip()
    if fn and fn.lower() not in ("off", "on", "vc", "admin", "owner", "user"):
        return fn.split()[0][:20]
    un = str(getattr(user, "username", "") or "").strip()
    if un:
        p = re.split(r"[_\d]+", un)[0].strip()
        if len(p) >= 2:
            return p[:20]
    return fn.split()[0][:20] if fn else "Dost"


async def _lookup_speaker(cli, cid, ssrc):
    if not ssrc or cli is None:
        return "Dost"
    key = (int(cid), int(ssrc))
    now = time.monotonic()
    hit = _SSRC_CACHE.get(key)
    if hit and (now - hit[0]) < 60.0:
        return hit[1]
    try:
        from pyrogram import raw as _raw
        peer = await cli.resolve_peer(int(cid))
        if isinstance(peer, _raw.types.InputPeerChannel):
            ch = _raw.types.InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)
            full = await cli.invoke(_raw.functions.channels.GetFullChannel(channel=ch))
        elif isinstance(peer, _raw.types.InputChannel):
            full = await cli.invoke(_raw.functions.channels.GetFullChannel(channel=peer))
        elif isinstance(peer, _raw.types.InputPeerChat):
            full = await cli.invoke(_raw.functions.messages.GetFullChat(chat_id=peer.chat_id))
        else:
            return "Dost"
        call = getattr(getattr(full, "full_chat", None), "call", None)
        if call is None:
            return "Dost"
        res = await cli.invoke(_raw.functions.phone.GetGroupParticipants(
            call=call, ids=[], sources=[int(ssrc)], offset="", limit=10,
        ))
        uid = None
        for p in (getattr(res, "participants", None) or []):
            if getattr(p, "left", False):
                continue
            if int(getattr(p, "source", -1) or -1) == int(ssrc):
                uid = getattr(getattr(p, "peer", None), "user_id", None)
                break
        if uid is not None:
            for u in (getattr(res, "users", None) or []):
                if int(getattr(u, "id", -1) or -1) == int(uid):
                    nm = _clean_user_name(u)
                    _SSRC_CACHE[key] = (now, nm)
                    return nm
    except Exception as e:
        print(f"[LIVE_VC] speaker lookup err: {type(e).__name__}: {e}")
    return "Dost"


def _handle_pcm_chunk(ctx, cid, ssrc, pcm, sr, ch):
    if not pcm or not _vai.is_enabled() or int(cid) in _SPEAKING:
        return
    now = time.monotonic()
    key = (int(cid), int(ssrc or 0))
    sr_i = int(sr) if sr else 16000
    ch_i = 2 if int(ch) == 2 else 1
    max_bytes = int(sr_i * ch_i * 2 * _MAX_SPEECH)
    rms = _pcm_rms(pcm)

    st = _BUFS.get(key)
    if st is None:
        if rms < _RMS_THR:
            return
        st = {"buf": bytearray(), "start": now, "last": now, "sr": sr_i, "ch": ch_i}
        _BUFS[key] = st

    if rms >= _RMS_THR:
        st["last"] = now
    st["buf"].extend(pcm)

    if len(st["buf"]) >= max_bytes or (now - st["start"]) >= _MAX_SPEECH:
        _flush_key(ctx, key, now)


def _flush_key(ctx, key, now):
    st = _BUFS.pop(key, None)
    if not st:
        return
    dur = st["last"] - st["start"]
    if dur < _MIN_SPEECH or len(st["buf"]) < 4000:
        return
    cid, ssrc = key
    asyncio.create_task(_process_utterance(ctx, cid, ssrc, bytes(st["buf"]), st["sr"], st["ch"]))


def _flush_stale(ctx):
    now = time.monotonic()
    for key, st in list(_BUFS.items()):
        if (now - st["last"]) >= _SILENCE_SEC:
            _flush_key(ctx, key, now)


async def _process_utterance(ctx, cid, ssrc, pcm, sr, ch):
    if cid in _SPEAKING or not _vai.is_enabled():
        return
    now = time.monotonic()
    if (now - _LAST_REPLY.get(cid, 0.0)) < 4.0:
        return

    bot, db, eng, yt_mgr = ctx["bot"], ctx["db"], ctx["engine"], ctx["yt_mgr"]
    owner_id, pm = ctx["owner_id"], ctx["parse_mode"]
    mp3_path = None
    try:
        asst_name, names, _, _ = await _vai._pick_live_assistant(
            db, owner_id, engine=eng, bot=bot, yt_mgr=yt_mgr, chat_id=cid,
        )
        if not names:
            return
        aid, ptg = _vai._find_active_pair(eng, cid)
        cli = await _vai._find_pyro_for_ptg(eng, aid, ptg) if ptg else None
        spk = await _lookup_speaker(cli, cid, ssrc)
        wav_bytes = _pcm_to_wav(pcm, sr=sr, ch=ch)
        res, err = await _vai.think_from_audio(
            asst_name or "Assistant", names, spk, wav_bytes,
            mime_type="audio/wav", is_reply=False,
        )
        if not res or not res.get("triggered") or not res.get("reply"):
            if err:
                print(f"[LIVE_VC] think err: {err}")
            return

        reply_txt = res["reply"]
        mp3_path, tts_err = await _vai.synthesize_speech(reply_txt, lang=res.get("lang", "hi"))
        if not mp3_path:
            print(f"[LIVE_VC] tts err: {tts_err}")
            return

        _SPEAKING.add(cid)
        _LAST_REPLY[cid] = time.monotonic()
        dur = _vai.probe_duration(mp3_path)
        print(f"[LIVE_VC] REPLY cid={cid} spk={spk} heard={res.get('heard', '')!r}")
        spoke, s_err = await _vai.speak_in_vc(eng, owner_id, cid, mp3_path, dur, yt_mgr=yt_mgr)
        if not spoke:
            print(f"[LIVE_VC] speak skip: {s_err}")
            return
        cap = f"🎙 <b>{html.escape(asst_name or 'Assistant')}</b> → <b>{html.escape(spk)}:</b> {html.escape(reply_txt)}"
        kw = {"parse_mode": pm} if pm is not None else {}
        try:
            await bot.send_message(cid, cap, **kw)
        except Exception:
            pass
    except Exception as e:
        print(f"[LIVE_VC] process err: {type(e).__name__}: {e}")
    finally:
        _SPEAKING.discard(cid)
        if hasattr(_vai, "_rm_file"):
            _vai._rm_file(mp3_path)


def _probe_caps():
    caps = {"ok": False}
    try:
        import pytgcalls
        from pytgcalls import PyTgCalls
        caps["ver"] = getattr(pytgcalls, "__version__", "?")
        _STATUS["ver"] = caps["ver"]
    except Exception as e:
        _STATUS["state"] = "no_pytgcalls"
        _STATUS["detail"] = str(e)[:80]
        return caps
    try:
        import ntgcalls
        _STATUS["ntg"] = getattr(ntgcalls, "__version__", "?")
    except Exception:
        _STATUS["ntg"] = "?"

    def _find_cls(name):
        for mod_nm in ("pytgcalls.types", "pytgcalls.types.raw", "pytgcalls.types.stream"):
            try:
                m = __import__(mod_nm, fromlist=[name])
                obj = getattr(m, name, None)
                if obj is not None:
                    return obj
            except Exception:
                continue
        return None

    caps["RecordStream"] = _find_cls("RecordStream")
    caps["AudioParameters"] = _find_cls("AudioParameters")
    caps["StreamFrames"] = _find_cls("StreamFrames")
    caps["Direction"] = _find_cls("Direction")
    caps["Device"] = _find_cls("Device")
    try:
        from pytgcalls import filters as _pf
        caps["stream_filter"] = getattr(_pf, "stream_frame", None)
    except Exception:
        caps["stream_filter"] = None

    has_rec = callable(getattr(PyTgCalls, "record", None))
    has_upd = callable(getattr(PyTgCalls, "on_update", None))
    meths = [m for m in dir(PyTgCalls) if any(k in m.lower() for k in ("record", "stream", "frame", "mute"))]
    print(f"[LIVE_VC] pytgcalls={_STATUS['ver']} ntgcalls={_STATUS['ntg']} methods={meths}")

    if not (has_rec and has_upd and caps["RecordStream"] is not None):
        _STATUS["state"] = "unsupported"
        _STATUS["detail"] = "Hybrid mode active (no RecordStream/on_update)"
        print(f"[LIVE_VC] {_STATUS['detail']}")
        return caps
    caps["ok"] = True
    return caps


def _build_rec_stream(caps):
    rs_cls, ap_cls = caps["RecordStream"], caps["AudioParameters"]
    if ap_cls is not None:
        for sr in (16000, 48000):
            try:
                ap = ap_cls(bitrate=sr, channels=1)
                return rs_cls(audio=True, audio_parameters=ap), sr, 1
            except Exception:
                pass
    try:
        return rs_cls(audio=True), 48000, 1
    except Exception:
        pass
    try:
        return rs_cls(), 48000, 1
    except Exception:
        return None, 16000, 1


def _attach_ptg(ptg, ctx, caps):
    if getattr(ptg, "_sarkar_live_vc", False):
        return False
    sf_fn = caps.get("stream_filter")
    dr, dv = caps.get("Direction"), caps.get("Device")
    sf_cls = caps.get("StreamFrames")
    flt = None
    if callable(sf_fn):
        if dr is not None and dv is not None and hasattr(dr, "INCOMING") and hasattr(dv, "MICROPHONE"):
            try:
                flt = sf_fn(dr.INCOMING, dv.MICROPHONE)
            except Exception:
                pass
        if flt is None:
            try:
                flt = sf_fn()
            except Exception:
                pass

    async def _on_upd(_c, upd):
        if sf_cls is not None and not isinstance(upd, sf_cls):
            return
        frames = getattr(upd, "frames", None)
        if not frames:
            return
        d_val = getattr(upd, "direction", None)
        if d_val is not None and "OUT" in str(d_val).upper():
            return
        cid = getattr(upd, "chat_id", None)
        if cid is None:
            return
        sr_def, ch_def = _CHAT_FMT.get(int(cid), (16000, 1))
        for fr in frames:
            pcm = getattr(fr, "frame", None) or getattr(fr, "data", None)
            ssrc = getattr(fr, "ssrc", None) or getattr(fr, "source", None) or 0
            info = getattr(fr, "info", None)
            sr = getattr(info, "sample_rate", None) or sr_def
            ch = getattr(info, "channels", None) or ch_def
            _handle_pcm_chunk(ctx, cid, ssrc, pcm, sr, ch)

    try:
        ptg.on_update(flt)(_on_upd) if flt is not None else ptg.on_update()(_on_upd)
        ptg._sarkar_live_vc = True
        _STATUS["attached"] += 1
        return True
    except Exception as e:
        print(f"[LIVE_VC] on_update hook err: {type(e).__name__}: {e}")
        return False


def _active_vc_chats(engine):
    out = {}
    in_vc = dict(getattr(engine, "in_vc", None) or {})
    for an, val in list(getattr(engine, "__dict__", {}).items()):
        al = str(an).lower()
        if not isinstance(val, dict) or "log" in al or not any(t in al for t in ("chat", "group", "vc")):
            continue
        for k, v in list(val.items()):
            try:
                cid = int(v)
                if cid < 0 and in_vc.get(k):
                    out[cid] = str(k)
            except Exception:
                pass
    return out


async def _watcher(ctx):
    await asyncio.sleep(5.0)
    caps = _probe_caps()
    if not caps["ok"]:
        return
    rec_stream, def_sr, def_ch = _build_rec_stream(caps)
    if rec_stream is None:
        _STATUS["state"] = "rec_init_err"
        _STATUS["detail"] = "Could not build RecordStream"
        return

    _STATUS["state"] = "listening"
    _STATUS["detail"] = f"Active ({def_sr}Hz/{def_ch}ch)"
    recorded, fails, tick = set(), {}, 0
    while True:
        await asyncio.sleep(0.4)
        tick += 1
        try:
            _flush_stale(ctx)
            if tick % 8 != 0:
                continue
            eng = ctx["engine"]
            for _, ptg in _vai._find_ptg_clients(eng):
                _attach_ptg(ptg, ctx, caps)

            active = _active_vc_chats(eng)
            for cid in list(recorded):
                if cid not in active:
                    recorded.discard(cid)
                    fails.pop(cid, None)
                    _CHAT_FMT.pop(cid, None)

            if _vai.is_enabled():
                for cid in active:
                    if cid in recorded or fails.get(cid, 0) >= 3:
                        continue
                    _, ptg = _vai._find_active_pair(eng, cid)
                    if ptg is None:
                        continue
                    try:
                        _attach_ptg(ptg, ctx, caps)
                        _CHAT_FMT[cid] = (def_sr, def_ch)
                        await ptg.record(cid, rec_stream)
                        recorded.add(cid)
                        fails.pop(cid, None)
                        print(f"[LIVE_VC] recording started cid={cid}")
                    except Exception as e:
                        msg = str(e).lower()
                        if "already" in msg:
                            recorded.add(cid)
                        else:
                            fails[cid] = fails.get(cid, 0) + 1
                            _STATUS["detail"] = f"rec err: {type(e).__name__}: {str(e)[:50]}"
                            print(f"[LIVE_VC] record err cid={cid}: {type(e).__name__}: {e}")
            _STATUS["recording"] = sorted(recorded)
        except asyncio.CancelledError:
            break
        except Exception as e:
            print(f"[LIVE_VC] watcher err: {e}")


_TASK = None


def start_bg(engine, bot, db, yt_mgr, owner_id, parse_mode=None):
    global _TASK
    if _TASK is not None and not _TASK.done():
        return _TASK
    ctx = {
        "engine": engine, "bot": bot, "db": db,
        "yt_mgr": yt_mgr, "owner_id": owner_id, "parse_mode": parse_mode,
    }
    _TASK = asyncio.create_task(_watcher(ctx))
    print("[LIVE_VC] background watcher scheduled")
    return _TASK


# === SARKAR LIVE FAST START ===
_SILENCE_SEC = 0.5
_MIN_SPEECH = 0.35
_MAX_SPEECH = 4.5


def _clean_user_name(user):
    return _vai._speaker_name(user)


async def _lookup_speaker(cli, cid, ssrc):
    if not ssrc or cli is None:
        return "Dost"
    key = (int(cid), int(ssrc))
    now = time.monotonic()
    hit = _SSRC_CACHE.get(key)
    if hit and (now - hit[0]) < 300.0:
        return hit[1]
    try:
        from pyrogram import raw as _raw
        peer = await cli.resolve_peer(int(cid))
        if isinstance(peer, _raw.types.InputPeerChannel):
            ch = _raw.types.InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)
            full = await cli.invoke(_raw.functions.channels.GetFullChannel(channel=ch))
        elif isinstance(peer, _raw.types.InputChannel):
            full = await cli.invoke(_raw.functions.channels.GetFullChannel(channel=peer))
        elif isinstance(peer, _raw.types.InputPeerChat):
            full = await cli.invoke(_raw.functions.messages.GetFullChat(chat_id=peer.chat_id))
        else:
            return "Dost"
        call = getattr(getattr(full, "full_chat", None), "call", None)
        if call is None:
            return "Dost"
        res = await cli.invoke(_raw.functions.phone.GetGroupParticipants(
            call=call, ids=[], sources=[int(ssrc)], offset="", limit=10,
        ))
        uid = None
        for p in (getattr(res, "participants", None) or []):
            if getattr(p, "left", False):
                continue
            if int(getattr(p, "source", -1) or -1) == int(ssrc):
                uid = getattr(getattr(p, "peer", None), "user_id", None)
                break
        if uid is not None:
            for u in (getattr(res, "users", None) or []):
                if int(getattr(u, "id", -1) or -1) == int(uid):
                    nm = _clean_user_name(u)
                    _SSRC_CACHE[key] = (now, nm)
                    return nm
            try:
                u_obj = await cli.get_users(int(uid))
                nm = _clean_user_name(u_obj)
                _SSRC_CACHE[key] = (now, nm)
                return nm
            except Exception:
                pass
    except Exception as e:
        print(f"[LIVE_VC] speaker lookup err: {type(e).__name__}: {e}")
    return "Dost"


async def _send_live_cap(bot, cid, cap, pm):
    kw = {"parse_mode": pm} if pm is not None else {}
    try:
        await bot.send_message(cid, cap, **kw)
    except Exception:
        pass


async def _process_utterance(ctx, cid, ssrc, pcm, sr, ch):
    if cid in _SPEAKING or not _vai.is_enabled():
        return
    now = time.monotonic()
    if (now - _LAST_REPLY.get(cid, 0.0)) < 1.0:
        return
    bot, db, eng, yt_mgr = ctx["bot"], ctx["db"], ctx["engine"], ctx["yt_mgr"]
    owner_id, pm = ctx["owner_id"], ctx["parse_mode"]
    mp3_path = None
    try:
        asst_name, names, _, _ = await _vai._pick_live_assistant(
            db, owner_id, engine=eng, bot=bot, yt_mgr=yt_mgr, chat_id=cid,
        )
        if not names:
            return
        aid, ptg = _vai._find_active_pair(eng, cid)
        cli = await _vai._find_pyro_for_ptg(eng, aid, ptg) if ptg else None
        spk = await _lookup_speaker(cli, cid, ssrc)
        in_conv = _vai.is_in_conv(cid, spk)
        hist = _vai.get_conv_history(cid, spk) if in_conv else []
        wav_bytes = _pcm_to_wav(pcm, sr=sr, ch=ch)
        res, err = await _vai.think_from_audio(
            asst_name or "Assistant", names, spk, wav_bytes,
            mime_type="audio/wav", is_reply=False, in_conv=in_conv, history=hist,
        )
        if not res or not res.get("triggered") or not res.get("reply"):
            if err:
                print(f"[LIVE_VC] think err: {err}")
            return
        reply_txt = res["reply"]
        heard_txt = res.get("heard") or ""
        end_chat = bool(res.get("end_chat", False)) or (bool(heard_txt) and bool(_vai._SLEEP_RE.search(heard_txt)))
        _vai.update_conv(cid, spk, heard_txt, reply_txt, end_chat=end_chat)
        emo = res.get("emotion", "calm")
        mp3_path, tts_err = await _vai.synthesize_speech(reply_txt, lang=res.get("lang", "hi"), emotion=emo)
        if not mp3_path:
            print(f"[LIVE_VC] tts err: {tts_err}")
            return
        _SPEAKING.add(cid)
        _LAST_REPLY[cid] = time.monotonic()
        dur = _vai.probe_duration(mp3_path)
        print(f"[LIVE_VC] cid={cid} spk={spk!r} emo={emo} heard={heard_txt!r}")
        spoke, s_err = await _vai.speak_in_vc(eng, owner_id, cid, mp3_path, dur, yt_mgr=yt_mgr)
        if not spoke:
            print(f"[LIVE_VC] speak skip: {s_err}")
            return
        cap = f"🎙 <b>{html.escape(asst_name or 'Assistant')}</b> → <b>{html.escape(spk)}:</b> {html.escape(reply_txt)}"
        asyncio.create_task(_send_live_cap(bot, cid, cap, pm))
    except Exception as e:
        print(f"[LIVE_VC] process err: {type(e).__name__}: {e}")
    finally:
        _SPEAKING.discard(cid)
        if hasattr(_vai, "_rm_file"):
            _vai._rm_file(mp3_path)


async def _watcher(ctx):
    await asyncio.sleep(4.0)
    caps = _probe_caps()
    if not caps["ok"]:
        return
    rec_stream, def_sr, def_ch = _build_rec_stream(caps)
    if rec_stream is None:
        _STATUS["state"] = "rec_init_err"
        _STATUS["detail"] = "Could not build RecordStream"
        return
    _STATUS["state"] = "listening"
    _STATUS["detail"] = f"Fast ({def_sr}Hz/{def_ch}ch)"
    recorded, fails, tick = set(), {}, 0
    while True:
        await asyncio.sleep(0.15)
        tick += 1
        try:
            _flush_stale(ctx)
            if tick % 20 != 0:
                continue
            eng = ctx["engine"]
            for _, ptg in _vai._find_ptg_clients(eng):
                _attach_ptg(ptg, ctx, caps)
            active = _active_vc_chats(eng)
            for cid in list(recorded):
                if cid not in active:
                    recorded.discard(cid)
                    fails.pop(cid, None)
                    _CHAT_FMT.pop(cid, None)
            if _vai.is_enabled():
                for cid in active:
                    if cid in recorded or fails.get(cid, 0) >= 3:
                        continue
                    _, ptg = _vai._find_active_pair(eng, cid)
                    if ptg is None:
                        continue
                    try:
                        _attach_ptg(ptg, ctx, caps)
                        _CHAT_FMT[cid] = (def_sr, def_ch)
                        await ptg.record(cid, rec_stream)
                        recorded.add(cid)
                        fails.pop(cid, None)
                        print(f"[LIVE_VC] recording started cid={cid}")
                    except Exception as e:
                        if "already" in str(e).lower():
                            recorded.add(cid)
                        else:
                            fails[cid] = fails.get(cid, 0) + 1
                            _STATUS["detail"] = f"rec err: {type(e).__name__}: {str(e)[:50]}"
            _STATUS["recording"] = sorted(recorded)
        except asyncio.CancelledError:
            break
        except Exception as e:
            print(f"[LIVE_VC] watcher err: {e}")
# === SARKAR LIVE FAST END ===
