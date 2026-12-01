#!/usr/bin/env python3
"""Stage the already imported NeuralHub 0.9 runtime in an explicit Proton prefix.

No game DLLs or Steam options are changed. This does not install a loader or
claim rendering works. Existing vendor directories are never overwritten.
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
import community_bridge
import neuralhub_readiness
import neuralhub_runtime_source as hub
import neuralhub_hip_config as config
from tools import neuralhub09_persistent_proton_lab as lab
from tools import neuralhub09_hip7_bridge as bridge

def prefix_local(prefix: Path) -> Path:
    prefix = prefix.expanduser().absolute()
    if not prefix.is_dir() or prefix.is_symlink() or not (prefix / "user.reg").is_file():
        raise ValueError("Select an existing Proton pfx directory.")
    path = prefix
    for part in ("drive_c", "users", "steamuser", "AppData", "Local"):
        path = path / part
        if not path.is_dir() or path.is_symlink():
            raise ValueError("Missing or unsafe Proton LocalAppData path: " + str(path))
    return path

def stage(prefix: Path, *, approved: bool = False) -> dict:
    if os.geteuid() == 0:
        raise ValueError("Do not run as root.")
    local = prefix_local(prefix)
    parent = local / "Danielblnc"
    dest = parent / "NeuralHub"
    if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
        raise ValueError("Unsafe target vendor directory.")
    if dest.exists() or dest.is_symlink():
        raise ValueError("Target NeuralHub already exists; refusing to overwrite.")
    source_root = lab.lab_location()
    lab._safe_lab(source_root)
    marker = lab._read_marker(source_root)
    if marker.get("installer_sha256") != hub.OFFICIAL_SETUP_SHA256:
        raise ValueError("Source lab does not match official installer.")
    source = prefix_local(source_root / "compatdata/pfx") / "Danielblnc/NeuralHub"
    if source.parent.is_symlink() or source.is_symlink() or not source.is_dir():
        raise ValueError("Unsafe source NeuralHub directory.")
    imported = neuralhub_readiness.inspect_vendor_model_import()
    if not imported["verified"]:
        raise ValueError("Import a compatible NR model in the official manager first.")
    if not bridge.status()["ready"]:
        raise ValueError("Dedicated HIP7 bridge must be prepared first.")
    host = hub.find_host_in_proton_lab()
    if host is None or host != source / "runtime/v0.9.0/neuralhub_host.dll":
        raise ValueError("Expected original NeuralHub 0.9 host in lab.")
    for folder in (source / "runtime", host.parent, source / "data"):
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("Unsafe source runtime or model directory.")
    inventory = hub.inventory(host)
    data = source / "data"
    filename = "nr-" + imported["sha256"] + ".dll"
    index = data / "index.ini"
    # Retain exactly the publisher-generated NR section, not unrelated models.
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    parser.read_string(index.read_text(encoding="utf-8-sig"))
    if not parser.has_section("nr") or parser["nr"].get("File") != filename:
        raise ValueError("Model index changed during verification.")
    if parser["nr"].get("Sha256") != imported["sha256"]:
        raise ValueError("Model index digest changed during verification.")
    selected = configparser.ConfigParser(interpolation=None)
    selected.optionxform = str
    selected["nr"] = dict(parser["nr"])
    files = [(host, Path("runtime/v0.9.0/neuralhub_host.dll"), inventory["host_sha256"])]
    files.extend((host.parent / item["name"], Path("runtime/v0.9.0") / item["name"], item["sha256"])
                 for item in inventory["companions"])
    files.append((data / filename, Path("data") / filename, imported["sha256"]))
    result = {"runtime": "0.9.0", "target": str(dest), "model_version": imported["model_version"],
              "models": imported["models"], "files": [str(item[1]) for item in files],
              "game_files_modified": False, "loader_installed": False, "rendering_verified": False}
    if not approved:
        return {**result, "status": "preview", "prefix_modified": False}
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".neuralhub-stage-", dir=parent) as work:
        pending = Path(work) / "NeuralHub"
        pending.mkdir()
        hashes = {}
        for src, relative, digest in files:
            if src.is_symlink() or not src.is_file():
                raise ValueError("Unsafe source file: " + str(src))
            target = pending / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
            if hub._digest(target) != digest:
                raise ValueError("Source changed during copy: " + str(relative))
            hashes[str(relative)] = digest
        with (pending / "data/index.ini").open("w", encoding="utf-8", newline="") as stream:
            selected.write(stream, space_around_delimiters=False)
        (pending / "settings.ini").write_bytes(config.render_hip_setting(b""))
        for relative in ("data/index.ini", "settings.ini"):
            hashes[relative] = hub._digest(pending / relative)
        (pending / ".amdnr-neuralhub-stage.json").write_text(json.dumps({
            "schema": 1, "runtime": "0.9.0", "files": hashes,
            "model_sha256": imported["sha256"], "loader_installed": False
        }, indent=2) + "\n", encoding="utf-8")
        if dest.exists() or dest.is_symlink():
            raise ValueError("Target appeared during staging; refusing replacement.")
        pending.rename(dest)
    return {**result, "status": "prefix_staged", "prefix_modified": True}

def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prefix", type=Path, required=True)
    p.add_argument("--approve-stage", action="store_true")
    args = p.parse_args()
    try:
        result = stage(args.prefix, approved=args.approve_stage)
    except (ValueError, OSError, configparser.Error) as error:
        print(json.dumps({"status": "blocked", "error": str(error)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0

if __name__ == "__main__":
    sys.exit(main())
