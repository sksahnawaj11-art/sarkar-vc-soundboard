import os
from dotenv import load_dotenv

load_dotenv()

API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "8056191996"))
MONGO_URL = os.getenv("MONGO_URL", "")
FERNET_KEY = os.getenv("FERNET_KEY", "")
LOG_CHANNEL = int(os.getenv("LOG_CHANNEL", "0"))

CACHE_DIR = "cache"
SILENCE_FILE = os.path.join(CACHE_DIR, "silence.mp3")
os.makedirs(CACHE_DIR, exist_ok=True)


def validate_config():
    missing = []
    if not API_ID:
        missing.append("API_ID")
    if not API_HASH:
        missing.append("API_HASH")
    if not BOT_TOKEN:
        missing.append("BOT_TOKEN")
    if not OWNER_ID:
        missing.append("OWNER_ID")
    if not MONGO_URL:
        missing.append("MONGO_URL")
    if not FERNET_KEY:
        missing.append("FERNET_KEY")
    if missing:
        raise RuntimeError(f"Missing env vars: {', '.join(missing)}")
