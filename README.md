# Mobile Bug Pack

Collect one Android test failure into a local ZIP. Start with an existing screenshot or recording, the relevant logs and a short manual replay recipe. The CLI never connects to a device, runs the recipe or sends files anywhere.

## Quickstart

Use Python 3.10+ on Linux or macOS with a local filesystem supporting hard links. No pip dependencies. From the extracted project directory, run once with a fresh output name.

```sh
python3 mobile_bug_pack.py --media sample/failure.png --log sample/test.log \
  --device "Mock API 35" --test CheckoutTest.confirmOrder \
  --replay sample/replay.md --output failure.zip
python3 -m zipfile -t failure.zip
python3 -m zipfile -l failure.zip
```

Expect `Verified 4 entries in failure.zip`, then `Done testing` and a listing of these files.

| Entry | Contents |
| --- | --- |
| metadata.json | Device description and failing test name |
| media/failure.png | Mock checkout screen showing “Network unavailable” |
| logs/1.log | Mock assertion failure after five seconds |
| replay.md | Steps and expected offline behavior |

The sample is synthetic. No Android app is included. Run `python3 -m unittest -v` for the offline tests.

## Use your own failure

Replace the sample paths and labels. Use one PNG, JPEG, MP4 or WebM and repeat `--log` for additional logs, numbered in argument order. Write the replay file in UTF-8 with build, starting state, actions, timing and expected versus observed results. Use a new ZIP name in an existing directory. Invalid inputs and existing destinations exit with code 2.

### Optional emulator capture

Only run these commands if you choose to capture your own authorized test emulator. Install Android SDK Platform Tools, start an isolated emulator with synthetic data and no accounts, and pause on the failure. From the project root, use a POSIX shell. Choose the serial of an emulator listed as `device`. Stop if the target is offline or unauthorized. Use a fresh capture directory for each failure.

```sh
adb devices -l
serial=emulator-5554  # replace with your emulator serial
capture_failure() (
  set -eu
  umask 077
  mkdir capture
  cd capture
  test "$(adb -s "$serial" get-state)" = device
  api=$(adb -s "$serial" shell getprop ro.build.version.sdk | tr -d '\r')
  case "$api" in ''|*[!0-9]*) echo "Missing API level" >&2; exit 1 ;; esac
  adb -s "$serial" exec-out screencap -p > screen.png
  python3 -c 'from pathlib import Path
with Path("screen.png").open("rb") as f:
    if f.read(8) != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("Invalid screenshot header")'
  printf 'Emulator API %s\n' "$api" > device.txt
)
capture_failure
```

Continue only after success. Open capture/screen.png and check the complete image, including the status bar. Save a redacted failure excerpt from your test runner as capture/test.log and write capture/replay.md. Skip unrelated device logs. Run this from the same project root after replacing the example test name.

```sh
python3 mobile_bug_pack.py --media capture/screen.png --log capture/test.log \
  --device "$(cat capture/device.txt)" --test CheckoutTest.confirmOrder \
  --replay capture/replay.md --output checkout.zip
python3 -m zipfile -t checkout.zip
```

The capture directory is intentionally excluded from Git. The screenshot header check alone cannot detect a truncated image.

## Boundaries

- Review and redact every input before packing. Files are copied verbatim without encryption or secret filtering. Use trusted, finished local files. Final-component symlinks are rejected.
- Media type is inferred from the extension. The tool does not decode media, parse logs or automate replay.
- The packer streams files into an uncompressed ZIP with fixed timestamps and generated relative names. It checks exact member names and CRCs before linking the result into place. Budget disk space for the full input size. CRCs detect accidental corruption and provide no authentication.

MIT licensed. See LICENSE.
