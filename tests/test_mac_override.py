"""Offline tests: macOS compose override follows the engine docker talks to."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "bin" / "lib" / "mac-override.sh"


class MacOverrideTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.bin = Path(self.temp.name)

    def override(self, engine_os, forced=None):
        docker = self.bin / "docker"
        docker.write_text("#!/usr/bin/env bash\nprintf '%s\\n' " + repr(engine_os) + "\n")
        docker.chmod(0o755)
        env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ["PATH"])
        env.pop("SIDELOOP_MAC_ENGINE", None)
        if forced is not None:
            env["SIDELOOP_MAC_ENGINE"] = forced
        return subprocess.run(["bash", "-c", f'source "{HELPER}"; mac_override /R'],
                              env=env, capture_output=True, text=True, timeout=5)

    def test_kiri_uses_bridge_override(self):
        self.assertEqual(self.override("Kiri").stdout.strip(), "/R/deploy/mac-kiri.yml")

    def test_docker_desktop_keeps_host_networking_override(self):
        self.assertEqual(self.override("Docker Desktop").stdout.strip(), "/R/deploy/mac-host.yml")

    def test_unreachable_engine_falls_back_to_docker_desktop(self):
        self.assertEqual(self.override("").stdout.strip(), "/R/deploy/mac-host.yml")

    def test_env_forces_engine(self):
        self.assertEqual(self.override("Docker Desktop", "kiri").stdout.strip(), "/R/deploy/mac-kiri.yml")
        self.assertEqual(self.override("Kiri", "desktop").stdout.strip(), "/R/deploy/mac-host.yml")

    def test_invalid_env_fails(self):
        result = self.override("Kiri", "orbstack")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
