"""Exercise the stat-only preview and compare it with the normal writer."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import mobile_bug_pack as mbp


class PreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.args = [sys.executable, str(Path(mbp.__file__).resolve()),
                     "--device", "PRIVATE device", "--test", "PRIVATE café"]
        for flag, name in [("--media", "shot.PNG"), ("--log", "first.log"),
                           ("--log", "second.log"), ("--replay", "steps.md")]:
            path = self.root / f"PRIVATE {name}"
            path.write_bytes(f"PRIVATE content {name}".encode())
            self.args.extend([flag, str(path)])

    def preview(self, *extra, status=0):
        result = subprocess.run([*self.args, "--dry-run", *extra], cwd=self.root,
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, status, result)
        for stream in (result.stdout, result.stderr):
            self.assertNotIn("PRIVATE", stream)
            self.assertNotIn(str(self.root), stream)
        if status:
            self.assertEqual(result.stdout, "")
        return result.stdout

    def test_matches_real_zip(self):
        before = list(self.root.iterdir())
        lines = self.preview().splitlines()
        self.assertCountEqual(before, self.root.iterdir())
        output = self.root / "bundle.zip"
        subprocess.run([*self.args, "--output", output], check=True, capture_output=True)
        roles = ["--device + --test", "--media", "--log #1", "--log #2", "--replay"]
        with zipfile.ZipFile(output) as archive:
            self.assertEqual(lines[:-1], [
                f"{role} -> {item.filename} ({item.file_size} bytes)"
                for role, item in zip(roles, archive.infolist(), strict=True)])
        self.assertIn(f"5 entries, {output.stat().st_size} ZIP bytes", lines[-1])

    def test_no_content_access_or_staging(self):
        with (
            patch.object(sys, "argv", [*self.args[1:], "--dry-run"]),
            patch.object(Path, "open", side_effect=AssertionError("opened input")),
            patch.object(zipfile, "ZipFile", side_effect=AssertionError("opened archive")),
            patch.object(tempfile, "TemporaryDirectory", side_effect=AssertionError("staged")),
            redirect_stdout(StringIO()) as out,
        ):
            mbp.main()
            self.assertIn("Dry run", out.getvalue())

    def test_private_errors(self):
        self.preview("--dry-run=PRIVATE", status=2)
        self.preview("--unknown=PRIVATE", status=2)
        self.preview("--output", "PRIVATE.zip", status=2)
        self.assertFalse((self.root / "PRIVATE.zip").exists())
        self.preview("--log", "PRIVATE missing.log", status=2)
        self.preview("--device", "é" * 11000, status=2)
        self.preview(*(["--log", str(self.root / "PRIVATE first.log")] * 252), status=2)
        with (self.root / "PRIVATE steps.md").open("wb") as replay:
            replay.truncate(mbp.MAX_REPLAY + 1)
        self.preview(status=2)
