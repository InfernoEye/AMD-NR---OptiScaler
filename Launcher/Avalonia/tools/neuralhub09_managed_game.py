#!/usr/bin/env python3
"""Persistent game-file staging only. No prefix or Steam writes.

Do not launch a staged game before its compatibility dependencies are ready.
The advisory lock coordinates this tool, not Steam or external writers.
"""
from __future__ import annotations
import argparse
import configparser
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_expanded_transaction as expanded
from tools import neuralhub09_install_plan as planner
from tools import neuralhub09_steam_prefix as steam
from tools import neuralhub09_r30_preflight as check
from tools.neuralhub09_cabinet_transaction import atomic_json,copy_new,sync_dir

MARKER = ".amdnr-neuralhub-managed"


def identity(path):
    stat = path.stat(follow_symlinks=False)
    return [stat.st_dev,stat.st_ino]


def guard(exe,appid,roots):
    result = steam.resolve(exe,appid,roots)
    if not result["prefix"] or result["game_running"]:
        raise ValueError("Unique inactive Steam prefix required.")
    pfx = Path(result["prefix"])
    if planner.active_prefix_users(pfx,appid):
        raise ValueError("Selected prefix has active processes.")
    return Path(result["game"]),pfx


def safe(root,name):
    target = root/name
    if any(p.is_symlink() for p in (target,*target.parents)):
        raise ValueError("Redirected target: "+name)
    return target


def plan(root,payload,hashes):
    if any(p.name.casefold() in planner.LEGACY for p in root.iterdir()):
        raise ValueError("Existing installation requires separate adoption.")
    f = expanded.Fixture.__new__(expanded.Fixture)
    f.game,f.payload,f.hashes = root,payload,hashes
    owned,borrowed,dirs = f.plan()
    return owned,borrowed,dirs


def stage(root,payload,hashes,journal,owned,borrowed,dirs,guard_fn,stop=None):
    journal.mkdir(mode=0o700)
    sync_dir(root)
    staging = journal/"staging"
    staging.mkdir()
    entries = {}
    for name in owned:
        target = staging/name
        target.parent.mkdir(parents=True,exist_ok=True)
        copy_new(payload/name,target)
        if check.digest(target) != hashes[name]:
            raise ValueError("Staged source mismatch: "+name)
        entries[name] = identity(target)
        sync_dir(target.parent)
    for folder in sorted((p for p in staging.rglob("*") if p.is_dir()),
                         key=lambda p:len(p.parts),reverse=True):
        sync_dir(folder)
    sync_dir(staging)
    record = {"schema":1,"phase":"prepared","root":str(root),
              "root_identity":identity(root),"hashes":hashes,"owned":owned,
              "borrowed":borrowed,"dirs":dirs,"inodes":entries}
    atomic_json(journal/"receipt.json",record)
    guard_fn()
    for name in dirs:
        target = safe(root,name)
        target.mkdir()
        sync_dir(target.parent)
    for i,name in enumerate(owned,1):
        target = safe(root,name)
        if planner.classify(root,name,hashes[name]) != "missing":
            raise ValueError("Target appeared: "+name)
        os.link(staging/name,target)
        sync_dir(target.parent)
        if stop == i:
            return record
    for name,digest in hashes.items():
        check.checked(root,name,digest)
    record["phase"] = "staged"
    atomic_json(journal/"receipt.json",record)
    return record


def recover(root,journal,hashes,guard_fn):
    record = json.loads(check.checked(journal,"receipt.json",maximum=1024**2).read_text())
    if (record.get("schema") != 1 or record.get("root") != str(root)
            or record.get("root_identity") != identity(root)
            or record.get("hashes") != hashes
            or record.get("phase") not in ("prepared","staged","restored")):
        raise ValueError("Invalid recovery receipt or payload.")
    owned,borrowed = record["owned"],record["borrowed"]
    if (len(owned)!=len(set(owned)) or len(borrowed)!=len(set(borrowed))
            or set(owned)&set(borrowed) or set(owned)|set(borrowed)!=set(hashes)
            or set(record["inodes"])!=set(owned)):
        raise ValueError("Invalid ownership inventory.")
    if record["phase"] == "restored":
        return record
    # Retained staging hardlinks prove ownership, not just matching bytes.
    for name in owned:
        source = safe(journal/"staging",name)
        target = safe(root,name)
        if identity(source)!=record["inodes"][name] or check.digest(source)!=hashes[name]:
            raise ValueError("Changed staging or managed content: "+name)
        if target.exists() and (not target.is_file() or identity(target)!=identity(source)):
            raise ValueError("Target no longer belongs to transaction: "+name)
    guard_fn()
    for name in reversed(owned):
        target = safe(root,name)
        if target.exists():
            if identity(target)!=record["inodes"][name]:
                raise ValueError("Target changed during recovery: "+name)
            target.unlink()
            sync_dir(target.parent)
    # Leave directories untouched: an outside writer may have created them.
    record["phase"] = "restored"
    atomic_json(journal/"receipt.json",record)
    return record


def self_test(payload,hashes):
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-managed-game-") as work:
        for label,stop in (("persistent_stage_remove",None),("interrupted_stage_recovery",1),
                           ("identical_replacement_protected",None)):
            print("Testing "+label,file=sys.stderr,flush=True)
            root = Path(work)/label
            root.mkdir()
            journal = root/MARKER
            (root/"fixture.exe").write_bytes(b"fixture")
            owned,borrowed,dirs = plan(root,payload,hashes)
            record = stage(root,payload,hashes,journal,owned,borrowed,dirs,lambda:None,stop)
            if label == "identical_replacement_protected":
                name = owned[0]
                target = root/name
                target.unlink()
                copy_new(payload/name,target)
                try:
                    recover(root,journal,hashes,lambda:None)
                except ValueError:
                    if not target.is_file():
                        raise ValueError("External replacement lost.")
                else:
                    raise ValueError("Identical external replacement removed.")
            else:
                recover(root,journal,hashes,lambda:None)
                recover(root,journal,hashes,lambda:None)
                if any((root/name).exists() for name in owned):
                    raise ValueError("Owned files remain.")
            results[label] = True
    return {"passed":all(results.values()),"tests":results,"fixture_only":True}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--payload",type=Path,required=True)
    p.add_argument("--game",type=Path)
    p.add_argument("--appid")
    p.add_argument("--action",choices=("preview","stage","recover"),default="preview")
    p.add_argument("--approve",action="store_true")
    p.add_argument("--self-test",action="store_true")
    args = p.parse_args()
    try:
        payload,hashes = expanded.verify(args.payload)
        if args.self_test:
            report = self_test(payload,hashes)
        else:
            if not args.game or not args.appid:
                raise ValueError("Game and AppID required.")
            roots = [Path.home()/".steam/root",Path.home()/".local/share/Steam",
                     Path.home()/".var/app/com.valvesoftware.Steam/.local/share/Steam"]
            exe,pfx = guard(args.game,args.appid,roots)
            root = exe.parent
            if any(p.is_symlink() for p in (root,*root.parents)):
                raise ValueError("Redirected game root.")
            if root.is_relative_to(payload) or payload.is_relative_to(root):
                raise ValueError("Payload and game overlap.")
            journal = root/MARKER
            if journal.is_symlink():
                raise ValueError("Redirected journal.")
            def recheck():
                if guard(args.game,args.appid,roots)!=(exe,pfx):
                    raise ValueError("Game or prefix identity changed.")
            if args.action=="preview":
                owned,borrowed,dirs = plan(root,payload,hashes)
                report = {"status":"game_stage_preview","owned":len(owned),"borrowed":len(borrowed)}
            else:
                if not args.approve:
                    raise ValueError("Explicit --approve required.")
                # Directory flock avoids creating a lock file on a blocked game.
                fd = os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    recheck()
                    if args.action=="stage":
                        owned,borrowed,dirs = plan(root,payload,hashes)
                        record = stage(root,payload,hashes,journal,owned,borrowed,dirs,recheck)
                    else:
                        record = recover(root,journal,hashes,recheck)
                    report = {"status":record["phase"],"journal":str(journal),
                              "owned":len(record["owned"]),"borrowed":len(record["borrowed"])}
                finally:
                    os.close(fd)
        report.update({"prefix_modified":False,"steam_modified":False,"install_ready":False,
                       "rendering_verified":False})
    except (OSError,ValueError,KeyError,RuntimeError,configparser.Error) as error:
        report = {"status":"blocked","error":str(error),"install_ready":False}
    print(json.dumps(report,indent=2))
    return int(report.get("status")=="blocked" or report.get("passed") is False)


if __name__=="__main__":
    sys.exit(main())
