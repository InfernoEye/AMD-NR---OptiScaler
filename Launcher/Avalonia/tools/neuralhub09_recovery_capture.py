#!/usr/bin/env python3
"""Extend an adopted baseline with read-only recovery evidence.

Never starts Wine or edits Steam. Registry excerpts are evidence, not a
registry import script. Launch text is supplied by the user, not discovered.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_install_plan as planner
from tools import neuralhub09_steam_prefix as steam
from tools.neuralhub09_cabinet_transaction import atomic_json,copy_new,sync_dir

EXTRA = (
    "amd_fidelityfx_framegeneration_dx12.dll",
    "amd_fidelityfx_upscaler_dx12.dll",
    "d3d12.dll","d3d12core.dll","d3dcompiler_47.dll",
)
LIMIT = 8*1024**3


def safe(path):
    path = path.expanduser().absolute()
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError("Redirected path: "+str(path))
    return path


def registry_sections(raw,exe):
    # Wine user.reg escapes literal backslashes in section names.
    wanted = {("Software\\Wine\\AppDefaults\\"+exe+"\\DllOverrides").casefold(),
              "software\\danielblnc\\neuralhub"}
    result = {}
    selected = None
    for line in raw.splitlines(keepends=True):
        if line.startswith("["):
            match = re.match(r"^\[([^\]]+)\]",line)
            selected = None
            if match:
                key = match[1].replace("\\\\","\\").casefold()
                if key in wanted:
                    if key in result:
                        raise ValueError("Duplicate scoped registry section.")
                    selected = key
                    result[key] = ""
        if selected is not None:
            result[selected] += line
    return result


def inspect(args):
    baseline = safe(args.baseline)
    record = json.loads(check.checked(baseline,"adoption.json",maximum=1024**2).read_text())
    if record.get("schema") != 1 or record.get("status") != "baseline_registered" or record.get("owned_files") != []:
        raise ValueError("Expected registered pre-existing baseline.")
    exe = safe(Path(record["game"]))
    pfx = safe(Path(record["prefix"]))
    roots = [Path.home()/".steam/root",Path.home()/".local/share/Steam",
             Path.home()/".var/app/com.valvesoftware.Steam/.local/share/Steam"]
    resolution = steam.resolve(exe,record["appid"],roots)
    if resolution["prefix"] != str(pfx) or resolution["game_running"] or planner.active_prefix_users(pfx,record["appid"]):
        raise ValueError("Expected same inactive Steam prefix.")
    game = exe.parent
    for name,digest in record["snapshot_files"].items():
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("Unsafe baseline entry.")
        check.checked(baseline/"baseline",name,digest,maximum=512*1024**2)
    for name,item in record["game_files"].items():
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("Unsafe game manifest.")
        check.checked(game,name,item["sha256"])
    for name,digest in record["prefix_files"].items():
        if name not in ("cabinet.dll","cabinet_original.dll","amdnr_lzms.dll"):
            raise ValueError("Unexpected prefix entry.")
        check.checked(pfx/"drive_c/windows/system32",name,digest)
    source_roots = [baseline,game,pfx]
    files = {}
    total = 0
    def add(name,path):
        nonlocal total
        path = safe(path)
        if not path.is_file() or path.stat().st_size > 1024**3:
            raise ValueError("Unexpected recovery file: "+str(path))
        total += path.stat().st_size
        if total > LIMIT or len(files) >= 4000:
            raise ValueError("Recovery size/count limit exceeded.")
        files[name] = (path,check.digest(path))
    for name in EXTRA:
        add("game-extra/"+name,game/name)
    # Explicitly selected directories only. No whole home or prefix backup.
    for label,root in (("hip",args.hip),("cabinet",args.cabinet)):
        root = safe(root)
        if not root.is_dir():
            raise ValueError("Missing runtime directory: "+str(root))
        source_roots.append(root)
        for path in sorted(root.rglob("*")):
            if path.is_symlink():
                raise ValueError("Redirected runtime entry: "+str(path))
            if path.is_dir():
                continue
            add("runtime/"+label+"/"+path.relative_to(root).as_posix(),path)
    reg = check.checked(pfx,"user.reg",maximum=64*1024**2)
    raw = reg.read_bytes()
    sections = registry_sections(raw.decode("utf-8"),exe.name)
    scoped = "software\\wine\\appdefaults\\"+exe.name.casefold()+"\\dlloverrides"
    if scoped not in sections or not re.search(r'^"cabinet"="native,builtin"\s*$',sections[scoped],re.M|re.I):
        raise ValueError("Expected scoped Cabinet override not found.")
    launch = args.launch_options
    if not launch.strip() or launch.count("%command%") != 1 or "\n" in launch or "\r" in launch:
        raise ValueError("Supply the exact current Steam launch options.")
    metadata = {"schema":1,"status":"recovery_preview","appid":record["appid"],
                "game":str(exe),"prefix":str(pfx),"baseline":str(baseline),
                "baseline_receipt_sha256":check.digest(baseline/"adoption.json"),
                "files":{name:digest for name,(_,digest) in files.items()},
                "registry_sections":sorted(sections),"user_reg_sha256":hashlib.sha256(raw).hexdigest(),
                "launch_options_source":"user_supplied_not_verified_against_steam",
                "launch_options_sha256":hashlib.sha256(launch.encode()).hexdigest(),
                "runtime_source_paths":{"hip":str(safe(args.hip)),"cabinet":str(safe(args.cabinet))},
                "bytes":total,"full_recovery_backup":False,"deployment_allowed":False,
                "game_modified":False,"prefix_modified":False,"steam_modified":False}
    return metadata,files,sections,source_roots


def run(args):
    meta,files,sections,roots = inspect(args)
    destination = safe(args.destination)
    if destination.exists() or not destination.parent.is_dir():
        raise ValueError("Choose new snapshot directory with existing parent.")
    if any(destination.is_relative_to(r) or r.is_relative_to(destination) for r in roots):
        raise ValueError("Snapshot overlaps source.")
    if args.approve:
        destination.mkdir(mode=0o700)
        for name,(path,digest) in files.items():
            target = destination/name
            target.parent.mkdir(parents=True,exist_ok=True)
            copy_new(path,target)
            if check.digest(target) != digest:
                raise ValueError("Source changed during copy: "+name)
            sync_dir(target.parent)
        atomic_json(destination/"registry-excerpts.json",sections)
        atomic_json(destination/"launch-options.json",{"options":args.launch_options,"source":meta["launch_options_source"]})
        current,_,_,_ = inspect(args)
        if meta != current:
            raise ValueError("Baseline changed during capture; no completion receipt.")
        meta["registry_excerpts_sha256"] = check.digest(destination/"registry-excerpts.json")
        meta["launch_snapshot_sha256"] = check.digest(destination/"launch-options.json")
        meta["status"] = "recovery_snapshot_captured"
        atomic_json(destination/"recovery.json",meta)
    return {**{k:v for k,v in meta.items() if k != "files"},
            "snapshot_files":len(files),"destination":str(destination)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline","hip","cabinet","destination"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--launch-options",required=True)
    p.add_argument("--approve",action="store_true")
    try:
        result = run(p.parse_args())
    except (OSError,ValueError,KeyError,RuntimeError) as error:
        result = {"status":"blocked","error":str(error),"deployment_allowed":False}
    print(json.dumps(result,indent=2))
    return int(result["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
