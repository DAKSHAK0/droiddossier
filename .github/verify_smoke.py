"""Check the runner's boot-screen bundle even when Python optimization is on."""
import json
from pathlib import Path
import sys
from zipfile import ZipFile


def verify(api):
    files = {
        "media/failure.png": "screen.png",
        "logs/1.log": "test.log",
        "replay.md": "replay.md",
    }
    with ZipFile("smoke.zip") as bundle:
        if bundle.namelist() != ["metadata.json", *files]:
            raise SystemExit("Unexpected smoke bundle entries")
        if bundle.testzip() is not None:
            raise SystemExit("Smoke bundle CRC failure")
        expected = {"device": f"Emulator API {api}", "test": "BootSmoke"}
        if json.loads(bundle.read("metadata.json")) != expected:
            raise SystemExit(f"Expected BootSmoke metadata for API {api}")
        for member, name in files.items():
            if bundle.read(member) != (Path("capture") / name).read_bytes():
                raise SystemExit(f"Capture mismatch in {member}")
        if b"capture complete" not in bundle.read("logs/1.log"):
            raise SystemExit("Missing DroidDossier capture marker")
        print(f"API {api} verified, marker found, PNG bytes:", bundle.getinfo("media/failure.png").file_size)


if __name__ == "__main__":
    verify(sys.argv[1])
