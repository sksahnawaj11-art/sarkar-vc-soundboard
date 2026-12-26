import contextlib, contextvars, json, os, sys

_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".vc_stay_state.json")
_STAY, _ALIAS = {}, {}
_IN_AF = contextvars.ContextVar("_SARKAR_IN_AF", default=False)
_MANUAL = contextvars.ContextVar("_SARKAR_MANUAL_LEAVE", default=False)
_AUTO_KEYS = (
    "auto_follow", "autofollow", "follow_loop", "follow_tick",
    "check_follow", "raw_update", "group_call", "vc_watch", "sync_vc",
)

try:
    if os.path.isfile(_FILE):
        with open(_FILE, "r", encoding="utf-8") as _f:
            _data = json.load(_f)
        if isinstance(_data, dict):
            _STAY.update({int(k): bool(v) for k, v in _data.items()})
except Exception:
    pass

def _save():
    try:
        with open(_FILE, "w", encoding="utf-8") as f:
            json.dump({str(k): bool(v) for k, v in _STAY.items()}, f)
    except Exception:
        pass

def register_alias(key, owner_uid):
    if key is None or owner_uid is None:
        return
    try:
        _ALIAS[str(key).strip()] = int(owner_uid)
    except Exception:
        pass

def resolve_uid(val):
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip()
    if s in _ALIAS:
        return _ALIAS[s]
    try:
        n = int(s)
        return n if n > 0 else None
    except Exception:
        return None

def set_stay(uid, val):
    _STAY[int(uid)] = bool(val)
    _save()

def is_stay(uid=None, allow_single_fallback=False):
    u = resolve_uid(uid) if uid is not None else None
    if u is not None and u in _STAY:
        return bool(_STAY[u])
    if allow_single_fallback and len(_STAY) == 1:
        return bool(next(iter(_STAY.values())))
    return False

@contextlib.contextmanager
def auto_follow_ctx():
    tok = _IN_AF.set(True)
    try:
        yield
    finally:
        _IN_AF.reset(tok)

@contextlib.contextmanager
def manual_leave_ctx():
    tok = _MANUAL.set(True)
    try:
        yield
    finally:
        _MANUAL.reset(tok)

def in_auto_follow():
    return bool(_IN_AF.get())

def is_manual_leave():
    return bool(_MANUAL.get())

def is_auto_caller():
    try:
        f = sys._getframe(1)
        for _ in range(35):
            if f is None:
                break
            if any(k in str(f.f_code.co_name or "").lower() for k in _AUTO_KEYS):
                return True
            f = f.f_back
    except Exception:
        pass
    return False
