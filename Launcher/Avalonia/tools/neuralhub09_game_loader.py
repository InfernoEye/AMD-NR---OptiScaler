#!/usr/bin/env python3
"""Experimental standalone NeuralHub loader transaction.

Use an actual manager-generated local proxy and optional game INI. Never
overwrite AMDNR, another mod, a game DLL, or the user's Proton prefix.
The optional launch mode validates the experimental files and sets process-local\nWine/ROCm environment variables. Rendering remains unverified.
"""
from __future__ import annotations

import argparse
import json
import os
import re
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

def verified_loader(exe: Path) -> tuple[Path, dict]:
    root = game_root(exe)
    journal = root / RECORD
    marker = journal / "receipt.json"
    if journal.is_symlink() or not regular(marker, 64 * 1024):
        raise ValueError("Experimental loader is not staged.")
    record = json.loads(marker.read_text(encoding="utf-8"))
    proxy = record.get("proxy")
    files = record.get("files")
    required = {proxy, "amdhip64_7.dll", "d3d12.dll", "d3d12core.dll",
                BRIDGE + "/x86_64-windows/amdhip64_7.dll",
                BRIDGE + "/x86_64-unix/amdhip64_7.so",
                BRIDGE + "/x86_64-unix/libamdnr_signal_guard.so"}
    if (record.get("schema") != 1 or record.get("game") != str(root)
            or proxy not in PROXIES or not isinstance(files, dict)
            or not required <= set(files) or not set(files) <= required | {"neuralhub.ini"}):
        raise ValueError("Invalid or incomplete loader receipt.")
    for relative, digest in files.items():
        path = safe_target(root, relative)
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Invalid managed checksum.")
        if not regular(path) or community.file_hash(path) != digest:
            raise ValueError("Missing or changed experimental file: " + relative)
    report = hip7.status()
    if not report["ready"]:
        raise ValueError("Dedicated HIP7 bridge cache is not verified.")
    for relative in required:
        if relative.startswith(BRIDGE + "/") or relative == "amdhip64_7.dll":
            if files[relative] != report["binary_sha256"].get(Path(relative).name):
                raise ValueError("Installed HIP7 bridge does not match verified build.")
    for parent in (root, *root.parents):
        if (parent / community.OWN_RECORD).exists() or (parent / community.OWN_RECORD).is_symlink():
            raise ValueError("AMDNR installation appeared; do not combine the two loaders.")
        if parent.name.casefold() == "common":
            break
    return root, record

def launch_environment(exe: Path, prefix: Path, native_hip: Path,
                       original: dict[str, str]) -> dict[str, str]:
    from tools.neuralhub09_stage_game_prefix import prefix_local
    root, record = verified_loader(exe)
    prefix = prefix.expanduser().absolute()
    if any(p.is_symlink() for p in (prefix, *prefix.parents)):
        raise ValueError("Refusing symlinked Proton prefix path.")
    local = prefix_local(prefix)
    vendor = local / "Danielblnc/NeuralHub"
    marker = vendor / ".amdnr-neuralhub-stage.json"
    if vendor.parent.is_symlink() or vendor.is_symlink() or not regular(marker, 64 * 1024):
        raise ValueError("Stage the verified NeuralHub vendor runtime in this prefix first.")
    receipt = json.loads(marker.read_text(encoding="utf-8"))
    digest = receipt.get("model_sha256")
    files = receipt.get("files")
    if (receipt.get("schema") != 1 or receipt.get("runtime") != "0.9.0"
            or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not isinstance(files, dict)):
        raise ValueError("Invalid staged vendor runtime receipt.")
    required = ("runtime/v0.9.0/neuralhub_host.dll", "data/index.ini",
                "settings.ini", "data/nr-" + digest + ".dll")
    for relative in required:
        path = vendor / relative
        if any(p.is_symlink() for p in path.parents if p.is_relative_to(vendor)):
            raise ValueError("Redirected vendor runtime file.")
        if not regular(path, 512 * 1024 * 1024) or community.file_hash(path) != files.get(relative):
            raise ValueError("Missing or changed staged vendor file: " + relative)
    # Steam must be launching the same compatdata that we prepared.
    compat = original.get("STEAM_COMPAT_DATA_PATH")
    wineprefix = original.get("WINEPREFIX")
    if compat and (Path(compat).expanduser() / "pfx").resolve() != prefix.resolve():
        raise ValueError("Steam selected a different Proton prefix.")
    if not compat and wineprefix and Path(wineprefix).expanduser().resolve() != prefix.resolve():
        raise ValueError("Wine selected a different prefix.")
    if not compat and not wineprefix:
        raise ValueError("Launch via Steam/Proton with the staged prefix.")
    system32 = prefix / "drive_c/windows/system32"
    if not system32.is_dir() or any(p.is_symlink() for p in (system32, system32.parent)):
        raise ValueError("Unsafe prefix system32.")
    expected = record["files"]["amdhip64_7.dll"]
    for entry in system32.iterdir():
        if entry.name.casefold() == "amdhip64_7.dll":
            if not regular(entry) or community.file_hash(entry) != expected:
                raise ValueError("Existing different HIP bridge in prefix; restore the legacy AMDNR install first.")
    hip = native_hip.expanduser().resolve(strict=True)
    if not regular(hip) or not hip.name.startswith("libamdhip64.so.7"):
        raise ValueError("Select the installed native ROCm HIP7 shared library.")
    with hip.open("rb") as stream:
        if stream.read(4) != b"\x7fELF":
            raise ValueError("Native HIP7 library is not ELF.")
    # Keep unrelated overrides; refuse overlapping ones rather than silently
    # taking ownership of the user's previous mod/Steam configuration.
    proxy = record["proxy"].removesuffix(".dll")
    managed = {proxy, "amdhip64_7", "dxgi", "d3d12", "d3d12core"}
    overrides = original.get("WINEDLLOVERRIDES", "")
    for entry in overrides.split(";"):
        names = {n.strip().lower().removesuffix(".dll").lstrip("*")
                 for n in entry.partition("=")[0].split(",")}
        if names & managed:
            raise ValueError("Remove conflicting Steam DLL overrides before experimental launch.")
    env = original.copy()
    bundle = root / BRIDGE
    guard = bundle / "x86_64-unix/libamdnr_signal_guard.so"
    env["AMDNR_HIP_LIBRARY"] = str(hip)
    env["LD_LIBRARY_PATH"] = ":".join(filter(None, (str(hip.parent), str(guard.parent),
                                                    original.get("LD_LIBRARY_PATH", ""))))
    env["LD_PRELOAD"] = ":".join(filter(None, (guard.name, original.get("LD_PRELOAD", ""))))
    env["WINEDLLPATH"] = ":".join(filter(None, (str(bundle), original.get("WINEDLLPATH", ""))))
    env["WINEDLLOVERRIDES"] = ";".join(filter(None, (overrides,
        "amdhip64_7=b,n;dxgi=n;" + proxy + ",d3d12,d3d12core=n,b")))
    env["AMDNR_HIP_TRACE"] = "1"
    return env

def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--game", type=Path, required=True)
    p.add_argument("--loader", type=Path)
    p.add_argument("--ini", type=Path)
    p.add_argument("--remove", action="store_true")
    p.add_argument("--prefix", type=Path)
    p.add_argument("--native-hip", type=Path)
    p.add_argument("--launch", nargs=argparse.REMAINDER, help="Steam runner command; must be last")
    p.add_argument("--approve", action="store_true")
    args = p.parse_args()
    try:
        if args.launch is not None:
            if not args.launch or args.prefix is None or args.native_hip is None or args.remove:
                raise ValueError("Launch requires --prefix, --native-hip and --launch COMMAND.")
            env = launch_environment(args.game, args.prefix, args.native_hip, dict(os.environ))
            os.execvpe(args.launch[0], args.launch, env)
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
