#!/usr/bin/env python3
"""Exercise journaled Cabinet deployment exclusively in a disposable fixture.

No live prefix is accepted by the CLI. This tests file ownership, original
symlink restoration, conflict rejection and recovery, not Wine registry changes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.neuralhub_lzms import build_cabinet_proxy as cabinet

NAMES = ("cabinet.dll", "cabinet_original.dll", "amdnr_lzms.dll")


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            sha.update(chunk)
    return sha.hexdigest()


def exists(path):
    return path.exists() or path.is_symlink()


def state(path):
    if path.is_symlink():
        if not path.is_file():
            raise ValueError("Cabinet link does not target a regular file: " + str(path))
        return {"kind": "symlink", "link": os.readlink(path), "sha256": digest(path)}
    if path.is_file():
        return {"kind": "file", "sha256": digest(path)}
    if exists(path):
        raise ValueError("Unexpected target type: " + str(path))
    return {"kind": "absent"}


def read_json(path, maximum=1024**2):
    """Read a bounded journal object without accepting redirected paths."""
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError(f"Redirected transaction path: {path}")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
            raise ValueError(f"Invalid transaction file: {path}")
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError(f"Oversized transaction file: {path}")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid transaction object: {path}")
    return data


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def copy_new(source, target):
    with source.open("rb") as incoming, target.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing)
        os.fchmod(outgoing.fileno(), stat.S_IMODE(os.fstat(incoming.fileno()).st_mode))
        outgoing.flush()
        os.fsync(outgoing.fileno())


def atomic_json(path, record):
    fd, name = tempfile.mkstemp(prefix=".journal-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(record, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        sync_dir(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


class Fixture:
    """All mutable paths are created internally; no external prefix argument."""

    def __init__(self, scratch, sources):
        self.root = scratch
        self.system = scratch / "pfx/drive_c/windows/system32"
        self.system.mkdir(parents=True)
        self.original = scratch / "original-cabinet.dll"
        copy_new(sources["cabinet_original.dll"], self.original)
        self.journal = scratch / "journal"
        self.sources = sources
        self.target = self.system / "cabinet.dll"

    def install(self, *, interrupt_after=None):
        if exists(self.journal):
            raise ValueError("Transaction already exists.")
        before = {name: state(self.system / name) for name in NAMES}
        if before["cabinet.dll"].get("sha256") != cabinet.ORIGINAL_SHA:
            raise ValueError("Unreviewed original Cabinet.")
        if any(before[name]["kind"] != "absent" for name in NAMES[1:]):
            raise ValueError("Conflicting aliases; nothing changed.")
        self.journal.mkdir(mode=0o700)
        record = {"schema": 1, "before": before,
                  "after": {name: {"kind": "file", "sha256": digest(self.sources[name])}
                            for name in NAMES}, "phase": "prepared"}
        if before["cabinet.dll"]["kind"] == "file":
            copy_new(self.target, self.journal / "original.dll")
        for name in NAMES:
            copy_new(self.sources[name], self.journal / name)
            if digest(self.journal / name) != record["after"][name]["sha256"]:
                raise ValueError("Source changed during copy.")
        atomic_json(self.journal / "receipt.json", record)
        # Install aliases first, then replace the original path atomically.
        for index, name in enumerate((*NAMES[1:], NAMES[0]), 1):
            target = self.system / name
            if state(target) != before[name]:
                raise ValueError("Target changed during transaction.")
            pending = self.journal / name
            if name == "cabinet.dll":
                os.replace(pending, target)
            else:
                os.link(pending, target)
            sync_dir(self.system)
            if interrupt_after == index:
                return
        record["phase"] = "installed"
        atomic_json(self.journal / "receipt.json", record)

    def rollback(self):
        record = json.loads((self.journal / "receipt.json").read_text())
        before, after = record["before"], record["after"]
        # Validate all targets before changing any of them. A partial install
        # can contain a mix of original and installed states.
        current = {name: state(self.system / name) for name in NAMES}
        if any(current[name] not in (before[name], after[name]) for name in NAMES):
            raise ValueError("External modification; refusing rollback.")
        original = before["cabinet.dll"]
        if current["cabinet.dll"] != original:
            pending = self.journal / "restore.dll"
            if exists(pending):
                raise ValueError("Unexpected recovery file.")
            if original["kind"] == "symlink":
                # Resolve relative original links from their eventual location.
                link = Path(original["link"])
                source = link if link.is_absolute() else self.system / link
                if digest(source) != original["sha256"]:
                    raise ValueError("Original symlink destination changed.")
                pending.symlink_to(original["link"])
            else:
                backup = self.journal / "original.dll"
                if digest(backup) != original["sha256"]:
                    raise ValueError("Original backup changed.")
                copy_new(backup, pending)
            os.replace(pending, self.target)
            sync_dir(self.system)
        for name in NAMES[1:]:
            if current[name] == after[name]:
                (self.system / name).unlink()
        sync_dir(self.system)
        if any(state(self.system / name) != before[name] for name in NAMES):
            raise ValueError("Restoration verification failed.")
        record["phase"] = "restored"
        atomic_json(self.journal / "receipt.json", record)


def sources_for(bundle):
    bundle = bundle.expanduser().absolute()
    if any(p.is_symlink() for p in (bundle, *bundle.parents)):
        raise ValueError("Redirected bundle.")
    receipt = bundle / "linux-compatibility.json"
    if receipt.is_symlink() or receipt.stat().st_size > 262144:
        raise ValueError("Unsafe bundle receipt.")
    record = json.loads(receipt.read_text())
    if record.get("status") != "compatibility_bundle_prepared":
        raise ValueError("Unprepared bundle.")
    sources = {}
    for name in NAMES:
        path = bundle / "cabinet" / name
        if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
            raise ValueError("Unsafe source: " + name)
        if digest(path) != record["files"].get("cabinet/" + name):
            raise ValueError("Modified source: " + name)
        sources[name] = path
    if record.get("cabinet_sha256", record["files"]["cabinet/cabinet_original.dll"]) != digest(sources["cabinet_original.dll"]):
        raise ValueError("Cabinet original receipt mismatch.")
    return sources


def exercise(bundle):
    sources = sources_for(bundle)
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-cabinet-transaction-") as work:
        root = Path(work)
        for name, symlink, interruption in (
            ("regular_restore", False, None),
            ("symlink_restore", True, None),
            ("interrupted_alias_one", True, 1),
            ("interrupted_alias_two", True, 2),
            ("interrupted_original_replace", True, 3),
        ):
            fixture = Fixture(root / name, sources)
            if symlink:
                fixture.target.symlink_to(os.path.relpath(fixture.original, fixture.system))
            else:
                copy_new(fixture.original, fixture.target)
            before = state(fixture.target)
            fixture.install(interrupt_after=interruption)
            fixture.rollback()
            fixture.rollback()  # idempotent restoration
            if state(fixture.target) != before or any(exists(fixture.system / n) for n in NAMES[1:]):
                raise ValueError("Fixture restoration failed: " + name)
            results[name] = True
        fixture = Fixture(root / "conflict", sources)
        fixture.target.symlink_to(fixture.original)
        unknown = fixture.system / NAMES[1]
        unknown.write_bytes(b"unknown")
        try:
            fixture.install()
        except ValueError:
            if unknown.read_bytes() != b"unknown" or exists(fixture.journal):
                raise ValueError("Conflict was modified.")
        else:
            raise ValueError("Conflict not rejected.")
        results["unknown_alias_preserved"] = True
        fixture = Fixture(root / "modified", sources)
        fixture.target.symlink_to(fixture.original)
        fixture.install()
        changed = fixture.system / NAMES[2]
        changed.unlink()
        changed.write_bytes(b"changed")
        snapshot = {n: state(fixture.system / n) for n in NAMES}
        try:
            fixture.rollback()
        except ValueError:
            if snapshot != {n: state(fixture.system / n) for n in NAMES}:
                raise ValueError("Rollback changed conflicting files.")
        else:
            raise ValueError("Modified target not rejected.")
        results["modified_target_preserved"] = True
    return {"status": "fixture_transactions_passed", "passed": True, "tests": results,
            "real_prefix_modified": False, "game_files_modified": False,
            "registry_modified": False, "install_ready": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--linux-bundle", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = exercise(args.linux_bundle)
    except (OSError, ValueError, KeyError) as error:
        report = {"passed": False, "error": str(error)}
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
