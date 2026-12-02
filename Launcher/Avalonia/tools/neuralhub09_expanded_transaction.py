#!/usr/bin/env python3
"""Expanded R30 install/remove acceptance test, private fixtures only."""
from __future__ import annotations

import argparse
import configparser
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_r30_expand as expand
from tools import neuralhub09_r30_prepare as initial
from tools import neuralhub09_game_transaction as basic
from tools.neuralhub09_cabinet_transaction import atomic_json, copy_new, sync_dir

RECEIPT = "r30-expanded.json"


def verify(payload):
    payload = payload.expanduser().absolute()
    if any(p.is_symlink() for p in (payload, *payload.parents)):
        raise ValueError("Redirected payload.")
    receipt = json.loads(check.checked(payload, RECEIPT, maximum=262144).read_text())
    model = initial.payload_model(receipt)
    required = basic.required_files(model)
    hashes = receipt["files"]
    resources = receipt["resource_source_sha256"]
    if not isinstance(hashes, dict) or not isinstance(resources, dict):
        raise ValueError("Invalid manifest.")
    base = set(hashes) - set(resources)
    if not required <= base <= required | basic.OPTIONAL:
        raise ValueError("Unexpected base files.")
    if set(resources) & (required | basic.OPTIONAL):
        raise ValueError("Overlapping resources.")
    if not set(expand.ROOT_FILES) <= set(resources):
        raise ValueError("Missing root resources.")
    if not all(any(name.startswith(folder + "/") for name in resources) for folder in expand.TREES):
        raise ValueError("Missing resource tree.")
    folded = set()
    for name, digest in hashes.items():
        p = Path(name)
        if (p.is_absolute() or ".." in p.parts or p.as_posix() != name
                or "\\" in name or ":" in name or name.casefold() in folded
                or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
            raise ValueError("Unsafe or duplicate manifest entry: " + name)
        folded.add(name.casefold())
        if name in resources and (not (name in expand.ROOT_FILES or p.parts[0] in expand.TREES)
                                  or resources[name] != digest):
            raise ValueError("Unexpected resource: " + name)
        check.checked(payload, name, digest)
    if set(basic.inventory(payload)["files"]) != set(hashes) | {RECEIPT}:
        raise ValueError("Untracked payload files.")
    if receipt["schema"] == 1:
        for name, digest in expand.PINS.items():
            if name == "OptiScaler.ini":
                continue
            check.checked(payload, "version.dll" if name == "OptiScaler.dll" else name, digest)
    else:
        initial.validate_loader(check.checked(payload, "version.dll"))
        for name in expand.PINS:
            if name != "OptiScaler.dll":
                check.checked(payload, name)
    check.checked(payload, check.PRIVATE + "/neuralhub_host.dll", check.HOST)
    initial.verify_payload_model(payload, receipt, model)
    cfg = configparser.ConfigParser(interpolation=None, strict=False, inline_comment_prefixes=(";", "#"))
    cfg.read_string((payload / "OptiScaler.ini").read_text())
    for section, values in expand.SETTINGS.items():
        for key, value in values.items():
            if cfg.get(section, key) != value:
                raise ValueError("Unexpected configured value: " + key)
    return payload, hashes


class Fixture:
    def __init__(self, root, payload, hashes):
        self.game = root / "game"
        self.game.mkdir(parents=True)
        self.exe = self.game / "fixture.exe"
        self.exe.write_bytes(b"fixture only")
        self.payload, self.hashes = payload, hashes
        self.journal = root / "journal"

    def snapshot(self):
        return basic.inventory(self.game)

    def plan(self):
        occupied = {p.name.casefold() for p in self.game.iterdir()}
        protected = {"optiscaler.ini", check.PRIVATE.casefold()} | set(check.PROXIES)
        if occupied & protected:
            raise ValueError("Existing configuration, host or proxy.")
        owned, borrowed, dirs = [], [], set()
        for name in sorted(self.hashes, key=lambda n: (n == "version.dll", n)):
            parts = Path(name).parts
            parent = self.game
            for i, part in enumerate(parts):
                if parent.is_dir():
                    aliases = [p.name for p in parent.iterdir() if p.name.casefold() == part.casefold()]
                    if aliases and aliases != [part]:
                        raise ValueError("Case-insensitive conflict: " + name)
                target = parent / part
                if target.is_symlink():
                    raise ValueError("Redirected target: " + name)
                if i < len(parts)-1:
                    if target.exists() and not target.is_dir():
                        raise ValueError("Parent conflict: " + name)
                    if not target.exists():
                        dirs.add(target.relative_to(self.game).as_posix())
                parent = target
            if target.exists():
                if not target.is_file() or check.digest(target) != self.hashes[name]:
                    raise ValueError("Existing different resource: " + name)
                borrowed.append(name)
            else:
                owned.append(name)
        return owned, borrowed, sorted(dirs, key=lambda d: (len(Path(d).parts),d))

    def install(self, stop=None):
        if self.journal.exists():
            raise ValueError("Existing transaction.")
        owned, borrowed, dirs = self.plan()
        self.journal.mkdir()
        staging = self.journal / "staging"
        staging.mkdir()
        for name in owned:
            dest = staging / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            copy_new(self.payload / name, dest)
            if check.digest(dest) != self.hashes[name]:
                raise ValueError("Source changed during copy.")
        record = {"schema": 1, "owned": owned, "borrowed": borrowed, "dirs": dirs,
                  "hashes": self.hashes, "phase": "prepared"}
        atomic_json(self.journal / "receipt.json", record)
        for directory in dirs:
            (self.game / directory).mkdir()
        for i, name in enumerate(owned, 1):
            # Exclusive file creation; staging is on the same filesystem.
            os.link(staging / name, self.game / name)
            sync_dir((self.game / name).parent)
            if stop == i:
                return record
        record["phase"] = "installed"
        atomic_json(self.journal / "receipt.json", record)
        return record

    def rollback(self):
        record = json.loads((self.journal / "receipt.json").read_text())
        if record["schema"] != 1 or record["hashes"] != self.hashes:
            raise ValueError("Invalid transaction.")
        owned, borrowed, dirs = record["owned"], record["borrowed"], record["dirs"]
        if set(owned) & set(borrowed) or set(owned) | set(borrowed) != set(self.hashes):
            raise ValueError("Invalid ownership.")
        # Check all managed paths before any removal. Borrowed resources
        # are never removed, even if changed after installation.
        for name in owned:
            target = self.game / name
            if any(p.is_symlink() for p in (target, *target.parents)):
                raise ValueError("Redirected managed target.")
            if target.exists() and (not target.is_file() or check.digest(target) != self.hashes[name]):
                raise ValueError("Modified managed file: " + name)
        for name in reversed(owned):
            target = self.game / name
            if target.exists():
                target.unlink()
                sync_dir(target.parent)
        # Keep directories containing any unrelated or new user files.
        for name in reversed(dirs):
            directory = self.game / name
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
        record["phase"] = "restored"
        atomic_json(self.journal / "receipt.json", record)


def exercise(payload):
    payload, hashes = verify(payload)
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-expanded-fixture-") as work:
        root = Path(work)
        def fixture(label):
            print("Testing " + label, file=sys.stderr, flush=True)
            return Fixture(root / label, payload, hashes)

        for label, stop in (("clean_install_remove", None),
                            ("interrupted_first_file", 1),
                            ("interrupted_midpoint", len(hashes)//2),
                            ("interrupted_proxy", len(hashes))):
            f = fixture(label)
            before = f.snapshot()
            f.install(stop)
            if stop is None:
                for name, digest in hashes.items():
                    check.checked(f.game, name, digest)
                if check.inspect(f.exe, f.game)["status"] != "baseline_preflight_passed":
                    raise ValueError("Installed preflight failed.")
            f.rollback()
            f.rollback()
            if f.snapshot() != before:
                raise ValueError("Rollback mismatch: " + label)
            results[label] = True
        f = fixture("borrowed_resources_preserved")
        for name in ("LICENSE", "OptiScaler/amd_fidelityfx_loader_dx12.dll"):
            target = f.game / name
            target.parent.mkdir(parents=True, exist_ok=True)
            copy_new(payload / name, target)
        before = f.snapshot()
        record = f.install()
        if set(record["borrowed"]) != {"LICENSE", "OptiScaler/amd_fidelityfx_loader_dx12.dll"}:
            raise ValueError("Incorrect borrowed ownership.")
        f.rollback()
        if f.snapshot() != before:
            raise ValueError("Borrowed resources changed.")
        results["borrowed_resources_preserved"] = True

        for label, name in (("different_license_preserved", "LICENSE"),
                            ("existing_config_preserved", "OptiScaler.ini"),
                            ("duplicate_proxy_preserved", "DXGI.DLL"),
                            ("case_conflict_preserved", "license")):
            f = fixture(label)
            (f.game / name).write_bytes(b"unmanaged")
            before = f.snapshot()
            try:
                f.install()
            except ValueError:
                if f.snapshot() != before or f.journal.exists():
                    raise ValueError("Conflict changed.")
            else:
                raise ValueError("Conflict accepted.")
            results[label] = True

        f = fixture("modified_config_preserved")
        f.install()
        (f.game / "OptiScaler.ini").write_bytes(b"user change")
        before = f.snapshot()
        try:
            f.rollback()
        except ValueError:
            if f.snapshot() != before:
                raise ValueError("Conflict changed on rollback.")
        else:
            raise ValueError("Modified config removed.")
        results["modified_config_preserved"] = True

        f = fixture("unrelated_new_file_preserved")
        f.install()
        extra = f.game / "OptiScaler/user.txt"
        extra.write_bytes(b"user data")
        f.rollback()
        if extra.read_bytes() != b"user data" or set(f.snapshot()["files"]) != {"fixture.exe", "OptiScaler/user.txt"}:
            raise ValueError("Unrelated file lost or managed files remain.")
        results["unrelated_new_file_preserved"] = True
    return {"passed": all(results.values()), "tests": results,
            "payload_files_verified": len(hashes), "fixture_only": True,
            "real_game_modified": False, "real_prefix_modified": False,
            "install_ready": False, "rendering_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = exercise(args.payload)
    except (OSError, ValueError, KeyError, configparser.Error) as error:
        report = {"passed": False, "error": str(error)}
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
