#!/usr/bin/env python3
"""Experimental standalone NeuralHub loader transaction.

Use an actual manager-generated local proxy and optional game INI. Never
overwrite AMDNR, another mod, a game DLL, or the user's Proton prefix.
This tool prepares game files; it does not yet launch the game.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import community_bridge as community
from tools import neuralhub09_hip7_bridge as hip7
from tools.neuralhub_pe_imports import inspect_pe

RECORD = ".amdnr-neuralhub-experiment"
PROXIES = {
    "version.dll": "GetFileVersionInfoW",
    "winmm.dll": "timeGetTime",
    "winhttp.dll": "WinHttpOpen",
    "wininet.dll": "InternetOpenW",
    "dbghelp.dll": "SymInitialize",
}
BRIDGE = "neuralhub-linux"
FILES = {"neuralhub.ini", "amdhip64_7.dll", "d3d12.dll", "d3d12core.dll",
         BRIDGE + "/x86_64-windows/amdhip64_7.dll",
         BRIDGE + "/x86_64-unix/amdhip64_7.so",
         BRIDGE + "/x86_64-unix/libamdnr_signal_guard.so", *PROXIES}

def safe_target(root: Path, relative: str) -> Path:
    if relative not in FILES:
        raise ValueError("Unexpected managed path: " + relative)
    path = root / relative
    for parent in path.parents:
        if parent == root:
            break
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError("Unsafe target directory: " + str(parent))
    if path.is_symlink():
        raise ValueError("Unsafe target file: " + str(path))
    return path

def regular(path: Path, maximum: int = 256 * 1024 * 1024) -> bool:
    return not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= maximum

def game_root(exe: Path) -> Path:
    root = community._game_directory(exe)
    if any(p.is_symlink() for p in exe.absolute().parents):
        raise ValueError("Refusing symlinked game path.")
    return root

def loader_files(loader: Path, ini: Path | None) -> dict[str, Path]:
    proxy = loader.name.lower()
    if proxy not in PROXIES or not regular(loader):
        raise ValueError("Select the original manager-generated supported proxy DLL.")
    pe = inspect_pe(loader)
    if pe["architecture"] != "x86_64" or PROXIES[proxy] not in pe["exports"]:
        raise ValueError("Loader is not a compatible x64 proxy.")
    files = {proxy: loader}
    if ini is not None:
        if ini.name.lower() != "neuralhub.ini" or not regular(ini, 1024 * 1024):
            raise ValueError("Expected the original manager-generated neuralhub.ini.")
        files["neuralhub.ini"] = ini
    return files

def preflight(exe: Path, loader: Path, ini: Path | None) -> tuple[Path, dict[str, Path]]:
    root = game_root(exe)
    problems = community.game_conflicts(exe)
    for name in (RECORD, BRIDGE, "amdhip64_7.dll", "neuralhub.ini"):
        if (root / name).exists() or (root / name).is_symlink():
            problems.append("Existing experimental/runtime path: " + name)
    # Wine names are case-insensitive even on a case-sensitive filesystem.
    existing = {p.name.casefold() for p in root.iterdir()}
    for name in (set(PROXIES) | {"d3d12.dll", "d3d12core.dll", "dxgi.dll",
                                "amdhip64_7.dll", "neuralhub.ini", "optiscaler.ini"}):
        if name in existing:
            problems.append("Existing hook/runtime file: " + name)
    if problems:
        raise ValueError("Use a clean test game, or remove existing managed mods first: " +
                         "; ".join(dict.fromkeys(problems)))
    files = loader_files(loader, ini)
    if not hip7.status()["ready"]:
        raise ValueError("Prepare verified dedicated HIP7 bridge v2 first.")
    return root, files

def install(exe: Path, loader: Path, ini: Path | None = None, *,
            approved: bool = False) -> dict:
    root, files = preflight(exe, loader, ini)
    proxy = loader.name.lower()
    result = {"runtime": "0.9.0", "game": str(root), "proxy": proxy,
              "loader_source": str(loader), "loader_source_sha256": community.file_hash(loader),
              "vendor_provenance": "user_selected_manager_output_not_authenticated",
              "rendering_verified": False, "steam_options_modified": False,
              "prefix_modified": False}
    if not approved:
        return {**result, "status": "preview", "game_files_modified": False}
    if os.geteuid() == 0:
        raise ValueError("Do not run as root.")
    report = hip7.status()
    if not report["ready"]:
        raise ValueError("Dedicated HIP7 bridge became invalid.")
    bridge = hip7.destination()
    for relative, name in (
        ("amdhip64_7.dll", "amdhip64_7.dll"),
        (BRIDGE + "/x86_64-windows/amdhip64_7.dll", "amdhip64_7.dll"),
        (BRIDGE + "/x86_64-unix/amdhip64_7.so", "amdhip64_7.so"),
        (BRIDGE + "/x86_64-unix/libamdnr_signal_guard.so", "libamdnr_signal_guard.so"),
    ):
        files[relative] = bridge / name
    # Extract the D3D12 pair directly from the checksum-pinned community release,
    # not from a possibly modified game or previously patched source tree.
    with tempfile.TemporaryDirectory(prefix="neuralhub-loader-") as work:
        source = community.safe_extract(community.fetch_verified(), Path(work) / "source")
        for name in ("d3d12.dll", "d3d12core.dll"):
            files[name] = source / "linux/build" / name
        hashes = {}
        for relative, path in files.items():
            safe_target(root, relative)
            if not regular(path):
                raise ValueError("Missing or unsafe source: " + str(path))
            hashes[relative] = community.file_hash(path)
            if path.parent == bridge and hashes[relative] != report["binary_sha256"][path.name]:
                raise ValueError("Dedicated bridge changed after verification.")
        if hashes[proxy] != result["loader_source_sha256"]:
            raise ValueError("Loader changed during preparation.")
        # Journal intent before copying anything. Exclusive links prevent
        # overwriting even when an external process creates a file concurrently.
        journal = root / RECORD
        journal.mkdir(mode=0o700)
        marker = journal / "receipt.json"
        with marker.open("x", encoding="utf-8") as out:
            json.dump({"schema": 1, "game": str(root), "proxy": proxy, "files": hashes}, out, indent=2)
            out.flush()
            os.fsync(out.fileno())
        for relative, path in files.items():
            target = safe_target(root, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".neuralhub-copy-", dir=target.parent)
            os.close(fd)
            pending = Path(tmp)
            try:
                shutil.copyfile(path, pending)
                if community.file_hash(pending) != hashes[relative]:
                    raise ValueError("Source changed during copy: " + relative)
                os.link(pending, target)
            finally:
                pending.unlink(missing_ok=True)
        return {**result, "status": "experimental_loader_staged", "game_files_modified": True,
                "receipt": str(marker), "files": hashes, "launch_ready": False}

def remove(exe: Path, *, approved: bool = False) -> dict:
    root = game_root(exe)
    journal = root / RECORD
    marker = journal / "receipt.json"
    if journal.is_symlink() or not regular(marker, 64 * 1024):
        raise ValueError("No valid experimental loader recovery journal.")
    record = json.loads(marker.read_text(encoding="utf-8"))
    files = record.get("files")
    if (record.get("schema") != 1 or record.get("game") != str(root)
            or not isinstance(files, dict) or not files or not set(files) <= FILES):
        raise ValueError("Invalid loader recovery record.")
    targets = []
    for relative, digest in files.items():
        path = safe_target(root, relative)
        if path.exists():
            if not regular(path) or community.file_hash(path) != digest:
                raise ValueError("File changed; preserving it: " + str(path))
            targets.append(path)
    if approved:
        for path in targets:
            path.unlink()
        for relative in (BRIDGE + "/x86_64-unix", BRIDGE + "/x86_64-windows", BRIDGE):
            path = root / relative
            if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
                path.rmdir()
        marker.unlink()
        journal.rmdir()
    return {"status": "removed" if approved else "remove_preview",
            "files": [str(p) for p in targets], "game_files_modified": approved,
            "prefix_modified": False, "steam_options_modified": False}

def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--game", type=Path, required=True)
    p.add_argument("--loader", type=Path)
    p.add_argument("--ini", type=Path)
    p.add_argument("--remove", action="store_true")
    p.add_argument("--approve", action="store_true")
    args = p.parse_args()
    try:
        if args.remove:
            result = remove(args.game, approved=args.approve)
        elif args.loader is not None:
            result = install(args.game, args.loader, args.ini, approved=args.approve)
        else:
            raise ValueError("Select a manager-generated --loader DLL.")
    except (ValueError, OSError) as error:
        print(json.dumps({"status": "blocked", "error": str(error),
                          "note": "If staging was interrupted, preserve the recovery journal and use remove."}))
        return 1
    print(json.dumps(result, indent=2))
    return 0

if __name__ == "__main__":
    sys.exit(main())
