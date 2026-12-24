import base64
import hashlib
import time
import uuid
from cryptography.fernet import Fernet
from motor.motor_asyncio import AsyncIOMotorClient
from config import MONGO_URL, FERNET_KEY, LOG_CHANNEL, OWNER_ID

_client = None
_db = None
_fernet = None
_allowed_cache = {int(OWNER_ID)}


def db():
    global _client, _db
    if _db is None:
        _client = AsyncIOMotorClient(MONGO_URL)
        _db = _client["sarkar_vc_soundboard"]
    return _db


def _get_fernet():
    global _fernet
    if _fernet is None:
        raw = FERNET_KEY.strip().encode()
        try:
            _fernet = Fernet(raw)
        except Exception:
            _fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw).digest()))
    return _fernet


def short_id():
    return uuid.uuid4().hex[:8]


def encrypt_str(val: str) -> str:
    return _get_fernet().encrypt(val.encode()).decode()


def decrypt_str(val: str) -> str:
    return _get_fernet().decrypt(val.encode()).decode()


def is_allowed_cached(uid: int) -> bool:
    return int(uid) in _allowed_cache


async def load_admins_cache():
    _allowed_cache.clear()
    _allowed_cache.add(int(OWNER_ID))
    docs = await db().admins.find().to_list(length=500)
    for d in docs:
        try:
            _allowed_cache.add(int(d["user_id"]))
        except Exception:
            pass


async def add_admin(user_id: int, name: str = "", username: str = ""):
    uid = int(user_id)
    doc = {
        "_id": str(uid),
        "user_id": uid,
        "name": (name or str(uid))[:40],
        "username": (username or "").lstrip("@")[:40],
        "added_at": int(time.time()),
    }
    await db().admins.update_one({"_id": str(uid)}, {"$set": doc}, upsert=True)
    _allowed_cache.add(uid)
    return doc


async def remove_admin(user_id: int):
    uid = int(user_id)
    if uid == int(OWNER_ID):
        return False
    await db().admins.delete_one({"_id": str(uid)})
    _allowed_cache.discard(uid)
    return True


async def list_admins():
    return await db().admins.find().sort("added_at", 1).to_list(length=500)


async def migrate_legacy_to_owner():
    oid = int(OWNER_ID)
    await db().accounts.update_many({"owner_id": {"$exists": False}}, {"$set": {"owner_id": oid}})
    await db().voices.update_many({"owner_id": {"$exists": False}}, {"$set": {"owner_id": oid}})

    old_groups = await db().groups.find({"owner_id": {"$exists": False}}).to_list(length=500)
    for g in old_groups:
        cid = int(g["chat_id"])
        new_id = f"{oid}:{cid}"
        exists = await db().groups.find_one({"_id": new_id})
        if not exists:
            await db().groups.insert_one({
                "_id": new_id,
                "owner_id": oid,
                "chat_id": cid,
                "title": g.get("title", str(cid)),
                "invite_link": g.get("invite_link", ""),
                "created_at": g.get("created_at", int(time.time())),
            })
        await db().groups.delete_one({"_id": g["_id"]})

    old_set = await db().settings.find_one({"_id": "main"})
    new_set = await db().settings.find_one({"_id": f"u_{oid}"})
    if old_set and not new_set:
        migrated = dict(old_set)
        migrated["_id"] = f"u_{oid}"
        migrated["owner_id"] = oid
        if not migrated.get("log_channel") and LOG_CHANNEL:
            migrated["log_channel"] = int(LOG_CHANNEL)
        await db().settings.insert_one(migrated)


async def get_settings(owner_id: int):
    uid = int(owner_id)
    sid = f"u_{uid}"
    doc = await db().settings.find_one({"_id": sid})
    defaults = {
        "_id": sid,
        "owner_id": uid,
        "auto_follow": True,
        "active_group": None,
        "active_player": None,
        "log_channel": int(LOG_CHANNEL) if uid == int(OWNER_ID) else 0,
        "follow_interval": 6,
    }
    if not doc:
        await db().settings.insert_one(defaults)
        return defaults
    for k, v in defaults.items():
        if k not in doc:
            doc[k] = v
    return doc


async def update_settings(owner_id: int, **kwargs):
    uid = int(owner_id)
    kwargs["owner_id"] = uid
    await db().settings.update_one({"_id": f"u_{uid}"}, {"$set": kwargs}, upsert=True)
    return await get_settings(uid)


async def get_storage_log_channel(owner_id: int):
    s = await get_settings(owner_id)
    return int(s.get("log_channel") or LOG_CHANNEL or 0)


async def get_log_channel_label(owner_id: int):
    uid = int(owner_id)
    s = await get_settings(uid)
    custom = int(s.get("log_channel") or 0)
    if uid == int(OWNER_ID):
        val = custom or int(LOG_CHANNEL or 0)
        return f"`{val}`" if val else "`Not Set`"
    if custom:
        return f"`{custom}`"
    return "`Default (Private)`" if LOG_CHANNEL else "`Not Set`"


async def add_account(owner_id: int, label, role, session_str, user_id, username="", is_default=False):
    uid = int(owner_id)
    aid = short_id()
    if role == "player" and is_default:
        await db().accounts.update_many({"owner_id": uid, "role": "player"}, {"$set": {"is_default": False}})
    elif role == "player":
        existing = await db().accounts.count_documents({"owner_id": uid, "role": "player"})
        if existing == 0:
            is_default = True
    doc = {
        "_id": aid,
        "owner_id": uid,
        "label": (label or "Account")[:30],
        "role": role,
        "session_enc": encrypt_str(session_str),
        "user_id": int(user_id),
        "username": username or "",
        "is_default": bool(is_default),
        "created_at": int(time.time()),
    }
    await db().accounts.insert_one(doc)
    return doc


async def list_accounts(owner_id=None, role=None):
    q = {}
    if owner_id is not None:
        q["owner_id"] = int(owner_id)
    if role:
        q["role"] = role
    return await db().accounts.find(q).sort("created_at", 1).to_list(length=200)


async def get_account(owner_id: int, aid: str):
    return await db().accounts.find_one({"_id": aid, "owner_id": int(owner_id)})


async def get_default_player(owner_id: int):
    uid = int(owner_id)
    s = await get_settings(uid)
    if s.get("active_player"):
        doc = await get_account(uid, s["active_player"])
        if doc and doc.get("role") == "player":
            return doc
    doc = await db().accounts.find_one({"owner_id": uid, "role": "player", "is_default": True})
    if doc:
        return doc
    return await db().accounts.find_one({"owner_id": uid, "role": "player"})


async def get_tracker(owner_id: int):
    return await db().accounts.find_one(
        {"owner_id": int(owner_id), "role": "tracker"},
        sort=[("created_at", -1)],
    )


async def set_default_player(owner_id: int, aid: str):
    uid = int(owner_id)
    await db().accounts.update_many({"owner_id": uid, "role": "player"}, {"$set": {"is_default": False}})
    await db().accounts.update_one({"_id": aid, "owner_id": uid, "role": "player"}, {"$set": {"is_default": True}})
    await update_settings(uid, active_player=aid)


async def delete_account(owner_id: int, aid: str):
    await db().accounts.delete_one({"_id": aid, "owner_id": int(owner_id)})


async def add_voice(owner_id: int, name, log_msg_id, file_id, ext="ogg", stored_chat_id=0):
    uid = int(owner_id)
    vid = short_id()
    doc = {
        "_id": vid,
        "owner_id": uid,
        "name": name.strip()[:30],
        "log_msg_id": int(log_msg_id),
        "stored_chat_id": int(stored_chat_id),
        "file_id": file_id,
        "ext": ext,
        "created_at": int(time.time()),
    }
    await db().voices.insert_one(doc)
    return doc


async def list_voices(owner_id: int):
    return await db().voices.find({"owner_id": int(owner_id)}).sort("created_at", -1).to_list(length=500)


async def get_voice(owner_id: int, vid: str):
    return await db().voices.find_one({"_id": vid, "owner_id": int(owner_id)})


async def delete_voice(owner_id: int, vid: str):
    await db().voices.delete_one({"_id": vid, "owner_id": int(owner_id)})


async def add_group(owner_id: int, chat_id, title, invite_link=""):
    uid = int(owner_id)
    cid = int(chat_id)
    gid = f"{uid}:{cid}"
    doc = {
        "_id": gid,
        "owner_id": uid,
        "chat_id": cid,
        "title": (title or str(cid))[:40],
        "invite_link": invite_link or "",
        "created_at": int(time.time()),
    }
    await db().groups.update_one({"_id": gid}, {"$set": doc}, upsert=True)
    return doc


async def list_groups(owner_id: int):
    return await db().groups.find({"owner_id": int(owner_id)}).sort("created_at", -1).to_list(length=100)


async def get_group(owner_id: int, chat_id):
    return await db().groups.find_one({"_id": f"{int(owner_id)}:{int(chat_id)}"})


async def delete_group(owner_id: int, chat_id):
    await db().groups.delete_one({"_id": f"{int(owner_id)}:{int(chat_id)}"})
