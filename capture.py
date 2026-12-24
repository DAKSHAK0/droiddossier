"""Opt-in screenshot capture for one explicitly selected local Android emulator."""
import argparse
from pathlib import Path
import re
import subprocess


def adb(*args):
    try:
        result = subprocess.run(["adb", *args], capture_output=True, timeout=20)
    except FileNotFoundError:
        raise ValueError("Install Android SDK Platform Tools and add adb to PATH.") from None
    except subprocess.TimeoutExpired:
        raise ValueError("adb timed out. Check emulator responsiveness and retry.") from None
    if result.returncode:
        raise ValueError(f"adb {args[-1]} failed. Check the target with adb devices -l.")
    return result.stdout


def capture(serial):
    if not re.fullmatch(r"emulator-[0-9]+", serial):
        raise ValueError("Select a local emulator serial such as emulator-5554.")
    folder = Path("capture")
    if folder.exists():
        raise ValueError("Move the existing capture directory before retrying.")

    rows = [line.split() for line in adb("devices").splitlines()]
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
    if adb(*target, "shell", "getprop", "sys.boot_completed").strip() != b"1":
        raise ValueError("Boot incomplete. Wait for the Android home screen and retry.")
    api = adb(*target, "shell", "getprop", "ro.build.version.sdk").strip()
    if not api.isdigit():
        raise ValueError("Missing API level. Check ro.build.version.sdk on the emulator.")
    image = adb(*target, "exec-out", "screencap", "-p")
    if not (image.startswith(b"\x89PNG\r\n\x1a\n") and
            image.endswith(b"\x00\x00\x00\x00IEND\xae\x42\x60\x82")):
        raise ValueError("Invalid or incomplete PNG. Retry capture on the unlocked emulator.")

    folder.mkdir(mode=0o700)
    (folder / "screen.png").write_bytes(image)
    (folder / "device.txt").write_bytes(b"Emulator API " + api + b"\n")
    print("Review capture/screen.png and capture/device.txt before packing.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial", help="local emulator serial from adb devices -l")
    try:
        capture(parser.parse_args().serial)
    except (OSError, ValueError) as error:
        parser.error(str(error))
