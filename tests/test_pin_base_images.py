"""Offline tests: Dockerfile base images are pinned by digest, idempotently."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "overlay" / "patch-pin-base-images.py"
DOCKER = """FROM ghcr.io/nyamisty/altserver_builder_alpine_aarch64 AS altserver-arm64
FROM ghcr.io/nyamisty/altserver_builder_alpine_amd64 AS altserver-amd64
FROM altserver-${TARGETARCH} AS altserver
FROM debian:trixie-slim
"""


class PinBaseImagesTests(unittest.TestCase):
    def run_patch(self, text):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        dockerfile = Path(temp.name) / "Dockerfile"
        dockerfile.write_text(text)
        run = subprocess.run([sys.executable, str(PATCH), temp.name], capture_output=True, text=True)
        return run, dockerfile

    def test_pins_every_base_image_and_is_idempotent(self):
        run, dockerfile = self.run_patch(DOCKER)
        self.assertEqual(run.returncode, 0, run.stderr)
        first = dockerfile.read_text()
        self.assertRegex(first, r"FROM debian:trixie-slim@sha256:[0-9a-f]{64}\n")
        self.assertRegex(first, r"altserver_builder_alpine_amd64@sha256:[0-9a-f]{64} AS altserver-amd64")
        self.assertRegex(first, r"altserver_builder_alpine_aarch64@sha256:[0-9a-f]{64} AS altserver-arm64")
        self.assertIn("FROM altserver-${TARGETARCH} AS altserver", first)
        subprocess.run([sys.executable, str(PATCH), str(dockerfile.parent)], check=True, capture_output=True)
        self.assertEqual(first, dockerfile.read_text())

    def test_an_old_pin_is_replaced(self):
        run, dockerfile = self.run_patch(DOCKER.replace("trixie-slim\n", "trixie-slim@sha256:" + "0" * 64 + "\n"))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertNotIn("0" * 64, dockerfile.read_text())

    def test_unknown_dockerfile_is_refused(self):
        run, _ = self.run_patch(DOCKER.replace("FROM debian:trixie-slim", "FROM debian:bookworm"))
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("expected one FROM debian:trixie-slim", run.stderr)


if __name__ == "__main__":
    unittest.main()
