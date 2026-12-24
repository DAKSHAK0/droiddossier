import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from mobile_bug_pack import validate

ROOT = Path(__file__).resolve().parent
SAMPLE = ROOT / "sample"


class PackTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / "failure.zip"

    def cli(self, *extra, status=0, log=SAMPLE / "test.log"):
        result = subprocess.run([
            sys.executable, ROOT / "mobile_bug_pack.py",
            "--media", SAMPLE / "failure.png", "--log", log,
            "--replay", SAMPLE / "replay.md", "--device", "Mock API 35",
            "--test", "CheckoutTest.confirmOrder", "--output", self.out, *extra
        ], capture_output=True, text=True)
        self.assertEqual(result.returncode, status, result.stderr)

    def test_optimized_smoke_verifier_checks_selected_api(self):
        folder = self.out.parent
        capture = folder / "capture"
        capture.mkdir()
        (capture / "screen.png").write_bytes((SAMPLE / "failure.png").read_bytes())
        (capture / "replay.md").write_bytes((SAMPLE / "replay.md").read_bytes())
        log = capture / "test.log"
        log.write_bytes(b"I/DroidDossier: capture complete\n")
        self.out = folder / "smoke.zip"
        self.cli("--device", "Emulator API 34", "--test", "BootSmoke", log=log)

        def verify(api):
            return subprocess.run(
                [sys.executable, "-O", ROOT / ".github/verify_smoke.py", api],
                cwd=folder, capture_output=True, text=True, timeout=10)

        match = verify("34")
        self.assertEqual(match.returncode, 0, match.stderr)
        mismatch = verify("30")
        self.assertNotEqual(mismatch.returncode, 0)
        self.assertIn("Expected BootSmoke metadata for API 30", mismatch.stderr)
        self.assertNotIn("verified", mismatch.stdout)

    def test_sample(self):
        self.cli()
        with zipfile.ZipFile(self.out) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.namelist(), [
                "metadata.json", "media/failure.png", "logs/1.log", "replay.md"])
            self.assertEqual(json.loads(archive.read("metadata.json")),
                             dict(device="Mock API 35", test="CheckoutTest.confirmOrder"))
            for name, source in [("media/failure.png", "failure.png"),
                                 ("logs/1.log", "test.log"), ("replay.md", "replay.md")]:
                self.assertEqual(archive.read(name), (SAMPLE / source).read_bytes())
        first = self.out.read_bytes()
        self.out.unlink()
        self.cli()
        self.assertEqual(first, self.out.read_bytes())

    def test_portable_fixture_paths(self):
        folder = self.out.parent / "démo run"
        folder.mkdir()
        media = folder / "Failure.PNG"
        media.write_bytes((SAMPLE / "failure.png").read_bytes())
        recipe = folder / "手順.md"
        steps = (SAMPLE / "replay.md").read_bytes().replace(b"\n", b"\r\n")
        recipe.write_bytes(steps)
        self.cli("--media", media, "--replay", recipe)
        with zipfile.ZipFile(self.out) as archive:
            self.assertEqual(archive.namelist(), [
                "metadata.json", "media/failure.png", "logs/1.log", "replay.md"])
            self.assertEqual(archive.read("media/failure.png"), media.read_bytes())
            self.assertEqual(archive.read("replay.md"), steps)

    def test_recording_and_extra_log(self):
        media = self.out.with_name("private.MP4")
        media.write_bytes(b"opaque recording stub")
        self.cli("--media", media, "--log", SAMPLE / "test.log")
        with zipfile.ZipFile(self.out) as archive:
            self.assertEqual(archive.read("media/failure.mp4"), media.read_bytes())
            self.assertEqual(archive.read("logs/2.log"), (SAMPLE / "test.log").read_bytes())

    def test_existing_output(self):
        self.out.write_bytes(b"keep")
        self.cli(status=2)
        self.assertEqual(self.out.read_bytes(), b"keep")

    def test_invalid_inputs(self):
        blank = self.out.with_name("blank")
        blank.touch()
        for flag, value in [("--media", blank), ("--log", blank), ("--test", " "),
                            ("--replay", self.out), ("--log", SAMPLE)]:
            with self.subTest(value=value):
                self.cli(flag, value, status=2)
                self.assertFalse(self.out.exists())

    def test_unsafe_members(self):
        for name in ["../escape", "/absolute", r"C:\drive", r"..\escape"]:
            with zipfile.ZipFile(self.out, "w") as archive:
                archive.writestr(name, "data")
            with self.assertRaises(ValueError):
                validate(self.out, ["metadata.json"])

    def test_corrupt_member(self):
        self.cli()
        data = self.out.read_bytes()
        self.assertIn(b"MOCK", data)
        self.out.write_bytes(data.replace(b"MOCK", b"FAIL"))
        with self.assertRaisesRegex(ValueError, "CRC"):
            validate(self.out, ["metadata.json", "media/failure.png", "logs/1.log", "replay.md"])
