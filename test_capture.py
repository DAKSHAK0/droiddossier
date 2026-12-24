"""Exercise the documented command against a local stand-in for adb."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SERIAL = "emulator-5554"


class CaptureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name)
        self.folder = self.cwd / "capture"
        self.adb = self.cwd / "adb"
        self.adb.write_text(r"""#!/bin/sh
echo "$*" >> calls
case "$*" in
  devices) printf 'List of devices attached\nemulator-5556\tdevice\nemulator-5554\t%s\n' "$STATE" ;;
  '-s emulator-5554 shell getprop sys.boot_completed') printf '%s\r\n' "$BOOT" ;;
  '-s emulator-5554 shell getprop ro.build.version.sdk') printf '%s\r\n' "$API" ;;
  '-s emulator-5554 exec-out screencap -p') /bin/cat "$IMAGE" ;;
  *) exit 1 ;;
esac
""")
        self.adb.chmod(0o700)

    def cli(self, serial=SERIAL, **values):
        env = dict(PATH=str(self.cwd), STATE="device", BOOT="1", API="35",
                   IMAGE=str(ROOT / "sample/failure.png"))
        env.update(values)
        return subprocess.run([sys.executable, ROOT / "capture.py", serial],
                              cwd=self.cwd, env=env, text=True, capture_output=True, timeout=30)

    def test_capture_and_refuse_overwrite(self):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.folder / "screen.png").read_bytes(),
                         (ROOT / "sample/failure.png").read_bytes())
        self.assertEqual((self.folder / "device.txt").read_bytes(), b"Emulator API 35\n")
        self.assertIn("Move the existing", self.cli().stderr)

    def test_interrupted_metadata_write(self):
        # Inject the failure in the child after the real CLI has run fake adb.
        (self.cwd / "sitecustomize.py").write_text("""
import os
from pathlib import Path

write = Path.write_bytes
def interrupt(path, data):
    if path.name != "device.txt":
        return write(path, data)
    write(path, data[:-2])
    if os.environ["FAULT"] == "kill":
        os._exit(99)
    raise OSError("simulated full disk")
Path.write_bytes = interrupt
""")
        failed = self.cli(PYTHONPATH=str(self.cwd), FAULT="disk")
        self.assertEqual(failed.returncode, 2)
        self.assertIn("simulated full disk", failed.stderr)
        self.assertFalse(self.folder.exists())
        self.assertEqual(list(self.cwd.glob(".capture-stage-*")), [])

        killed = self.cli(PYTHONPATH=str(self.cwd), FAULT="kill")
        self.assertEqual(killed.returncode, 99)
        self.assertFalse(self.folder.exists())
        retry = self.cli()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual((self.folder / "device.txt").read_bytes(), b"Emulator API 35\n")

    def test_preflight_stops_before_screenshot(self):
        for args, hint in [
            (dict(serial="physical"), "local emulator"),
            (dict(serial="emulator-555"), "missing"),
            (dict(STATE="offline"), "offline"),
            (dict(STATE="unauthorized"), "debugging prompt"),
            (dict(BOOT="0"), "Boot incomplete"),
            (dict(API="unknown"), "Missing API"),
        ]:
            with self.subTest(args=args):
                result = self.cli(**args)
                self.assertEqual(result.returncode, 2)
                self.assertIn(hint, result.stderr)
                self.assertFalse(self.folder.exists())
        self.assertNotIn("screencap", (self.cwd / "calls").read_text())

    def test_screenshot_command_failure(self):
        result = self.cli(IMAGE="missing.png")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Screenshot capture failed", result.stderr)
        self.assertFalse(self.folder.exists())

    def test_server_overrides_stop_before_adb(self):
        for key in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS"):
            with self.subTest(key=key):
                result = self.cli(**{key: "tcp:example.invalid:5037"})
                self.assertEqual(result.returncode, 2)
                self.assertIn(f"Unset {key}", result.stderr)
                self.assertFalse((self.cwd / "calls").exists())
                self.assertFalse(self.folder.exists())

    def test_damaged_screenshot(self):
        image = self.cwd / "broken.png"
        png = (ROOT / "sample/failure.png").read_bytes()
        cases = {
            "truncated": png[:-1],
            "empty": png[:8] + png[-12:],
            "missing data": png[:33] + png[-12:],
            "bad checksum": png[:29] + bytes([png[29] ^ 1]) + png[30:],
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                image.write_bytes(content)
                result = self.cli(IMAGE=str(image))
                self.assertEqual(result.returncode, 2)
                self.assertIn("incomplete PNG", result.stderr)
                self.assertFalse(self.folder.exists())

    def test_missing_adb(self):
        self.adb.unlink()
        self.assertIn("Platform Tools", self.cli().stderr)
