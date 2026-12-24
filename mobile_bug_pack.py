"""Package one Android test failure using only explicitly selected local files."""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import sys
import tempfile
import zipfile


MEDIA = {".png", ".jpg", ".jpeg", ".mp4", ".webm"}
MAX_ARCHIVE = 1024 ** 3
MAX_ENTRIES = 256
MAX_DIRECTORY = 64 * 1024
MAX_METADATA = 64 * 1024
MAX_REPLAY = 1024 ** 2


def check_directory(source):
    """Bound the directory before ZipFile allocates it. The writer has no ZIP comment."""
    size = source.seek(0, os.SEEK_END)
    if not 42 <= size <= MAX_ARCHIVE:
        raise ValueError("invalid ZIP size or archive exceeds 1 GiB")
    source.seek(-42, os.SEEK_END)
    # Standard end-of-central-directory record and preceding ZIP64 locator slot.
    locator, end, disk, start, count, total, length, offset, comment = struct.unpack(
        "<20s4s4H2IH", source.read(42))
    if (end != b"PK\x05\x06" or locator.startswith(b"PK\x06\x07") or
            disk or start or comment or count != total or offset + length != size - 22):
        raise ValueError("expected a single standard ZIP without a comment")
    if not 4 <= total <= MAX_ENTRIES or length > MAX_DIRECTORY:
        raise ValueError("expected 4 to 256 entries and at most 64 KiB of directory data")
    return total, offset, size


def check_headers(source, items, directory):
    """Confirm contiguous local records agree with the directory used by zipfile."""
    position = 0
    for item in items:
        source.seek(position)
        header = source.read(30)
        if len(header) != 30 or item.header_offset != position:
            raise ValueError("invalid ZIP member offset")
        signature, flags, method, crc, stored, size, name_len, extra = struct.unpack(
            "<4s2xHH4xIIIHH", header)
        name = item.orig_filename.encode("ascii")
        if (signature != b"PK\x03\x04" or flags or method or crc != item.CRC or
                stored != item.compress_size or size != item.file_size or
                name_len != len(name) or source.read(name_len) != name):
            raise ValueError(f"inconsistent local ZIP header for {item.orig_filename}")
        position += 30 + name_len + extra + size
        if position > directory:
            raise ValueError("member exceeds ZIP data area")
    if position != directory:
        raise ValueError("unexpected data before ZIP directory")


def read_text(archive, item):
    try:
        return archive.read(item).decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{item.orig_filename} must be UTF-8") from None


def metadata_object(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate metadata field")
    return fields


def inspect_bundle(path):
    """Return only validated entry names and sizes after all integrity checks."""
    if not path.is_file():
        raise ValueError("expected a regular ZIP file")
    with path.open("rb") as source:
        count, directory, archive_size = check_directory(source)
        with zipfile.ZipFile(source) as archive:
            items = archive.infolist()
            if len(items) != count:
                raise ValueError("inconsistent entry count")
            media = items[1].orig_filename
            logs = [f"logs/{n}.log" for n in range(1, count - 2)]
            expected = ["metadata.json", media, *logs, "replay.md"]
            if (media not in {"media/failure" + ext for ext in MEDIA} or
                    [item.orig_filename for item in items] != expected):
                raise ValueError("expected metadata, one media file, numbered logs and replay.md")
            for item in items:
                kind = stat.S_IFMT(item.external_attr >> 16)
                if (kind not in (0, stat.S_IFREG) or item.external_attr & 0x10 or
                        item.flag_bits or item.compress_type != zipfile.ZIP_STORED or
                        not item.file_size or item.file_size != item.compress_size):
                    raise ValueError("expected nonempty, uncompressed regular files")
            if items[0].file_size > MAX_METADATA or items[-1].file_size > MAX_REPLAY:
                raise ValueError("metadata exceeds 64 KiB or replay exceeds 1 MiB")

            check_headers(source, items, directory)
            metadata = json.loads(read_text(archive, items[0]),
                                  object_pairs_hook=metadata_object)
            if (not isinstance(metadata, dict) or set(metadata) != {"device", "test"} or
                    not all(isinstance(v, str) and v.strip() for v in metadata.values())):
                raise ValueError("metadata must contain only nonblank device and test strings")
            if not read_text(archive, items[-1]).strip():
                raise ValueError("empty replay instructions")
            # Reading each member to EOF checks its CRC. Never buffer a whole recording.
            for item in items[1:-1]:
                with archive.open(item) as member:
                    while member.read(64 * 1024):
                        pass
    return archive_size, {item.orig_filename: item.file_size for item in items}


def check_bundle(path):
    """Validate the complete ZIP before publication or on receipt."""
    _, entries = inspect_bundle(path)
    return len(entries)


def report(path):
    """Verify a bundle offline and summarize its entries without displaying contents."""
    size, entries = inspect_bundle(path)
    logs = [n for name, n in entries.items() if name.startswith("logs/")]
    print("DroidDossier bundle report")
    print(f"{len(entries)} entries, {size} ZIP bytes")
    print(f"Log files: {len(logs)} ({sum(logs)} bytes)")
    print("Bundle format and CRC checks passed.")
    print()
    for name, length in entries.items():
        print(f"  {name:<24} {length:>10} bytes")
    print()
    print("Warnings")
    print("  Sender identity and device origin are unverified.")
    print("  Media type comes from the extension. Media was not decoded.")
    print("  Files may contain sensitive data. Review locally before sharing.")


def verify(path):
    """Check a received bundle in place without extracting or executing anything."""
    count = check_bundle(path)
    print(f"Verified {count} entries in {path}")


def select_logs(logs, omitted):
    """Filter by original argument position before touching any log paths."""
    excluded = set(omitted)
    if any(index < 1 or index > len(logs) for index in excluded):
        raise ValueError("--omit-log must identify an existing --log starting at 1")
    selected = {i: path for i, path in enumerate(logs, 1) if i not in excluded}
    if not selected:
        raise ValueError("keep at least one log")
    if len(selected) > MAX_ENTRIES - 3:
        raise ValueError(f"expected at most {MAX_ENTRIES - 3} included logs")
    return selected


def plan(args, selected):
    """Build the ordered inventory from file attributes and bounded CLI metadata."""
    suffix = args.media.suffix.lower()
    if suffix not in MEDIA:
        raise ValueError("expected PNG, JPEG, MP4 or WebM media")
    files = {f"media/failure{suffix}": args.media}
    for index, log in enumerate(selected.values(), 1):
        files[f"logs/{index}.log"] = log
    files["replay.md"] = args.replay

    metadata = {"device": args.device.strip(), "test": args.test.strip()}
    if not all(metadata.values()):
        raise ValueError("device and test must be nonblank")
    if args.output and args.output.suffix.lower() != ".zip":
        raise ValueError("output must end in .zip")

    if sum(map(len, metadata.values())) > MAX_METADATA:
        raise ValueError("metadata exceeds 64 KiB")
    encoded = (json.dumps(metadata, indent=2) + "\n").encode("utf-8")
    if len(encoded) > MAX_METADATA:
        raise ValueError("metadata exceeds 64 KiB")
    sizes = {"metadata.json": len(encoded)}
    for name, path in files.items():
        try:
            info = path.lstat()
        except OSError:
            raise ValueError(f"cannot inspect input for {name}") from None
        if not stat.S_ISREG(info.st_mode) or not info.st_size:
            raise ValueError(f"expected a nonempty regular file for {name}")
        sizes[name] = info.st_size
    if sizes["replay.md"] > MAX_REPLAY:
        raise ValueError("replay exceeds 1 MiB")

    # The stored ZIP has ASCII names, no extras or comments and no ZIP64 records.
    directory = sum(46 + len(name) for name in sizes)
    if directory > MAX_DIRECTORY:
        raise ValueError("ZIP directory exceeds 64 KiB")
    total = 22 + directory + sum(30 + len(name) + size for name, size in sizes.items())
    if total > MAX_ARCHIVE:
        raise ValueError("archive exceeds 1 GiB including ZIP headers")
    return files, encoded, sizes, total


def warn_duplicate_logs(logs, excluded):
    """Compare path arguments without resolving or inspecting excluded files."""
    groups = {}
    cwd = Path.cwd()
    for index, path in enumerate(logs, 1):
        # Collapse ".." only in the warning key. Symlinks can change its meaning.
        key = Path(os.path.normpath(cwd / path))
        groups.setdefault(key, []).append(index)
    for indices in groups.values():
        if len(indices) < 2:
            continue
        positions = ", ".join(f"#{i}" for i in indices)
        kept = ", ".join(f"#{i}" for i in indices if i not in excluded)
        spellings = {cwd / logs[i - 1] for i in indices}
        label = "Possible duplicate" if len(spellings) > 1 else "Duplicate"
        print(f"Warning: {label} log path {positions}. Still included: {kept or 'none'}.")
        if kept:
            print("  Use --omit-log N for each unwanted position. Keep at least one log.")


def disclose(inventory, logs, omitted):
    """Explain inclusion rules using generated names and argument numbers only."""
    print("Included by the current selection")
    for role, name in inventory.items():
        reason = "required labels" if name == "metadata.json" else "explicitly selected, copied as supplied"
        print(f"  {role} -> {name} ({reason})")
    print("Omitted")
    excluded = set(omitted)
    for index in sorted(excluded):
        print(f"  --log #{index} (excluded by --omit-log {index})")
    print("  Source paths as entry names (fixed ZIP names only)")
    print("  Unselected files and diagnostics (no automatic collection)")
    warn_duplicate_logs(logs, excluded)
    print("No ZIP written. No content inspection or redaction.")
    print("Review retained files and labels for sensitive data before packing.")
    if omitted:
        print("Keep the same log order and --omit-log options when packing. Choices are not saved.")


def pack(args):
    selected = select_logs(args.log, args.omit_log)
    files, encoded, sizes, total = plan(args, selected)
    if args.dry_run or args.disclosure:
        roles = ["--device + --test", "--media", *(f"--log #{i}" for i in selected), "--replay"]
        inventory = dict(zip(roles, sizes, strict=True))
        if args.disclosure:
            disclose(inventory, args.log, args.omit_log)
        else:
            for role, name in inventory.items():
                print(f"{role} -> {name} ({sizes[name]} bytes)")
            print(f"Dry run: {len(sizes)} entries, {total} ZIP bytes. No input contents read or ZIP written.")
        return

    # Stage on the destination filesystem. Linking fails if the name exists.
    with tempfile.TemporaryDirectory(dir=args.output.parent) as folder:
        staged = Path(folder) / "bundle.zip"
        with zipfile.ZipFile(staged, "x") as archive:
            archive.writestr(zipfile.ZipInfo("metadata.json"), encoded)
            for name, path in files.items():
                info = zipfile.ZipInfo(name)
                info.file_size = sizes[name]
                with path.open("rb") as source, archive.open(info, "w") as target:
                    shutil.copyfileobj(source, target)
        count = check_bundle(staged)
        os.link(staged, args.output)
    print(f"Verified {count} entries in {args.output}")


class PreviewParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse may echo private tokens from malformed arguments.
        super().error("choose one of --dry-run, --disclosure or --output and check arguments (see --help)")


class ReportParser(argparse.ArgumentParser):
    def error(self, message):
        super().error("expected one ZIP path (see --help)")


def main():
    if sys.argv[1:2] in (["verify"], ["report"]):
        command = sys.argv[1]
        action = report if command == "report" else verify
        parser_class = ReportParser if command == "report" else argparse.ArgumentParser
        parser = parser_class(prog=f"{Path(sys.argv[0]).name} {command}",
                              description=action.__doc__)
        parser.add_argument("bundle", type=Path)
        args = parser.parse_args(sys.argv[2:])
        try:
            action(args.bundle)
        except (OSError, ValueError, RecursionError, EOFError, NotImplementedError,
                struct.error, zipfile.BadZipFile) as exc:
            if command == "report":
                # Library errors may include a private path or untrusted member name.
                if isinstance(exc, OSError):
                    reason = "cannot read the ZIP file"
                elif isinstance(exc, zipfile.BadZipFile):
                    reason = "ZIP structure or CRC check failed"
                else:
                    reason = "invalid or unsupported bundle"
                parser.exit(2, f"report error: {reason}. No inventory shown.\n")
            parser.error(str(exc) or "invalid ZIP")
        return

    preview = any(arg.split("=", 1)[0] in {"--dry-run", "--disclosure"} for arg in sys.argv[1:])
    parser_class = PreviewParser if preview else argparse.ArgumentParser
    parser = parser_class(
        allow_abbrev=False,
        description=__doc__, epilog="Use %(prog)s verify BUNDLE.zip for a short check "
        "or %(prog)s report BUNDLE.zip for an inventory and warnings.")
    parser.add_argument("--media", required=True, type=Path, help="PNG, JPEG, MP4 or WebM")
    parser.add_argument("--log", required=True, type=Path, action="append",
                        help="test log (repeat for more)")
    parser.add_argument("--omit-log", type=int, action="append", default=[], metavar="N",
                        help="exclude the Nth --log, starting at 1 (repeatable)")
    parser.add_argument("--device", required=True, help="model and Android API level")
    parser.add_argument("--test", required=True, help="failing test identifier")
    parser.add_argument("--replay", required=True, type=Path, help="UTF-8 replay steps")
    destination = parser.add_mutually_exclusive_group(required=True)
    destination.add_argument("--output", type=Path, help="new ZIP path")
    destination.add_argument("--disclosure", action="store_true",
                             help="explain included and omitted evidence without writing a ZIP")
    destination.add_argument("--dry-run", action="store_true",
                             help="show planned entries and sizes without opening input files")
    args = parser.parse_args()
    try:
        pack(args)
    except (OSError, ValueError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        if args.dry_run or args.disclosure:
            parser.exit(2, f"preview error: {exc}\n")
        parser.error(str(exc))


if __name__ == "__main__":
    main()
