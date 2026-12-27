"""Apple Account per phone.

config.env holds the default account. A phone listed in accounts/<udid>.env
signs with its own account instead. refresh.sh sources the same file and
exports SIDELOADER_DEVICE, so its helper commands resolve the same account.
"""
import hashlib
import os
import re
import shlex

from . import config

KEYS = ("APPLE_ID", "APPLE_PASSWORD")
UDID = re.compile(r"[0-9A-Fa-f-]{20,64}")


def account_key(email):
    email = str(email or "").strip().casefold()
    return hashlib.sha256(email.encode("utf-8")).hexdigest() if email else ""


def _file(udid):
    if not UDID.fullmatch(str(udid)):
        raise ValueError("that doesn't look like a device ID")
    return config.DATA / "accounts" / f"{udid}.env"


def own(udid):
    """This phone's own credentials, or None when it uses the default account."""
    try:
        words = shlex.split(_file(udid).read_text())
    except (OSError, ValueError):
        return None
    values = dict(word.split("=", 1) for word in words if "=" in word)
    creds = {key: values.get(key, "") for key in KEYS}
    return creds if all(creds.values()) else None


def credentials(udid=None):
    cfg = (own(udid) if udid else None) or config.read()
    return {key: cfg.get(key, "") for key in KEYS}


def current():
    """Credentials of the phone refresh.sh is signing for, else the default."""
    return credentials(os.environ.get("SIDELOADER_DEVICE"))


def all_own():
    folder = config.DATA / "accounts"
    found = {f.stem: own(f.stem) for f in sorted(folder.glob("*.env"))} if folder.is_dir() else {}
    return {udid: creds for udid, creds in found.items() if creds}


def every():
    return [credentials(), *all_own().values()]


def passwords():
    """Every saved password, longest first, for redaction."""
    return sorted({c["APPLE_PASSWORD"] for c in every() if c["APPLE_PASSWORD"]}, key=len, reverse=True)


def save(udid, email, password):
    path = _file(udid)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"APPLE_ID={shlex.quote(email)}\nAPPLE_PASSWORD={shlex.quote(password)}\n")
    os.replace(tmp, path)
    config.update({})  # refresh.sh needs config.env even without a default account


def remove(udid):
    _file(udid).unlink(missing_ok=True)
