#!/usr/bin/env python3
"""Exercise R30 game payload deployment in internally created fixtures only.

No real game path is accepted. Unknown proxies, configs and private trees
are not replaced. This covers the prepared Host Link subset, not the complete
AMDNR distribution or a playable installation.
"""
from __future__ import annotations

import argparse
import configparser
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_r30_prepare as prepare
from tools.neuralhub09_cabinet_transaction import atomic_json, sync_dir, copy_new

PRIVATE = check.PRIVATE
ITEMS = ("OptiScaler.ini", PRIVATE, "version.dll")
def required_files(model):
    return {"version.dll", "OptiScaler.ini", PRIVATE + "/neuralhub_host.dll",
            PRIVATE + "/settings.ini", PRIVATE + "/neuralhub.ini", PRIVATE + "/data/index.ini",
            f"{PRIVATE}/data/nr-{model['sha256']}.dll",
            *(PRIVATE + "/" + name for name in prepare.COMPANIONS)}


REQUIRED = required_files(prepare.BASELINE_MODEL)
OPTIONAL = {PRIVATE + "/.nh_payload"}


def exists(path):
    return path.exists() or path.is_symlink()


def inventory(path):
    if path.is_symlink():
        raise ValueError("Unexpected symlink: " + str(path))
    if not exists(path):
        return None
    if path.is_file():
        return {"kind": "file", "sha256": check.digest(path)}
    if not path.is_dir():
        raise ValueError("Unexpected file type: " + str(path))
    files, dirs = {}, []
    for entry in path.rglob("*"):
        rel = entry.relative_to(path).as_posix()
        if entry.is_symlink():
            raise ValueError("Unexpected symlink: " + rel)
        if entry.is_dir():
            dirs.append(rel)
        elif entry.is_file():
            files[rel] = check.digest(entry)
        else:
            raise ValueError("Unexpected file type: " + rel)
    return {"kind": "directory", "files": files, "dirs": sorted(dirs)}


def verify_payload(payload):
    payload = payload.expanduser().absolute()
    if any(p.is_symlink() for p in (payload, *payload.parents)):
        raise ValueError("Redirected payload.")
    receipt = json.loads(check.checked(payload, "r30-preparation.json", maximum=262144).read_text())
    model = prepare.payload_model(receipt)
    required = required_files(model)
    hashes = receipt.get("files", {})
    if not isinstance(hashes, dict) or not required <= set(hashes) <= required | OPTIONAL:
        raise ValueError("Incomplete or unexpected payload files.")
    for name, digest in hashes.items():
        check.checked(payload, name, digest)
    if receipt["schema"] == 1:
        check.checked(payload, "version.dll", check.R30)
    else:
        prepare.validate_loader(check.checked(payload, "version.dll"))
    check.checked(payload, PRIVATE + "/neuralhub_host.dll", check.HOST)
    prepare.verify_payload_model(payload, receipt, model)
    tree = inventory(payload)
    if set(tree["files"]) != set(hashes) | {"r30-preparation.json"}:
        raise ValueError("Untracked payload files.")
    return payload, hashes


class Fixture:
    def __init__(self, root, payload, hashes):
        self.root = root
        self.game = root / "game"
        self.game.mkdir(parents=True)
        self.exe = self.game / "fixture.exe"
        self.exe.write_bytes(b"fixture only")
        self.payload = payload
        self.hashes = hashes
        self.journal = root / "journal"

    def install(self, interrupt_after=None):
        if exists(self.journal):
            raise ValueError("Existing transaction.")
        occupied = {p.name.casefold() for p in self.game.iterdir()}
        if occupied & (set(check.PROXIES) | {name.casefold() for name in ITEMS}):
            raise ValueError("Existing proxy, configuration or private host; refusing replacement.")
        self.journal.mkdir()
        staging = self.journal / "staging"
        staging.mkdir()
        for name, digest in self.hashes.items():
            dest = staging / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            copy_new(self.payload / name, dest)
            if check.digest(dest) != digest:
                raise ValueError("Source changed during copy.")
        after = {name: inventory(staging / name) for name in ITEMS}
        record = {"schema": 1, "after": after, "phase": "prepared"}
        atomic_json(self.journal / "receipt.json", record)
        for i, name in enumerate(ITEMS, 1):
            # All paths are inside a private fixture. No live-game races
            # are covered by this test; production needs exclusive ownership.
            if exists(self.game / name):
                raise ValueError("Target appeared during transaction.")
            (staging / name).rename(self.game / name)
            sync_dir(self.game)
            if interrupt_after == i:
                return
        record["phase"] = "installed"
        atomic_json(self.journal / "receipt.json", record)

    def rollback(self):
        record = json.loads((self.journal / "receipt.json").read_text())
        if record.get("schema") != 1 or set(record["after"]) != set(ITEMS):
            raise ValueError("Unexpected receipt.")
        current = {name: inventory(self.game / name) for name in ITEMS}
        if any(current[name] not in (None, record["after"][name]) for name in ITEMS):
            raise ValueError("External modification; refusing rollback.")
        # Move the exact owned items out of the game; keep them in the
        # journal until the entire restoration has been verified.
        removed = self.journal / "removed"
        removed.mkdir(exist_ok=True)
        for name in reversed(ITEMS):
            if current[name] is not None:
                if exists(removed / name):
                    raise ValueError("Unexpected recovery target.")
                (self.game / name).rename(removed / name)
                sync_dir(self.game)
        if any(exists(self.game / name) for name in ITEMS):
            raise ValueError("Restoration failed.")
        record["phase"] = "restored"
        atomic_json(self.journal / "receipt.json", record)


def exercise(payload):
    payload, hashes = verify_payload(payload)
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-game-transaction-") as work:
        root = Path(work)
        for label, stop in (("clean_install_remove", None),
                            ("interrupted_config", 1),
                            ("interrupted_private_host", 2),
                            ("interrupted_proxy", 3)):
            print("Testing " + label, file=sys.stderr, flush=True)
            fixture = Fixture(root / label, payload, hashes)
            fixture.install(stop)
            if stop is None:
                report = check.inspect(fixture.exe, fixture.game)
                if report["status"] != "baseline_preflight_passed":
                    raise ValueError("Installed fixture failed preflight.")
                for name, digest in hashes.items():
                    check.checked(fixture.game, name, digest)
            fixture.rollback()
            fixture.rollback()
            if set(fixture.game.iterdir()) != {fixture.exe}:
                raise ValueError("Unexpected files remain.")
            results[label] = True
        for label, name in (("unknown_proxy_preserved", "DXGI.DLL"),
                            ("existing_config_preserved", "OptiScaler.ini"),
                            ("existing_host_preserved", PRIVATE)):
            fixture = Fixture(root / label, payload, hashes)
            target = fixture.game / name
            if name == PRIVATE:
                target.mkdir()
                (target / "unmanaged.txt").write_bytes(b"unknown")
            else:
                target.write_bytes(b"unknown")
            before = inventory(target)
            try:
                fixture.install()
            except ValueError:
                if inventory(target) != before or exists(fixture.journal):
                    raise ValueError("Conflict was modified.")
            else:
                raise ValueError("Conflict not rejected.")
            results[label] = True
        fixture = Fixture(root / "modified", payload, hashes)
        fixture.install()
        (fixture.game / PRIVATE / "settings.ini").write_bytes(b"user change")
        snapshot = {name: inventory(fixture.game / name) for name in ITEMS}
        try:
            fixture.rollback()
        except ValueError:
            if snapshot != {name: inventory(fixture.game / name) for name in ITEMS}:
                raise ValueError("Rollback modified conflicting installation.")
        else:
            raise ValueError("Modified installation not rejected.")
        results["user_config_change_preserved"] = True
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
