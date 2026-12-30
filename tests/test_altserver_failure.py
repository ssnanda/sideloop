"""AltServer alerts must end the job promptly with the real reason."""
import importlib.util
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "overlay" / "patch-altserver-failure.py"
JOBS = '''import re
class Job:
    def __init__(self):
        self.verification_delivery = "not_reported"
    def _track(self, line):
        pass
    def say(self, line):
        self.add(line + "\\n")
def run_pty(job):
                if "Press any key to continue" in fatal_dialog_buffer:
                    pass
'''
SHELL = r'''#!/usr/bin/env bash
set -euo pipefail
out="$STATE_DIR/out"; rc=0; : > "$out"
log() { echo "$*"; }
app_state() { echo check >> "$STATE_DIR/checks"; echo missing; }
stamp_success() { return 1; }
sleep() { :; }
log "One AltServer invocation started; another cannot launch concurrently"
printf '%s' "$ALERT" > "$ALTSERVER_TARGET"
verify_completed_install() {
  local attempt
  for attempt in {1..15}; do
    if [[ "$(app_state)" == installed ]] && stamp_success; then return 0; fi
    (( attempt < 15 )) && sleep 2
  done
  return 1
}
if verify_completed_install; then exit 0; fi
hint=""
if (( rc == 0 )); then
  rc=1
  hint="AltServer returned success but installed-app inventory did not confirm this app"
fi
log "FAIL $rc $hint"
'''


class AltServerFailureTests(unittest.TestCase):
    def run_shell(self, alert):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "sideloop").mkdir()
            (root / "scripts").mkdir()
            (root / "altserver").mkdir()
            jobs, shell = root / "sideloop/jobs.py", root / "scripts/refresh.sh"
            jobs.write_text(JOBS)
            shell.write_text(SHELL)
            results = []
            for _ in range(2):
                run = subprocess.run([sys.executable, str(PATCH), d, str(ROOT / "overlay")], capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                results.append((jobs.read_text(), shell.read_text()))
            self.assertEqual(*results)
            self.assertIn(b"attempt >= 5", (root / "altserver/gsa-retry.patch").read_bytes())
            # Linux has no Windows ADI folder; resetting it must not mask Apple's error.
            reset = (root / "altserver/reset-provisioning.patch").read_text()
            self.assertIn("+++ b/src/AnisetteDataManager.cpp", reset)
            self.assertIn("fs::is_directory(adiDirectoryPath, sideloopError)", reset)
            # Apple rejects App ID names with "_": the registered name must be cleaned.
            name = (root / "altserver/app-id-name.patch").read_text()
            self.assertIn("+++ b/upstream_repo/AltSign/AppleAPI.cpp", name)
            self.assertIn('+        { "name", SideloopAppIDName(name) },', name)
            # Apple answers -20970 to sign-ins that do not name the client app.
            client = (root / "altserver/client-name.patch").read_text()
            self.assertEqual(client.count('+\t\t{ "capp"') + client.count('+\t\t\t\t\t{ "capp"'), 3)
            self.assertIn('+\t\t{L"X-Apple-I-Client-Bundle-Id", L"com.apple.dt.Xcode"}', client)
            run = subprocess.run(["bash", str(shell)], capture_output=True, text=True, env={
                "PATH": "/usr/bin:/bin", "STATE_DIR": d, "ALERT": alert,
                "ALTSERVER_TARGET": d + "/.altserver-alert"})
            self.assertEqual(run.returncode, 0, run.stderr)
            return run.stdout, len((root / "checks").read_text().splitlines())

    def test_sign_in_failure_checks_once_and_reports_reason(self):
        output, checks = self.run_shell(
            "Alert: Could not install app.ipa to unknown.\n    Server returned invalid response.\n")
        self.assertEqual(checks, 1)
        self.assertIn("FAIL 1 AltServer: Server returned invalid response.", output)

    def test_failure_after_copying_still_waits_for_ios(self):
        _, checks = self.run_shell("Writing to device...\nAlert: Could not install app.ipa to x.\n    Late error\n")
        self.assertEqual(checks, 15)

    def test_no_alert_keeps_waiting(self):
        output, checks = self.run_shell("")
        self.assertEqual(checks, 15)
        self.assertIn("inventory did not confirm", output)

    def test_classifies_invalid_response_with_status(self):
        package = types.ModuleType("failure_guard")
        package.__path__ = [str(ROOT / "overlay")]
        package.config = types.SimpleNamespace(STATE=Path("/nonexistent"), read=lambda: {})
        old = {k: sys.modules.get(k) for k in ("failure_guard",)}
        sys.modules["failure_guard"] = package
        try:
            spec = importlib.util.spec_from_file_location("failure_guard.retry_guard", ROOT / "overlay/retry_guard.py")
            guard = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(guard)
        finally:
            if old["failure_guard"] is None:
                sys.modules.pop("failure_guard")
        result = guard._classify("Last Apple HTTP status: 503\nServer returned invalid response.", 1)
        self.assertEqual(result[0], "invalid_response")
        self.assertIn("503", result[2])


if __name__ == "__main__":
    unittest.main()
