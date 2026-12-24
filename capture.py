"""Opt-in screenshot capture for one explicitly selected local Android emulator."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile
import zlib


def adb(step, *args):
    try:
        result = subprocess.run(["adb", *args], capture_output=True, timeout=20)
    except FileNotFoundError:
        raise ValueError("Install Android SDK Platform Tools and add adb to PATH.") from None
    except subprocess.TimeoutExpired:
        raise ValueError(f"{step} timed out. Check emulator responsiveness and retry.") from None
    if result.returncode:
        raise ValueError(f"{step} failed. Check the target with adb devices -l.")
    return result.stdout


def valid_png_chunks(image):
    """Check screenshot framing and chunk checksums without decoding pixels."""
    if not image.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    data = memoryview(image)
    offset = 8
    has_pixels = False
    while offset + 12 <= len(data):
        size = int.from_bytes(data[offset:offset + 4], "big")
        kind = data[offset + 4:offset + 8]
        end = offset + 8 + size
        if end + 4 > len(data):
            return False
        if zlib.crc32(data[offset + 4:end]) != int.from_bytes(data[end:end + 4], "big"):
            return False
        if offset == 8 and (kind != b"IHDR" or size != 13):
            return False
        if kind == b"IDAT" and size:
            has_pixels = True
        if kind == b"IEND":
            return has_pixels and size == 0 and end + 4 == len(data)
        offset = end + 4
    return False


def require_unused(folder):
    if folder.exists() or folder.is_symlink():
        raise ValueError("Move the existing capture path outside the repository before retrying.")


def capture(serial):
    if not re.fullmatch(r"emulator-[0-9]+", serial):
        raise ValueError("Select a local emulator serial such as emulator-5554.")
    for key in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS"):
        if os.environ.get(key):
            raise ValueError(f"Unset {key} to use the default local adb server.")
    folder = Path("capture")
    require_unused(folder)

    rows = [line.split() for line in adb("Emulator discovery", "devices").splitlines()]
    states = [row[1] for row in rows if len(row) >= 2 and row[0] == serial.encode()]
    if not states:
        raise ValueError("Emulator missing. Start it and confirm its serial with adb devices -l.")
    if states == [b"unauthorized"]:
        raise ValueError("Unauthorized. Check the debugging prompt on your test emulator.")
    if states == [b"offline"]:
        raise ValueError("Emulator offline. Wait for it to reconnect or restart the emulator.")
    if states != [b"device"]:
        raise ValueError("Cannot identify one ready emulator. Check adb devices -l.")

    target = ("-s", serial)
    if adb("Boot check", *target, "shell", "getprop", "sys.boot_completed").strip() != b"1":
        raise ValueError("Boot incomplete. Wait for the Android home screen and retry.")
    api = adb("API level check", *target, "shell", "getprop", "ro.build.version.sdk").strip()
    if not api.isdigit():
        raise ValueError("Missing API level. Check ro.build.version.sdk on the emulator.")
    image = adb("Screenshot capture", *target, "exec-out", "screencap", "-p")
    if not valid_png_chunks(image):
        raise ValueError("Invalid or incomplete PNG. Retry capture on the unlocked emulator.")

    # Keep partial files private and on the same filesystem for atomic publication.
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".capture-stage-") as temp:
        ready = Path(temp) / "ready"
        ready.mkdir(mode=0o700)
        (ready / "screen.png").write_bytes(image)
        (ready / "device.txt").write_bytes(b"Emulator API " + api + b"\n")
        require_unused(folder)
        ready.rename(folder)
    print("Review capture/screen.png and capture/device.txt before packing.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial", help="local emulator serial from adb devices -l")
    try:
        capture(parser.parse_args().serial)
    except (OSError, ValueError) as error:
        parser.error(str(error))
