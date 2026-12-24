import uuid
import base64
import hashlib
import time
from cryptography.fernet import Fernet
from motor.motor_asyncio import AsyncIOMotorClient
from config import MONGO_URL, FERNET_KEY, LOG_CHANNEL

_client = None
_db = None
_fernet = None

DEFAULT_CATEGORIES = ["Comedy", "Music", "Dialogue", "Other"]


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


async def get_settings():
    doc = await db().settings.find_one({"_id": "main"})
    defaults = {
        "_id": "main",
        "stay_mode": True,
        "one_tap": True,
        "interrupt": True,
        "auto_follow": True,
        "volume": 100,
        "active_group": None,
        "active_player": None,
        "log_channel": LOG_CHANNEL,
        "follow_interval": 10,
    }
    if not doc:
        await db().settings.insert_one(defaults)
        return defaults
    for k, v in defaults.items():
        if k not in doc:
            doc[k] = v
    return doc


async def update_settings(**kwargs):
    await db().settings.update_one({"_id": "main"}, {"$set": kwargs}, upsert=True)
    return await get_settings()


async def get_log_channel():
    s = await get_settings()
    return int(s.get("log_channel") or LOG_CHANNEL or 0)


async def add_account(label, role, session_str, user_id, username="", phone_hint="", is_default=False):
    aid = short_id()
    if role == "player" and is_default:
        await db().accounts.update_many({"role": "player"}, {"$set": {"is_default": False}})
    elif role == "player":
        existing = await db().accounts.count_documents({"role": "player"})
        if existing == 0:
            is_default = True
    doc = {
        "_id": aid,
        "label": label,
        "role": role,
        "session_enc": encrypt_str(session_str),
        "user_id": int(user_id),
        "username": username or "",
        "phone_hint": phone_hint or "",
        "is_default": bool(is_default),
        "created_at": int(time.time()),
    }
    await db().accounts.insert_one(doc)
    return doc


async def list_accounts(role=None):
    q = {"role": role} if role else {}
    return await db().accounts.find(q).sort("created_at", 1).to_list(length=50)


async def get_account(aid):
    return await db().accounts.find_one({"_id": aid})


async def get_default_player():
    s = await get_settings()
    if s.get("active_player"):
        doc = await get_account(s["active_player"])
        if doc and doc.get("role") == "player":
            return doc
    doc = await db().accounts.find_one({"role": "player", "is_default": True})
    if doc:
        return doc
    return await db().accounts.find_one({"role": "player"})


async def get_tracker():
    return await db().accounts.find_one({"role": "tracker"}, sort=[("created_at", -1)])


async def set_default_player(aid):
    await db().accounts.update_many({"role": "player"}, {"$set": {"is_default": False}})
    await db().accounts.update_one({"_id": aid, "role": "player"}, {"$set": {"is_default": True}})
    await update_settings(active_player=aid)


async def delete_account(aid):
    await db().accounts.delete_one({"_id": aid})


async def list_categories():
    docs = await db().categories.find().sort("created_at", 1).to_list(length=50)
    names = list(DEFAULT_CATEGORIES)
    for d in docs:
        if d["name"] not in names:
            names.append(d["name"])
    return names


async def add_category(name):
    name = name.strip()[:20]
    if not name:
        return None
    exists = await db().categories.find_one({"name": name})
    if not exists and name not in DEFAULT_CATEGORIES:
        await db().categories.insert_one({"_id": short_id(), "name": name, "created_at": int(time.time())})
    return name


async def add_voice(name, category, log_msg_id, file_id, ext="ogg"):
    vid = short_id()
    doc = {
        "_id": vid,
        "name": name.strip()[:30],
        "category": category,
        "log_msg_id": int(log_msg_id),
        "file_id": file_id,
        "ext": ext,
        "created_at": int(time.time()),
    }
    await db().voices.insert_one(doc)
    return doc


async def list_voices(category="All"):
    q = {} if category == "All" else {"category": category}
    return await db().voices.find(q).sort("created_at", -1).to_list(length=500)


async def get_voice(vid):
    return await db().voices.find_one({"_id": vid})


async def rename_voice(vid, new_name):
    await db().voices.update_one({"_id": vid}, {"$set": {"name": new_name.strip()[:30]}})


async def delete_voice(vid):
    await db().voices.delete_one({"_id": vid})


async def add_group(chat_id, title, invite_link=""):
    chat_id = int(chat_id)
    doc = {
        "_id": str(chat_id),
        "chat_id": chat_id,
        "title": title[:40],
        "invite_link": invite_link or "",
        "created_at": int(time.time()),
    }
    await db().groups.update_one({"_id": str(chat_id)}, {"$set": doc}, upsert=True)
    return doc


async def list_groups():
    return await db().groups.find().sort("created_at", -1).to_list(length=100)


async def get_group(chat_id):
    return await db().groups.find_one({"_id": str(int(chat_id))})


async def delete_group(chat_id):
    await db().groups.delete_one({"_id": str(int(chat_id))})
