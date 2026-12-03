#!/usr/bin/env python3
"""Read-only real-game installation plan; no apply or recovery command yet."""
from __future__ import annotations
import argparse
import configparser
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_expanded_transaction as expanded
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_steam_prefix as steam
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_cabinet_transaction as cabinet
from tools.neuralhub_lzms import build_cabinet_proxy as proxy

LEGACY = (".amdnr-linux-install.json", ".amdnr-linux-backup",
          ".amdnr-neuralhub-experiment", ".amdnr-neuralhub-managed",
          "amdnr-linux")


def classify(root,name,digest):
    target = root
    for part in Path(name).parts:
        if target.is_dir():
            matches = [p.name for p in target.iterdir() if p.name.casefold() == part.casefold()]
            if matches and matches != [part]:
                return "case_conflict"
        target = target / part
        if target.is_symlink():
            return "symlink_conflict"
        if target.exists() and target != root/name and not target.is_dir():
            return "parent_conflict"
    if not target.exists():
        return "missing"
    if not target.is_file() or target.stat().st_size > 512*1024*1024:
        return "type_or_size_conflict"
    return "identical" if check.digest(target) == digest else "different"


def active_prefix_users(pfx,appid):
    # Supplement the executable-specific resolver with same-user processes
    # carrying the selected Steam AppID or prefix. Not an exclusive lock.
    rows = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal() or int(proc.name) == os.getpid():
            continue
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            with (proc/"environ").open("rb") as stream:
                raw = stream.read(1024*1024)
            env = dict(item.split(b"=",1) for item in raw.split(b"\0") if b"=" in item)
            ids = {env.get(b"SteamAppId"),env.get(b"SteamGameId")}
            matches = appid.encode() in ids
            for key in (b"WINEPREFIX",b"STEAM_COMPAT_DATA_PATH"):
                if key in env:
                    path = Path(os.fsdecode(env[key]))
                    if path.is_absolute():
                        matches |= path.resolve() in (pfx,pfx.parent)
            if matches:
                rows.append(int(proc.name))
        except (OSError,RuntimeError,ValueError):
            continue
    return sorted(rows)


def plan(exe,appid,payload,bundle,proton,existing,roots):
    payload,hashes = expanded.verify(payload)
    bundle,count = launch.verify(bundle,proton)
    resolution = steam.resolve(exe,appid,roots)
    root = Path(resolution["game"]).parent
    blockers = []
    if resolution["blocker"]:
        blockers.append(resolution["blocker"])
    if any(p.is_symlink() for p in (root,*root.parents)):
        blockers.append("Redirected game directory.")
    if any(root.is_relative_to(p) or p.is_relative_to(root) for p in (payload,bundle)):
        raise ValueError("Source and game directories overlap.")
    files = {name:classify(root,name,digest) for name,digest in hashes.items()}
    for name,status in files.items():
        if status not in ("missing","identical"):
            blockers.append("Game file "+status+": "+name)
    proxies = check.proxy_inventory(root)
    if proxies:
        blockers.append("Existing proxy requires managed migration or adoption.")
    existing_private = {p.name.casefold() for p in root.iterdir()}
    if existing_private & {"optiscaler.ini",check.PRIVATE.casefold()}:
        blockers.append("Existing backend configuration or private host requires migration.")
    legacy = [p.name for p in root.iterdir() if p.name.casefold() in LEGACY]
    if legacy:
        blockers.append("Existing AMDNR ownership or wrapper requires migration.")
    prefix_state = {}
    active = []
    if resolution["prefix"]:
        pfx = Path(resolution["prefix"])
        if any(pfx.is_relative_to(p) or p.is_relative_to(pfx) for p in (payload,bundle,root)):
            raise ValueError("Prefix overlaps deployment sources or game.")
        active = active_prefix_users(pfx,appid)
        if active:
            blockers.append("Selected AppID or prefix has active processes.")
        system = pfx/"drive_c/windows/system32"
        if any(p.is_symlink() for p in (system,system.parent,system.parent.parent,pfx)):
            blockers.append("Redirected system32 directory.")
        else:
            for name in cabinet.NAMES:
                target = system/name
                try:
                    if target.is_file() and target.stat().st_size > 512*1024*1024:
                        raise ValueError("Oversized prefix DLL.")
                    prefix_state[name] = cabinet.state(target)
                except (OSError,ValueError) as error:
                    prefix_state[name] = {"kind":"unreadable","error":str(error)}
            if prefix_state["cabinet.dll"].get("sha256") != proxy.ORIGINAL_SHA:
                blockers.append("Cabinet original is not the reviewed Proton DLL.")
            if any(prefix_state[n]["kind"] != "absent" for n in cabinet.NAMES[1:]):
                blockers.append("Existing Cabinet aliases require managed migration.")
    options = None
    try:
        options = launch.generate(bundle,existing)
    except ValueError as error:
        blockers.append("Launch environment: "+str(error))
    totals = {}
    for value in files.values():
        totals[value] = totals.get(value,0)+1
    return {"status":"blocked" if blockers else "plan_prepared",
            "game":resolution["game"],"appid":appid,"prefix_resolution":resolution,
            "active_prefix_processes":active,"game_file_counts":totals,
            "game_file_conflicts":{n:v for n,v in files.items() if v not in ("missing","identical")},
            "existing_proxies":proxies,"legacy_markers":legacy,"prefix_files":prefix_state,
            "launch_preview":options,"payload_files_verified":len(hashes),
            "bundle_files_verified":count,"blockers":blockers,
            "registry_inspected":False,"exclusive_lock_acquired":False,
            "deployment_allowed":False,"install_ready":False,
            "real_game_modified":False,"real_prefix_modified":False,"steam_modified":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game",type=Path,required=True)
    parser.add_argument("--appid",required=True)
    parser.add_argument("--payload",type=Path,required=True)
    parser.add_argument("--linux-bundle",type=Path,required=True)
    parser.add_argument("--proton",type=Path,required=True)
    parser.add_argument("--existing",default="")
    parser.add_argument("--steam-root",type=Path,action="append",default=[])
    args = parser.parse_args()
    roots = args.steam_root or [Path.home()/".steam/root",Path.home()/".local/share/Steam",
                                Path.home()/".var/app/com.valvesoftware.Steam/.local/share/Steam"]
    try:
        report = plan(args.game,args.appid,args.payload,args.linux_bundle,args.proton,args.existing,roots)
    except (OSError,ValueError,KeyError,RuntimeError,configparser.Error) as error:
        report = {"status":"blocked","error":str(error),"deployment_allowed":False}
    print(json.dumps(report,indent=2))
    return int(report["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
