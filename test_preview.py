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

    def preview(self, *extra, status=0, mode="--dry-run"):
        result = subprocess.run([*self.args, mode, *extra], cwd=self.root,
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

    def test_disclosure_matches_filtered_archive(self):
        fourth = self.root / "PRIVATE fourth.log"
        fourth.write_bytes(b"PRIVATE fourth")
        self.args += ["--log", str(self.root / "PRIVATE absent.log"), "--log", str(fourth)]
        omit = ["--omit-log", "1", "--omit-log", "3"]
        before = list(self.root.iterdir())
        disclosure = self.preview(*omit, mode="--disclosure")
        preview = self.preview(*omit)
        self.assertCountEqual(before, self.root.iterdir())
        for index in (1, 3):
            self.assertIn(f"--log #{index} (excluded by --omit-log {index})", disclosure)
        for text in (preview, disclosure):
            self.assertIn("--log #2 -> logs/1.log", text)
            self.assertIn("--log #4 -> logs/2.log", text)
        self.assertIn("No content inspection or redaction", disclosure)
        self.assertIn("no automatic collection", disclosure)
        output = self.root / "bundle.zip"
        subprocess.run([*self.args, *omit, "--output", output], check=True, capture_output=True)
        self.assertIn(f"5 entries, {output.stat().st_size} ZIP bytes", preview)
        with zipfile.ZipFile(output) as archive:
            self.assertEqual(archive.read("logs/1.log"), b"PRIVATE content second.log")
            self.assertEqual(archive.read("logs/2.log"), fourth.read_bytes())
        self.assertNotIn(b"PRIVATE content first.log", output.read_bytes())

    def test_duplicate_log_disclosure_matches_packed_occurrences(self):
        first = self.root / "PRIVATE first.log"
        self.args.extend(["--log", "./PRIVATE first.log"])
        for label, omitted, expected, kept in [
            ("both", [], "#1, #3", [first, self.root / "PRIVATE second.log", first]),
            ("partial", ["--omit-log", "1"], "#3", [self.root / "PRIVATE second.log", first]),
            ("neither", ["--omit-log", "1", "--omit-log", "3"], "none",
             [self.root / "PRIVATE second.log"]),
        ]:
            with self.subTest(label=label):
                view = self.preview(*omitted, mode="--disclosure")
                self.assertIn(f"Duplicate log path #1, #3. Still included: {expected}.", view)
                self.assertIn("No content inspection or redaction", view)
                self.assertNotIn("Duplicate", self.preview(*omitted))
                output = self.root / f"{label}.zip"
                subprocess.run([*self.args, *omitted, "--output", output], cwd=self.root,
                               check=True, capture_output=True, timeout=10)
                with zipfile.ZipFile(output) as archive:
                    logs = [archive.read(n) for n in archive.namelist() if n.startswith("logs/")]
                    self.assertEqual(logs, [path.read_bytes() for path in kept])

    def test_parent_alias_warning_preserves_selection(self):
        (self.root / "PRIVATE subdir").mkdir()
        self.args.extend(["--log", "PRIVATE subdir/../PRIVATE first.log"])
        for omit, kept in [(["--omit-log", "1"], "#3"),
                           (["--omit-log", "1", "--omit-log", "3"], "none")]:
            with self.subTest(kept=kept):
                view = self.preview(*omit, mode="--disclosure")
                self.assertIn(f"Possible duplicate log path #1, #3. Still included: {kept}.", view)
        output = self.root / "result.zip"
        subprocess.run([*self.args, "--omit-log", "1", "--output", output],
                       cwd=self.root, check=True, capture_output=True, timeout=10)
        with zipfile.ZipFile(output) as archive:
            self.assertEqual(archive.read("logs/2.log"), b"PRIVATE content first.log")

    def test_alias_comparison_never_resolves_paths(self):
        paths = [Path("PRIVATE.log"), Path("missing/../PRIVATE.log")]
        with (
            patch.object(Path, "resolve", side_effect=AssertionError("resolved a link")),
            patch.object(Path, "stat", side_effect=AssertionError("inspected a file")),
            patch.object(Path, "open", side_effect=AssertionError("opened a file")),
            redirect_stdout(StringIO()) as out,
        ):
            mbp.warn_duplicate_logs(paths, {2})
        self.assertIn("Possible duplicate log path #1, #2. Still included: #1.", out.getvalue())
        self.assertNotIn("PRIVATE", out.getvalue())

    def test_fully_excluded_duplicate_needs_no_file(self):
        self.args.extend(["--log", "PRIVATE missing.log"] * 2)
        view = self.preview("--omit-log", "3", "--omit-log", "4", mode="--disclosure")
        self.assertIn("Duplicate log path #3, #4. Still included: none.", view)

    def test_invalid_omissions_never_publish(self):
        output = self.root / "PRIVATE.zip"
        for options in [("0",), ("3",), ("-1",), ("1", "--omit-log", "2")]:
            self.preview("--omit-log", *options, mode="--disclosure", status=2)
            result = subprocess.run([*self.args, "--omit-log", *options, "--output", output],
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(output.exists())
        for extra in [("--omit-log", "PRIVATE"), ("--dry-run",), ("--output", str(output))]:
            self.preview(*extra, mode="--disclosure", status=2)
        self.assertFalse(output.exists())

    def test_no_content_access_or_staging(self):
        for mode in ("--dry-run", "--disclosure"):
            with (
                self.subTest(mode=mode),
                patch.object(sys, "argv", [*self.args[1:], mode]),
                patch.object(Path, "open", side_effect=AssertionError("opened input")),
                patch.object(zipfile, "ZipFile", side_effect=AssertionError("opened archive")),
                patch.object(tempfile, "TemporaryDirectory", side_effect=AssertionError("staged")),
                redirect_stdout(StringIO()) as out,
            ):
                mbp.main()
                self.assertIn("--media -> media/failure.png", out.getvalue())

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
