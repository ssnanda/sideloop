"""Offline tests: build-docker.sh's build timing history and countdown helper."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "bin" / "lib" / "build-timer.sh"
CACHE = ROOT / "bin" / "lib" / "build-cache.sh"


def bash(script, cwd):
    return subprocess.run(["bash", "-c", f'set -euo pipefail; source "{HELPER}"; {script}'],
                          cwd=cwd, capture_output=True, text=True, timeout=20,
                          stdin=subprocess.DEVNULL)


class BuildTimerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.times = self.dir / "times.txt"

    def test_estimate_is_median_of_last_three_of_same_kind(self):
        self.times.write_text("1 cached 999\n2 cached 40\n3 no-cache 500\n4 cached 400\n5 cached 35\n")
        run = bash(f'build_estimate cached "{self.times}"; echo "|$(build_estimate no-cache "{self.times}")"', self.dir)
        self.assertEqual(run.stdout.split(), ["40", "|500"])

    def test_no_history_gives_no_estimate(self):
        run = bash(f'echo "[$(build_estimate cached "{self.times}")]"', self.dir)
        self.assertEqual(run.stdout.strip(), "[]")

    def test_record_keeps_last_fifty(self):
        self.times.write_text("".join(f"{i} cached {i}\n" for i in range(60)))
        bash(f'build_record cached "{self.times}" 7', self.dir)
        lines = self.times.read_text().splitlines()
        self.assertEqual(len(lines), 50)
        self.assertTrue(lines[-1].endswith(" cached 7"))

    def test_clock_format(self):
        run = bash('build_clock 125; echo; build_clock 45', self.dir)
        self.assertEqual(run.stdout.split(), ["2m05s", "45s"])

    def test_success_off_terminal_streams_output_and_records_time(self):
        log = self.dir / "build.log"
        run = bash(f'timed_build cached "{self.times}" "{log}" -- echo built-ok', self.dir)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("built-ok", run.stdout)
        self.assertIn("Image built in", run.stdout)
        self.assertRegex(self.times.read_text(), r"^\d+ cached \d+\n$")
        self.assertIn("built-ok", log.read_text())

    def test_failure_passes_exit_code_and_records_nothing(self):
        log = self.dir / "build.log"
        run = bash(f'timed_build cached "{self.times}" "{log}" -- bash -c "exit 7" || echo "rc=$?"', self.dir)
        self.assertIn("rc=7", run.stdout)
        self.assertFalse(self.times.exists())

    def test_build_script_times_both_build_modes(self):
        build = (ROOT / "bin" / "build-docker.sh").read_text()
        self.assertIn('timed_build cached "$BUILD_TIMES" "$BUILD_LOG" --', build)
        self.assertIn('timed_build no-cache "$BUILD_TIMES" "$BUILD_LOG" --', build)
        self.assertIn('up --detach --no-build --remove-orphans', build)

    def test_kiri_keeps_build_cache_on_mac_disk(self):
        kiri = (ROOT / "deploy" / "mac-kiri.yml").read_text()
        self.assertIn("type=local,src=${SIDELOADER_BUILD_CACHE_FROM", kiri)
        self.assertIn("type=local,dest=${SIDELOADER_BUILD_CACHE_TO", kiri)
        self.assertIn("mode=max,ignore-error=true", kiri)


class BuildCacheRotationTests(unittest.TestCase):
    """The on-disk cache is rotated past its size limit, never just dropped."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.cache = self.dir / "buildcache"
        self.trash = self.dir / "trash"
        self.trash.mkdir()

    def run_cache(self, body, max_gb):
        # Stub the Trash so tests never touch the real one.
        script = (f'set -euo pipefail; source "{CACHE}"; '
                  f'build_cache_trash() {{ [[ -e "$1" ]] && mv "$1" "{self.trash}/" || true; }}; '
                  f'SIDELOADER_BUILD_CACHE_MAX_GB={max_gb}; {body}')
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=20)

    def test_small_cache_reads_and_writes_same_folder(self):
        run = self.run_cache(f'build_cache_prepare "{self.cache}"; '
                             'echo "$SIDELOADER_BUILD_CACHE_FROM|$SIDELOADER_BUILD_CACHE_TO|$BUILD_CACHE_ROTATE"', 8)
        self.assertEqual(run.stdout.strip(), f"{self.cache}|{self.cache}|false")

    def test_oversized_cache_writes_fresh_copy_then_swaps(self):
        self.cache.mkdir()
        (self.cache / "blob").write_bytes(b"x" * 4096)
        run = self.run_cache(f'build_cache_prepare "{self.cache}"; echo "TO=$SIDELOADER_BUILD_CACHE_TO"; '
                             f'echo new > "$SIDELOADER_BUILD_CACHE_TO/index.json"; build_cache_finish "{self.cache}"', 0)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn(f"TO={self.cache}.new", run.stdout)
        self.assertEqual((self.cache / "index.json").read_text(), "new\n")
        self.assertFalse((self.cache / "blob").exists())
        self.assertTrue((self.trash / "buildcache" / "blob").exists())

    def test_unfinished_export_keeps_existing_cache(self):
        self.cache.mkdir()
        (self.cache / "blob").write_bytes(b"x" * 4096)
        run = self.run_cache(f'build_cache_prepare "{self.cache}"; build_cache_finish "{self.cache}"', 0)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue((self.cache / "blob").exists())
        self.assertIn("keeping the existing cache", run.stderr)


if __name__ == "__main__":
    unittest.main()
