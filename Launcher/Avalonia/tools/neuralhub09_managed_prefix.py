#!/usr/bin/env python3
"""Persistent Cabinet file staging; registry activation is deliberately separate."""
from __future__ import annotations
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_cabinet_transaction as files
from tools import neuralhub09_managed_game as game
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_r30_preflight as check
from tools.neuralhub_lzms import build_cabinet_proxy as proxy

MARKER = ".amdnr-neuralhub-prefix"
NAMES = files.NAMES


def state(path):
    if path.is_file() and path.stat().st_size > 64*1024**2:
        raise ValueError("Oversized Cabinet target.")
    result = files.state(path)
    if result["kind"] != "absent":
        result["identity"] = game.identity(path)
    return result


def safe_system(pfx):
    system = pfx/"drive_c/windows/system32"
    if any(p.is_symlink() for p in (system,*system.parents)) or not system.is_dir():
        raise ValueError("Unsafe system32 directory.")
    return system


def plan(system,journal):
    if files.exists(journal):
        raise ValueError("Existing prefix transaction.")
    for name in NAMES:
        aliases = [p.name for p in system.iterdir() if p.name.casefold()==name.casefold()]
        if aliases and aliases != [name]:
            raise ValueError("Case conflict: "+name)
    before = {name:state(system/name) for name in NAMES}
    if before["cabinet.dll"].get("sha256") != proxy.ORIGINAL_SHA:
        raise ValueError("Existing Cabinet is not the reviewed original; migration required.")
    if any(before[n]["kind"]!="absent" for n in NAMES[1:]):
        raise ValueError("Existing Cabinet aliases require migration.")
    return before


def stage(system,journal,sources,guard,stop=None):
    before = plan(system,journal)
    journal.mkdir(mode=0o700)
    files.sync_dir(journal.parent)
    # Retain original inode using a hardlink, including a symlink inode.
    # A relative symlink cannot be dereferenced from the journal directory.
    original = journal/"original"
    os.link(system/"cabinet.dll",original,follow_symlinks=False)
    if game.identity(original)!=before["cabinet.dll"]["identity"]:
        raise ValueError("Original changed during preparation.")
    after = {}
    for name in NAMES:
        target = journal/name
        files.copy_new(sources[name],target)
        after[name] = state(target)
        if after[name]["sha256"] != files.digest(sources[name]):
            raise ValueError("Source changed during preparation.")
    record = {"schema":1,"system":str(system),"identity":game.identity(system),
              "before":before,"after":after,"phase":"prepared"}
    files.atomic_json(journal/"receipt.json",record)
    guard()
    for i,name in enumerate((*NAMES[1:],NAMES[0]),1):
        target = system/name
        if state(target)!=before[name]:
            raise ValueError("Target changed during stage: "+name)
        if name=="cabinet.dll":
            pending = journal/"pending"
            os.link(journal/name,pending)
            files.sync_dir(journal)
            os.replace(pending,target)
        else:
            os.link(journal/name,target)
        files.sync_dir(system)
        if stop==i:
            return record
    if any(state(system/n)!=after[n] for n in NAMES):
        raise ValueError("Installed Cabinet mismatch.")
    record["phase"]="staged"
    files.atomic_json(journal/"receipt.json",record)
    return record


def recover(system,journal,sources,guard):
    record = json.loads(check.checked(journal,"receipt.json",maximum=262144).read_text())
    if (record.get("schema")!=1 or record.get("system")!=str(system)
            or record.get("identity")!=game.identity(system)
            or record.get("phase") not in ("prepared","staged","restored")):
        raise ValueError("Invalid prefix transaction.")
    before,after = record["before"],record["after"]
    if set(before)!=set(NAMES) or set(after)!=set(NAMES):
        raise ValueError("Invalid file inventory.")
    if before["cabinet.dll"].get("sha256")!=proxy.ORIGINAL_SHA or any(
            before[n]!={"kind":"absent"} for n in NAMES[1:]):
        raise ValueError("Invalid original state.")
    if record["phase"]=="restored":
        return record
    original = journal/"original"
    if game.identity(original)!=before["cabinet.dll"]["identity"]:
        raise ValueError("Original backup identity changed.")
    if original.is_symlink():
        link = os.readlink(original)
        if before["cabinet.dll"].get("link")!=link:
            raise ValueError("Original link changed.")
        source = system/link
    else:
        source = original
    if files.digest(source)!=proxy.ORIGINAL_SHA:
        raise ValueError("Original backup bytes changed.")
    for name in NAMES:
        saved = journal/name
        if saved.is_symlink() or state(saved)!=after[name] or after[name]["sha256"]!=files.digest(sources[name]):
            raise ValueError("Changed staged binary: "+name)
        if state(system/name) not in (before[name],after[name]):
            raise ValueError("External target change: "+name)
    guard()
    target = system/"cabinet.dll"
    if state(target)!=before["cabinet.dll"]:
        pending = journal/"restore"
        if files.exists(pending):
            if game.identity(pending)!=game.identity(original):
                raise ValueError("Unknown recovery link.")
        else:
            os.link(original,pending,follow_symlinks=False)
            files.sync_dir(journal)
        if state(target)!=after["cabinet.dll"]:
            raise ValueError("Cabinet changed before restore.")
        os.replace(pending,target)
        files.sync_dir(system)
    for name in NAMES[1:]:
        target = system/name
        current = state(target)
        if current==after[name]:
            target.unlink()
            files.sync_dir(system)
        elif current!=before[name]:
            raise ValueError("Alias changed during restore.")
    if any(state(system/n)!=before[n] for n in NAMES):
        raise ValueError("Restoration mismatch.")
    record["phase"]="restored"
    files.atomic_json(journal/"receipt.json",record)
    return record


def self_test(sources):
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-managed-prefix-") as work:
        for label,link,stop in (("regular_restore",False,None),
                                ("relative_symlink_restore",True,None),
                                ("interrupted_alias_one",True,1),
                                ("interrupted_alias_two",True,2),
                                ("interrupted_proxy",True,3),
                                ("external_identical_alias_protected",False,None),
                                ("pending_restore_resumed",True,None)):
            print("Testing "+label,file=sys.stderr,flush=True)
            root = Path(work)/label
            system = root/"system32"
            system.mkdir(parents=True)
            journal = root/MARKER
            original = root/"original.dll"
            files.copy_new(sources["cabinet_original.dll"],original)
            target = system/"cabinet.dll"
            if link:
                target.symlink_to("../original.dll")
            else:
                files.copy_new(original,target)
            before = {n:state(system/n) for n in NAMES}
            stage(system,journal,sources,lambda:None,stop)
            if label=="external_identical_alias_protected":
                alias = system/NAMES[1]
                alias.unlink()
                files.copy_new(sources[NAMES[1]],alias)
                snapshot = {n:state(system/n) for n in NAMES}
                try:
                    recover(system,journal,sources,lambda:None)
                except ValueError:
                    if snapshot!={n:state(system/n) for n in NAMES}:
                        raise ValueError("Conflict changed.")
                else:
                    raise ValueError("External alias accepted.")
            else:
                if label=="pending_restore_resumed":
                    os.link(journal/"original",journal/"restore",follow_symlinks=False)
                recover(system,journal,sources,lambda:None)
                recover(system,journal,sources,lambda:None)
                if before!={n:state(system/n) for n in NAMES}:
                    raise ValueError("Original state not restored.")
            results[label]=True
    return {"passed":all(results.values()),"tests":results,"fixture_only":True}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--linux-bundle",type=Path,required=True)
    p.add_argument("--proton",type=Path,required=True)
    p.add_argument("--game",type=Path)
    p.add_argument("--appid")
    p.add_argument("--action",choices=("preview","stage","recover"),default="preview")
    p.add_argument("--approve",action="store_true")
    p.add_argument("--self-test",action="store_true")
    args = p.parse_args()
    try:
        bundle,count = launch.verify(args.linux_bundle,args.proton)
        sources = files.sources_for(bundle)
        if args.self_test:
            report = self_test(sources)
        else:
            if not args.game or not args.appid:
                raise ValueError("Game and AppID required.")
            roots = [Path.home()/".steam/root",Path.home()/".local/share/Steam",
                     Path.home()/".var/app/com.valvesoftware.Steam/.local/share/Steam"]
            exe,pfx = game.guard(args.game,args.appid,roots)
            system = safe_system(pfx)
            journal = pfx/MARKER
            if journal.is_symlink() or bundle.is_relative_to(pfx) or pfx.is_relative_to(bundle):
                raise ValueError("Unsafe journal or overlapping source.")
            def guard():
                if game.guard(args.game,args.appid,roots)!=(exe,pfx):
                    raise ValueError("Game or prefix identity changed.")
                safe_system(pfx)
            if args.action=="preview":
                report = {"status":"prefix_stage_preview","original":plan(system,journal)}
            else:
                if not args.approve:
                    raise ValueError("Explicit approval required.")
                # Require a game transaction created by the new installer.
                # This excludes existing manually configured installations.
                receipt = exe.parent/game.MARKER/"receipt.json"
                record = json.loads(check.checked(receipt.parent,receipt.name,maximum=1024**2).read_text())
                if record.get("root")!=str(exe.parent) or record.get("root_identity")!=game.identity(exe.parent) or record.get("phase")!="staged":
                    raise ValueError("Managed game staging required.")
                fd = os.open(pfx,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    guard()
                    if args.action=="stage":
                        record = stage(system,journal,sources,guard)
                    else:
                        record = recover(system,journal,sources,guard)
                    report = {"status":record["phase"],"journal":str(journal)}
                finally:
                    os.close(fd)
        report.update({"bundle_files_verified":count,"registry_modified":False,
                       "steam_modified":False,"game_files_modified":False,
                       "install_ready":False,"rendering_verified":False})
    except (OSError,ValueError,KeyError,RuntimeError) as error:
        report = {"status":"blocked","error":str(error),"install_ready":False}
    print(json.dumps(report,indent=2))
    return int(report.get("status")=="blocked" or report.get("passed") is False)


if __name__=="__main__":
    sys.exit(main())
