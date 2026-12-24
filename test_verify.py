"""Offline recipient checks using the public CLI."""
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile

from mobile_bug_pack import MAX_ARCHIVE, MAX_METADATA, MAX_REPLAY

ROOT = Path(__file__).resolve().parent
CLI = ROOT / "mobile_bug_pack.py"
SAMPLE = ROOT / "sample"


class VerifyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cwd = Path(folder.name)
        self.bundle = self.cwd / "received.zip"
        self.files = [
            ("metadata.json", b'{"device":"Mock API 34","test":"Example"}'),
            ("media/failure.png", (SAMPLE / "failure.png").read_bytes()),
            ("logs/1.log", b"mock failure"),
            ("replay.md", b"Open the example"),
        ]

    def build(self, entries, compression=zipfile.ZIP_STORED):
        with zipfile.ZipFile(self.bundle, "w", compression) as archive:
            for name, data in entries:
                archive.writestr(name, data)

    def check(self, status=2, command="verify"):
        before = self.bundle.stat()
        result = subprocess.run([sys.executable, CLI, command, self.bundle],
                                cwd=self.cwd, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, status, result)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(list(self.cwd.iterdir()), [self.bundle])
        self.assertEqual(before.st_mtime_ns, self.bundle.stat().st_mtime_ns)
        if status:
            self.assertFalse(result.stdout)
            self.assertIn("error:", result.stderr)
        return result

    def test_report_inventory_and_privacy(self):
        self.bundle = self.cwd / "PRIVATE sender.zip"
        entries = [
            ("metadata.json", b'{"device":"PRIVATE phone","test":"PRIVATE test"}'),
            ("media/failure.mp4", b"PRIVATE recording"),
            ("logs/1.log", b"PRIVATE first"),
            ("logs/2.log", b"PRIVATE second log"),
            ("replay.md", b"PRIVATE replay"),
        ]
        self.build(entries)
        original = self.bundle.read_bytes()
        result = self.check(0, "report")
        self.assertEqual(self.bundle.read_bytes(), original)
        self.assertEqual(result.stderr, "")
        self.assertNotIn("PRIVATE", result.stdout)
        self.assertNotIn(str(self.cwd), result.stdout)
        self.assertIn(f"5 entries, {len(original)} ZIP bytes", result.stdout)
        self.assertIn("Log files: 2 (31 bytes)", result.stdout)
        self.assertIn("CRC checks passed", result.stdout)
        self.assertIn("Sender identity and device origin are unverified", result.stdout)
        self.assertIn("not decoded", result.stdout)
        self.assertIn("sensitive data", result.stdout)
        rows = [line.split() for line in result.stdout.splitlines()
                if line.startswith("  ") and line.endswith(" bytes")]
        self.assertEqual(rows, [[name, str(len(data)), "bytes"] for name, data in entries])

        # Damage the last log only. No inventory should appear before all CRCs pass.
        damaged = original.replace(b"PRIVATE second log", b"PRIVATE SECOND LOG")
        self.bundle.write_bytes(damaged)
        failure = self.check(2, "report")
        self.assertEqual(self.bundle.read_bytes(), damaged)
        self.assertIn("CRC", failure.stderr)
        self.assertNotIn("PRIVATE", failure.stderr)

    def test_report_rejects_unsupported_bundle_without_echoing_values(self):
        self.bundle = self.cwd / "PRIVATE path.zip"
        self.build(self.files + [("../PRIVATE extra", b"PRIVATE contents")])
        failure = self.check(2, "report")
        self.assertNotIn("PRIVATE", failure.stderr)
        self.assertIn("No inventory shown", failure.stderr)
        bad_args = subprocess.run([sys.executable, CLI, "report", self.bundle, "PRIVATE"],
                                  text=True, capture_output=True, timeout=10)
        self.assertEqual(bad_args.returncode, 2)
        self.assertNotIn("PRIVATE", bad_args.stderr + bad_args.stdout)

    def test_packer_round_trip(self):
        for suffix in (".png", ".mp4"):
            with self.subTest(suffix=suffix):
                media = self.cwd / ("source" + suffix)
                media.write_bytes(self.files[1][1] if suffix == ".png" else b"stub" * 50000)
                subprocess.run([sys.executable, CLI, "--media", media,
                                "--log", SAMPLE / "test.log", "--log", SAMPLE / "test.log",
                                "--replay", SAMPLE / "replay.md", "--device", "Mock API 34",
                                "--test", "Example", "--output", self.bundle], check=True,
                               capture_output=True)
                media.unlink()
                before = self.bundle.read_bytes()
                self.assertIn("Verified 5 entries", self.check(0).stdout)
                self.assertEqual(self.bundle.read_bytes(), before)
                self.bundle.unlink()

    def test_member_contract(self):
        meta, media, log, recipe = self.files
        link = zipfile.ZipInfo("logs/1.log")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for entries in [
            [meta, media, recipe], [meta, media, log, log, recipe],
            [meta, media, ("logs/2.log", b"x"), recipe],
            [meta, ("media/failure.exe", b"x"), log, recipe],
            [meta, media, ("../outside", b"x"), recipe],
            [meta, media, (link, b"../target"), recipe],
            [meta, media, ("logs/1.log", b""), recipe],
            [*self.files, ("extra", b"x")],
        ]:
            with self.subTest(names=[name for name, _ in entries]):
                with warnings.catch_warnings():
                    warnings.filterwarnings("ignore", "Duplicate name:", UserWarning)
                    self.build(entries)
                self.check()

    def test_text_contract(self):
        for data in [b'{}', b'null', b'{"device":1,"test":"X"}', b'{"device":" ","test":"X"}',
                     b'{"device":"a","test":"x","test":"y"}', b'{', b'\xff',
                     b'[' * 2000, b'x' * (MAX_METADATA + 1)]:
            self.build([("metadata.json", data), *self.files[1:]])
            self.check()
        for data in [b" \n", b"\xff", b"x" * (MAX_REPLAY + 1)]:
            self.build([*self.files[:-1], ("replay.md", data)])
            self.check()

    def test_corruption_and_limits(self):
        self.build(self.files)
        original = self.bundle.read_bytes()
        self.bundle.write_bytes(original.replace(b"mock failure", b"mock FAILURE"))
        self.assertIn("CRC", self.check().stderr)
        for offset in (6, 8, 14, 18, 22):
            with self.subTest(offset=offset):
                damaged = bytearray(original)
                damaged[offset] ^= 8
                self.bundle.write_bytes(damaged)
                self.assertIn("local ZIP header", self.check().stderr)
        self.bundle.write_bytes(original[:-10])
        self.check()
        self.build(self.files, zipfile.ZIP_DEFLATED)
        self.check()
        self.build(self.files + [("x" * 33000, b"x"), ("y" * 33000, b"y")])
        self.assertIn("directory", self.check().stderr)
        with self.bundle.open("wb") as sparse:
            sparse.truncate(MAX_ARCHIVE + 1)
        self.assertIn("1 GiB", self.check().stderr)
