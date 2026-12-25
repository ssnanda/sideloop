"""Offline tests: Apple sign-in retries show in progress; one percentage everywhere."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "overlay" / "patch-signin-progress.py"

JOBS = '''import re
PROGRESS = re.compile(r"(Signing|Installation) Progress: ([0-9.]+)")
APP_START = re.compile(r"\\[(.+?)\\]")
class Job:
    def __init__(self):
        self.apple_http = None   # last HTTP status AltServer printed
        self.stage, self.fraction, self.app = None, 0.0, None
        self.needs_input = False

    def _track(self, line):
        if m := re.match(r"Received (?:auth )?response status code: (\\d+)", line):
            self.apple_http = m.group(1)
        if m := PROGRESS.match(line):
            self.stage, self.fraction = "sign", float(m.group(2))
        elif "signing and installing" in line:
            if m := APP_START.search(line):
                self.app = m.group(1)
            self.stage, self.fraction = "signin", 0.0

    def view(self):
        return {"id": 1,
                 "stage": self.stage, "fraction": round(self.fraction, 4), "app": self.app,
                 "total": 0}
'''
INDEX = '''const SPAN = {signin: [0, .06], sign: [.06, .5], send: [.5, .95], install: [.95, 1]};
const pct = j => { const [a, b] = SPAN[j.stage]; return a + (b - a) * (j.stage === "signin" ? 0 : j.fraction); };
    const sentence = auto && auto.stage ? {signin: `Signing in to install ${what}…`, sign: `x`}[auto.stage] : "";
    const sentence = {signin: "Signing in to Apple…", sign: `Signing ${who}…`}[j.stage];
'''


SERVER = '''        return {
            "watcher": {"running": bool(auto and auto.running), "job": auto.view() if auto and auto.running else None},
        }
'''


class SigninProgressTests(unittest.TestCase):
    def patched(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        package = Path(temp.name) / "sideloop"
        package.mkdir()
        (package / "jobs.py").write_text(JOBS)
        (package / "index.html").write_text(INDEX)
        (package / "server.py").write_text(SERVER)
        self.server = package / "server.py"
        results = []
        for _ in range(2):   # repeat builds must not change anything further
            run = subprocess.run([sys.executable, str(PATCH), temp.name], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            results.append(((package / "jobs.py").read_text(), (package / "index.html").read_text()))
        self.assertEqual(results[0], results[1])
        return results[0]

    def job(self):
        namespace = {}
        exec(self.patched()[0], namespace)
        return namespace["Job"]()

    def test_retries_move_progress_and_set_note(self):
        job = self.job()
        job._track("2026 [AJ Ops on S] signing and installing app.ipa on X")
        self.assertEqual((job.stage, job.fraction, job.view()["note"]), ("signin", 0.0, None))
        job._track("Apple's sign-in server is busy (HTTP 503), trying again (2 of 5).")
        self.assertEqual(job.view()["note"], "Apple busy, retry 2 of 5")
        self.assertAlmostEqual(job.fraction, 0.2)
        job._track("Apple's sign-in server did not answer (Failed to read HTTP status line), trying again (4 of 5).")
        self.assertAlmostEqual(job.fraction, 0.6)
        # A second request starting over at "2 of 5" never moves the bar back.
        job._track("Apple's sign-in server is busy (HTTP 503), trying again (2 of 5).")
        self.assertAlmostEqual(job.fraction, 0.6)

    def test_real_apple_answer_clears_note(self):
        job = self.job()
        job._track("Apple's sign-in server is busy (HTTP 503), trying again (2 of 5).")
        job._track("Received auth response status code: 503")
        self.assertIsNotNone(job.note)
        job._track("Received auth response status code: 200")
        self.assertIsNone(job.note)

    def test_note_is_served_only_while_signing_in(self):
        job = self.job()
        job._track("Apple's sign-in server is busy (HTTP 503), trying again (3 of 5).")
        job._track("Signing Progress: 0.5")
        self.assertIsNone(job.view()["note"])

    def test_card_and_activity_share_one_percentage(self):
        index = self.patched()[1]
        self.assertIn("return a + (b - a) * (j.fraction || 0);", index)
        self.assertIn("signin: [.02, .1]", index)
        self.assertIn("auto.note", index)
        self.assertIn("j.note", index)
        card = (ROOT / "overlay" / "apps-dashboard-ui.js").read_text()
        self.assertIn("percent:stage ? Math.round(pct(job) * 100) : 2", card)
        self.assertNotIn("Math.max(5, Math.round(pct(job)", card)

    def test_dashboard_shows_automatic_retry_time(self):
        self.patched()
        self.assertIn('"cooldown_until": (lambda c: c["until"] if c["remaining"] else 0)(retry_guard.cooldown())',
                      self.server.read_text())
        card = (ROOT / "overlay" / "apps-dashboard-ui.js").read_text()
        self.assertIn("S.watcher?.cooldown_until", card)

    def test_build_script_runs_patch(self):
        build = (ROOT / "bin" / "build-docker.sh").read_text()
        self.assertIn('overlay/patch-signin-progress.py" "$UPSTREAM"', build)


if __name__ == "__main__":
    unittest.main()
