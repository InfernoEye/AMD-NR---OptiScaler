#!/usr/bin/env python3
"""Register a reviewed existing R30 baseline outside the game.

No game, prefix or Steam writes. Snapshot is not a full restoration backup
and grants no ownership of pre-existing resources.
"""
from __future__ import annotations
import argparse
import configparser
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_install_plan as planner
from tools import neuralhub09_expanded_transaction as expanded
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_backend_transaction as backend
from tools.neuralhub09_cabinet_transaction import atomic_json, copy_new, sync_dir
from tools import neuralhub09_steam_prefix as steam

CUSTOM = {"OptiScaler.ini","LICENSE",check.PRIVATE+"/settings.ini",
          check.PRIVATE+"/neuralhub.ini",check.PRIVATE+"/data/index.ini"}
MANUAL_CABINET = {
    "cabinet.dll":"74023784cdcb4351999d897997c3b2d521514c8d0fc64bd18d10012f3db85ee0",
    "cabinet_original.dll":"e616a81c14897f143b93ed39dbfdfd7282099d62c90ff2561acb779b6c54200e",
    "amdnr_lzms.dll":"0e540b52673ee55a900e87a84c52e7a955d59f5a414c03cc1463fe56d7b8819a",
}


def inspect(args,roots):
    report = planner.plan(args.game,args.appid,args.payload,args.linux_bundle,
                          args.proton,"",roots)
    resolution = report["prefix_resolution"]
    if not resolution["prefix"] or resolution["game_running"] or report["active_prefix_processes"]:
        raise ValueError("Unique inactive prefix required.")
    game = Path(report["game"]).parent
    pfx = Path(resolution["prefix"])
    payload,hashes = expanded.verify(args.payload)
    bundle,_ = launch.verify(args.linux_bundle,args.proton)
    for root in (game,pfx):
        if any(p.is_symlink() for p in (root,*root.parents)):
            raise ValueError("Redirected installation root.")
    if report["existing_proxies"] != [{"name":"version.dll","sha256":check.R30,"classification":"r30"}]:
        raise ValueError("Expected exactly one reviewed R30 proxy.")
    if check.inspect(Path(report["game"]),game)["status"] != "baseline_preflight_passed":
        raise ValueError("Existing Host Link baseline failed validation.")
    if backend.values(backend.read(game/"OptiScaler.ini")) != backend.HOST:
        raise ValueError("Existing backend configuration is not the reviewed host profile.")
    records = {}
    snapshots = {}
    for name,digest in hashes.items():
        state = planner.classify(game,name,digest)
        if state != "identical" and not (state == "different" and name in CUSTOM):
            raise ValueError("Unreviewed game resource: "+name+" ("+state+")")
        actual = check.digest(check.checked(game,name,maximum=1024*1024 if name in CUSTOM else 512*1024*1024))
        if name not in CUSTOM and actual != digest:
            raise ValueError("Resource changed during inspection: "+name)
        records[name] = {"sha256":actual,"ownership":"preexisting","classification":state}
        if name in CUSTOM:
            snapshots["game/"+name] = (game/name,actual)
    system = pfx/"drive_c/windows/system32"
    for name,digest in MANUAL_CABINET.items():
        source = check.checked(system,name,digest)
        snapshots["prefix/system32/"+name] = (source,digest)
    if any(p.is_symlink() for p in (system,system.parent,system.parent.parent)):
        raise ValueError("Redirected system32.")
    # Capture legacy receipt as evidence, never interpret its old ownership
    # claims as permission to uninstall this mixed installation.
    old = game/".amdnr-linux-install.json"
    if old.exists() or old.is_symlink():
        source = check.checked(game,old.name,maximum=4*1024*1024)
        snapshots["game/"+old.name] = (source,check.digest(source))
    return {"schema":1,"status":"adoption_preview","appid":args.appid,
            "game":report["game"],"prefix":str(pfx),"game_files":records,
            "prefix_files":MANUAL_CABINET,"legacy_markers":report["legacy_markers"],
            "snapshot_files":{name:digest for name,(_,digest) in snapshots.items()},
            "original_launch_options_captured":False,"registry_captured":False,
            "full_recovery_backup":False,"owned_files":[],"deployment_allowed":False,
            "install_ready":False,"rendering_verified":False,
            "real_game_modified":False,"real_prefix_modified":False,"steam_modified":False},snapshots,(game,pfx,payload,bundle)


def adopt(args,roots):
    record,snapshots,sources = inspect(args,roots)
    destination = args.destination.expanduser().absolute()
    if destination.exists() or any(p.is_symlink() for p in (destination,*destination.parents)):
        raise ValueError("Choose a new, non-redirected snapshot directory.")
    if any(destination.is_relative_to(p) or p.is_relative_to(destination) for p in sources):
        raise ValueError("Snapshot must be outside all deployment roots.")
    if not destination.parent.is_dir():
        raise ValueError("Snapshot parent must already exist.")
    if not args.approve:
        return summary(record,destination)
    # Exclusive directory creation; incomplete snapshots never get a receipt.
    destination.mkdir(mode=0o700)
    for name,(source,digest) in snapshots.items():
        target = destination/"baseline"/name
        target.parent.mkdir(parents=True,exist_ok=True)
        copy_new(source,target)
        if check.digest(target) != digest:
            raise ValueError("Snapshot source changed: "+name)
        sync_dir(target.parent)
    # Repeat full read-only validation before publishing baseline record.
    current,_,_ = inspect(args,roots)
    if record != current:
        raise ValueError("Installation changed during snapshot; no receipt published.")
    record["status"] = "baseline_registered"
    atomic_json(destination/"adoption.json",record)
    return summary(record,destination)


def summary(record,destination):
    result = {k:v for k,v in record.items() if k != "game_files"}
    result["destination"] = str(destination)
    result["preexisting_files"] = len(record["game_files"])
    result["identical_files"] = sum(r["classification"] == "identical" for r in record["game_files"].values())
    result["customized_files"] = [n for n,r in record["game_files"].items() if r["classification"] == "different"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game",type=Path,required=True)
    parser.add_argument("--appid",required=True)
    parser.add_argument("--payload",type=Path,required=True)
    parser.add_argument("--linux-bundle",type=Path,required=True)
    parser.add_argument("--proton",type=Path,required=True)
    parser.add_argument("--destination",type=Path,required=True)
    parser.add_argument("--steam-root",type=Path,action="append",default=[])
    parser.add_argument("--approve",action="store_true")
    args = parser.parse_args()
    roots = args.steam_root or [Path.home()/".steam/root",Path.home()/".local/share/Steam",
                                Path.home()/".var/app/com.valvesoftware.Steam/.local/share/Steam"]
    try:
        report = adopt(args,roots)
    except (OSError,ValueError,KeyError,RuntimeError,configparser.Error) as error:
        report = {"status":"blocked","error":str(error),"deployment_allowed":False,
                  "real_game_modified":False,"real_prefix_modified":False,"steam_modified":False}
    print(json.dumps(report,indent=2))
    return int(report["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
