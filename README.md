# Mobile Bug Pack

Collect one Android test failure into a local ZIP. Start with an existing screenshot or recording, the relevant logs and a short manual replay recipe. The offline packer never connects to a device, runs the recipe or sends files anywhere.

## Quickstart

Use Python 3.10+ on Linux or macOS with a local filesystem supporting hard links. For offline packing and verification on Windows, use Python 3.13 on NTFS. In PowerShell, replace `python3` with `python` and enter the pack command on one line without the trailing backslashes. No pip dependencies. From the extracted project directory, run once with a fresh output name.

```sh
python3 mobile_bug_pack.py --media sample/failure.png --log sample/test.log \
  --device "Mock API 35" --test CheckoutTest.confirmOrder \
  --replay sample/replay.md --output failure.zip
python3 mobile_bug_pack.py verify failure.zip
python3 -m zipfile -l failure.zip
```

Expect `Verified 4 entries in failure.zip` twice, then a listing of these files.

| Entry | Contents |
| --- | --- |
| metadata.json | Device description and failing test name |
| media/failure.png | Mock checkout screen showing “Network unavailable” |
| logs/1.log | Mock assertion failure after five seconds |
| replay.md | Steps and expected offline behavior |

The sample is synthetic. No Android app is included. Run `python3 -m unittest -v` for the offline tests.

## One-minute demo with reusable evidence profiles

**Choose a QA handoff by name, preview the permitted ZIP entries and verify the result offline.** A local JSON profile selects logs by role, even when a test runner supplies them in a different order. For broader system service diagnostics and system messages, see [Android bugreport](https://developer.android.com/studio/debug/bug-report).

From the project root in a POSIX shell, try the same synthetic evidence twice. Preview both handoffs before writing either ZIP.

```sh
(
set -e
set -- --media sample/failure.png --log context=sample/context.log \
  --log assertion=sample/test.log --device "Mock API 35" \
  --test CheckoutTest.confirmOrder --replay sample/replay.md
python3 mobile_bug_pack.py profile sample/qa.json "$@" --preview
python3 mobile_bug_pack.py profile sample/triage.json "$@" --preview
out=$(mktemp -d ./handoff.XXXXXX)
for handoff in qa triage; do
  python3 mobile_bug_pack.py profile "sample/$handoff.json" "$@" --output "$out/$handoff.zip"
  python3 mobile_bug_pack.py verify "$out/$handoff.zip"
done
)
```

| Profile | Preview and verified ZIP | Logs in archive order |
| --- | --- | --- |
| [QA](sample/qa.json) | 5 entries | Assertion as `logs/1.log`, background sync as `logs/2.log` |
| [Triage](sample/triage.json) | 4 entries | Assertion as `logs/1.log` only |

Both keep `metadata.json`, `media/failure.png` and `replay.md`. The profile and role names stay local. Preview opens only the profile and checks input attributes and limits. It shows generated names and extensions only. Packing reads the selected files and verifies the ZIP before publication.

To reuse a selection, copy the triage profile and edit its ordered `logs` list.

```json
{"metadata":["device","test"],"media":"png","logs":["assertion"],"replay":true}
```

Use a UTF-8 JSON file up to 16 KiB with exactly these four keys. The bundle format requires both labels in the order shown, one media extension (`png`, `jpg`, `jpeg`, `mp4` or `webm`), replay enabled and 1–253 distinct log roles. Start roles with a lowercase ASCII letter and use up to 32 lowercase letters, digits, underscores or hyphens. Supply each required role once with `--log role=path`. Missing or duplicate roles and mismatched media extensions fail. Unlisted log roles are skipped without inspecting their files. Positional `--omit-log` applies only outside profile mode.

**Profiles do not redact content.** Check the role assignments and review every retained file and label. The same file can still be supplied under a permitted role. A received ZIP cannot prove which profile the sender used.

## Preview before packing

Replace `--output failure.zip` with `--dry-run` to list exactly which archive entries would be created and how many bytes they would use.

```sh
python3 mobile_bug_pack.py --dry-run --media sample/failure.png --log sample/test.log \
  --device "Mock API 35" --test CheckoutTest.confirmOrder --replay sample/replay.md
```

The preview maps each flag to its archive name, numbering logs in argument order. It reports sizes including ZIP overhead without printing source paths, device or test values, or file contents. Avoid secrets in command arguments because your shell may record them.

The preview uses file attributes and the encoded metadata size. It checks layout and size limits without opening inputs or creating an archive. It cannot check readability, replay text, disk space or subsequent file changes. Review and redact the actual inputs before packing.

## Decide what to share

**DroidDossier lets you choose evidence for one Android test failure, preview what will travel and verify the ZIP offline.**

Use [Android bugreport](https://developer.android.com/studio/debug/bug-report) when you need broader diagnostics such as system service state, error logs and system messages. DroidDossier packs only the files and labels you select. It does not collect those diagnostics automatically.

Try this before-and-after demo in a POSIX shell from the project root with a fresh output name. If `focused.zip` already exists, choose another name in the first line inside the subshell. Both logs are synthetic. The background sync log is accidentally selected twice, at positions 1 and 3. The failed assertion is at position 2.

```sh
(
bundle=focused.zip
set -e
set -- --media sample/failure.png --log sample/context.log --log sample/test.log \
  --log sample/context.log \
  --device "Mock API 35" --test CheckoutTest.confirmOrder --replay sample/replay.md

# Excluding only #1 still includes the background log at #3.
set -- "$@" --omit-log 1
python3 mobile_bug_pack.py "$@" --disclosure

# Exclude both occurrences and check the selection before packing.
set -- "$@" --omit-log 3
python3 mobile_bug_pack.py "$@" --disclosure
python3 mobile_bug_pack.py "$@" --output "$bundle"
python3 mobile_bug_pack.py report "$bundle"
)
```

The first warning says `Duplicate log path #1, #3. Still included: #3.` The second says `Still included: none.` for that pair and maps log #2 to `logs/1.log`. The final report should show one log and four entries. If a preview or packing fails, the demo stops before reporting on any existing ZIP. Repeat `--omit-log N` for additional exclusions. Positions start at 1 in the original argument order. Keep at least one log. The same selection applies to `--dry-run` and packing. The CLI saves no choices.

The disclosure view prints only roles, numbered positions, generated entry names and selection rules. It omits sizes, source paths, labels and file contents. It does **not** scan or redact data. Review retained labels, screenshots, logs and replay text before sharing.

A `Possible duplicate` warning means paths such as `sample/context.log` and `sample/../sample/context.log` match after simplifying `..`. This comparison never follows links or reads file contents. A symlink can make those paths refer to different files. Other aliases, hard links and copies can go undetected. Only explicit exclusions change the bundle.

## Verify a received bundle

Run `python3 mobile_bug_pack.py verify failure.zip` with Python 3.10+ and the received ZIP. No phone, adb or original inputs are needed. The command reads the ZIP in place without extracting files or executing replay instructions. Exit 0 means the ordered file names, local headers, CRCs, device and test strings, and nonblank UTF-8 replay passed. Invalid or unsupported bundles exit 2.

Packing and verification share the same limits. Include 1–253 numbered logs and allow at most 1 GiB for the complete ZIP including headers, 64 KiB each for the central directory and serialized JSON metadata, and 1 MiB for the replay file. ZIP64, encryption, archive comments and split archives are unsupported. The packer verifies the staged ZIP before publishing it. If validation fails, it exits with code 2 and leaves the destination untouched.

Verification cannot establish who created a bundle, whether a test ran on a device, or whether media and logs are safe to open.

## Read a bundle report

After the quickstart, run this command to inspect the finished ZIP offline.

```sh
python3 mobile_bug_pack.py report failure.zip
```

The report runs the same checks as `verify` and lists the four sample entries, their sizes, the total ZIP size and the number and combined size of logs. It reads files inside the ZIP to check CRCs without extracting them. The report omits the ZIP path, device and test values, file contents and log text.

Read the warnings before sharing. A passing report cannot authenticate the sender, prove device origin, decode media or detect secrets. If verification fails, the command exits 2 and prints an error to stderr without a partial inventory.

## Use your own failure

Replace the sample paths and labels. Use one PNG, JPEG, MP4 or WebM and repeat `--log` for additional logs, numbered in argument order. Write the replay file in UTF-8 with build, starting state, actions, timing and expected versus observed results. Use a new ZIP name in an existing directory. Invalid inputs and existing destinations exit with code 2.

### Optional emulator capture

Only run these commands if you choose to capture your own authorized test emulator. Install Android SDK Platform Tools, start an isolated emulator with synthetic data and no accounts, and pause on the failure. From the project root, use a POSIX shell. Choose the serial of an emulator listed as `device`. Stop if the target is offline or unauthorized. Use a fresh capture directory for each failure.

```sh
unset ADB_SERVER_SOCKET ANDROID_ADB_SERVER_ADDRESS
adb devices -l
python3 capture.py emulator-5554  # replace with your local emulator serial
```

The helper accepts only an explicit `emulator-<port>` serial. The first command clears server overrides in this shell before discovery. The helper checks adb state, boot completion and API level before requesting a screenshot. Each adb call times out after 20 seconds. If a check fails, follow the printed hint and retry. Move any previous capture directory outside the repository first. Renaming it inside the repository can expose captures to Git.

Continue only after success. Open capture/screen.png and check the complete image, including the status bar. Save a redacted failure excerpt from your test runner as capture/test.log and write capture/replay.md. Skip unrelated device logs. Run this from the same project root after replacing the example test name.

```sh
python3 mobile_bug_pack.py --media capture/screen.png --log capture/test.log \
  --device "$(cat capture/device.txt)" --test CheckoutTest.confirmOrder \
  --replay capture/replay.md --output checkout.zip
python3 -m zipfile -t checkout.zip
```

The helper publishes `capture/` only after both files are written. A hard kill can leave sensitive files in `.capture-stage-*/`. After the process stops, move any leftover staging directories outside the repository. Git ignores both paths. The helper checks PNG framing, image data presence and chunk checksums. It does not decode pixels. Always inspect the image.

## Boundaries

- Review and redact every input before packing. Files are copied verbatim without encryption or secret filtering. Use trusted, finished local files. Final-component symlinks are rejected.
- Media type is inferred from the extension. The tool does not decode media, parse logs or automate replay.
- The packer streams files into an uncompressed ZIP with fixed timestamps and generated relative names. It checks exact member names and CRCs before linking the result into place. Budget disk space for the full input size. CRCs detect accidental corruption and provide no authentication.

MIT licensed. See LICENSE.

## Optional hosted smoke test

In GitHub Actions select **Android emulator smoke → Run workflow** on main. Choose API **30** (default) or **34**. Pushes to the dedicated `smoke/android` branch use API 30. The 15-minute job boots a disposable AOSP x86_64 emulator on standard Ubuntu, captures the boot screen and a tagged log message, then checks the reported API against your selection, ZIP integrity, metadata and file contents. Screenshots, logs and bundles stay on the runner. Regular pushes to main and pull requests keep the offline tests.
