import asyncio, base64, json, os, re, urllib.error, urllib.request

_CFG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".voice_ai_cfg.json")
_KEY_IDX = 0
_SKIP_NAMES = {"vc", "alt", "acc", "account", "player", "tracker", "main", "bot", "assistant"}

_CFG = {
    "enabled": os.environ.get("VOICE_AI_DEFAULT", "off").strip().lower() not in ("0", "off", "false", "no"),
    "gender": os.environ.get("VOICE_AI_GENDER", "male").strip().lower(),
    "names": [x.strip() for x in os.environ.get("ASSISTANT_NAME", "").split(",") if x.strip()],
}

try:
    if os.path.isfile(_CFG_FILE):
        with open(_CFG_FILE, "r", encoding="utf-8") as _f:
            _d = json.load(_f)
        if isinstance(_d, dict):
            _CFG.update(_d)
except Exception:
    pass


def _save_cfg():
    try:
        with open(_CFG_FILE, "w", encoding="utf-8") as f:
            json.dump(_CFG, f, ensure_ascii=False)
    except Exception:
        pass


def get_cfg():
    return dict(_CFG)


def set_cfg(**kw):
    _CFG.update(kw)
    _save_cfg()
    return dict(_CFG)


def is_enabled():
    return bool(_CFG.get("enabled", False))


def get_gender():
    return "female" if str(_CFG.get("gender", "male")).lower().startswith("f") else "male"


def get_names(extra_name=""):
    out, seen = [], set()
    raw = list(_CFG.get("names") or []) + [x.strip() for x in os.environ.get("ASSISTANT_NAME", "").split(",")]
    if extra_name:
        ex = str(extra_name).strip().split()[0]
        if len(ex) >= 3 and ex.lower() not in _SKIP_NAMES:
            raw.append(ex)
    for n in raw:
        ns = str(n or "").strip()
        if len(ns) >= 2 and ns.lower() not in seen:
            seen.add(ns.lower())
            out.append(ns)
    return out


def _norm(s):
    t = re.sub(r"[^a-z0-9\u0900-\u097f\s]+", " ", str(s or "").lower())
    t = t.replace("ee", "i").replace("oo", "u")
    return re.sub(r"\s+", " ", t).strip()


def match_wake_text(text, names):
    if not text or not names:
        return False
    nt = _norm(text)
    for nm in names:
        nn = _norm(nm)
        if nn and re.search(rf"(?:^|\s){re.escape(nn)}(?:\s|$)", nt):
            return True
    return False


def _gemini_keys():
    raw = f"{os.environ.get('GEMINI_API_KEY', '')},{os.environ.get('GEMINI_API_KEYS', '')}"
    return [k.strip() for k in raw.split(",") if k.strip()]


def _parse_json_obj(raw_txt):
    s = str(raw_txt or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I | re.S).strip()
    m = re.search(r"\{.*\}", s, flags=re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _post_gemini_sync(parts):
    global _KEY_IDX
    keys = _gemini_keys()
    if not keys:
        return None, "GEMINI_API_KEY missing"
    model = os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest").strip() or "gemini-flash-lite-latest"
    payload = json.dumps({
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": 0.75, "maxOutputTokens": 180},
    }).encode("utf-8")
    last_err = "error"
    for attempt in range(len(keys)):
        idx = (_KEY_IDX + attempt) % len(keys)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={keys[idx]}"
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=18) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            _KEY_IDX = (idx + 1) % len(keys)
            cands = data.get("candidates") or []
            if not cands:
                return None, "empty response"
            txt = "".join(p.get("text", "") for p in ((cands[0].get("content") or {}).get("parts") or []))
            return txt.strip(), ""
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}"
            continue
        except Exception as e:
            last_err = str(e)[:80]
            continue
    return None, last_err


def _build_prompt(assistant_name, speaker_name, user_text="", names=None, is_reply=False):
    nm_list = ", ".join(names or [assistant_name])
    if user_text:
        return (
            f"You are {assistant_name}, a warm, real-sounding Indian friend hanging out on Telegram voice chat. "
            f"The user speaking to you is named {speaker_name}. "
            f"Message: {user_text!r}\n"
            "Rules:\n"
            "1. Sound like a friendly human, NOT an AI assistant. Keep reply natural, warm, and short (1-2 sentences, under 22 words).\n"
            f"2. Greet or address them naturally using their name ({speaker_name}) when fitting.\n"
            "3. Match the language strictly: if the message is mainly English, set lang='en' and reply in natural casual English. "
            "If Hindi or Hinglish, set lang='hi' and write the reply in natural everyday spoken Hindi using Devanagari script (no stiff textbook words, avoid robotic phrasing).\n"
            'Return ONLY JSON: {"triggered": true, "lang": "en"|"hi", "reply": "..."}'
        )
    return (
        f"Listen to this Telegram voice message. Your name(s): {nm_list}. "
        f"The speaker's name is {speaker_name}. Direct reply to you: {bool(is_reply)}.\n"
        "Tasks:\n"
        "1. Set triggered=true if the speaker says any of your name(s) (even slightly mispronounced) OR if Direct reply is true; else triggered=false.\n"
        "2. If triggered=true, reply warmly like a real human friend in 1-2 short sentences (under 22 words), addressing them naturally by their name.\n"
        "3. Match their spoken language strictly: English -> lang='en' with casual English reply; "
        "Hindi/Hinglish -> lang='hi' with everyday spoken Hindi written in Devanagari script.\n"
        'Return ONLY JSON: {"triggered": true|false, "lang": "en"|"hi", "heard": "...", "reply": "..."}'
    )


async def think_from_text(assistant_name, speaker_name, user_text):
    raw, err = await asyncio.to_thread(_post_gemini_sync, [{"text": _build_prompt(assistant_name, speaker_name, user_text=user_text)}])
    if not raw:
        return None, err
    obj = _parse_json_obj(raw)
    if obj and obj.get("reply"):
        return {
            "triggered": True,
            "lang": "en" if str(obj.get("lang", "")).lower().startswith("en") else "hi",
            "reply": str(obj["reply"]).strip(),
            "heard": str(user_text).strip(),
        }, ""
    return None, "bad json"


async def think_from_audio(assistant_name, names, speaker_name, audio_bytes, mime_type="audio/ogg", is_reply=False):
    prompt = _build_prompt(assistant_name, speaker_name, names=names, is_reply=is_reply)
    parts = [
        {"text": prompt},
        {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(audio_bytes).decode("ascii")}},
    ]
    raw, err = await asyncio.to_thread(_post_gemini_sync, parts)
    if not raw:
        return None, err
    obj = _parse_json_obj(raw)
    if not obj:
        return None, "bad json"
    return {
        "triggered": bool(obj.get("triggered", False)),
        "lang": "en" if str(obj.get("lang", "")).lower().startswith("en") else "hi",
        "reply": str(obj.get("reply") or "").strip(),
        "heard": str(obj.get("heard") or "").strip(),
    }, ""


import shutil, subprocess, tempfile, time

_VOICES = {
    ("hi", "male"): "hi-IN-MadhurNeural",
    ("hi", "female"): "hi-IN-SwaraNeural",
    ("en", "male"): "en-IN-PrabhatNeural",
    ("en", "female"): "en-IN-NeerjaNeural",
}


def _clean_tts_text(text):
    s = re.sub(r"[*_`~#<>]+", " ", str(text or ""))
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"[\U00010000-\U0010ffff]+", "", s)
    return re.sub(r"\s+", " ", s).strip()[:320]


def _pick_voice(lang="hi", gender=None):
    lk = "en" if str(lang or "").lower().startswith("en") else "hi"
    gk = "female" if str(gender or get_gender()).lower().startswith("f") else "male"
    return os.environ.get(f"VOICE_AI_{lk.upper()}_{gk.upper()}", "").strip() or _VOICES[(lk, gk)]


def _rm_file(path):
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except Exception:
        pass


def _elevenlabs_sync(text, out_path):
    api_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    voice_id = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
    if not (api_key and voice_id):
        return False, "not configured"
    model_id = os.environ.get("ELEVENLABS_MODEL", "eleven_multilingual_v2").strip()
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    payload = json.dumps({
        "text": text,
        "model_id": model_id,
        "voice_settings": {"stability": 0.45, "similarity_boost": 0.78},
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload,
        headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
        if not data:
            return False, "empty audio"
        with open(out_path, "wb") as f:
            f.write(data)
        return True, ""
    except Exception as e:
        return False, str(e)[:80]


async def synthesize_speech(text, lang="hi", gender=None):
    clean = _clean_tts_text(text)
    if not clean:
        return None, "empty text"
    fd, out_path = tempfile.mkstemp(prefix="sarkar_vai_", suffix=".mp3")
    os.close(fd)
    ok_el, _ = await asyncio.to_thread(_elevenlabs_sync, clean, out_path)
    if ok_el and os.path.isfile(out_path) and os.path.getsize(out_path) > 500:
        return out_path, ""
    try:
        import edge_tts
    except Exception as e:
        _rm_file(out_path)
        return None, f"edge-tts missing: {e}"
    voice = _pick_voice(lang, gender)
    rate = "+4%" if str(lang).startswith("hi") else "+2%"
    try:
        comm = edge_tts.Communicate(clean, voice, rate=rate)
    except TypeError:
        comm = edge_tts.Communicate(clean, voice)
    try:
        await asyncio.wait_for(comm.save(out_path), timeout=22.0)
        if os.path.isfile(out_path) and os.path.getsize(out_path) > 300:
            return out_path, ""
        _rm_file(out_path)
        return None, "empty tts file"
    except Exception as e:
        _rm_file(out_path)
        return None, f"tts err: {str(e)[:80]}"


def probe_duration(path):
    ffp = shutil.which("ffprobe")
    if ffp and path and os.path.isfile(path):
        try:
            r = subprocess.run(
                [ffp, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", path],
                capture_output=True, text=True, timeout=6,
            )
            d = float((r.stdout or "").strip())
            if d > 0.3:
                return max(1.0, min(25.0, d))
        except Exception:
            pass
    try:
        return max(1.5, min(25.0, os.path.getsize(path) / 6000.0))
    except Exception:
        return 4.5


import inspect

_SPEAK_LOCKS = {}


def _find_ptg_clients(engine):
    out, seen = [], set()
    ao = dict(getattr(engine, "acc_owner", None) or {})

    def _walk(obj, depth, bound_aid):
        if obj is None or depth > 3 or id(obj) in seen:
            return
        if isinstance(obj, (int, float, str, bytes, bool, range, type)):
            return
        if inspect.ismodule(obj) or inspect.isfunction(obj) or inspect.ismethod(obj):
            return
        seen.add(id(obj))
        mod = str(getattr(type(obj), "__module__", "") or "")
        if (mod.startswith("pytgcalls") or type(obj).__name__ == "PyTgCalls") and (
            callable(getattr(obj, "play", None)) or callable(getattr(obj, "change_stream", None))
        ):
            out.append((str(bound_aid or ""), obj))
            return
        if isinstance(obj, dict):
            for k, v in list(obj.items()):
                ks = str(k)
                _walk(v, depth + 1, ks if ks in ao else bound_aid)
            return
        if isinstance(obj, (list, tuple, set)):
            for v in list(obj):
                _walk(v, depth + 1, bound_aid)
            return
        if mod.startswith(("pyrogram", "pymongo", "motor", "PIL", "urllib", "aiohttp", "asyncio", "json", "re")):
            return
        d = getattr(obj, "__dict__", None)
        if isinstance(d, dict):
            for k, v in list(d.items()):
                if not str(k).startswith("__"):
                    _walk(v, depth + 1, bound_aid)

    _walk(engine, 0, None)
    return out


def _find_active_pair(engine, chat_id):
    cid = int(chat_id)
    in_vc = dict(getattr(engine, "in_vc", None) or {})
    matched_aid = None
    for attr_nm, val in list(getattr(engine, "__dict__", {}).items()):
        al = str(attr_nm).lower()
        if not isinstance(val, dict) or "log" in al or not any(t in al for t in ("chat", "group", "vc")):
            continue
        for k, v in list(val.items()):
            try:
                if int(v) == cid and in_vc.get(k):
                    matched_aid = str(k)
                    break
            except Exception:
                pass
        if matched_aid:
            break
    if not matched_aid:
        return None, None
    ptgs = _find_ptg_clients(engine)
    for b_aid, obj in ptgs:
        if b_aid == matched_aid:
            return matched_aid, obj
    if len(ptgs) == 1:
        return matched_aid, ptgs[0][1]
    return None, None


def _build_stream(path, seek_sec=0):
    ff = f"-ss {int(seek_sec)}" if seek_sec and seek_sec >= 2 else None
    try:
        from pytgcalls.types import MediaStream
        try:
            fl = getattr(MediaStream, "Flags", None)
            kw = {}
            if fl is not None and hasattr(fl, "IGNORE"):
                kw["video_flags"] = fl.IGNORE
            if ff:
                kw["ffmpeg_parameters"] = ff
            return MediaStream(path, **kw)
        except TypeError:
            return MediaStream(path, ffmpeg_parameters=ff) if ff else MediaStream(path)
    except Exception:
        pass
    try:
        from pytgcalls.types.input_stream import AudioPiped
        return AudioPiped(path, additional_ffmpeg_parameters=ff) if ff else AudioPiped(path)
    except Exception:
        return None


async def _inject_stream(ptg, chat_id, stream):
    for mn in ("play", "change_stream"):
        fn = getattr(ptg, mn, None)
        if callable(fn):
            await fn(int(chat_id), stream)
            return True
    return False


def _extract_resume_path(cur_yt, cur_vdoc):
    for d in (cur_vdoc, cur_yt):
        if not isinstance(d, dict):
            continue
        for k in ("file_path", "path", "audio_path", "filepath", "file"):
            p = d.get(k)
            if isinstance(p, str) and os.path.isfile(p):
                return p
    return None


def to_ogg_opus(mp3_path):
    ff = shutil.which("ffmpeg")
    if not ff or not mp3_path or not os.path.isfile(mp3_path):
        return mp3_path, False
    out = os.path.splitext(mp3_path)[0] + ".ogg"
    try:
        r = subprocess.run(
            [ff, "-y", "-i", mp3_path, "-c:a", "libopus", "-b:a", "48k", "-vn", out],
            capture_output=True, timeout=15,
        )
        if r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 200:
            return out, True
    except Exception:
        pass
    _rm_file(out)
    return mp3_path, False


async def speak_in_vc(engine, owner_uid, chat_id, audio_path, dur, yt_mgr=None):
    aid, ptg = _find_active_pair(engine, chat_id)
    if not (aid and ptg):
        return False, "vc_inactive"
    stream = _build_stream(audio_path)
    if stream is None:
        return False, "no_stream_cls"
    lock = _SPEAK_LOCKS.setdefault(aid, asyncio.Lock())
    async with lock:
        pl_map = getattr(engine, "playing", {})
        pz_map = getattr(engine, "is_paused", {})
        ig_map = getattr(engine, "ignore_end_until", None)
        was_playing = bool(pl_map.get(aid))
        was_paused = bool(pz_map.get(aid))
        cur_yt = (getattr(engine, "current_yt_track", None) or {}).get(aid) or (
            yt_mgr.get_current(int(owner_uid)) if yt_mgr is not None else None
        )
        cur_vdoc = (getattr(engine, "current_vdoc", None) or {}).get(aid)
        prev_src = _extract_resume_path(cur_yt, cur_vdoc) if was_playing else None
        try:
            pos = float(engine.get_position(aid) or 0.0) if was_playing else 0.0
        except Exception:
            pos = 0.0
        old_ig = float(ig_map.get(aid, 0.0) or 0.0) if isinstance(ig_map, dict) else 0.0
        now_fn = time.time if old_ig > 1_000_000_000 else time.monotonic
        try:
            if isinstance(ig_map, dict):
                ig_map[aid] = now_fn() + dur + 6.0
            if isinstance(pz_map, dict):
                pz_map[aid] = True
            await _inject_stream(ptg, chat_id, stream)
            await asyncio.sleep(dur + 0.5)
            return True, "ok"
        except Exception as e:
            print(f"[VOICE_AI] VC speak err: {type(e).__name__}: {e}")
            return False, str(e)[:80]
        finally:
            try:
                if was_playing and not was_paused:
                    resumed = False
                    if prev_src:
                        rs = _build_stream(prev_src, seek_sec=pos)
                        if rs is not None:
                            await _inject_stream(ptg, chat_id, rs)
                            resumed = True
                    if not resumed and cur_yt and callable(getattr(engine, "play_yt_track", None)):
                        await engine.play_yt_track(int(owner_uid), cur_yt, aid=aid)
                    if isinstance(pl_map, dict):
                        pl_map[aid] = True
                    if isinstance(pz_map, dict):
                        pz_map[aid] = False
                    if isinstance(ig_map, dict):
                        ig_map[aid] = now_fn() + 2.5
                else:
                    if isinstance(pz_map, dict):
                        pz_map[aid] = was_paused
                    if isinstance(pl_map, dict) and not was_playing:
                        pl_map[aid] = False
                    if isinstance(ig_map, dict):
                        ig_map[aid] = old_ig
            except Exception as re_err:
                print(f"[VOICE_AI] resume err: {re_err}")


import html as _html

_LAST_CHAT_HIT = {}


def _speaker_name(user):
    if user is None:
        return "Dost"
    raw_fn = str(getattr(user, "first_name", "") or "")
    fn = re.sub(r"[^A-Za-z0-9\u0900-\u097f ]+", "", raw_fn).strip()
    if fn and fn.lower() not in ("off", "on", "vc", "admin", "owner", "user"):
        return fn.split()[0][:20]
    un = str(getattr(user, "username", "") or "").strip()
    if un:
        part = re.split(r"[_\d]+", un)[0].strip()
        if len(part) >= 2:
            return part[:20]
    return fn.split()[0][:20] if fn else "Dost"


async def _pick_assistant_name(db, owner_id):
    extra = ""
    try:
        accs = await db.list_accounts(int(owner_id))
        for a in accs or []:
            if a.get("role") == "player":
                extra = str(a.get("first_name") or a.get("name") or a.get("label") or "").strip()
                if extra:
                    break
    except Exception:
        pass
    names = get_names(extra)
    return (names[0] if names else "Dipankar"), (names or ["Dipankar"])


def _is_reply_to_us(bot, msg):
    rep = getattr(msg, "reply_to_message", None)
    r_from = getattr(rep, "from_user", None)
    b_me = getattr(bot, "me", None)
    return bool(r_from and b_me and getattr(r_from, "id", None) == getattr(b_me, "id", None))


async def _send_voice_fallback(bot, chat_id, mp3_path, caption_html, reply_id=None):
    v_path, is_tmp = await asyncio.to_thread(to_ogg_opus, mp3_path)
    try:
        try:
            await bot.send_voice(chat_id, voice=v_path, caption=caption_html, reply_to_message_id=reply_id)
        except Exception:
            await bot.send_voice(chat_id, voice=v_path, caption=caption_html)
    finally:
        if is_tmp:
            _rm_file(v_path)


async def handle_message(bot, db, engine, yt_mgr, msg, owner_id, parse_mode=None):
    if not is_enabled() or msg is None or getattr(msg, "from_user", None) is None:
        return
    if getattr(msg.from_user, "is_bot", False):
        return
    txt = (getattr(msg, "text", None) or getattr(msg, "caption", None) or "").strip()
    if txt.startswith("/"):
        return
    voice = getattr(msg, "voice", None) or getattr(msg, "audio", None)
    is_voice = voice is not None
    if not is_voice and not txt:
        return

    asst_name, names = await _pick_assistant_name(db, owner_id)
    is_rep = _is_reply_to_us(bot, msg)
    if not is_voice and not (is_rep or match_wake_text(txt, names)):
        return

    cid = int(msg.chat.id)
    now = time.monotonic()
    if now - _LAST_CHAT_HIT.get(cid, 0.0) < 3.0:
        return
    _LAST_CHAT_HIT[cid] = now

    spk = _speaker_name(msg.from_user)
    tmp_in, mp3_path = None, None
    try:
        if is_voice:
            dur_in = int(getattr(voice, "duration", 0) or 0)
            sz_in = int(getattr(voice, "file_size", 0) or 0)
            if dur_in > 25 or sz_in > 2 * 1024 * 1024:
                return
            tmp_in = await msg.download()
            if not tmp_in or not os.path.isfile(tmp_in):
                return
            with open(tmp_in, "rb") as f:
                raw_audio = f.read()
            mime = "audio/ogg" if getattr(msg, "voice", None) else (getattr(voice, "mime_type", None) or "audio/mpeg")
            res, err = await think_from_audio(asst_name, names, spk, raw_audio, mime_type=mime, is_reply=is_rep)
        else:
            res, err = await think_from_text(asst_name, spk, txt)

        if not res:
            if err:
                print(f"[VOICE_AI] think err: {err}")
            return
        if not res.get("triggered") or not res.get("reply"):
            return

        reply_txt = res["reply"]
        lang = res.get("lang", "hi")
        mp3_path, tts_err = await synthesize_speech(reply_txt, lang=lang)
        if not mp3_path:
            print(f"[VOICE_AI] tts err: {tts_err}")
            return

        tts_dur = probe_duration(mp3_path)
        cap = f"🔊 <b>{_html.escape(asst_name)}:</b> {_html.escape(reply_txt)}"
        spoke_vc = False
        if cid < 0 and engine is not None:
            spoke_vc, _ = await speak_in_vc(engine, owner_id, cid, mp3_path, tts_dur, yt_mgr=yt_mgr)

        if spoke_vc:
            kw = {"parse_mode": parse_mode} if parse_mode is not None else {}
            try:
                await msg.reply_text(cap, **kw)
            except Exception:
                await bot.send_message(cid, cap, **kw)
        else:
            await _send_voice_fallback(bot, cid, mp3_path, cap, reply_id=msg.id)
    except Exception as e:
        print(f"[VOICE_AI] handle err: {type(e).__name__}: {e}")
    finally:
        _rm_file(tmp_in)
        _rm_file(mp3_path)


async def handle_voiceai_cmd(db, msg, owner_id, parse_mode=None):
    uid = int(getattr(getattr(msg, "from_user", None), "id", 0) or 0)
    is_allowed = uid == int(owner_id)
    if not is_allowed and hasattr(db, "is_allowed_cached"):
        try:
            is_allowed = bool(db.is_allowed_cached(uid))
        except Exception:
            pass
    if not is_allowed:
        return
    parts = (msg.text or "").split(None, 2)
    sub = parts[1].strip().lower() if len(parts) > 1 else "status"
    kw = {"parse_mode": parse_mode} if parse_mode is not None else {}

    if sub in ("on", "enable", "1"):
        set_cfg(enabled=True)
        out = "✔ <b>Voice AI: ON</b>\nNaam pukarne par VC / voice note mein reply aayega."
    elif sub in ("off", "disable", "0"):
        set_cfg(enabled=False)
        out = "✖ <b>Voice AI: OFF</b>"
    elif sub in ("male", "boy", "m"):
        set_cfg(gender="male")
        out = "🎙 <b>Voice: MALE</b> (Madhur / Prabhat neural)"
    elif sub in ("female", "girl", "f"):
        set_cfg(gender="female")
        out = "🎙 <b>Voice: FEMALE</b> (Swara / Neerja neural)"
    elif sub == "name" and len(parts) > 2:
        nms = [x.strip() for x in parts[2].split(",") if len(x.strip()) >= 2]
        if not nms:
            out = "Use: <code>/voiceai name Dipankar</code>"
        else:
            set_cfg(names=nms)
            out = f"✔ <b>Assistant Name(s):</b> <code>{_html.escape(', '.join(nms))}</code>"
    else:
        asst_name, names = await _pick_assistant_name(db, owner_id)
        gk = "OK" if _gemini_keys() else "MISSING"
        el = "ON" if (os.environ.get("ELEVENLABS_API_KEY") and os.environ.get("ELEVENLABS_VOICE_ID")) else "OFF (edge-tts)"
        out = (
            f"🎙 <b>Voice AI Status</b>\n"
            f"▸ State: <b>{'ON' if is_enabled() else 'OFF'}</b>\n"
            f"▸ Voice: <b>{get_gender().upper()}</b>\n"
            f"▸ Wake Name(s): <code>{_html.escape(', '.join(names))}</code>\n"
            f"▸ Gemini Key: <b>{gk}</b>\n"
            f"▸ ElevenLabs: <b>{el}</b>\n\n"
            f"Commands: <code>/voiceai on|off|male|female|name Dipankar</code>"
        )
    await msg.reply_text(out, **kw)


# === AUTO LIVE NAME START ===
import sys as _sys
import unicodedata as _ud

_LIVE_NAME_CACHE = {}
_NAME_TTL = 45.0
_ENGINE_REF = None
_SC_MAP = str.maketrans(
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
    "abcdefghijklmnopqrstuvwxyz",
)
_AUTO_SKIP = {
    "vc", "alt", "acc", "account", "player", "tracker", "main", "bot",
    "assistant", "music", "official", "live", "op", "yt", "xd",
    "owner", "admin", "the", "mr", "ms", "itz", "its",
}


def _clean_unicode(s):
    t = _ud.normalize("NFKC", str(s or ""))
    return t.translate(_SC_MAP)


def _norm(s):
    t = re.sub(r"[^a-z0-9\u0900-\u097f\s]+", " ", _clean_unicode(s).lower())
    t = t.replace("ee", "i").replace("oo", "u")
    return re.sub(r"\s+", " ", t).strip()


def _extract_aliases(first_name="", last_name="", username=""):
    def _words(raw_txt):
        cleaned = re.sub(r"[^A-Za-z\u0900-\u097f ]+", " ", _clean_unicode(raw_txt))
        toks = [w.strip() for w in cleaned.split() if len(w.strip()) >= 2]
        filtered = [w for w in toks if w.lower() not in _AUTO_SKIP]
        long_w = [w for w in filtered if len(w) >= 3]
        return long_w or filtered

    fn_words = _words(first_name)
    ln_words = _words(last_name)
    chosen = fn_words or ln_words
    if not chosen and username:
        u_clean = re.split(r"[_\d]+", str(username).strip())[0]
        if len(u_clean) >= 2 and u_clean.lower() not in _AUTO_SKIP:
            chosen = [u_clean]
    if not chosen:
        return "", []

    primary = chosen[0].title() if (chosen[0].isascii() and chosen[0].islower()) else chosen[0]
    aliases, seen = [], set()
    candidates = [chosen[0]]
    if len(chosen) >= 2:
        candidates.append(" ".join(chosen[:2]))
    for c in candidates:
        nk = _norm(c)
        if nk and nk not in seen:
            seen.add(nk)
            aliases.append(c)
    return primary, aliases


def _resolve_engine(engine=None):
    if engine is not None:
        return engine
    if _ENGINE_REF is not None:
        return _ENGINE_REF
    try:
        import vc_stay_v3 as _vs3
        e = (_vs3._R or {}).get("engine")
        if e is not None:
            return e
    except Exception:
        pass
    for mn in ("__main__", "main"):
        mod = _sys.modules.get(mn)
        if mod is not None and getattr(mod, "engine", None) is not None:
            return getattr(mod, "engine")
    return None


def _find_active_aid(engine, chat_id):
    if engine is None or chat_id is None:
        return None
    try:
        cid = int(chat_id)
    except Exception:
        return None
    in_vc = dict(getattr(engine, "in_vc", None) or {})
    for an, val in list(getattr(engine, "__dict__", {}).items()):
        al = str(an).lower()
        if not isinstance(val, dict) or "log" in al or not any(t in al for t in ("chat", "group", "vc")):
            continue
        for k, v in list(val.items()):
            try:
                if int(v) == cid and in_vc.get(k):
                    return str(k)
            except Exception:
                pass
    return None


def _find_player_clients(engine, bot, db, yt_mgr, owner_id, accs, chat_id=None):
    if engine is None:
        return []
    accs = accs or []
    tr_aids = {str(a.get("_id")) for a in accs if a.get("role") == "tracker" and a.get("_id") is not None}
    pl_aids = {str(a.get("_id")) for a in accs if a.get("role") == "player" and a.get("_id") is not None}
    ao = {str(k): int(v) for k, v in dict(getattr(engine, "acc_owner", None) or {}).items() if v is not None}
    active_aid = _find_active_aid(engine, chat_id)
    uid_i = int(owner_id)
    found, seen_o, seen_c = [], set(), set()

    def _is_ub(o):
        if o is None or o is bot:
            return False
        if not (callable(getattr(o, "get_me", None)) and callable(getattr(o, "invoke", None))):
            return False
        if not getattr(o, "is_connected", False) or getattr(o, "bot_token", None):
            return False
        me = getattr(o, "me", None)
        return not (me is not None and getattr(me, "is_bot", False))

    def _walk(o, depth, b_aid):
        if o is None or depth > 3 or id(o) in seen_o or o in (bot, db, yt_mgr):
            return
        if isinstance(o, (int, float, str, bytes, bool, range, type)):
            return
        if inspect.ismodule(o) or inspect.isfunction(o) or inspect.ismethod(o):
            return
        seen_o.add(id(o))
        if _is_ub(o):
            if id(o) not in seen_c:
                seen_c.add(id(o))
                aid_s = str(b_aid) if b_aid is not None else ""
                ow = ao.get(aid_s)
                if ow is None or ow == uid_i:
                    if active_aid and aid_s == active_aid:
                        prio = 0
                    elif aid_s in pl_aids:
                        prio = 1
                    elif aid_s not in tr_aids:
                        prio = 2
                    else:
                        return
                    found.append((prio, aid_s, o))
            return
        if isinstance(o, dict):
            for k, v in list(o.items()):
                ks = str(k)
                nxt = ks if (ks in ao or ks in tr_aids or ks in pl_aids) else b_aid
                _walk(v, depth + 1, nxt)
            return
        if isinstance(o, (list, tuple, set)):
            for v in list(o):
                _walk(v, depth + 1, b_aid)
            return
        mod = str(getattr(type(o), "__module__", "") or "")
        if mod.startswith(("pyrogram", "pymongo", "motor", "PIL", "urllib", "aiohttp", "asyncio", "json", "re")):
            return
        d = getattr(o, "__dict__", None)
        if isinstance(d, dict):
            for k, v in list(d.items()):
                if not str(k).startswith("__"):
                    _walk(v, depth + 1, b_aid)

    _walk(engine, 0, None)
    found.sort(key=lambda x: x[0])
    return found


async def _fetch_live_name(aid_s, cli, force=False):
    key = aid_s or f"cli_{id(cli)}"
    now = time.monotonic()
    cached = _LIVE_NAME_CACHE.get(key)
    if (not force) and cached and (now - cached[0]) < _NAME_TTL:
        return cached[1], cached[2], cached[3]

    me = None
    try:
        me = await asyncio.wait_for(cli.get_me(), timeout=6.0)
        cli.me = me
    except Exception:
        me = getattr(cli, "me", None)

    if me is None:
        return "", [], ""
    fn = str(getattr(me, "first_name", "") or "").strip()
    ln = str(getattr(me, "last_name", "") or "").strip()
    un = str(getattr(me, "username", "") or "").strip()
    raw_full = f"{fn} {ln}".strip() or un
    primary, aliases = _extract_aliases(fn, ln, un)
    _LIVE_NAME_CACHE[key] = (now, primary, aliases, raw_full)
    return primary, aliases, raw_full


async def _pick_live_assistant(db, owner_id, engine=None, bot=None, yt_mgr=None, chat_id=None, force=False):
    eng = _resolve_engine(engine)
    try:
        accs = await db.list_accounts(int(owner_id)) if db is not None else []
    except Exception:
        accs = []

    clients = _find_player_clients(eng, bot, db, yt_mgr, owner_id, accs, chat_id=chat_id)
    for _, aid_s, cli in clients:
        primary, aliases, raw_full = await _fetch_live_name(aid_s, cli, force=force)
        if primary and aliases:
            return primary, aliases, raw_full, f"live:{aid_s or 'player'}"

    # Offline fallback: sirf DB player record se
    for a in accs or []:
        if a.get("role") == "player":
            raw_db = str(a.get("first_name") or a.get("name") or a.get("label") or "").strip()
            if raw_db:
                primary, aliases = _extract_aliases(raw_db)
                if primary and aliases:
                    return primary, aliases, raw_db, "db"
    return "", [], "", "none"


async def handle_message(bot, db, engine, yt_mgr, msg, owner_id, parse_mode=None):
    global _ENGINE_REF
    if engine is not None:
        _ENGINE_REF = engine
    if not is_enabled() or msg is None or getattr(msg, "from_user", None) is None:
        return
    if getattr(msg.from_user, "is_bot", False):
        return
    txt = (getattr(msg, "text", None) or getattr(msg, "caption", None) or "").strip()
    if txt.startswith("/"):
        return
    voice = getattr(msg, "voice", None) or getattr(msg, "audio", None)
    is_voice = voice is not None
    if not is_voice and not txt:
        return

    cid = int(msg.chat.id)
    is_rep = _is_reply_to_us(bot, msg)
    asst_name, names, _, _ = await _pick_live_assistant(
        db, owner_id, engine=engine, bot=bot, yt_mgr=yt_mgr, chat_id=cid
    )
    if not names and not is_rep:
        return
    if not is_voice and not (is_rep or match_wake_text(txt, names)):
        return

    asst_name = asst_name or "Assistant"
    now = time.monotonic()
    if now - _LAST_CHAT_HIT.get(cid, 0.0) < 3.0:
        return
    _LAST_CHAT_HIT[cid] = now

    spk = _speaker_name(msg.from_user)
    tmp_in, mp3_path = None, None
    try:
        if is_voice:
            dur_in = int(getattr(voice, "duration", 0) or 0)
            sz_in = int(getattr(voice, "file_size", 0) or 0)
            if dur_in > 25 or sz_in > 2 * 1024 * 1024:
                return
            tmp_in = await msg.download()
            if not tmp_in or not os.path.isfile(tmp_in):
                return
            with open(tmp_in, "rb") as f:
                raw_audio = f.read()
            mime = "audio/ogg" if getattr(msg, "voice", None) else (getattr(voice, "mime_type", None) or "audio/mpeg")
            res, err = await think_from_audio(asst_name, names or [asst_name], spk, raw_audio, mime_type=mime, is_reply=is_rep)
        else:
            res, err = await think_from_text(asst_name, spk, txt)

        if not res:
            if err:
                print(f"[VOICE_AI] think err: {err}")
            return
        if not res.get("triggered") or not res.get("reply"):
            return

        reply_txt = res["reply"]
        lang = res.get("lang", "hi")
        mp3_path, tts_err = await synthesize_speech(reply_txt, lang=lang)
        if not mp3_path:
            print(f"[VOICE_AI] tts err: {tts_err}")
            return

        tts_dur = probe_duration(mp3_path)
        cap = f"🔊 <b>{_html.escape(asst_name)}:</b> {_html.escape(reply_txt)}"
        spoke_vc = False
        if cid < 0 and engine is not None:
            spoke_vc, _ = await speak_in_vc(engine, owner_id, cid, mp3_path, tts_dur, yt_mgr=yt_mgr)

        if spoke_vc:
            kw = {"parse_mode": parse_mode} if parse_mode is not None else {}
            try:
                await msg.reply_text(cap, **kw)
            except Exception:
                await bot.send_message(cid, cap, **kw)
        else:
            await _send_voice_fallback(bot, cid, mp3_path, cap, reply_id=msg.id)
    except Exception as e:
        print(f"[VOICE_AI] handle err: {type(e).__name__}: {e}")
    finally:
        _rm_file(tmp_in)
        _rm_file(mp3_path)


async def handle_voiceai_cmd(db, msg, owner_id, parse_mode=None):
    uid = int(getattr(getattr(msg, "from_user", None), "id", 0) or 0)
    is_allowed = uid == int(owner_id)
    if not is_allowed and hasattr(db, "is_allowed_cached"):
        try:
            is_allowed = bool(db.is_allowed_cached(uid))
        except Exception:
            pass
    if not is_allowed:
        return

    parts = (msg.text or "").split(None, 2)
    sub = parts[1].strip().lower() if len(parts) > 1 else "status"
    kw = {"parse_mode": parse_mode} if parse_mode is not None else {}
    cid = int(msg.chat.id) if getattr(msg, "chat", None) else None

    if sub in ("on", "enable", "1"):
        set_cfg(enabled=True)
        out = "✔ <b>Voice AI: ON</b>\nAssistant account ke live naam par reply aayega."
    elif sub in ("off", "disable", "0"):
        set_cfg(enabled=False)
        out = "✖ <b>Voice AI: OFF</b>"
    elif sub in ("male", "boy", "m"):
        set_cfg(gender="male")
        out = "🎙 <b>Voice: MALE</b> (Madhur / Prabhat neural)"
    elif sub in ("female", "girl", "f"):
        set_cfg(gender="female")
        out = "🎙 <b>Voice: FEMALE</b> (Swara / Neerja neural)"
    elif sub in ("refresh", "reload", "sync"):
        _LIVE_NAME_CACHE.clear()
        an, names, raw_full, src = await _pick_live_assistant(db, owner_id, chat_id=cid, force=True)
        if an:
            out = (
                f"🔄 <b>Live Name Synced</b>\n"
                f"▸ Account: <code>{_html.escape(raw_full)}</code>\n"
                f"▸ Wake Match: <code>{_html.escape(', '.join(names))}</code>\n"
                f"▸ Source: <code>{_html.escape(src)}</code>"
            )
        else:
            out = "⚠ <b>Assistant account abhi online nahi mila.</b>"
    elif sub == "name":
        out = (
            "ℹ <b>Ab naam code/command mein set nahi karna padta.</b>\n"
            "Telegram par assistant account ka naam badlo, bot lagbhag 45 sec mein "
            "auto-capture kar lega (ya turant ke liye <code>/voiceai refresh</code> bhejo)."
        )
    else:
        an, names, raw_full, src = await _pick_live_assistant(db, owner_id, chat_id=cid)
        gk = "OK" if _gemini_keys() else "MISSING"
        el = "ON" if (os.environ.get("ELEVENLABS_API_KEY") and os.environ.get("ELEVENLABS_VOICE_ID")) else "OFF (edge-tts)"
        out = (
            f"🎙 <b>Voice AI Status</b>\n"
            f"▸ State: <b>{'ON' if is_enabled() else 'OFF'}</b>\n"
            f"▸ Voice: <b>{get_gender().upper()}</b>\n"
            f"▸ Live Account: <code>{_html.escape(raw_full or 'Offline')}</code>\n"
            f"▸ Wake Match: <code>{_html.escape(', '.join(names) or 'Waiting')}</code> ({_html.escape(src)})\n"
            f"▸ Gemini Key: <b>{gk}</b>\n"
            f"▸ ElevenLabs: <b>{el}</b>\n\n"
            f"Commands: <code>/voiceai on|off|male|female|refresh</code>"
        )
    await msg.reply_text(out, **kw)
# === AUTO LIVE NAME END ===


# === AUTO MIC TOGGLE START ===
async def _find_pyro_for_ptg(engine, aid, ptg):
    for an in ("_app", "app", "client", "_client", "mtproto_client"):
        c = getattr(ptg, an, None)
        if c is not None and callable(getattr(c, "invoke", None)) and callable(getattr(c, "resolve_peer", None)):
            return c
    d = getattr(ptg, "__dict__", None)
    if isinstance(d, dict):
        for v in d.values():
            if callable(getattr(v, "invoke", None)) and callable(getattr(v, "resolve_peer", None)):
                if not getattr(v, "bot_token", None):
                    return v
    if engine is not None:
        for val in getattr(engine, "__dict__", {}).values():
            if isinstance(val, dict) and aid in val:
                c = val[aid]
                if callable(getattr(c, "invoke", None)) and callable(getattr(c, "resolve_peer", None)):
                    if not getattr(c, "bot_token", None):
                        return c
    return None


async def _set_vc_mic(engine, aid, ptg, chat_id, muted: bool):
    cid = int(chat_id)
    # 1) PyTgCalls mute / unmute (jo method installed version mein ho)
    cands = ("mute", "mute_stream") if muted else ("unmute", "unmute_stream")
    for mn in cands:
        fn = getattr(ptg, mn, None)
        if callable(fn):
            try:
                await fn(cid)
                break
            except Exception as e:
                print(f"[VOICE_AI] ptg.{mn} err: {type(e).__name__}: {e}")

    # 2) Pyrogram raw EditGroupCallParticipant taaki VC mic icon sync rahe
    cli = await _find_pyro_for_ptg(engine, aid, ptg)
    if cli is None:
        return
    try:
        from pyrogram import raw as _raw
        peer = await cli.resolve_peer(cid)
        if isinstance(peer, _raw.types.InputPeerChannel):
            ch = _raw.types.InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)
            full = await cli.invoke(_raw.functions.channels.GetFullChannel(channel=ch))
        elif isinstance(peer, _raw.types.InputChannel):
            full = await cli.invoke(_raw.functions.channels.GetFullChannel(channel=peer))
        elif isinstance(peer, _raw.types.InputPeerChat):
            full = await cli.invoke(_raw.functions.messages.GetFullChat(chat_id=peer.chat_id))
        else:
            return
        call = getattr(getattr(full, "full_chat", None), "call", None)
        if call is None:
            return
        await cli.invoke(
            _raw.functions.phone.EditGroupCallParticipant(
                call=call,
                participant=_raw.types.InputPeerSelf(),
                muted=bool(muted),
            )
        )
        print(f"[VOICE_AI] mic {'MUTED' if muted else 'UNMUTED'} cid={cid}")
    except Exception as e:
        print(f"[VOICE_AI] raw mic err: {type(e).__name__}: {e}")


async def speak_in_vc(engine, owner_uid, chat_id, audio_path, dur, yt_mgr=None):
    aid, ptg = _find_active_pair(engine, chat_id)
    if not (aid and ptg):
        return False, "vc_inactive"
    stream = _build_stream(audio_path)
    if stream is None:
        return False, "no_stream_cls"
    lock = _SPEAK_LOCKS.setdefault(aid, asyncio.Lock())
    async with lock:
        pl_map = getattr(engine, "playing", {})
        pz_map = getattr(engine, "is_paused", {})
        ig_map = getattr(engine, "ignore_end_until", None)
        was_playing = bool(pl_map.get(aid))
        was_paused = bool(pz_map.get(aid))
        cur_yt = (getattr(engine, "current_yt_track", None) or {}).get(aid) or (
            yt_mgr.get_current(int(owner_uid)) if yt_mgr is not None else None
        )
        cur_vdoc = (getattr(engine, "current_vdoc", None) or {}).get(aid)
        prev_src = _extract_resume_path(cur_yt, cur_vdoc) if was_playing else None
        try:
            pos = float(engine.get_position(aid) or 0.0) if was_playing else 0.0
        except Exception:
            pos = 0.0
        old_ig = float(ig_map.get(aid, 0.0) or 0.0) if isinstance(ig_map, dict) else 0.0
        now_fn = time.time if old_ig > 1_000_000_000 else time.monotonic
        try:
            if isinstance(ig_map, dict):
                ig_map[aid] = now_fn() + dur + 6.0
            if isinstance(pz_map, dict):
                pz_map[aid] = True
            await _set_vc_mic(engine, aid, ptg, chat_id, muted=False)
            await _inject_stream(ptg, chat_id, stream)
            await asyncio.sleep(dur + 0.5)
            return True, "ok"
        except Exception as e:
            print(f"[VOICE_AI] VC speak err: {type(e).__name__}: {e}")
            return False, str(e)[:80]
        finally:
            try:
                if was_playing and not was_paused:
                    resumed = False
                    if prev_src:
                        rs = _build_stream(prev_src, seek_sec=pos)
                        if rs is not None:
                            await _inject_stream(ptg, chat_id, rs)
                            resumed = True
                    if not resumed and cur_yt and callable(getattr(engine, "play_yt_track", None)):
                        await engine.play_yt_track(int(owner_uid), cur_yt, aid=aid)
                    if isinstance(pl_map, dict):
                        pl_map[aid] = True
                    if isinstance(pz_map, dict):
                        pz_map[aid] = False
                    if isinstance(ig_map, dict):
                        ig_map[aid] = now_fn() + 2.5
                else:
                    await _set_vc_mic(engine, aid, ptg, chat_id, muted=True)
                    if isinstance(pz_map, dict):
                        pz_map[aid] = was_paused
                    if isinstance(pl_map, dict) and not was_playing:
                        pl_map[aid] = False
                    if isinstance(ig_map, dict):
                        ig_map[aid] = old_ig
            except Exception as re_err:
                print(f"[VOICE_AI] resume/mute err: {re_err}")
# === AUTO MIC TOGGLE END ===


# === SARKAR FAST EMOTION CONV START ===
import http.client, threading, unicodedata as _ud2

_NAME_TTL = 180.0
_CONV_TTL = 120.0
_CONV_UNTIL = {}
_CONV_HIST = {}
_CALL_CACHE = {}
_TLS = threading.local()

_SC_MAP = str.maketrans(
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
    "abcdefghijklmnopqrstuvwxyz",
)
_FANCY_MAP = str.maketrans({
    "ℓ": "l", "ρ": "p", "β": "b", "ß": "b", "є": "e", "ε": "e", "ℯ": "e",
    "α": "a", "σ": "o", "ο": "o", "ι": "i", "υ": "u", "κ": "k", "η": "n",
    "τ": "t", "χ": "x", "ү": "y", "γ": "y", "ω": "w", "ν": "v", "μ": "m",
    "м": "m", "н": "h", "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ѕ": "s", "ј": "j", "ɡ": "g", "ı": "i",
    "в": "b", "к": "k", "т": "t", "я": "r", "ℛ": "R", "ℬ": "B", "ℰ": "E",
    "ℱ": "F", "ℋ": "H", "ℐ": "I", "ℒ": "L", "ℳ": "M", "ℴ": "o", "ℊ": "g",
    "ʀ": "r", "ᴤ": "s", "ꞯ": "q", "ꜱ": "s",
})
_SLEEP_RE = re.compile(
    r"\b(bye|tata|good\s*night|chup|so\s*ja|so\s*jao|bas\s*kar|bas\s*karo|"
    r"band\s*kar|stop\s*talking|baad\s*mein\s*baat|chal\s*bye)\b",
    re.I,
)


def _tls_post(host, path, body, headers, timeout=14):
    conns = getattr(_TLS, "conns", None)
    if conns is None:
        conns = {}
        _TLS.conns = conns
    for attempt in range(2):
        conn = conns.get(host)
        if conn is None:
            conn = http.client.HTTPSConnection(host, timeout=timeout)
            conns[host] = conn
        try:
            hdrs = dict(headers or {})
            hdrs.setdefault("Connection", "keep-alive")
            conn.request("POST", path, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            if resp.will_close:
                conn.close()
                conns.pop(host, None)
            return resp.status, data, ""
        except Exception as e:
            try:
                conn.close()
            except Exception:
                pass
            conns.pop(host, None)
            if attempt == 1:
                return 0, b"", str(e)[:80]
    return 0, b"", "conn err"


def _clean_unicode(s):
    t = _ud2.normalize("NFKC", str(s or ""))
    return t.translate(_SC_MAP).translate(_FANCY_MAP)


def _speaker_name(user):
    if user is None:
        return "Dost"
    fn = str(getattr(user, "first_name", "") or "").strip()
    ln = str(getattr(user, "last_name", "") or "").strip()
    cleaned = _clean_unicode(f"{fn} {ln}".strip())
    cleaned = re.sub(r"[^A-Za-z0-9\u0900-\u097f ]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) >= 2:
        return " ".join(cleaned.split()[:3])[:25]
    un = str(getattr(user, "username", "") or "").strip()
    if un:
        part = re.split(r"[_\d]+", un)[0].strip()
        if len(part) >= 2:
            return part[:20]
    return "Dost"


def _conv_key(cid, spk):
    return (int(cid), re.sub(r"\s+", " ", str(spk or "dost").strip().lower()))


def is_in_conv(cid, spk):
    if not is_enabled():
        return False
    k = _conv_key(cid, spk)
    exp = _CONV_UNTIL.get(k, 0.0)
    if exp > time.monotonic():
        return True
    _CONV_UNTIL.pop(k, None)
    _CONV_HIST.pop(k, None)
    return False


def get_conv_history(cid, spk):
    if not is_in_conv(cid, spk):
        return []
    return list(_CONV_HIST.get(_conv_key(cid, spk), []))


def update_conv(cid, spk, heard, reply, end_chat=False):
    k = _conv_key(cid, spk)
    if end_chat:
        _CONV_UNTIL.pop(k, None)
        _CONV_HIST.pop(k, None)
        return
    _CONV_UNTIL[k] = time.monotonic() + _CONV_TTL
    h = _CONV_HIST.setdefault(k, [])
    if heard and reply:
        h.append((str(heard)[:160], str(reply)[:180]))
        if len(h) > 6:
            del h[:-6]


def clear_conv(cid=None):
    if cid is None:
        _CONV_UNTIL.clear()
        _CONV_HIST.clear()
        return
    ci = int(cid)
    for k in [x for x in _CONV_UNTIL if x[0] == ci]:
        _CONV_UNTIL.pop(k, None)
        _CONV_HIST.pop(k, None)


_EMOTION_CFG = {
    "happy":   {"rate": "+10%", "pitch": "+6Hz",  "stab": 0.28, "sim": 0.80, "style": 0.65},
    "laugh":   {"rate": "+12%", "pitch": "+9Hz",  "stab": 0.22, "sim": 0.78, "style": 0.80},
    "excited": {"rate": "+15%", "pitch": "+10Hz", "stab": 0.24, "sim": 0.78, "style": 0.85},
    "sad":     {"rate": "-10%", "pitch": "-8Hz",  "stab": 0.35, "sim": 0.82, "style": 0.60},
    "teasing": {"rate": "+8%",  "pitch": "+5Hz",  "stab": 0.26, "sim": 0.78, "style": 0.70},
    "calm":    {"rate": "+6%",  "pitch": "+0Hz",  "stab": 0.45, "sim": 0.78, "style": 0.30},
}


def _post_gemini_sync(parts, history=None):
    global _KEY_IDX
    keys = _gemini_keys()
    if not keys:
        return None, "GEMINI_API_KEY missing"
    model = os.environ.get("GEMINI_MODEL", "gemini-flash-lite-latest").strip() or "gemini-flash-lite-latest"
    contents = []
    for hu, ha in (history or [])[-6:]:
        if hu and ha:
            contents.append({"role": "user", "parts": [{"text": str(hu)}]})
            contents.append({"role": "model", "parts": [{"text": str(ha)}]})
    contents.append({"role": "user", "parts": parts})
    payload = json.dumps({
        "contents": contents,
        "generationConfig": {"temperature": 0.82, "maxOutputTokens": 115},
    }).encode("utf-8")
    last_err = "error"
    for attempt in range(len(keys)):
        idx = (_KEY_IDX + attempt) % len(keys)
        path = f"/v1beta/models/{model}:generateContent?key={keys[idx]}"
        st, raw, err = _tls_post(
            "generativelanguage.googleapis.com", path, payload,
            {"Content-Type": "application/json"}, timeout=12,
        )
        if st == 200 and raw:
            try:
                data = json.loads(raw.decode("utf-8"))
                _KEY_IDX = (idx + 1) % len(keys)
                cands = data.get("candidates") or []
                if not cands:
                    return None, "empty"
                txt = "".join(p.get("text", "") for p in ((cands[0].get("content") or {}).get("parts") or []))
                return txt.strip(), ""
            except Exception as e:
                last_err = str(e)[:60]
                continue
        last_err = err or f"HTTP {st}"
    return None, last_err


def _build_fast_prompt(asst_name, spk, names, user_text="", is_reply=False, in_conv=False):
    nm_str = ", ".join(names or [asst_name])
    base = (
        f"You are {asst_name}, a warm emotional real Indian friend talking live on Telegram VC. "
        f"Caller exact name: {spk}. Always use this name naturally when greeting or addressing them.\n"
        "Speak like a real human (never AI/robotic), 1 short lively sentence (max 16 words). "
        "Match mood with expressive words (like 'हाहा अरे वाह!', 'अरे यार...', 'ओहो', 'Haha!', 'Aww no!'), NO brackets like [laughs], NO emojis.\n"
        "Language rule: English -> lang='en' casual English. Hindi/Hinglish -> lang='hi' everyday spoken Hindi in Devanagari.\n"
        "Pick emotion from: happy, laugh, excited, sad, teasing, calm.\n"
        "If user says bye/good night/chup/so ja/bas karo, set end_chat=true with a warm bye.\n"
    )
    if user_text:
        return base + f"User said: {user_text!r}\n" + (
            'Return ONLY JSON: {"triggered":true,"lang":"en"|"hi","emotion":"...","end_chat":false|true,"reply":"..."}'
        )
    trig_rule = (
        "Since active chat is ON (or direct reply), set triggered=true unless audio is pure noise/silence."
        if (in_conv or is_reply) else
        f"Set triggered=true ONLY if caller says your name ({nm_str}, even slightly mispronounced); else false."
    )
    return base + trig_rule + (
        '\nReturn ONLY JSON: {"triggered":true|false,"lang":"en"|"hi","emotion":"...","end_chat":false|true,"heard":"...","reply":"..."}'
    )


def _norm_emo(val):
    e = str(val or "calm").strip().lower()
    return e if e in _EMOTION_CFG else "calm"


async def think_from_text(assistant_name, speaker_name, user_text, in_conv=False, history=None, names=None):
    p = _build_fast_prompt(assistant_name, speaker_name, names or [assistant_name], user_text=user_text, in_conv=in_conv)
    raw, err = await asyncio.to_thread(_post_gemini_sync, [{"text": p}], history)
    if not raw:
        return None, err
    obj = _parse_json_obj(raw)
    if obj and obj.get("reply"):
        return {
            "triggered": True,
            "lang": "en" if str(obj.get("lang", "")).lower().startswith("en") else "hi",
            "emotion": _norm_emo(obj.get("emotion")),
            "end_chat": bool(obj.get("end_chat", False)),
            "reply": str(obj["reply"]).strip(),
            "heard": str(user_text).strip(),
        }, ""
    return None, "bad json"


async def think_from_audio(assistant_name, names, speaker_name, audio_bytes, mime_type="audio/ogg", is_reply=False, in_conv=False, history=None):
    p = _build_fast_prompt(assistant_name, speaker_name, names, is_reply=is_reply, in_conv=in_conv)
    parts = [
        {"text": p},
        {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(audio_bytes).decode("ascii")}},
    ]
    raw, err = await asyncio.to_thread(_post_gemini_sync, parts, history)
    if not raw:
        return None, err
    obj = _parse_json_obj(raw)
    if not obj:
        return None, "bad json"
    return {
        "triggered": bool(obj.get("triggered", False)),
        "lang": "en" if str(obj.get("lang", "")).lower().startswith("en") else "hi",
        "emotion": _norm_emo(obj.get("emotion")),
        "end_chat": bool(obj.get("end_chat", False)),
        "reply": str(obj.get("reply") or "").strip(),
        "heard": str(obj.get("heard") or "").strip(),
    }, ""


def _clean_tts_text(text):
    s = re.sub(r"\[[^\]]*\]", " ", str(text or ""))
    s = re.sub(r"[*_`~#<>]+", " ", s)
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf]+", "", s)
    return re.sub(r"\s+", " ", s).strip()[:300]


def _elevenlabs_sync(text, out_path, emotion="calm"):
    api_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    voice_id = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
    if not (api_key and voice_id):
        return False, "not configured"
    em = _EMOTION_CFG.get(_norm_emo(emotion), _EMOTION_CFG["calm"])
    model_id = os.environ.get("ELEVENLABS_MODEL", "eleven_multilingual_v2").strip()
    path = f"/v1/text-to-speech/{voice_id}"
    hdrs = {"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"}
    bodies = [
        {"text": text, "model_id": model_id, "voice_settings": {
            "stability": em["stab"], "similarity_boost": em["sim"],
            "style": em["style"], "use_speaker_boost": True,
        }},
        {"text": text, "model_id": model_id, "voice_settings": {
            "stability": em["stab"], "similarity_boost": em["sim"],
        }},
    ]
    for b in bodies:
        st, data, err = _tls_post("api.elevenlabs.io", path, json.dumps(b).encode("utf-8"), hdrs, timeout=15)
        if st == 200 and data and len(data) > 400:
            with open(out_path, "wb") as f:
                f.write(data)
            return True, ""
        if st != 400:
            return False, err or f"HTTP {st}"
    return False, "HTTP 400"


async def synthesize_speech(text, lang="hi", gender=None, emotion="calm"):
    clean = _clean_tts_text(text)
    if not clean:
        return None, "empty text"
    fd, out_path = tempfile.mkstemp(prefix="sarkar_vai_", suffix=".mp3")
    os.close(fd)
    ok_el, _ = await asyncio.to_thread(_elevenlabs_sync, clean, out_path, emotion)
    if ok_el and os.path.isfile(out_path) and os.path.getsize(out_path) > 500:
        return out_path, ""
    try:
        import edge_tts
    except Exception as e:
        _rm_file(out_path)
        return None, f"edge-tts missing: {e}"
    em = _EMOTION_CFG.get(_norm_emo(emotion), _EMOTION_CFG["calm"])
    voice = _pick_voice(lang, gender)
    try:
        comm = edge_tts.Communicate(clean, voice, rate=em["rate"], pitch=em["pitch"])
    except TypeError:
        try:
            comm = edge_tts.Communicate(clean, voice, rate=em["rate"])
        except TypeError:
            comm = edge_tts.Communicate(clean, voice)
    try:
        await asyncio.wait_for(comm.save(out_path), timeout=16.0)
        if os.path.isfile(out_path) and os.path.getsize(out_path) > 300:
            return out_path, ""
        _rm_file(out_path)
        return None, "empty tts"
    except Exception as e:
        _rm_file(out_path)
        return None, f"tts err: {str(e)[:80]}"


async def _set_vc_mic(engine, aid, ptg, chat_id, muted: bool):
    cid = int(chat_id)
    async def _ptg_call():
        for mn in (("mute", "mute_stream") if muted else ("unmute", "unmute_stream")):
            fn = getattr(ptg, mn, None)
            if callable(fn):
                try:
                    await fn(cid)
                    return
                except Exception:
                    pass

    async def _raw_call():
        cli = await _find_pyro_for_ptg(engine, aid, ptg)
        if cli is None:
            return
        try:
            from pyrogram import raw as _raw
            call = _CALL_CACHE.get(cid)
            if call is None:
                peer = await cli.resolve_peer(cid)
                if isinstance(peer, _raw.types.InputPeerChannel):
                    ch = _raw.types.InputChannel(channel_id=peer.channel_id, access_hash=peer.access_hash)
                    full = await cli.invoke(_raw.functions.channels.GetFullChannel(channel=ch))
                elif isinstance(peer, _raw.types.InputChannel):
                    full = await cli.invoke(_raw.functions.channels.GetFullChannel(channel=peer))
                elif isinstance(peer, _raw.types.InputPeerChat):
                    full = await cli.invoke(_raw.functions.messages.GetFullChat(chat_id=peer.chat_id))
                else:
                    return
                call = getattr(getattr(full, "full_chat", None), "call", None)
                if call is None:
                    return
                _CALL_CACHE[cid] = call
            try:
                await cli.invoke(_raw.functions.phone.EditGroupCallParticipant(
                    call=call, participant=_raw.types.InputPeerSelf(), muted=bool(muted),
                ))
            except Exception as e1:
                if "invalid" in str(e1).lower() or "call" in str(e1).lower():
                    _CALL_CACHE.pop(cid, None)
        except Exception:
            _CALL_CACHE.pop(cid, None)

    await asyncio.gather(_ptg_call(), _raw_call(), return_exceptions=True)


async def speak_in_vc(engine, owner_uid, chat_id, audio_path, dur, yt_mgr=None):
    aid, ptg = _find_active_pair(engine, chat_id)
    if not (aid and ptg):
        return False, "vc_inactive"
    stream = _build_stream(audio_path)
    if stream is None:
        return False, "no_stream_cls"
    lock = _SPEAK_LOCKS.setdefault(aid, asyncio.Lock())
    async with lock:
        pl_map = getattr(engine, "playing", {})
        pz_map = getattr(engine, "is_paused", {})
        ig_map = getattr(engine, "ignore_end_until", None)
        was_playing = bool(pl_map.get(aid))
        was_paused = bool(pz_map.get(aid))
        cur_yt = (getattr(engine, "current_yt_track", None) or {}).get(aid) or (
            yt_mgr.get_current(int(owner_uid)) if yt_mgr is not None else None
        )
        cur_vdoc = (getattr(engine, "current_vdoc", None) or {}).get(aid)
        prev_src = _extract_resume_path(cur_yt, cur_vdoc) if was_playing else None
        try:
            pos = float(engine.get_position(aid) or 0.0) if was_playing else 0.0
        except Exception:
            pos = 0.0
        old_ig = float(ig_map.get(aid, 0.0) or 0.0) if isinstance(ig_map, dict) else 0.0
        now_fn = time.time if old_ig > 1_000_000_000 else time.monotonic
        try:
            if isinstance(ig_map, dict):
                ig_map[aid] = now_fn() + dur + 4.0
            if isinstance(pz_map, dict):
                pz_map[aid] = True
            await _set_vc_mic(engine, aid, ptg, chat_id, muted=False)
            await _inject_stream(ptg, chat_id, stream)
            await asyncio.sleep(dur + 0.15)
            return True, "ok"
        except Exception as e:
            print(f"[VOICE_AI] VC speak err: {type(e).__name__}: {e}")
            return False, str(e)[:80]
        finally:
            try:
                if was_playing and not was_paused:
                    resumed = False
                    if prev_src:
                        rs = _build_stream(prev_src, seek_sec=pos)
                        if rs is not None:
                            await _inject_stream(ptg, chat_id, rs)
                            resumed = True
                    if not resumed and cur_yt and callable(getattr(engine, "play_yt_track", None)):
                        await engine.play_yt_track(int(owner_uid), cur_yt, aid=aid)
                    if isinstance(pl_map, dict):
                        pl_map[aid] = True
                    if isinstance(pz_map, dict):
                        pz_map[aid] = False
                    if isinstance(ig_map, dict):
                        ig_map[aid] = now_fn() + 2.0
                else:
                    await _set_vc_mic(engine, aid, ptg, chat_id, muted=True)
                    if isinstance(pz_map, dict):
                        pz_map[aid] = was_paused
                    if isinstance(pl_map, dict) and not was_playing:
                        pl_map[aid] = False
                    if isinstance(ig_map, dict):
                        ig_map[aid] = old_ig
            except Exception as re_err:
                print(f"[VOICE_AI] resume/mute err: {re_err}")


async def _reply_cap_bg(bot, msg, cid, cap, parse_mode):
    kw = {"parse_mode": parse_mode} if parse_mode is not None else {}
    try:
        await msg.reply_text(cap, **kw)
    except Exception:
        try:
            await bot.send_message(cid, cap, **kw)
        except Exception:
            pass


async def handle_message(bot, db, engine, yt_mgr, msg, owner_id, parse_mode=None):
    global _ENGINE_REF
    if engine is not None:
        _ENGINE_REF = engine
    if not is_enabled() or msg is None or getattr(msg, "from_user", None) is None:
        return
    if getattr(msg.from_user, "is_bot", False):
        return
    txt = (getattr(msg, "text", None) or getattr(msg, "caption", None) or "").strip()
    if txt.startswith("/"):
        return
    voice = getattr(msg, "voice", None) or getattr(msg, "audio", None)
    is_voice = voice is not None
    if not is_voice and not txt:
        return

    cid = int(msg.chat.id)
    spk = _speaker_name(msg.from_user)
    in_conv = is_in_conv(cid, spk)
    is_rep = _is_reply_to_us(bot, msg)
    asst_name, names, _, _ = await _pick_live_assistant(
        db, owner_id, engine=engine, bot=bot, yt_mgr=yt_mgr, chat_id=cid,
    )
    if not names and not (is_rep or in_conv):
        return
    if not is_voice and not (is_rep or in_conv or match_wake_text(txt, names)):
        return

    now = time.monotonic()
    if now - _LAST_CHAT_HIT.get(cid, 0.0) < 0.8:
        return
    _LAST_CHAT_HIT[cid] = now

    hist = get_conv_history(cid, spk) if in_conv else []
    asst_name = asst_name or "Assistant"
    tmp_in, mp3_path = None, None
    try:
        if is_voice:
            dur_in = int(getattr(voice, "duration", 0) or 0)
            sz_in = int(getattr(voice, "file_size", 0) or 0)
            if dur_in > 25 or sz_in > 2 * 1024 * 1024:
                return
            tmp_in = await msg.download()
            if not tmp_in or not os.path.isfile(tmp_in):
                return
            with open(tmp_in, "rb") as f:
                raw_audio = f.read()
            mime = "audio/ogg" if getattr(msg, "voice", None) else (getattr(voice, "mime_type", None) or "audio/mpeg")
            res, err = await think_from_audio(
                asst_name, names or [asst_name], spk, raw_audio,
                mime_type=mime, is_reply=is_rep, in_conv=in_conv, history=hist,
            )
        else:
            res, err = await think_from_text(
                asst_name, spk, txt, in_conv=in_conv, history=hist, names=names or [asst_name],
            )
        if not res or not res.get("triggered") or not res.get("reply"):
            if err:
                print(f"[VOICE_AI] think err: {err}")
            return

        reply_txt = res["reply"]
        heard_txt = res.get("heard") or txt
        end_chat = bool(res.get("end_chat", False)) or (bool(txt) and bool(_SLEEP_RE.search(txt)))
        update_conv(cid, spk, heard_txt, reply_txt, end_chat=end_chat)
        emo = res.get("emotion", "calm")
        mp3_path, tts_err = await synthesize_speech(reply_txt, lang=res.get("lang", "hi"), emotion=emo)
        if not mp3_path:
            print(f"[VOICE_AI] tts err: {tts_err}")
            return
        tts_dur = probe_duration(mp3_path)
        print(f"[VOICE_AI] spk={spk!r} emo={emo} conv={'END' if end_chat else 'ON'}")
        cap = f"🔊 <b>{_html.escape(asst_name)}:</b> {_html.escape(reply_txt)}"
        spoke_vc = False
        if cid < 0 and engine is not None:
            spoke_vc, _ = await speak_in_vc(engine, owner_id, cid, mp3_path, tts_dur, yt_mgr=yt_mgr)
        if spoke_vc:
            asyncio.create_task(_reply_cap_bg(bot, msg, cid, cap, parse_mode))
        else:
            await _send_voice_fallback(bot, cid, mp3_path, cap, reply_id=msg.id)
    except Exception as e:
        print(f"[VOICE_AI] handle err: {type(e).__name__}: {e}")
    finally:
        _rm_file(tmp_in)
        _rm_file(mp3_path)


async def handle_voiceai_cmd(db, msg, owner_id, parse_mode=None):
    uid = int(getattr(getattr(msg, "from_user", None), "id", 0) or 0)
    is_allowed = uid == int(owner_id)
    if not is_allowed and hasattr(db, "is_allowed_cached"):
        try:
            is_allowed = bool(db.is_allowed_cached(uid))
        except Exception:
            pass
    if not is_allowed:
        return
    parts = (msg.text or "").split(None, 2)
    sub = parts[1].strip().lower() if len(parts) > 1 else "status"
    kw = {"parse_mode": parse_mode} if parse_mode is not None else {}
    cid = int(msg.chat.id) if getattr(msg, "chat", None) else None
    if sub in ("on", "enable", "1"):
        set_cfg(enabled=True)
        out = "✔ <b>Voice AI: ON</b> (Fast + Emotional + 120s chat mode)"
    elif sub in ("off", "disable", "0"):
        set_cfg(enabled=False)
        clear_conv()
        out = "✖ <b>Voice AI: OFF</b> — ab sab ignore hoga."
    elif sub in ("end", "sleep", "stop"):
        clear_conv(cid)
        out = "😴 <b>Active chat band</b> — ab dobara naam lene par uthega."
    elif sub in ("male", "boy", "m"):
        set_cfg(gender="male")
        out = "🎙 <b>Voice: MALE</b> (Madhur / Prabhat neural)"
    elif sub in ("female", "girl", "f"):
        set_cfg(gender="female")
        out = "🎙 <b>Voice: FEMALE</b> (Swara / Neerja neural)"
    elif sub in ("refresh", "reload", "sync"):
        _LIVE_NAME_CACHE.clear()
        _CALL_CACHE.clear()
        an, names, raw_full, src = await _pick_live_assistant(db, owner_id, chat_id=cid, force=True)
        out = f"🔄 <b>Live Name:</b> <code>{_html.escape(raw_full or 'Offline')}</code> | Match: <code>{_html.escape(', '.join(names) or '-')}</code> ({_html.escape(src)})"
    else:
        an, names, raw_full, src = await _pick_live_assistant(db, owner_id, chat_id=cid)
        gk = "OK" if _gemini_keys() else "MISSING"
        el = "ON" if (os.environ.get("ELEVENLABS_API_KEY") and os.environ.get("ELEVENLABS_VOICE_ID")) else "OFF (edge-tts)"
        my_nm = _speaker_name(msg.from_user)
        now = time.monotonic()
        act = sum(1 for v in _CONV_UNTIL.values() if v > now)
        out = (
            f"🎙 <b>Voice AI Status</b>\n"
            f"▸ State: <b>{'ON' if is_enabled() else 'OFF'}</b> | Active Chats: <b>{act}</b>\n"
            f"▸ Voice: <b>{get_gender().upper()}</b> | ElevenLabs: <b>{el}</b>\n"
            f"▸ Your Name: <code>{_html.escape(my_nm)}</code>\n"
            f"▸ Live Account: <code>{_html.escape(raw_full or 'Offline')}</code>\n"
            f"▸ Wake Match: <code>{_html.escape(', '.join(names) or 'Waiting')}</code>\n"
            f"▸ Gemini Key: <b>{gk}</b>\n\n"
            f"Commands: <code>/voiceai on|off|end|male|female|refresh</code>"
        )
    await msg.reply_text(out, **kw)
# === SARKAR FAST EMOTION CONV END ===
