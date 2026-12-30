#!/usr/bin/env python3
"""End a job promptly, with the real reason, when AltServer reports a failure.

AltServer exits 0 even after "Could not install". Browser-started jobs run it on
a terminal, so refresh.sh never saw that alert: it polled the iPhone for about a
minute (the dashboard stayed at "Signing in to Apple · 5%") and then blamed
device connectivity. The job runner now hands the alert to refresh.sh.

Also adds altserver-gsa-retry.patch to the AltServer build: Apple's sign-in
server intermittently answers HTTP 502/503/504 or drops the connection, reported as
"Server returned invalid response" or "Failed to read HTTP status line". It repeats that one request, up to 5 times.

Also adds altserver-app-id-name.patch: Apple refuses App ID names with characters
such as "_" ("The name for this app is invalid"), so they are replaced by spaces.

Also adds altserver-client-name.patch (AltServer-Windows commit 2fdecefda9b2): since
2026-12-25 Apple answers -20970 to sign-ins that do not name the client app.
Drop it when ALTSERVER_REV moves to ee331a8cb2ac or later.

Idempotent. Must run after patch-one-attempt.py and patch-apple-2fa-safety.py.
"""
from pathlib import Path
import sys

if len(sys.argv) != 3:
    sys.exit("Usage: patch-altserver-failure.py <sideloop-checkout> <overlay-dir>")
root, overlay = Path(sys.argv[1]), Path(sys.argv[2])
jobs_file, shell_file = root / "sideloop" / "jobs.py", root / "scripts" / "refresh.sh"
jobs, shell = jobs_file.read_text(), shell_file.read_text()


def insert(source, anchor, addition, label, before=False):
    """Add text beside an anchor, leaving the anchor intact for earlier patches."""
    new = addition + anchor if before else anchor + addition
    if new in source:
        return source
    if source.count(anchor) != 1:
        sys.exit(f"AltServer failure patch {label}: expected 1 anchor, found {source.count(anchor)}")
    return source.replace(anchor, new, 1)


jobs = insert(jobs,
    '        self.verification_delivery = "not_reported"\n',
    '        self.apple_http = None   # last HTTP status AltServer printed\n',
    "status field")
jobs = insert(jobs,
    '    def _track(self, line):\n',
    '        if m := re.match(r"Received (?:auth )?response status code: (\\d+)", line):\n'
    '            self.apple_http = m.group(1)\n',
    "track HTTP status")
jobs = insert(jobs,
    '    def say(self, line):\n        self.add(line + "\\n")\n',
    '''
    def report_altserver_alert(self):
        """Give refresh.sh this attempt's (already redacted) output."""
        if self.apple_http:
            self.say(f"Last Apple HTTP status: {self.apple_http}")
        with self.lock:
            start = max((i for i, ln in enumerate(self.lines) if "signing and installing" in ln), default=0)
            text = "\\n".join(self.lines[start:]) + "\\n"
        try:
            (config.STATE / ".altserver-alert").write_text(text)
        except OSError as exc:
            self.say(f"Could not save the AltServer alert: {exc}")
''',
    "alert hand-off")
# Before the block that presses a key: AltServer cannot exit until then.
jobs = insert(jobs,
    '                if "Press any key to continue" in fatal_dialog_buffer:\n',
    '                if ("Alert: Could not install" in fatal_dialog_buffer\n'
    '                        and "Press any key to continue" in fatal_dialog_buffer):\n'
    '                    job.report_altserver_alert()\n',
    "report alert", before=True)

shell = insert(shell,
    'log "One AltServer invocation started; another cannot launch concurrently"\n',
    'ALERT_FILE="$STATE_DIR/.altserver-alert"\n: > "$ALERT_FILE"\n',
    "reset alert")
shell = insert(shell,
    'verify_completed_install() {\n',
    '''# AltServer exits 0 even when it fails. If it stopped before copying anything,
# there is no install to wait for: check the iPhone once instead of polling.
cat "$ALERT_FILE" >> "$out"
ALTSERVER_ALERT=0; ALTSERVER_ABORTED=0
if grep -aq 'Alert: Could not install' "$out"; then
  ALTSERVER_ALERT=1
  if ! grep -aq 'Writing to device' "$out"; then ALTSERVER_ABORTED=1; fi
fi

''',
    "detect alert", before=True)
shell = insert(shell,
    '    if [[ "$(app_state)" == installed ]] && stamp_success; then return 0; fi\n',
    '    if (( ALTSERVER_ABORTED )); then return 1; fi\n',
    "skip pointless polling")
shell = insert(shell,
    '''if (( rc == 0 )); then
  rc=1
  hint="AltServer returned success but installed-app inventory''',
    '''if (( rc == 0 && ALTSERVER_ALERT )); then
  rc=1
  hint="AltServer: $(grep -a -A1 'Alert: Could not install' "$out" | tail -n 1 | tr -d '\\r' | sed 's/^ *//' | cut -c1-200)"
el''',
    "real failure reason", before=True)

# The Dockerfile applies altserver/*.patch. Bytes: the AltSign source uses CRLF.
(root / "altserver" / "gsa-retry.patch").write_bytes((overlay / "altserver-gsa-retry.patch").read_bytes())
# Linux has no Windows iTunes ADI folder: without this, Apple's InvalidAnisetteData
# surfaced as "directory iterator cannot open directory" and skipped the fresh retry.
(root / "altserver" / "reset-provisioning.patch").write_bytes(
    (overlay / "altserver-reset-provisioning.patch").read_bytes())
# Apple rejects App ID names such as "tasteevo_app" on an app's first install.
(root / "altserver" / "app-id-name.patch").write_bytes(
    (overlay / "altserver-app-id-name.patch").read_bytes())
# Without the client name Apple refuses every sign-in, whatever the password is.
(root / "altserver" / "client-name.patch").write_bytes(
    (overlay / "altserver-client-name.patch").read_bytes())
jobs_file.write_text(jobs)
shell_file.write_text(shell)
print("AltServer failures end the job promptly with the reported reason.")
