import os
import secrets
from pathlib import Path


def env(name: str, default: str = "") -> str:
    """MEVIN_<name>, falling back to the older MIRAGE_<name>."""
    return os.environ.get("MEVIN_" + name) or os.environ.get("MIRAGE_" + name) or default


DATA = Path(env("DATA", "./data")).expanduser().resolve()
ADMIN_PASSWORD = env("ADMIN_PASSWORD")
PUBLIC_URL = env("PUBLIC_URL", "http://127.0.0.1:8030").rstrip("/")
SECRET = env("SECRET") or secrets.token_hex(32)
CLASSIC_URL = env("CLASSIC_URL").rstrip("/")  # the classic panel, shown as a link in the new one; empty: no link
SHELL_TIMEOUT = int(env("SHELL_TIMEOUT", "300"))
