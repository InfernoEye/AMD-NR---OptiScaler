#!/usr/bin/env python3
"""Read-only prefix resolution for a Steam game selected by the launcher.

The caller supplies the executable and AppID from Steam metadata. A live
matching Wine process wins over on-disk guesses. Ambiguity is a blocker,
not a reason to create a prefix or pick the newest directory.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys


def valid_prefix(compat: Path) -> Path | None:
    try:
        pfx = (compat / "pfx").resolve(strict=True)
        if pfx.is_dir() and (pfx / "user.reg").is_file() and (pfx / "drive_c/windows/system32").is_dir():
            return pfx
    except (OSError, RuntimeError):
        pass
    return None


def process_matches(exe: Path, appid: str, proc: Path = Path("/proc")) -> list[dict]:
    matches = []
    for entry in proc.iterdir():
        if not entry.name.isdecimal() or int(entry.name) == os.getpid():
            continue
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            with (entry / "cmdline").open("rb") as stream:
                args = stream.read(1024 * 1024).split(b"\0")
            # Wine command lines may use a Windows drive letter. Require
            # matching executable basename AND Steam AppID for those paths.
            names = [a.decode(errors="replace").replace("\\", "/").rsplit("/", 1)[-1].casefold()
                     for a in args]
            if not names:
                continue
            # Wine typically exposes the Windows executable as argv[0].
            # Also accept an explicit Wine loader followed by the executable,
            # but never match an arbitrary Python/shell/diagnostic argument.
            loader = names[0]
            is_wine = loader in {"wine", "wine64", "wine-preloader", "wine64-preloader"}
            if names[0] != exe.name.casefold() and not (
                    is_wine and len(names) > 1 and names[1] == exe.name.casefold()):
                continue
            with (entry / "environ").open("rb") as stream:
                raw = stream.read(1024 * 1024)
            env = {}
            for item in raw.split(b"\0"):
                key, sep, value = item.partition(b"=")
                if sep and key in (b"SteamAppId", b"SteamGameId", b"STEAM_COMPAT_DATA_PATH",
                                   b"WINEPREFIX", b"STEAM_COMPAT_TOOL_PATHS"):
                    env[key.decode()] = os.fsdecode(value)
            ids = {env.get("SteamAppId"), env.get("SteamGameId")} - {None, "", "0"}
            if ids and appid not in ids:
                continue
            if not ids:
                # A matching basename without Steam identity is still an
                # active-process blocker, but is not trusted for resolution.
                matches.append({"pid": int(entry.name), "prefix": None,
                                "reason": "unidentified_matching_executable"})
                continue
            compat = env.get("STEAM_COMPAT_DATA_PATH")
            prefix = valid_prefix(Path(compat)) if compat and Path(compat).is_absolute() else None
            if prefix is None and not compat and env.get("WINEPREFIX"):
                wp = Path(env["WINEPREFIX"])
                if wp.is_absolute() and wp.name == "pfx":
                    prefix = valid_prefix(wp.parent)
            matches.append({"pid": int(entry.name), "prefix": str(prefix) if prefix else None,
                            "reason": "matching_steam_process"})
        except (OSError, RuntimeError):
            continue
    return matches


def resolve(exe: Path, appid: str, steam_roots: list[Path], *,
            proc: Path = Path("/proc")) -> dict:
    if not re.fullmatch(r"[1-9][0-9]{0,9}", appid):
        raise ValueError("Expected Steam AppID from game metadata.")
    exe = exe.expanduser().resolve(strict=True)
    if not exe.is_file() or exe.suffix.casefold() != ".exe":
        raise ValueError("Select the Windows game executable.")
    # Derive the owning Steam library from the executable's ancestor chain.
    libraries = [p.parent for p in exe.parents if p.name == "common" and p.parent.name == "steamapps"]
    if len(libraries) != 1:
        raise ValueError("Executable is not in an unambiguous Steam library.")
    owner = libraries[0]
    manifest = owner / ("appmanifest_" + appid + ".acf")
    if not manifest.is_file() or manifest.stat().st_size > 1024 * 1024:
        raise ValueError("Matching Steam appmanifest not found in game library.")
    raw = manifest.read_text(encoding="utf-8-sig")
    ids = re.findall(r'"appid"\s+"([^"]+)"', raw, re.I)
    installs = re.findall(r'"installdir"\s+"([^"]+)"', raw, re.I)
    if ids != [appid] or len(installs) != 1 or installs[0] in (".", "..") or "/" in installs[0] or "\\" in installs[0]:
        raise ValueError("Invalid or ambiguous Steam appmanifest.")
    installed = (owner / "common" / installs[0]).resolve(strict=True)
    if not exe.is_relative_to(installed):
        raise ValueError("AppID manifest does not describe selected executable.")
    paths = [owner] + [root.expanduser() / "steamapps" for root in steam_roots]
    candidates = {}
    for path in paths:
        prefix = valid_prefix(path / "compatdata" / appid)
        if prefix:
            candidates.setdefault(str(prefix), []).append(str(path / "compatdata" / appid))
    live = process_matches(exe, appid, proc)
    live_paths = {row["prefix"] for row in live if row["prefix"]}
    selected = None
    source = None
    if live:
        if len(live_paths) == 1 and all(row["prefix"] for row in live):
            selected = next(iter(live_paths))
            source = "running_game_environment"
    elif len(candidates) == 1:
        selected = next(iter(candidates))
        source = "canonical_steam_library"
    return {"status": "resolved" if selected else "blocked",
            "appid": appid, "game": str(exe), "prefix": selected,
            "source": source, "candidates": candidates, "running_processes": live,
            "game_running": bool(live), "deployment_allowed": False,
            "prefix_modified": False, "game_files_modified": False,
            "blocker": ("Game is running; close before deployment." if live else
                        None if selected else "No unique existing prefix.")}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--game", type=Path, required=True)
    p.add_argument("--appid", required=True)
    p.add_argument("--steam-root", type=Path, action="append", default=[])
    args = p.parse_args()
    roots = args.steam_root or [Path.home()/".steam/root", Path.home()/".local/share/Steam",
                              Path.home()/".var/app/com.valvesoftware.Steam/.local/share/Steam"]
    try:
        result = resolve(args.game, args.appid, roots)
    except (ValueError, OSError, RuntimeError) as error:
        result = {"status": "blocked", "error": str(error), "prefix_modified": False}
    print(json.dumps(result, indent=2))
    return int(result["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
