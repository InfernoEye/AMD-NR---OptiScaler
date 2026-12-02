#!/usr/bin/env python3
"""Persistent executable-specific Cabinet registry activation.

Uses locally compiled registry helper; never imports a full registry file.
Live writes are not exposed until the unified installer coordinates locks.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_registry_transaction as base
from tools.neuralhub09_cabinet_transaction import atomic_json
from tools import neuralhub09_managed_game as game

VALUE = "cabinet"
DESIRED = "native,builtin"


def key_for(exe):
    if not re.fullmatch(r"[A-Za-z0-9_. -]{1,180}\.exe",exe,re.I):
        raise ValueError("Unsupported executable basename.")
    return "HKCU\\Software\\Wine\\AppDefaults\\"+exe+"\\DllOverrides"


class ScopedRegistry(base.Registry):
    def __init__(self,proton,scratch,exe):
        self.key = key_for(exe)
        super().__init__(proton,scratch)
        source = scratch/"registry-helper.c"
        guest = base.GUEST.replace("amdnr-registry-test.exe",exe)
        if "amdnr-registry-test.exe" in guest and exe != "amdnr-registry-test.exe":
            raise ValueError("Helper key substitution failed.")
        source.write_text(guest)
        subprocess.run(["x86_64-w64-mingw32-gcc","-O2",str(source),
                        "-o",str(self.exe),"-ladvapi32"],check=True,
                       capture_output=True,text=True,timeout=90)
        self.prefix = scratch/"compatdata/pfx"


def binding(reg):
    return {"key":reg.key,"prefix":str(reg.prefix),
            "prefix_identity":game.identity(reg.prefix),
            "value":VALUE,"after":DESIRED}


def apply(reg,journal,stop=None):
    if journal.exists() or journal.is_symlink():
        raise ValueError("Existing registry transaction.")
    before = reg.get(VALUE)
    record = {"schema":1,**binding(reg),"before":before,"phase":"prepared"}
    atomic_json(journal,record)
    if stop == 0:
        return
    if reg.get(VALUE)!=before:
        raise ValueError("Registry changed before deployment.")
    if before!=DESIRED:
        reg.set(VALUE,DESIRED)
    if stop == 1:
        return
    record["phase"]="installed"
    atomic_json(journal,record)


def restore(reg,journal):
    if journal.is_symlink() or not journal.is_file() or journal.stat().st_size>65536:
        raise ValueError("Unsafe registry journal.")
    record = json.loads(journal.read_text())
    if (record.get("schema")!=1 or any(record.get(k)!=v for k,v in binding(reg).items())
            or record.get("phase") not in ("prepared","installed","restored")):
        raise ValueError("Registry journal identity mismatch.")
    before = record["before"]
    if before is not None and not re.fullmatch(r"[A-Za-z,]+",before):
        raise ValueError("Unsupported original registry value.")
    if record["phase"]=="restored":
        return
    current = reg.get(VALUE)
    if current!=before:
        if current!=DESIRED:
            raise ValueError("External registry change; refusing restoration.")
        if before is None:
            reg.delete(VALUE)
        else:
            reg.set(VALUE,before)
    if reg.get(VALUE)!=before:
        raise ValueError("Registry restoration failed.")
    record["phase"]="restored"
    atomic_json(journal,record)


def exercise(proton):
    proton = proton.expanduser().resolve(strict=True)
    if proton.name!="proton" or not os.access(proton,os.X_OK):
        raise ValueError("Select executable Proton runner.")
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-managed-registry-") as work:
        scratch = Path(work)
        reg = ScopedRegistry(proton,scratch,"Example Game-Win64-Shipping.exe")
        reg.set("unrelated","builtin")
        for label,before,stop in (
            ("absent_value_restored",None,None),
            ("existing_value_restored","builtin",None),
            ("identical_value_preserved",DESIRED,None),
            ("prepared_only_recovery","builtin",0),
            ("interrupted_write_recovery","builtin",1)):
            print("Testing "+label,file=sys.stderr,flush=True)
            current = reg.get(VALUE)
            if before is None and current is not None:
                reg.delete(VALUE)
            elif before is not None and current!=before:
                reg.set(VALUE,before)
            journal = scratch/(label+".json")
            apply(reg,journal,stop)
            if stop!=0 and reg.get(VALUE)!=DESIRED:
                raise ValueError("Activation failed.")
            restore(reg,journal)
            restore(reg,journal)
            if reg.get(VALUE)!=before or reg.get("unrelated")!="builtin":
                raise ValueError("Restoration failed.")
            results[label]=True
        print("Testing external_change_preserved",file=sys.stderr,flush=True)
        journal = scratch/"external.json"
        apply(reg,journal)
        reg.set(VALUE,"native")
        try:
            restore(reg,journal)
        except ValueError:
            if reg.get(VALUE)!="native":
                raise ValueError("External change overwritten.")
        else:
            raise ValueError("External change accepted.")
        results["external_change_preserved"]=True
        print("Testing wrong_executable_journal_rejected",file=sys.stderr,flush=True)
        record = json.loads(journal.read_text())
        record["key"]=key_for("OtherGame.exe")
        wrong = scratch/"wrong.json"
        atomic_json(wrong,record)
        try:
            restore(reg,wrong)
        except ValueError:
            results["wrong_executable_journal_rejected"]=True
        else:
            raise ValueError("Wrong executable journal accepted.")
        # Inspect actual on-disk Wine registry after helper exits.
        from tools.neuralhub09_recovery_capture import registry_sections
        raw = (reg.prefix/"user.reg").read_text()
        sections = registry_sections(raw,"Example Game-Win64-Shipping.exe")
        scoped = reg.key.removeprefix("HKCU\\").casefold()
        results["actual_executable_scope_verified"] = scoped in sections and '"cabinet"="native"' in sections[scoped]
    return {"passed":all(results.values()),"tests":results,
            "temporary_prefix":True,"real_prefix_modified":False,
            "game_modified":False,"steam_modified":False,
            "live_registry_activation_supported":False,
            "install_ready":False,"rendering_verified":False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--proton",type=Path,required=True)
    p.add_argument("--self-test",action="store_true",required=True)
    args = p.parse_args()
    try:
        report = exercise(args.proton)
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
        report = {"passed":False,"error":str(error)}
    print(json.dumps(report,indent=2))
    return int(not report["passed"])


if __name__=="__main__":
    sys.exit(main())
