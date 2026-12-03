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
HIP = "amdhip64_7.dll"


def inventory_names(inventory):
    """Accept historical Cabinet-only and current Cabinet + HIP receipts."""
    keys = set(inventory)
    if keys == set(NAMES):
        return NAMES
    if keys == set(NAMES) | {HIP}:
        return (*NAMES, HIP)
    raise ValueError("Invalid managed prefix file inventory.")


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


def check_case(system, names=NAMES):
    for path in system.iterdir():
        if path.name.casefold() in names and path.name not in names:
            raise ValueError("Cabinet case conflict: "+path.name)


def _borrowed(before,expected):
    return (expected is not None and set(before)==set(expected)
            and all(before[n].get("kind")=="file" and before[n].get("sha256")==expected[n]
                    for n in before))


def plan(system,journal,*,expected=None):
    if files.exists(journal):
        raise ValueError("Existing prefix transaction.")
    names = inventory_names(expected) if expected is not None else NAMES
    check_case(system, names)
    before = {name:state(system/name) for name in names}
    if _borrowed(before,expected):
        return before
    # Replace the prefix copies with the verified selected-Proton bundle.
    # The actual prior bytes (including an older proxy) are retained for rollback.
    if any(before[n]["kind"] not in ("absent","file","symlink") for n in names):
        raise ValueError("Unsupported Cabinet target type.")
    return before


def retire_orphan(system, journal, guard):
    """Retire an abandoned prefix transaction, retaining its original bytes.

    Called by the approved live installer under both root locks after checking
    that there is no active game lifecycle. Restore prior Cabinet files if
    possible; otherwise retain the old journal and use the actual current
    DLLs as the baseline for the next transaction.
    """
    from uuid import uuid4
    if not files.exists(journal):
        return None
    if journal.is_symlink() or any(p.is_symlink() for p in journal.parents):
        raise ValueError("Redirected prefix journal: " + str(journal))
    guard()
    history = journal.parent / ".amdnr-neuralhub-prefix-history"
    if history.is_symlink() or (history.exists() and not history.is_dir()):
        raise ValueError("Unsafe prefix recovery history: " + str(history))
    history.mkdir(mode=0o700, exist_ok=True)
    snapshot = history / uuid4().hex
    snapshot.mkdir(mode=0o700)
    report = {"journal": str(snapshot / journal.name), "original_restored": False,
              "previous_transaction": None}
    try:
        record = files.read_json(journal / "receipt.json", 262144)
        transaction = record["transaction"]
        report["previous_transaction"] = transaction
        recover(system, journal, None, guard, transaction=transaction)
        report["original_restored"] = True
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        report["recovery_note"] = str(error)
    guard()
    files.atomic_json(snapshot / "retirement.json", report)
    journal.rename(snapshot / journal.name)
    files.sync_dir(snapshot)
    files.sync_dir(journal.parent)
    print("Retained abandoned Cabinet transaction at " + report["journal"] +
          ("; previous DLLs restored." if report["original_restored"] else
           "; current DLLs will be backed up/replaced as needed."),
          file=sys.stderr, flush=True)
    return report


def source_hashes(sources):
    if sources is None:
        raise ValueError("Invalid prefix source inventory.")
    names = inventory_names(sources)
    hashes = {}
    for name in names:
        source = sources[name]
        if any(p.is_symlink() for p in (source,*source.parents)) or not source.is_file():
            raise ValueError("Unsafe Cabinet source: "+name)
        hashes[name] = state(source)["sha256"]
    return hashes


def stage(system,journal,sources,guard,stop=None,*,transaction=None,expected=None,prepared=None):
    expected = source_hashes(sources) if expected is None else expected
    names = inventory_names(expected)
    before = plan(system,journal,expected=expected)
    borrowed = _borrowed(before,expected)
    journal.mkdir(mode=0o700)
    files.sync_dir(journal.parent)
    record = {"schema":2,"system":str(system),"identity":game.identity(system),
              "journal_identity":game.identity(journal),"transaction":transaction,
              "before":before,"hashes":expected,"phase":"preparing",
              "mode":"borrowed" if borrowed else "managed"}
    files.atomic_json(journal/"receipt.json",record)
    if borrowed:
        record.update(after=before,phase="prepared")
        files.atomic_json(journal/"receipt.json",record)
        if prepared is not None:
            prepared()
        guard()
        verify_staged(system,record)
        record["phase"] = "staged"
        files.atomic_json(journal/"receipt.json",record)
        return record
    # Keep the original inode, including a symlink inode. A relative link is
    # interpreted from its final system32 location, never from the journal.
    originals = journal/"originals"
    originals.mkdir()
    for name in names:
        if before[name]["kind"] != "absent":
            original = originals/name
            os.link(system/name,original,follow_symlinks=False)
            if game.identity(original)!=before[name]["identity"] or state(system/name)!=before[name]:
                raise ValueError("Original changed during preparation: "+name)
    files.sync_dir(originals)
    record["originals_layout"] = 1
    after = {}
    for name in names:
        target = journal/name
        files.copy_new(sources[name],target)
        after[name] = state(target)
        if after[name]["sha256"]!=expected[name]:
            raise ValueError("Cabinet source changed during preparation: "+name)
    record.update(after=after,phase="prepared")
    files.atomic_json(journal/"receipt.json",record)
    if prepared is not None:
        prepared()
    guard()
    for i,name in enumerate((*names[1:],names[0]),1):
        target = system/name
        if state(target)!=before[name]:
            raise ValueError("Target changed during stage: "+name)
        if before[name]["kind"]!="absent":
            pending = journal/("pending-"+name)
            os.link(journal/name,pending,follow_symlinks=False)
            files.sync_dir(journal)
            os.replace(pending,target)
            files.sync_dir(journal)
        else:
            os.link(journal/name,target,follow_symlinks=False)
        files.sync_dir(system)
        if stop==i:
            return record
    verify_staged(system,record)
    record["phase"]="staged"
    files.atomic_json(journal/"receipt.json",record)
    return record


def load(system,journal,transaction=None,expected=None):
    record = files.read_json(journal/"receipt.json",262144)
    if (record.get("schema")!=2 or record.get("system")!=str(system)
            or record.get("identity")!=game.identity(system)
            or record.get("journal_identity")!=game.identity(journal)
            or record.get("transaction")!=transaction
            or record.get("phase") not in ("preparing","prepared","staged","restored")):
        raise ValueError("Invalid prefix transaction.")
    before,hashes = record["before"],record["hashes"]
    names = inventory_names(game.manifest(hashes))
    if (set(before)!=set(names)
            or (expected is not None and hashes!=expected)):
        raise ValueError("Invalid Cabinet file inventory.")
    mode = record.get("mode","managed")
    if mode=="borrowed":
        if not _borrowed(before,hashes) or (record["phase"] in ("prepared","staged")
                                         and record.get("after")!=before):
            raise ValueError("Invalid borrowed Cabinet state.")
        return record
    if mode!="managed" or any(before[n].get("kind") not in ("absent","file","symlink") for n in names):
        raise ValueError("Invalid original Cabinet state.")
    if record.get("originals_layout") != 1 and (names != NAMES or before["cabinet.dll"].get("kind") not in ("file","symlink") or any(before[n]["kind"]!="absent" for n in NAMES[1:])):
        raise ValueError("Invalid legacy Cabinet backup layout.")
    if record["phase"] in ("prepared","staged"):
        after = record["after"]
        if set(after)!=set(names) or any(
                after[n].get("kind")!="file" or after[n].get("sha256")!=hashes[n] for n in names):
            raise ValueError("Invalid staged Cabinet state.")
    return record


def verify_staged(system,record):
    names = inventory_names(record["hashes"])
    check_case(system, names)
    if any(state(system/n)!=record["after"][n] for n in names):
        raise ValueError("Installed Cabinet mismatch.")


def recovery_plan(system,journal,*,transaction=None,expected=None):
    record = load(system,journal,transaction,expected)
    if record["phase"] in ("preparing","restored") or record.get("mode")=="borrowed":
        # The lifecycle never owns borrowed inodes, even if an external writer
        # replaces them after staging. Recovery does not touch those paths.
        return record
    before,after = record["before"],record["after"]
    names = inventory_names(record["hashes"])
    for name in names:
        prior = before[name]
        if prior["kind"] == "absent":
            continue
        original = journal/"originals"/name if record.get("originals_layout")==1 else journal/"original"
        if game.identity(original)!=prior["identity"]:
            raise ValueError("Original Cabinet backup identity changed: "+name)
        if original.is_symlink():
            link = os.readlink(original)
            if prior.get("link")!=link:
                raise ValueError("Original Cabinet link changed: "+name)
            source = system/link
        else:
            source = original
        if not source.is_file() or source.stat().st_size>64*1024**2 or files.digest(source)!=prior["sha256"]:
            raise ValueError("Original Cabinet backup bytes changed: "+name)
    check_case(system, names)
    for name in names:
        saved = journal/name
        if saved.is_symlink() or state(saved)!=after[name]:
            raise ValueError("Changed staged Cabinet binary: "+name)
        if state(system/name) not in (before[name],after[name]):
            raise ValueError("External Cabinet target change; restore reviewed bytes and retry: "+name)
    return record


def recover(system,journal,sources,guard,*,transaction=None,expected=None):
    if expected is None and sources is not None:
        expected = source_hashes(sources)
    record = recovery_plan(system,journal,transaction=transaction,expected=expected)
    if record["phase"] == "restored":
        return record
    guard()
    if record["phase"] != "preparing" and record.get("mode")!="borrowed":
        before,after = record["before"],record["after"]
        names = inventory_names(record["hashes"])
        for name in names:
            target = system/name
            current = state(target)
            if current == before[name]:
                continue
            if current != after[name]:
                raise ValueError("Cabinet target changed before restore: "+name)
            if before[name]["kind"] == "absent":
                target.unlink()
            else:
                original = journal/"originals"/name if record.get("originals_layout")==1 else journal/"original"
                pending = journal/("restore-"+name) if record.get("originals_layout")==1 else journal/"restore"
                if files.exists(pending):
                    if game.identity(pending)!=game.identity(original):
                        raise ValueError("Unknown Cabinet recovery link.")
                else:
                    os.link(original,pending,follow_symlinks=False)
                    files.sync_dir(journal)
                os.replace(pending,target)
                files.sync_dir(journal)
            files.sync_dir(system)
        if any(state(system/n)!=before[n] for n in names):
            raise ValueError("Cabinet restoration verification failed.")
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
                    os.link(journal/"originals"/"cabinet.dll",journal/"restore-cabinet.dll",follow_symlinks=False)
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
                report = {"status":"prefix_stage_preview","original":plan(system,journal,expected=source_hashes(sources))}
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
