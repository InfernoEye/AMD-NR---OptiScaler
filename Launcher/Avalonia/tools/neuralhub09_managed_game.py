#!/usr/bin/env python3
"""Persistent game-file staging only. No prefix or Steam writes.

Do not launch a staged game before its compatibility dependencies are ready.
The advisory lock coordinates this tool, not Steam or external writers.
"""
from __future__ import annotations
import argparse
import configparser
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_expanded_transaction as expanded
from tools import neuralhub09_install_plan as planner
from tools import neuralhub09_steam_prefix as steam
from tools import neuralhub09_r30_preflight as check
from tools.neuralhub09_cabinet_transaction import atomic_json,copy_new,exists,read_json,sync_dir

MARKER = ".amdnr-neuralhub-managed"
PRESERVABLE_CONFIGS = frozenset({"OptiScaler.ini",check.PRIVATE+"/settings.ini",check.PRIVATE+"/neuralhub.ini"})
CONFIG_LIMIT = 4*1024**2
# The approved launcher repair path also preserves a replaced AMDNR proxy.
PRESERVABLE_FILES = PRESERVABLE_CONFIGS | {"version.dll"}
RECOVERY_LIMIT = 512*1024**2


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


def relative(name):
    if not isinstance(name,str) or not name or len(name)>1024:
        raise ValueError("Invalid managed path.")
    p = Path(name)
    if (p.is_absolute() or not p.parts or p.as_posix()!=name or ".." in p.parts
            or "\\" in name or ":" in name or any(ord(c)<32 for c in name)
            or p.parts[0].casefold().startswith(".amdnr-neuralhub")):
        raise ValueError("Unsafe managed path: "+name)
    return p


def manifest(hashes):
    if not isinstance(hashes,dict) or not hashes:
        raise ValueError("Invalid game manifest.")
    folded = set()
    for name,digest in hashes.items():
        relative(name)
        if (name.casefold() in folded or not isinstance(digest,str)
                or not re.fullmatch(r"[a-f0-9]{64}",digest)):
            raise ValueError("Invalid manifest entry: "+name)
        folded.add(name.casefold())
    return hashes


def safe(root,name,*,case_check=False):
    path = relative(name)
    target = root/path
    if any(p.is_symlink() for p in (target,*target.parents)):
        raise ValueError("Redirected target: "+name)
    if case_check:
        parent = root
        for part in path.parts:
            if parent.is_dir() and any(p.name!=part and p.name.casefold()==part.casefold()
                                       for p in parent.iterdir()):
                raise ValueError("Case-insensitive game target conflict; move it aside and retry: "+name)
            if exists(parent) and not parent.is_dir():
                raise ValueError("Game target ancestor was replaced; move it aside and retry: "+name)
            parent /= part
    return target


def plan(root,payload,hashes,*,allow_wrapper_dir=False):
    manifest(hashes)
    if root.is_symlink() or any(p.is_symlink() for p in root.parents):
        raise ValueError("Redirected game root.")
    wrapper = "amdnr-linux"
    wrapper_markers = {"run.sh","proxy.json","components.json","experimental-hip7.json","activation.json"}
    for p in root.iterdir():
        if p.name.casefold() not in planner.LEGACY:
            continue
        if (allow_wrapper_dir and p.name==wrapper and not p.is_symlink() and p.is_dir()
                and not any(child.name.casefold() in wrapper_markers for child in p.iterdir())):
            # Runtime logs and unrelated files may remain after restore. The
            # candidate plan still checks every new managed path for conflicts.
            continue
        raise ValueError("Existing installation requires separate adoption: "+str(p))
    f = expanded.Fixture.__new__(expanded.Fixture)
    f.game,f.payload,f.hashes = root,payload,hashes
    return f.plan()


def stage(root,payload,hashes,journal,owned,borrowed,dirs,guard_fn,stop=None,*,transaction=None,prepared=None):
    journal.mkdir(mode=0o700)
    sync_dir(journal.parent)
    record = {"schema":2,"phase":"preparing","root":str(root),"transaction":transaction,
              "root_identity":identity(root),"journal_identity":identity(journal),
              "hashes":hashes,"owned":owned,"borrowed":borrowed,"dirs":dirs}
    atomic_json(journal/"receipt.json",record)
    staging = journal/"staging"
    staging.mkdir()
    entries = {}
    for name in owned:
        target = staging/name
        target.parent.mkdir(parents=True,exist_ok=True)
        copy_new(check.checked(payload,name,hashes[name]),target)
        check.checked(staging,name,hashes[name])
        entries[name] = identity(target)
        sync_dir(target.parent)
    for folder in sorted((p for p in staging.rglob("*") if p.is_dir()),
                         key=lambda p:len(p.parts),reverse=True):
        sync_dir(folder)
    sync_dir(staging)
    # Persist the identity of empty directory inodes before publication. This
    # makes recovery safe even if interrupted immediately after a rename.
    directory_staging = journal/"directories"
    directory_staging.mkdir()
    directory_ids = {}
    for i,name in enumerate(dirs):
        source = directory_staging/str(i)
        source.mkdir()
        directory_ids[name] = identity(source)
    sync_dir(directory_staging)
    record.update(phase="prepared",inodes=entries,directory_inodes=directory_ids)
    atomic_json(journal/"receipt.json",record)
    if prepared is not None:
        prepared()
    guard_fn()
    for i,name in enumerate(dirs):
        target = safe(root,name,case_check=True)
        if exists(target):
            raise ValueError("Directory appeared: "+name)
        (directory_staging/str(i)).rename(target)
        sync_dir(target.parent)
        sync_dir(directory_staging)
    for i,name in enumerate(owned,1):
        target = safe(root,name,case_check=True)
        if planner.classify(root,name,hashes[name]) != "missing":
            raise ValueError("Target appeared: "+name)
        # Only private, verified staging inodes are linked, never cache files.
        os.link(staging/name,target,follow_symlinks=False)
        sync_dir(target.parent)
        if stop == i:
            return record
    for name,digest in hashes.items():
        check.checked(root,name,digest)
    record["phase"] = "staged"
    atomic_json(journal/"receipt.json",record)
    return record


def load(root,journal,hashes,transaction=None):
    record = read_json(journal/"receipt.json")
    recorded_hashes = manifest(record.get("hashes"))
    if (record.get("schema") != 2 or record.get("root") != str(root)
            or record.get("root_identity") != identity(root)
            or record.get("journal_identity") != identity(journal)
            or (hashes is not None and recorded_hashes != hashes)
            or record.get("transaction") != transaction
            or record.get("phase") not in ("preparing","prepared","staged","restored")):
        raise ValueError("Invalid game recovery receipt or payload.")
    owned,borrowed,dirs = (record.get(n) for n in ("owned","borrowed","dirs"))
    if any(not isinstance(names,list) or any(not isinstance(n,str) for n in names)
           or len(names)!=len(set(names)) for names in (owned,borrowed,dirs)):
        raise ValueError("Invalid game ownership inventory.")
    parents = {p.as_posix() for name in owned for p in relative(name).parents if p.parts}
    if set(owned)&set(borrowed) or set(owned)|set(borrowed)!=set(recorded_hashes) or not set(dirs)<=parents:
        raise ValueError("Invalid game ownership inventory.")
    if record["phase"] in ("prepared","staged"):
        for field,names in (("inodes",owned),("directory_inodes",dirs)):
            ids = record.get(field)
            if (not isinstance(ids,dict) or set(ids)!=set(names)
                    or any(not isinstance(v,list) or len(v)!=2 or
                           any(type(i) is not int or i<0 for i in v) for v in ids.values())):
                raise ValueError("Invalid game inode inventory.")
    return record


def _config_digest(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>RECOVERY_LIMIT:
        raise ValueError("Unsafe or oversized managed configuration: "+str(path))
    return check.digest(path)


def _replacement(path):
    return {"sha256":_config_digest(path),"identity":identity(path)}


def recovery_plan(root,journal,hashes,*,transaction=None,backup=None,preserve_replaced_configs=False,force_owned=False):
    record = load(root,journal,hashes,transaction)
    if record["phase"] == "restored":
        return record, record.get("preserved_configs",{})
    if record["phase"] == "preparing":
        return record,{}
    preserved = {}
    replacements = record.get("replacement_configs",{})
    allowed = set(record["owned"]) if force_owned else PRESERVABLE_FILES.intersection(record["owned"])
    if not isinstance(replacements,dict) or not set(replacements)<=allowed:
        raise ValueError("Invalid replacement configuration inventory.")
    for name in record["owned"]:
        source = safe(journal/"staging",name)
        target = safe(root,name,case_check=True)
        if not source.is_file() or identity(source)!=record["inodes"][name]:
            raise ValueError("Changed game ownership link: "+name)
        live = exists(target)
        replaced = live and (not target.is_file() or identity(target)!=identity(source))
        saved = safe(backup,name) if backup is not None and (force_owned or name in PRESERVABLE_CONFIGS or (preserve_replaced_configs and name in PRESERVABLE_FILES)) else None
        if replaced or name in replacements:
            if not (preserve_replaced_configs or force_owned) or saved is None:
                raise ValueError("Game target was externally replaced; move it aside and retry: "+name)
            if live:
                current = _replacement(target)
                if name in replacements and replacements[name]!=current:
                    raise ValueError("Replacement config changed after recovery began: "+name)
                replacements[name] = current
            if exists(saved):
                if _config_digest(saved)!=replacements[name]["sha256"]:
                    raise ValueError("Recovery config path already occupied: "+str(saved))
            elif not live:
                raise ValueError("Recorded recovery config is missing: "+str(saved))
            preserved[name] = str(saved)
            continue
        if not live and saved is None:
            continue
        # Owned in-place edits can retain the private ownership inode. An
        # interrupted backup may leave both links or only the recovery link.
        if saved is not None and exists(saved):
            if not saved.is_file() or identity(saved)!=identity(source):
                raise ValueError("Recovery config path already occupied: "+str(saved))
            preserved[name] = str(saved)
        if source.stat().st_size>512*1024**2:
            raise ValueError("Oversized managed file: "+name)
        if check.digest(source)!=record["hashes"][name]:
            if saved is None:
                raise ValueError("Modified managed game file; restore its original bytes or move it aside and retry: "+name)
            preserved[name] = str(saved)
    if replacements:
        record["replacement_configs"] = replacements
    return record,preserved


def _publish_config_copy(journal,target,saved,digest):
    # Never leave a partial copy at the final recovery path. Exclusive link
    # publication is safe to retry after an interruption and never overwrites.
    if not exists(saved):
        with tempfile.TemporaryDirectory(prefix="config-backup-",dir=journal) as scratch:
            candidate = Path(scratch)/"config"
            copy_new(target,candidate)
            if _config_digest(candidate)!=digest:
                raise ValueError("Replacement config changed while copying: "+str(target))
            os.link(candidate,saved,follow_symlinks=False)
    if _config_digest(saved)!=digest:
        raise ValueError("Config backup could not be verified: "+str(saved))


def recover(root,journal,hashes,guard_fn,*,transaction=None,backup=None,preserve_replaced_configs=False,force_owned=False):
    record,preserved = recovery_plan(root,journal,hashes,transaction=transaction,backup=backup,
                                     preserve_replaced_configs=preserve_replaced_configs,force_owned=force_owned)
    if record["phase"] == "restored":
        return record
    guard_fn()
    if record["phase"] != "preparing":
        replacements = record.get("replacement_configs",{})
        if replacements:
            atomic_json(journal/"receipt.json",record)
        for name in reversed(record["owned"]):
            target = safe(root,name,case_check=True)
            live = exists(target)
            replacement = replacements.get(name)
            if live and (not target.is_file() or identity(target)!=(
                    replacement["identity"] if replacement else record["inodes"][name])):
                raise ValueError("Target changed during recovery: "+name)
            if name in preserved:
                saved = safe(backup,name)
                for directory in reversed((saved.parent,*saved.parent.parents)):
                    if directory.is_relative_to(backup.parent) and not directory.exists():
                        directory.mkdir(mode=0o700)
                        sync_dir(directory.parent)
                if replacement:
                    _publish_config_copy(journal,target,saved,replacement["sha256"])
                else:
                    if not exists(saved):
                        source = safe(journal/"staging",name)
                        if not source.is_file() or identity(source)!=record["inodes"][name]:
                            raise ValueError("Config ownership changed during recovery: "+name)
                        os.link(source,saved,follow_symlinks=False)
                    if identity(saved)!=record["inodes"][name]:
                        raise ValueError("Config backup could not be verified: "+name)
                # Durability is also required on retry after interrupted publication.
                with saved.open("rb") as stream:
                    os.fsync(stream.fileno())
                sync_dir(saved.parent)
            elif live and check.digest(target)!=record["hashes"][name]:
                raise ValueError("Target changed during recovery: "+name)
            if live:
                if replacement is not None and _replacement(target)!=replacement:
                    raise ValueError("Replacement config changed before removal: "+name)
                target.unlink()
                sync_dir(target.parent)
        for name in reversed(record["dirs"]):
            directory = safe(root,name)
            if not directory.is_dir() or identity(directory)!=record["directory_inodes"][name]:
                continue
            try:
                directory.rmdir()
            except OSError as error:
                if error.errno not in (errno.ENOTEMPTY,errno.EEXIST):
                    raise
            else:
                sync_dir(directory.parent)
    record.update(phase="restored",preserved_configs=preserved)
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
