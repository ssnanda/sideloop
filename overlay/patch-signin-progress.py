#!/usr/bin/env python3
"""Show Apple sign-in retries in the progress bars, and one percentage everywhere.

AltServer (altserver-gsa-retry.patch) logs "Apple's sign-in server is busy
(HTTP 503), trying again (3 of 5)." Before this overlay the job stayed at
"Signing in to Apple" with a fixed percentage for minutes, and the app card
(clamped to 5%) disagreed with the Activity bar (0%).

Idempotent; runs after patch-apps-dashboard.py on new and existing builds.
"""
from pathlib import Path
import sys

if len(sys.argv) != 2:
    sys.exit("Usage: patch-signin-progress.py <sideloop-checkout>")
root = Path(sys.argv[1])


def replace(path, before, after, label):
    data = path.read_text()
    if after in data:
        return
    if data.count(before) != 1:
        sys.exit(f"Sign-in progress patch {label}: expected one anchor, found {data.count(before)}")
    path.write_text(data.replace(before, after, 1))


jobs = root / "sideloop" / "jobs.py"
replace(jobs,
        "        self.stage, self.fraction, self.app = None, 0.0, None\n",
        "        self.stage, self.fraction, self.app = None, 0.0, None\n"
        "        self.note = None   # e.g. \"Apple busy, retry 3 of 5\" while signing in\n",
        "note field")
replace(jobs,
        '        if m := re.match(r"Received (?:auth )?response status code: (\\d+)", line):\n'
        '            self.apple_http = m.group(1)\n',
        '        if m := re.match(r"Received (?:auth )?response status code: (\\d+)", line):\n'
        '            self.apple_http = m.group(1)\n'
        '            if m.group(1) not in ("502", "503", "504"):\n'
        '                self.note = None\n'
        '        if m := re.search(r"Apple\'s sign-in server .*trying again \\((\\d+) of (\\d+)\\)", line):\n'
        '            attempt, total = int(m.group(1)), max(1, int(m.group(2)))\n'
        '            done = (attempt - 1) / total\n'
        '            self.fraction = max(self.fraction, done) if self.stage == "signin" else done\n'
        '            self.stage, self.note = "signin", f"Apple busy, retry {attempt} of {total}"\n',
        "track sign-in retries")
replace(jobs,
        '            self.stage, self.fraction = "signin", 0.0\n',
        '            self.stage, self.fraction, self.note = "signin", 0.0, None\n',
        "reset note per app")
replace(jobs,
        '                 "stage": self.stage, "fraction": round(self.fraction, 4), "app": self.app,\n',
        '                 "stage": self.stage, "fraction": round(self.fraction, 4), "app": self.app,\n'
        '                 "note": self.note if self.stage == "signin" else None,\n',
        "serve note")

index = root / "sideloop" / "index.html"
# Sign-in now moves (2% -> 10%) as retries happen; every view uses this pct().
replace(index,
        'const SPAN = {signin: [0, .06], sign: [.06, .5], send: [.5, .95], install: [.95, 1]};',
        'const SPAN = {signin: [.02, .1], sign: [.1, .5], send: [.5, .95], install: [.95, 1]};',
        "stage spans")
replace(index,
        'const pct = j => { const [a, b] = SPAN[j.stage]; return a + (b - a) * (j.stage === "signin" ? 0 : j.fraction); };',
        'const pct = j => { const [a, b] = SPAN[j.stage]; return a + (b - a) * (j.fraction || 0); };',
        "shared pct")
replace(index,
        '{signin: `Signing in to install ${what}…`, sign:',
        '{signin: `Signing in to install ${what}…${auto.note ? ` (${esc(auto.note)})` : ""}`, sign:',
        "automatic banner note")
replace(index,
        'const sentence = {signin: "Signing in to Apple…", sign:',
        'const sentence = {signin: `Signing in to Apple…${j.note ? ` (${esc(j.note)})` : ""}`, sign:',
        "activity sheet note")
# Tell the dashboard when automatic renewal is waiting after an Apple-side failure
# (retry_guard.cooldown); manual Re-sign is never held.
server = root / "sideloop" / "server.py"
replace(server,
        '            "watcher": {"running": bool(auto and auto.running), "job": auto.view() if auto and auto.running else None},\n',
        '            "watcher": {"running": bool(auto and auto.running), "job": auto.view() if auto and auto.running else None,\n'
        '                        "cooldown_until": (lambda c: c["until"] if c["remaining"] else 0)(retry_guard.cooldown())},\n',
        "serve automatic retry time")
print("Sign-in retries are shown in progress; card and Activity share one percentage.")
