"""Exercise local handoff policies with synthetic inputs only."""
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
CLI = [sys.executable, str(ROOT / "mobile_bug_pack.py")]


class ProfileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.log = self.root / "PRIVATE test=1.log"
        self.log.write_bytes((SAMPLE / "test.log").read_bytes())
        self.bundle = self.root / "PRIVATE bundle.zip"
        self.base = ["--media", SAMPLE / "failure.png", "--device", "PRIVATE device",
                     "--test", "PRIVATE test", "--replay", SAMPLE / "replay.md"]
        self.logs = ["--log", f"context={SAMPLE / 'context.log'}",
                     "--log", f"assertion={self.log}"]

    def invoke(self, profile, logs, *destination, status=0):
        result = subprocess.run([*CLI, "profile", profile, *self.base, *logs, *destination],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertNotIn("PRIVATE", result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    def test_handoffs_and_order(self):
        for name, logs in [("qa", ["test.log", "context.log"]), ("triage", ["test.log"])]:
            with self.subTest(name=name):
                profile = SAMPLE / (name + ".json")
                preview = self.invoke(profile, self.logs, "--preview")
                self.invoke(profile, self.logs, "--output", self.bundle)
                with zipfile.ZipFile(self.bundle) as archive:
                    self.assertEqual([line.split()[0] for line in preview.splitlines()], archive.namelist())
                    self.assertEqual(len(archive.namelist()), len(logs) + 3)
                    for i, log in enumerate(logs, 1):
                        self.assertEqual(archive.read(f"logs/{i}.log"), (SAMPLE / log).read_bytes())
                moved = self.root / (name + ".zip")
                self.bundle.rename(moved)
                subprocess.run([*CLI, "verify", moved], check=True, capture_output=True)
                self.invoke(profile, self.logs[2:] + self.logs[:2], "--output", self.bundle)
                self.assertEqual(moved.read_bytes(), self.bundle.read_bytes())
                self.bundle.unlink()

    def test_unlisted_missing_file_is_ignored_and_preview_opens_only_policy(self):
        profile = SAMPLE / "triage.json"
        logs = ["--log", "secret=PRIVATE-missing", *self.logs[2:]]
        out = io.StringIO()
        argv = [CLI[1], "profile", profile, *self.base, *logs, "--preview"]
        with profile.open("rb") as stream, patch.object(Path, "open", autospec=True,
                                                       return_value=stream) as opened:
            with patch.object(sys, "argv", list(map(str, argv))), contextlib.redirect_stdout(out):
                mbp.main()
            opened.assert_called_once_with(profile, "rb")
        self.assertEqual(out.getvalue().splitlines(), ["metadata.json (JSON)", "media/failure.png (PNG)",
                                                     "logs/1.log (LOG)", "replay.md (MD)"])
        self.assertEqual(list(self.root.iterdir()), [self.log])
        self.invoke(profile, logs, "--output", self.bundle)
        saved = self.bundle.read_bytes()
        self.invoke(profile, logs, "--output", self.bundle, status=2)
        self.assertEqual(self.bundle.read_bytes(), saved)

    def test_invalid_policy_never_falls_back(self):
        path = self.root / "PRIVATE.json"
        valid = json.loads((SAMPLE / "triage.json").read_text())
        invalid = [b'{"logs":["PRIVATE"],' + json.dumps(valid).encode()[1:],
                   b' ' * mbp.MAX_PROFILE + json.dumps(valid).encode(), b'{}', b'\xff']
        for changes in [dict(logs=[]), dict(logs=["assertion"] * 2), dict(logs=["../PRIVATE"]),
                        dict(media="mp4"), dict(replay=1), dict(metadata=["device"]), dict(extra=True)]:
            invalid.append(json.dumps({**valid, **changes}).encode())
        for i, raw in enumerate(invalid):
            with self.subTest(case=i):
                path.write_bytes(raw)
                self.assertFalse(self.invoke(path, self.logs, "--preview", status=2))
                self.invoke(path, self.logs, "--output", self.bundle, status=2)
                self.assertFalse(self.bundle.exists())

    def test_invalid_roles_and_mixed_modes(self):
        for logs in [self.logs[:2], self.logs * 2, self.logs + ["--log", "PRIVATE"],
                     self.logs + ["--omit-log", "1"], self.logs + ["--preview"]]:
            self.invoke(SAMPLE / "triage.json", logs, "--output", self.bundle, status=2)
            self.assertFalse(self.bundle.exists())
