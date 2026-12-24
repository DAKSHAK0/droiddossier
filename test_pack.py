import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import mobile_bug_pack as mbp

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

    def test_sender_limits(self):
        self.cli()
        original = self.out.read_bytes()
        self.out.unlink()
        argv = ["mobile_bug_pack.py", "--media", str(SAMPLE / "failure.png"),
                "--log", str(SAMPLE / "test.log"), "--replay", str(SAMPLE / "replay.md"),
                "--device", "Mock API 35", "--test", "CheckoutTest.confirmOrder",
                "--output", str(self.out)]
        with zipfile.ZipFile(io.BytesIO(original)) as archive:
            limits = {
                "MAX_ARCHIVE": len(original),
                "MAX_DIRECTORY": len(original) - 22 - archive.start_dir,
                "MAX_METADATA": archive.getinfo("metadata.json").file_size,
                "MAX_REPLAY": archive.getinfo("replay.md").file_size,
            }
        # The archive case fits every payload byte but exceeds the cap with headers.
        for limit, value in limits.items():
            with (
                self.subTest(limit=limit),
                patch.object(mbp, limit, value - 1),
                contextlib.redirect_stdout(io.StringIO()) as out,
                contextlib.redirect_stderr(io.StringIO()) as err,
            ):
                for command in (argv, [*argv[:-2], "--dry-run"]):
                    with patch.object(sys, "argv", command), self.assertRaises(SystemExit) as failure:
                        mbp.main()
                    self.assertEqual(failure.exception.code, 2)
                self.assertIn("error:", err.getvalue())
                self.assertEqual(out.getvalue(), "")
                self.assertEqual(list(self.out.parent.iterdir()), [])

        with (
            patch.multiple(mbp, **limits),
            patch.object(sys, "argv", argv),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            mbp.main()
            mbp.verify(self.out)
            self.assertEqual(self.out.read_bytes(), original)
            self.assertEqual(out.getvalue().count("Verified"), 2)

    def test_log_count_boundary(self):
        extra = ["--log", SAMPLE / "test.log"]
        self.cli(*(extra * 253), status=2)
        self.assertEqual(list(self.out.parent.iterdir()), [])
        self.cli(*(extra * 252))
        with zipfile.ZipFile(self.out) as archive:
            self.assertEqual(len(archive.infolist()), 256)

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
                for entry in ["metadata.json", "media/failure.png", name, "replay.md"]:
                    archive.writestr(entry, "data")
            with self.assertRaisesRegex(ValueError, "numbered logs"):
                mbp.check_bundle(self.out)

    def test_corrupt_member(self):
        self.cli()
        data = self.out.read_bytes()
        self.assertIn(b"MOCK", data)
        self.out.write_bytes(data.replace(b"MOCK", b"FAIL"))
        with self.assertRaisesRegex(zipfile.BadZipFile, "CRC"):
            mbp.check_bundle(self.out)
