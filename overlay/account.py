"""SideLoader Apple Account lifecycle and evidence-based verification state.

Saving credentials is never treated as successful Apple authentication.
A successful on-device app install is the only current verification signal.
"""
import json
import os
import shutil
import sys
import time

from . import config, phone_accounts
from .phone_accounts import account_key as _account_key


def verified_file():
    return config.STATE / "sideloader-apple-verification.json"


def _clear_cache():
    """Prevent a previous account's signing identity being reused."""
    if phone_accounts.all_own():
        return  # Shared folder, one certificate file per team: other phones still need theirs.
    cache = config.DATA / "AltServerData"
    if cache.is_symlink() or (cache.exists() and not cache.is_dir()):
        raise RuntimeError("Unexpected signing-cache path; account was not changed")
    if cache.is_dir():
        try:
            shutil.rmtree(cache)
        except OSError as exc:
            raise RuntimeError("Could not clear old signing cache; account was not changed") from exc


def _verified():
    """{account key: time of its last verified install}"""
    try:
        record = json.loads(verified_file().read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(record, dict):
        return {}
    if "account" in record:  # written before accounts were per phone
        return {record["account"]: record.get("verified_at")}
    return record


def _write_verified(record):
    if not record:
        verified_file().unlink(missing_ok=True)
        return
    verified_file().parent.mkdir(parents=True, exist_ok=True)
    tmp = verified_file().with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(record, f)
        os.replace(tmp, verified_file())
    finally:
        tmp.unlink(missing_ok=True)


def _invalidate(email):
    record = _verified()
    record.pop(_account_key(email), None)
    _write_verified(record)


def verification():
    """The default account's state, plus each phone that has its own account."""
    from . import retry_guard
    phones = {}
    for udid, creds in phone_accounts.all_own().items():
        backoff = retry_guard.cooldown(udid)
        phones[udid] = {"apple_id": creds["APPLE_ID"], "state": _state(creds)["state"],
                        "cooldown_until": backoff["until"] if backoff["remaining"] else 0}
    return {**_state(phone_accounts.credentials()), "phones": phones}


def _state(cfg):
    if not cfg.get("APPLE_ID") or not cfg.get("APPLE_PASSWORD"):
        return {"state": "missing", "message": "Enter an Apple Account and password."}
    from . import retry_guard
    blocked = retry_guard.status()
    if blocked.get("reason") == "account_changed":
        # A newly selected account was NOT tested just because another account
        # was blocked. Show the paused guard without falsely claiming sign-in failed.
        return {"state": "paused", "code": blocked.get("code", "previous_account_attempt"),
                "message": blocked.get("message", "A previous account attempt is paused."),
                "action": blocked.get("action", "Explicitly resume before a new installation.")}
    if blocked.get("code") == "attempt_in_progress":
        return {"state": "signing", "message": blocked.get("message", "One signing attempt is underway.")}
    if blocked.get("blocked"):
        return {"state": "failed", "code": blocked.get("code", "unknown"),
                "message": blocked.get("message", "Apple signing failed."),
                "action": blocked.get("action", "Review Activity before retrying.")}
    verified_at = _verified().get(_account_key(cfg["APPLE_ID"]))
    if verified_at:
        return {"state": "verified", "verified_at": verified_at,
                "message": "Verified by a successful sign and confirmed app installation."}
    return {"state": "unverified",
            "message": "Credentials saved but Apple has not authenticated this account through SideLoader."}


def is_verified(udid=None):
    return _state(phone_accounts.credentials(udid))["state"] == "verified"


def mark_verified():
    key = _account_key(phone_accounts.current()["APPLE_ID"])
    if key:
        _write_verified({**_verified(), key: int(time.time())})


def save_phone_account(app, data):
    """Give one phone its own Apple Account, or return it to the default."""
    udid = app.device(data)
    old = phone_accounts.own(udid)
    if data.get("use_default"):
        app.idle()
        phone_accounts.remove(udid)
        return {"ok": True, "message": "This phone uses the default Apple Account."}
    email = _email(data)
    password = str(data.get("password") or "")
    same = bool(old) and email.casefold() == old["APPLE_ID"].casefold()
    if not password and not same:
        raise ValueError("Enter this account's password.")
    app.idle()
    if password and not (same and password == old["APPLE_PASSWORD"]):
        # The first automatic renewal waits for one successful manual install.
        phone_accounts.save(udid, email, password)
        _invalidate(email)
    return {"ok": True, "message": "Saved; Apple sign-in not yet verified."}


def _email(data):
    email = str(data.get("apple_id", "")).strip()
    if "@" not in email or len(email) > 254 or any(c.isspace() for c in email):
        raise ValueError("Enter the Apple Account email address.")
    return email


def save_account(app, data):
    if data.get("device"):
        return save_phone_account(app, data)
    email = _email(data)
    cfg = config.read()
    new_password = str(data.get("password") or "")
    changed_email = email.casefold() != cfg["APPLE_ID"].strip().casefold()
    if not new_password and (changed_email or not cfg["APPLE_PASSWORD"]):
        raise ValueError("Enter the new account's password; the old account password cannot be reused.")
    changed_password = bool(new_password and new_password != cfg["APPLE_PASSWORD"])
    changed = changed_email or changed_password
    app.idle()
    if changed_email:
        # Keep it for a password change: without the cached certificate
        # AltServer revokes the old one and every app must be re-signed.
        _clear_cache()
    if changed:
        _invalidate(cfg["APPLE_ID"])
        _invalidate(email)
    values = {"APPLE_ID": email}
    if new_password:
        values["APPLE_PASSWORD"] = new_password
    if changed:
        # Prevent scheduled Apple requests until the first deliberate installation succeeds.
        values["AUTO_CHECK"] = "0"
    config.update(values)
    return {"ok": True, "verification": verification(),
            "message": "Saved; Apple sign-in not yet verified. Automatic renewal paused." if changed
                       else "Account settings retained."}


def forget_account(app):
    app.idle()
    _clear_cache()
    _invalidate(phone_accounts.credentials()["APPLE_ID"])
    values = {"APPLE_ID": "", "APPLE_PASSWORD": ""}
    if not phone_accounts.all_own():
        values["AUTO_CHECK"] = "0"
    config.update(values)
    return {"ok": True}


def _cli():
    if sys.argv[1:] == ["verified"]:
        mark_verified()
        return 0
    raise SystemExit("Usage: python3 -m sideloop.account verified")


if __name__ == "__main__":
    sys.exit(_cli())
