#!/usr/bin/env python3
"""Read-only resource inventory for expanding the R30 Host Link payload.

Hashes original extracted release files, compares matching game paths,
and inventories relevant additional installed resources. Does not read
arbitrary game assets, follow symlinks, or write to either source.
"""
from __future__ import annotations

import argparse
import configparser
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_r30_preflight as check

MAX_FILES = 4000
MAX_FILE = 1024 * 1024 * 1024
MAX_TOTAL = 8 * 1024 * 1024 * 1024
RESOURCE_DIRS = {"optiscaler", "fsr4fast"}
ROOT_FILES = {"amdnrfinalimageflow.dll", "optiscaler.ini", "optiscaler.dll",
              "version.dll", "d3d12.dll", "d3d12core.dll", "d3dcompiler_47.dll",
              "amd_fidelityfx_upscaler_dx12.dll",
              "amd_fidelityfx_framegeneration_dx12.dll"}
CONFIG_KEYS = {"nrbackend", "neuralhubenabled", "neuralhubnrselected",
               "neuralhubnrenabled", "neuralhubnrmodel", "neuralhubsrmodel",
               "enabled", "dxgi", "fsr4fast", "fgtype", "rrtype", "upscaler",
               "foveated", "foveatednr", "gpuSpoof".casefold()}


def safe_root(path):
    path = path.expanduser().absolute()
    if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_dir():
        raise ValueError("Missing or redirected directory: " + str(path))
    return path


class Scan:
    def __init__(self):
        self.count = 0
        self.total = 0

    def file(self, path):
        if path.is_symlink():
            return {"kind": "symlink", "sha256": None}
        if not path.is_file():
            return {"kind": "non_regular", "sha256": None}
        size = path.stat().st_size
        self.count += 1
        self.total += size
        if self.count > MAX_FILES or size > MAX_FILE or self.total > MAX_TOTAL:
            raise ValueError("Inventory exceeds bounded scan limits.")
        return {"kind": "file", "bytes": size, "sha256": check.digest(path)}

    def tree(self, root):
        result = {}
        pending = [root]
        visited = 0
        while pending:
            parent = pending.pop()
            for item in sorted(parent.iterdir(), key=lambda p: p.name.casefold()):
                visited += 1
                if visited > MAX_FILES:
                    raise ValueError("Too many resource entries.")
                name = item.relative_to(root).as_posix()
                if not item.is_symlink() and item.is_dir():
                    pending.append(item)
                else:
                    result[name] = self.file(item)
        return result


def compare_path(root, relative):
    path = root / relative
    for part in (path, *path.parents):
        if part.is_symlink():
            return {"kind": "symlink", "sha256": None}
        if part == root:
            break
    if not path.exists():
        return {"kind": "missing", "sha256": None}
    return None


def relevant_config(root):
    path = root / "OptiScaler.ini"
    if compare_path(root, path.name) is not None or not path.is_file():
        return {}
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("Configuration exceeds inspection limit.")
    try:
        cfg = configparser.ConfigParser(interpolation=None, strict=False)
        cfg.read_string(path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, configparser.Error) as error:
        return {"parse_error": str(error)[:200]}
    selected = {}
    for section in cfg.sections():
        for key, value in cfg.items(section, raw=True):
            if (key.casefold() in CONFIG_KEYS or "neuralhub" in key.casefold()
                    or "foveat" in key.casefold()):
                selected[section + "." + key] = value[:160]
    return selected


def inspect(runtime, game):
    runtime = safe_root(runtime)
    game = game.expanduser().absolute()
    root = safe_root(game.parent)
    if game.is_symlink() or not game.is_file() or game.suffix.casefold() != ".exe":
        raise ValueError("Select the real game executable.")
    check.checked(runtime, "OptiScaler.dll", check.R30)
    check.checked(root, "version.dll", check.R30)
    release_scan, game_scan = Scan(), Scan()
    release = release_scan.tree(runtime)
    matched = {}
    for name, info in sorted(release.items()):
        game_name = "version.dll" if name == "OptiScaler.dll" else name
        other = compare_path(root, game_name)
        if other is None:
            other = game_scan.file(root / game_name)
        same = (info["kind"] == other["kind"] == "file"
                and info["sha256"] == other["sha256"])
        matched[name] = {"release": info, "game_path": game_name,
                         "game": other, "identical": same}
    extras = {}
    for item in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        lower = item.name.casefold()
        if lower in RESOURCE_DIRS and not item.is_symlink() and item.is_dir():
            for name, info in game_scan.tree(item).items():
                relative = item.name + "/" + name
                if relative not in release:
                    extras[relative] = info
        elif (lower in RESOURCE_DIRS or lower in ROOT_FILES or lower in check.PROXIES):
            if item.name not in release and item.name != "version.dll":
                extras[item.name] = game_scan.file(item)
    return {"status": "resource_inventory_complete", "runtime": str(runtime),
            "game": str(game), "release_entries": len(release),
            "identical_entries": sum(row["identical"] for row in matched.values()),
            "release_comparison": matched, "additional_game_resources": extras,
            "release_config": relevant_config(runtime),
            "working_config": relevant_config(root),
            "game_files_modified": False, "prefix_modified": False,
            "install_ready": False, "rendering_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--game", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = inspect(args.runtime, args.game)
    except (OSError, ValueError, configparser.Error) as error:
        report = {"status": "blocked", "error": str(error),
                  "game_files_modified": False, "prefix_modified": False}
    print(json.dumps(report, indent=2))
    return int(report["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
