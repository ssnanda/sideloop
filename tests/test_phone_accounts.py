"""Each phone can sign with its own Apple Account; the rest use the default."""
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "overlay"
PKG = "sideloader_phone_accounts_test"
pkg = types.ModuleType(PKG)
pkg.__path__ = [str(OVERLAY)]
config = types.ModuleType(PKG + ".config")
config.STATE = config.DATA = config.APPS = Path("/nonexistent")
stubs = {"config": config}
for name, attrs in {"store": {}, "remote_altkeeper": {"enabled": lambda: False}, "jobs": {"run_capture": None},
                    "log": {"log": lambda *a: None}, "sources": {"Sources": None}}.items():
    stubs[name] = types.ModuleType(f"{PKG}.{name}")
    vars(stubs[name]).update(attrs)
sys.modules[PKG] = pkg
for name, module in stubs.items():
    sys.modules[f"{PKG}.{name}"] = module
    setattr(pkg, name, module)


def load(name, file=None):
    spec = importlib.util.spec_from_file_location(f"{PKG}.{name}", OVERLAY / (file or name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    setattr(pkg, name, module)
    spec.loader.exec_module(module)
    return module


phones = load("phone_accounts")
guard = load("retry_guard")
account = load("account")
watcher = load("watcher", "auto_resign_watcher.py")
A, B = "00008160-AAAAAAAAAAAAAAAA", "00008160-BBBBBBBBBBBBBBBB"
REJECTED = "Your account information was entered incorrectly. (-20970)"


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        config.DATA = Path(temp.name)
        config.STATE, config.APPS = config.DATA / "state", config.DATA / "apps"
        guard.FILE = config.STATE / "block.json"
        guard.LOCK = config.STATE / ".lock"
        self.cfg = {"APPLE_ID": "main@example.com", "APPLE_PASSWORD": "main-pw", "AUTO_CHECK": "1", "UPDATE_MINUTES": "360"}
        config.read = lambda: dict(self.cfg)
        config.update = self.cfg.update
        self.app = types.SimpleNamespace(idle=lambda: None, device=lambda data: data["device"])

    def signing(self, udid):
        return mock.patch.dict(os.environ, {"SIDELOADER_DEVICE": udid})

    def use_own(self, udid=B, email="second@example.com", password="it's $ecret `x`"):
        return account.save_account(self.app, {"device": udid, "apple_id": email, "password": password})


class AccountTests(Base):
    def test_phone_overrides_default_and_can_return_to_it(self):
        self.use_own()
        self.assertEqual(phones.credentials(A)["APPLE_ID"], "main@example.com")
        self.assertEqual(phones.credentials(B), {"APPLE_ID": "second@example.com", "APPLE_PASSWORD": "it's $ecret `x`"})
        file = config.DATA / "accounts" / f"{B}.env"
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        self.assertEqual(self.cfg["APPLE_ID"], "main@example.com")
        self.assertEqual(self.cfg["AUTO_CHECK"], "1")
        account.save_account(self.app, {"device": B, "use_default": True})
        self.assertFalse(file.exists())
        self.assertEqual(phones.credentials(B)["APPLE_ID"], "main@example.com")

    def test_new_account_needs_a_password_and_edit_may_keep_it(self):
        with self.assertRaises(ValueError):
            self.use_own(password="")
        self.use_own()
        self.use_own(password="")
        with self.assertRaises(ValueError):
            self.use_own(email="third@example.com", password="")
        with self.assertRaises(ValueError):
            phones.save("../../config", "x@example.com", "x")

    def test_state_lists_phones_without_passwords(self):
        self.use_own()
        state = account.verification()
        self.assertEqual(state["phones"][B], {"apple_id": "second@example.com", "state": "unverified", "cooldown_until": 0})
        self.assertNotIn("ecret", json.dumps(state))

    def test_verification_is_separate_and_reads_the_old_format(self):
        config.STATE.mkdir()
        account.verified_file().write_text(json.dumps(
            {"account": phones.account_key("main@example.com"), "verified_at": 5}))
        self.use_own()
        self.assertTrue(account.is_verified(A))
        self.assertFalse(account.is_verified(B))
        with self.signing(B):
            account.mark_verified()
        self.assertTrue(account.is_verified(A))
        self.assertTrue(account.is_verified(B))

    def test_changing_the_default_keeps_certificates_other_phones_use(self):
        cache = config.DATA / "AltServerData"
        cache.mkdir()
        self.use_own()
        account.save_account(self.app, {"apple_id": "new@example.com", "password": "x"})
        self.assertTrue(cache.exists())

    def test_passwords_for_redaction_cover_every_account(self):
        self.use_own()
        self.assertEqual(set(phones.passwords()), {"main-pw", "it's $ecret `x`"})


class CooldownTests(Base):
    def test_one_account_never_pauses_another(self):
        self.use_own()
        with self.signing(B):
            self.assertEqual(guard.failed(REJECTED, 1, guard.begin())["cooldown"], 1800)
        self.assertGreater(guard.cooldown(B)["remaining"], 0)
        self.assertEqual(guard.cooldown(A)["remaining"], 0)
        with self.signing(A):
            guard.succeeded(guard.begin())
        self.assertGreater(guard.cooldown(B)["remaining"], 0)

    def test_server_releases_a_2fa_timeout_of_any_phone(self):
        self.use_own()
        with self.signing(B):
            guard.begin()
        self.assertEqual(guard.cancelled_2fa_timeout()["code"], "2fa_timeout")


class WatcherTests(Base):
    def run_once(self, targets, fail=()):
        """One pass of the watcher loop; returns the phones it signed for."""
        ran = []

        def capture(job, argv, timeout=None):
            ran.append(argv[argv.index("--device") + 1])
            job.rc = 9 if ran[-1] in fail else 0
        self.job = types.SimpleNamespace(rc=None, lines=[], ended=None, say=lambda line: None)
        jobs = types.SimpleNamespace(claim_auto=lambda: self.job, auto=None)
        health = types.SimpleNamespace(lock=__import__("threading").Lock(), here=[A, B], scan=lambda: None)
        w = self.watcher = watcher.Watcher(jobs, health)
        w.next_run, w.next_update = 0, float("inf")
        w.due_targets = lambda devices=None: targets
        stubs["store"].device_ids = lambda: [A, B]
        stubs["store"].app_ids = lambda: ["app"]
        ticks = iter([None])

        def sleep(_):
            if next(ticks, StopIteration) is StopIteration:
                raise KeyboardInterrupt
        with mock.patch.object(watcher, "run_capture", capture), mock.patch.object(watcher.time, "sleep", sleep):
            with self.assertRaises(KeyboardInterrupt):
                w.loop()
        return ran

    def verify(self, *udids):
        for udid in udids:
            with self.signing(udid):
                account.mark_verified()

    def test_unverified_phone_is_held_while_the_other_renews(self):
        self.use_own()
        self.verify(A)
        self.assertEqual(self.run_once([(1, "x", B), (2, "x", A)]), [A])

    def test_failure_stops_only_that_account(self):
        self.use_own()
        self.verify(A, B)
        self.assertEqual(self.run_once([(1, "x", B), (2, "y", B), (3, "x", A)], fail=[B]), [B, A])
        self.assertEqual(self.job.rc, 9)

    def test_shared_account_stops_after_one_failure(self):
        self.verify(A)
        self.assertEqual(self.run_once([(1, "x", B), (2, "x", A)], fail=[B]), [B])

    def test_all_held_pauses(self):
        self.assertEqual(self.run_once([(1, "x", A)]), [])
        self.assertIn("successful manual install", self.watcher.status["paused"])


class PatchTests(unittest.TestCase):
    FILES = {
        "scripts/refresh.sh": '''set -euo pipefail
set -a; . "$DATA_DIR/config.env"; set +a
: "${APPLE_ID:?}" "${APPLE_PASSWORD:?}"
RECHECK=0; DEVICE="$1"; DEVICE_NAME="$1"; APP_DIR=/app
IPA_PATH="$APP_DIR/app.ipa"
export HOME="$DATA_DIR/.altserver"
printf '%s|%s|%s|%s' "$APPLE_ID" "$APPLE_PASSWORD" "${HOME#$DATA_DIR/}" "$SIDELOADER_DEVICE"
''',
        "sideloop/jobs.py": '''from . import config
def redact(lines):
    secret = config.read()["APPLE_PASSWORD"]
    return [OTP_ECHO.sub(MASK, ln.replace(secret, MASK) if secret else ln)
            for ln in lines if not hidden(ln)]
class Job:
    def __init__(self):
        self.secret = config.read()["APPLE_PASSWORD"]
    def add(self, text):
        if self.secret:
            text = text.replace(self.secret, MASK)
''',
        "sideloop/server.py": "class App:\n    def remove_device(self, udid):\n        store.remove_device(udid)\n",
        "sideloop/index.html": '    ${c.apple_id ? `<div class="step-account-remove">x</div>` : ""}\n',
    }

    def test_repeatable_patch_and_shell_uses_the_phones_account(self):
        with tempfile.TemporaryDirectory() as d:
            root, data = Path(d), Path(d) / "data"
            for name, text in self.FILES.items():
                (root / name).parent.mkdir(exist_ok=True)
                (root / name).write_text(text)
            seen = []
            for _ in range(2):
                run = subprocess.run([sys.executable, str(OVERLAY / "patch-phone-accounts.py"), d, str(OVERLAY)],
                                     capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                seen.append([(root / name).read_text() for name in self.FILES])
            self.assertEqual(*seen)
            data.mkdir()
            (data / "config.env").write_text("APPLE_ID=main@example.com\nAPPLE_PASSWORD=main-pw\n")
            config.DATA, config.update = data, lambda values: None
            phones.save(B, "second@example.com", "it's $ecret `x`")

            def sign(udid):
                return subprocess.run(["bash", str(root / "scripts/refresh.sh"), udid], capture_output=True, text=True,
                                      env={"PATH": os.environ["PATH"], "DATA_DIR": str(data)})
            self.assertEqual(sign(A).stdout, f"main@example.com|main-pw|.altserver|{A}")
            email, password, home, device = sign(B).stdout.split("|")
            self.assertEqual((email, password, device), ("second@example.com", "it's $ecret `x`", B))
            self.assertRegex(home, r"^\.altserver/accounts/[0-9a-f]{16}$")
            (data / "config.env").write_text("APPLE_ID=''\nAPPLE_PASSWORD=''\n")
            self.assertEqual(sign(A).returncode, 78)
            self.assertEqual(sign(B).returncode, 0)


if __name__ == "__main__":
    unittest.main()
