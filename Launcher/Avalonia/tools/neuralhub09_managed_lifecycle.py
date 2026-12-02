#!/usr/bin/env python3
"""Persistent transaction orchestration acceptance test, not a live installer."""
from __future__ import annotations
import argparse
import configparser
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from contextlib import contextmanager, ExitStack

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_managed_game as game
from tools import neuralhub09_managed_prefix as prefix
from tools import neuralhub09_managed_registry as registry
from tools import neuralhub09_expanded_transaction as expanded
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_cabinet_transaction as files


@contextmanager
def lock(path):
    fd = os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


class Lifecycle:
    def __init__(self,root,reg,payload,hashes,sources,options):
        self.root = root
        self.reg = reg
        self.payload,self.hashes,self.sources = payload,hashes,sources
        self.options = options
        self.system = prefix.safe_system(reg.prefix)
        self.game_journal = root/game.MARKER
        self.prefix_journal = reg.prefix/prefix.MARKER
        self.receipt = root/"lifecycle.json"
        self.registry_journal = root/"registry.json"
        self.preview = root/"launch-options.json"

    def guard(self):
        # The only caller creates both mutable roots internally.
        if self.root.is_symlink() or prefix.safe_system(self.reg.prefix)!=self.system:
            raise ValueError("Fixture root changed.")

    def binding(self):
        return {"schema":1,"game":str(self.root),"game_identity":game.identity(self.root),
                "prefix":str(self.reg.prefix),"prefix_identity":game.identity(self.reg.prefix),
                "key":self.reg.key,"hashes":self.hashes}

    def install(self,stop=None):
        with lock(self.root),lock(self.reg.prefix):
            self.guard()
            if self.receipt.exists():
                raise ValueError("Existing lifecycle.")
            owned,borrowed,dirs = game.plan(self.root,self.payload,self.hashes)
            prefix.plan(self.system,self.prefix_journal)
            before = self.reg.get(registry.VALUE)
            record = {**self.binding(),"phase":"prepared","registry_before":before}
            files.atomic_json(self.receipt,record)
            print("  Stage game",file=sys.stderr,flush=True)
            game.stage(self.root,self.payload,self.hashes,self.game_journal,
                       owned,borrowed,dirs,self.guard)
            record["phase"]="game_staged"
            files.atomic_json(self.receipt,record)
            if stop=="game":
                return
            print("  Stage Cabinet",file=sys.stderr,flush=True)
            prefix.stage(self.system,self.prefix_journal,self.sources,self.guard)
            record["phase"]="prefix_staged"
            files.atomic_json(self.receipt,record)
            if stop=="prefix":
                return
            print("  Activate scoped registry",file=sys.stderr,flush=True)
            if self.reg.get(registry.VALUE)!=before:
                raise ValueError("Registry changed during staging.")
            registry.apply(self.reg,self.registry_journal)
            record["phase"]="registry_installed"
            files.atomic_json(self.receipt,record)
            if stop=="registry":
                return
            files.atomic_json(self.preview,{"options":self.options})
            record["phase"]="staged"
            files.atomic_json(self.receipt,record)

    def restore(self):
        with lock(self.root),lock(self.reg.prefix):
            self.guard()
            record = json.loads(check.checked(self.root,self.receipt.name,maximum=1024**2).read_text())
            if any(record.get(k)!=v for k,v in self.binding().items()):
                raise ValueError("Lifecycle identity changed.")
            if record["phase"]=="restored":
                return
            if record["phase"] not in ("prepared","game_staged","prefix_staged","registry_installed","staged"):
                raise ValueError("Invalid lifecycle phase.")
            if self.preview.exists():
                if json.loads(check.checked(self.root,self.preview.name,maximum=65536).read_text())!={"options":self.options}:
                    raise ValueError("Launch preview changed.")
                self.preview.unlink()
                files.sync_dir(self.root)
            # Stop on conflicts rather than blindly removing prerequisites
            # while a managed registry override might still be active.
            if self.registry_journal.exists():
                registry.restore(self.reg,self.registry_journal)
            if (self.prefix_journal/"receipt.json").exists():
                prefix.recover(self.system,self.prefix_journal,self.sources,self.guard)
            if (self.game_journal/"receipt.json").exists():
                game.recover(self.root,self.game_journal,self.hashes,self.guard)
            if self.reg.get(registry.VALUE)!=record["registry_before"]:
                raise ValueError("Original registry value not restored.")
            record["phase"]="restored"
            files.atomic_json(self.receipt,record)


def exercise(payload,bundle,proton,existing):
    payload,hashes = expanded.verify(payload)
    bundle,count = launch.verify(bundle,proton)
    sources = files.sources_for(bundle)
    options = launch.generate(bundle,existing)
    proton = proton.expanduser().resolve(strict=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-managed-lifecycle-") as work:
        for label,stop in (("complete_lifecycle",None),("interrupted_game_stage","game"),
                           ("interrupted_prefix_stage","prefix"),("interrupted_registry_stage","registry")):
            print("Testing "+label,file=sys.stderr,flush=True)
            root = Path(work)/label
            root.mkdir()
            reg = registry.ScopedRegistry(proton,root,"fixture.exe")
            reg.set("unrelated","builtin")
            before = reg.get(registry.VALUE)
            system = prefix.safe_system(reg.prefix)
            original = {n:prefix.state(system/n) for n in prefix.NAMES}
            folder = root/"game"
            folder.mkdir()
            (folder/"fixture.exe").write_bytes(b"fixture")
            tx = Lifecycle(folder,reg,payload,hashes,sources,options)
            tx.install(stop)
            if stop is None:
                for name,digest in hashes.items():
                    check.checked(folder,name,digest)
                if reg.get(registry.VALUE)!=registry.DESIRED:
                    raise ValueError("Registry activation failed.")
                if json.loads(tx.preview.read_text())!={"options":options}:
                    raise ValueError("Launch preview failed.")
                if any(files.digest(system/n)!=files.digest(sources[n]) for n in prefix.NAMES):
                    raise ValueError("Cabinet deployment failed.")
            # Reconstruct coordinator from persistent journals.
            tx = Lifecycle(folder,reg,payload,hashes,sources,options)
            tx.restore()
            tx.restore()
            if any((folder/n).exists() for n in hashes):
                raise ValueError("Managed game files remain.")
            if original!={n:prefix.state(system/n) for n in prefix.NAMES}:
                raise ValueError("Original Cabinet not restored.")
            if reg.get(registry.VALUE)!=before or reg.get("unrelated")!="builtin" or tx.preview.exists():
                raise ValueError("Registry or launch restoration failed.")
            results[label]=True
    return {"passed":all(results.values()),"tests":results,
            "payload_files_verified":len(hashes),"bundle_files_verified":count,
            "fixture_only":True,"real_game_modified":False,"real_prefix_modified":False,
            "steam_modified":False,"game_launch_tested":False,
            "install_ready":False,"rendering_verified":False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--payload",type=Path,required=True)
    p.add_argument("--linux-bundle",type=Path,required=True)
    p.add_argument("--proton",type=Path,required=True)
    p.add_argument("--existing",default="")
    args = p.parse_args()
    try:
        report = exercise(args.payload,args.linux_bundle,args.proton,args.existing)
    except (OSError,ValueError,KeyError,RuntimeError,configparser.Error,subprocess.SubprocessError) as error:
        report = {"passed":False,"error":str(error)}
    print(json.dumps(report,indent=2))
    return int(not report["passed"])


if __name__=="__main__":
    sys.exit(main())
