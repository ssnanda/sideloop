#!/usr/bin/env python3
"""Let each phone sign with its own Apple Account (phone_accounts.py).

Phones without one keep using the default account from config.env. Each account
gets its own AltServer home, so Apple sees a separate Mac identity per account.
Idempotent; runs last. Validates every anchor before writing anything.
"""
from pathlib import Path
import sys

if len(sys.argv) != 3:
    sys.exit("Usage: patch-phone-accounts.py <sideloop-checkout> <overlay-dir>")
root, overlay = Path(sys.argv[1]), Path(sys.argv[2])
pages = {}


def replace(name, before, after, label):
    path = root / name
    source = pages.get(path) or path.read_text()
    if after not in source:
        if source.count(before) != 1:
            sys.exit(f"Phone account patch {label}: expected 1 anchor, found {source.count(before)}")
        source = source.replace(before, after, 1)
    pages[path] = source


shell = "scripts/refresh.sh"
replace(shell, ': "${APPLE_ID:?}" "${APPLE_PASSWORD:?}"\n',
        '# The Apple Account is resolved per phone below.\n', "account check")
replace(shell, 'IPA_PATH="$APP_DIR/app.ipa"\n', '''# SideLoader per-phone Apple Account: retry_guard and account resolve it from SIDELOADER_DEVICE.
export SIDELOADER_DEVICE="$DEVICE"
DEFAULT_APPLE_ID="${APPLE_ID:-}"
[[ -r "$DATA_DIR/accounts/$DEVICE.env" ]] && { set -a; . "$DATA_DIR/accounts/$DEVICE.env"; set +a; }
APPLE_ID="${APPLE_ID:-}"; APPLE_PASSWORD="${APPLE_PASSWORD:-}"
if (( ! RECHECK )) && [[ -z "$APPLE_ID" || -z "$APPLE_PASSWORD" ]]; then
  echo "no Apple Account saved for $DEVICE_NAME"; exit 78
fi
account_id() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | sha256sum | cut -c1-16; }
ALTSERVER_HOME="$DATA_DIR/.altserver"
if [[ "$(account_id "$APPLE_ID")" != "$(account_id "$DEFAULT_APPLE_ID")" ]]; then
  ALTSERVER_HOME="$DATA_DIR/.altserver/accounts/$(account_id "$APPLE_ID")"
fi
IPA_PATH="$APP_DIR/app.ipa"
''', "account of this phone")
replace(shell, 'export HOME="$DATA_DIR/.altserver"\n', 'export HOME="$ALTSERVER_HOME"\n', "AltServer home")

jobs = "sideloop/jobs.py"
replace(jobs, "from . import config\n", "from . import config\nfrom . import phone_accounts\n", "jobs import")
# Keeps the default account's masking below it: patch-apple-2fa-safety.py looks for that code.
replace(jobs, "def redact(lines):\n", '''def mask(text, passwords):
    for password in passwords:
        text = text.replace(password, MASK)
    return text


def redact(lines):
    passwords = phone_accounts.passwords()
    lines = [mask(ln, passwords) for ln in lines]
''', "redact saved log")
replace(jobs, '        self.secret = config.read()["APPLE_PASSWORD"]\n',
        '        self.passwords = phone_accounts.passwords()\n', "job passwords")
replace(jobs, '''        if self.secret:
            text = text.replace(self.secret, MASK)
''', '        text = mask(text, self.passwords)\n', "redact live output")

replace("sideloop/server.py", "        store.remove_device(udid)\n",
        "        store.remove_device(udid)\n"
        "        from . import phone_accounts\n"
        "        phone_accounts.remove(udid)\n", "forget a removed phone's account")

anchor = '''    ${c.apple_id ? `<div class="step-account-remove">'''
replace("sideloop/index.html", anchor, "    ${slPhoneAccounts()}\n" + anchor, "Step 2 list")

for path, source in pages.items():
    path.write_text(source)
(root / "sideloop" / "phone_accounts.py").write_bytes((overlay / "phone_accounts.py").read_bytes())
print("Each phone can use its own Apple Account; others use the default.")
