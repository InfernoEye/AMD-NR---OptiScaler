#!/usr/bin/env python3
"""Coordinate managed game, Cabinet and registry transactions under both root locks.

The command-line entry point still exercises only disposable fixtures. Live callers
provide a guarded registry adapter and enforce Steam identity and inactivity.
"""
from __future__ import annotations
import argparse
import configparser
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from uuid import uuid4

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


MARKER = ".amdnr-neuralhub-lifecycle"
PHASES = ("prepared","game_prepared","game_staged","prefix_prepared","prefix_staged",
          "registry_prepared","registry_installed","staged","cleaning","restored")


def read_receipt(path):
    """Read metadata without invoking Wine. Treat it as untrusted until bound."""
    record = files.read_json(path)
    if (record.get("schema")!=2 or record.get("phase") not in PHASES
            or not isinstance(record.get("transaction"),str)
            or not re.fullmatch(r"[a-f0-9]{32}",record["transaction"])
            or not isinstance(record.get("metadata"),dict)):
        raise ValueError("Invalid lifecycle receipt.")
    return record


def _temporary_only(path):
    return path.is_dir() and not path.is_symlink() and all(
        p.name.startswith(".journal-") and not p.is_symlink() and p.is_file()
        for p in path.iterdir())


class Lifecycle:
    def __init__(self,root,reg,payload=None,hashes=None,sources=None,options=None,*,metadata=None):
        self.root = root
        self.reg = reg
        self.payload,self.hashes,self.sources = payload,hashes,sources
        self.options = options
        self.metadata = {} if metadata is None else metadata
        self.system = prefix.safe_system(reg.prefix)
        self._root_id,self._prefix_id,self._system_id = map(game.identity,(root,reg.prefix,self.system))
        self.game_journal = root/game.MARKER
        self.prefix_journal = reg.prefix/prefix.MARKER
        self.control = root/MARKER
        self.receipt = self.control/"receipt.json"
        self.registry_journal = self.control/"registry.json"
        self.preview = self.control/"launch-options.json"

    def guard(self):
        if (not self.root.is_dir() or any(p.is_symlink() for p in (self.root,*self.root.parents))
                or prefix.safe_system(self.reg.prefix)!=self.system
                or tuple(map(game.identity,(self.root,self.reg.prefix,self.system)))!=
                   (self._root_id,self._prefix_id,self._system_id)):
            raise ValueError("Game or prefix root identity changed.")
        if self.root.is_relative_to(self.reg.prefix) or self.reg.prefix.is_relative_to(self.root):
            raise ValueError("Game and prefix roots overlap.")
        for path in (self.game_journal,self.prefix_journal,self.receipt,
                     self.registry_journal,self.preview):
            if any(p.is_symlink() for p in (path,*path.parents)):
                raise ValueError("Redirected transaction path: "+str(path))

    def binding(self):
        return {"schema":2,"game":str(self.root),"game_identity":self._root_id,
                "prefix":str(self.reg.prefix),"prefix_identity":self._prefix_id,
                "system_identity":self._system_id,"key":self.reg.key}

    def _record(self):
        control = self.receipt.parent
        if not files.exists(self.receipt):
            if (files.exists(control) and not _temporary_only(control)) or any(
                    files.exists(p) for p in (self.registry_journal,self.preview)):
                raise ValueError("Lifecycle receipt missing from nonempty control directory.")
            return None
        record = read_receipt(self.receipt)
        if (any(record.get(k)!=v for k,v in self.binding().items())
                or record.get("control_identity")!=game.identity(control)):
            raise ValueError("Lifecycle identity changed.")
        game.manifest(record.get("hashes"))
        if set(game.manifest(record.get("cabinet_hashes")))!=set(prefix.NAMES):
            raise ValueError("Incomplete Cabinet manifest.")
        registry.valid_value(record["registry_before"])
        if not isinstance(record.get("options"),(str,dict)):
            raise ValueError("Missing launch options in lifecycle receipt.")
        return record

    def status(self,*,verify=False):
        """Inspect the bound receipt; opt-in verification may invoke Wine."""
        with lock(self.root),lock(self.reg.prefix):
            self.guard()
            record = self._record()
            if record is None:
                return None
            record["integrity"] = {"checked":False,"ok":None,"problems":[]}
            if verify and record["phase"]=="staged":
                problems = self._integrity(record)
                record["integrity"] = {"checked":True,"ok":not problems,"problems":problems}
            return record

    def _integrity(self,record):
        transaction = record["transaction"]
        problems = []
        def verify(label,check_fn):
            try:
                check_fn()
            except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError) as error:
                problems.append(f"{label}: {error}")

        def game_files():
            staged = game.load(self.root,self.game_journal,record["hashes"],transaction)
            if staged["phase"]!="staged":
                raise ValueError("Game transaction is not staged.")
            for name in staged["owned"]:
                if game.identity(game.safe(self.root,name))!=staged["inodes"][name]:
                    problems.append("Game ownership changed: "+name)

        def cabinet():
            staged = prefix.recovery_plan(self.system,self.prefix_journal,transaction=transaction,
                                          expected=record["cabinet_hashes"])
            if staged["phase"]!="staged":
                raise ValueError("Cabinet files are not activated.")
            prefix.verify_staged(self.system,staged)

        def cabinet_registry():
            staged,current = registry.recovery_plan(self.reg,self.registry_journal,transaction=transaction,
                                                     expected_before=record["registry_before"])
            if staged["phase"]!="installed" or current!=registry.DESIRED:
                raise ValueError("Cabinet registry override is not activated.")

        verify("Game journal",game_files)
        for name,digest in record["hashes"].items():
            verify(name,lambda: check.checked(self.root,name,digest))
        verify("Cabinet",cabinet)
        verify("Registry",cabinet_registry)
        verify("Launch options",lambda: self._check_preview(record,required=True))
        return problems

    def _install_plan(self, *, replace_orphan=False):
        record = self._record()
        if record is not None and record["phase"]!="restored":
            raise ValueError("Existing managed lifecycle; recover it first.")
        if (self.payload is None or self.hashes is None or not isinstance(self.sources,dict)
                or not isinstance(self.options,(str,dict))):
            raise ValueError("Install requires a verified payload, Cabinet sources and launch options.")
        if not isinstance(self.metadata,dict):
            raise ValueError("Invalid lifecycle metadata.")
        for source in (self.payload,*self.sources.values()):
            source = source.absolute()
            if any(source.is_relative_to(root) or root.is_relative_to(source) for root in (self.root,self.reg.prefix)):
                raise ValueError("Deployment and source overlap.")
        if any(files.exists(p) for p in (self.registry_journal,self.preview)):
            raise ValueError("Existing registry or launch journal.")
        planned = game.plan(self.root,self.payload,self.hashes,allow_wrapper_dir=True)
        expected = prefix.source_hashes(self.sources)
        if replace_orphan and files.exists(self.prefix_journal):
            retired = prefix.retire_orphan(self.system,self.prefix_journal,self.guard)
            self.metadata = {**self.metadata, "retired_prefix": retired}
        prefix.plan(self.system,self.prefix_journal,expected=expected)
        return record,planned,expected

    def preflight(self):
        """Check install prerequisites without mutating files or invoking Wine."""
        with lock(self.root),lock(self.reg.prefix):
            self.guard()
            record,_,_ = self._install_plan()
            return record

    def install(self,stop=None,*,replace_orphan=False):
        with lock(self.root),lock(self.reg.prefix):
            self.guard()
            _,(owned,borrowed,dirs),cabinet_hashes = self._install_plan(replace_orphan=replace_orphan)
            before = registry.valid_value(self.reg.get(registry.VALUE))
            self.guard()
            control = self.receipt.parent
            if not files.exists(control):
                control.mkdir(mode=0o700)
                files.sync_dir(control.parent)
            transaction = uuid4().hex
            record = {**self.binding(),"control_identity":game.identity(control),"transaction":transaction,
                      "registry_before":before,"hashes":self.hashes,"cabinet_hashes":cabinet_hashes,
                      "options":self.options,"metadata":self.metadata}

            def advance(phase):
                record["phase"] = phase
                files.atomic_json(self.receipt,record)

            advance("prepared")
            game.stage(self.root,self.payload,self.hashes,self.game_journal,owned,borrowed,dirs,self.guard,
                       transaction=transaction,prepared=lambda: advance("game_prepared"))
            advance("game_staged")
            if stop=="game":
                return record
            prefix.stage(self.system,self.prefix_journal,self.sources,self.guard,transaction=transaction,
                         expected=cabinet_hashes,prepared=lambda: advance("prefix_prepared"))
            advance("prefix_staged")
            if stop=="prefix":
                return record
            self.guard()
            registry.apply(self.reg,self.registry_journal,transaction=transaction,expected_before=before,
                           prepared=lambda: advance("registry_prepared"))
            advance("registry_installed")
            if stop=="registry":
                return record
            files.atomic_json(self.preview,{"options":self.options})
            advance("staged")
            return record

    def _check_preview(self,record,*,required=False):
        if not required and not files.exists(self.preview):
            return
        if files.read_json(self.preview,262144)!={"options":record["options"]}:
            raise ValueError("Launch options preview changed; refusing removal.")

    def _component(self,journal,phase,required):
        """A pre-receipt interruption can only leave an empty or tmp-only directory."""
        receipt = journal/"receipt.json"
        if files.exists(receipt):
            return True
        if PHASES.index(phase)>=PHASES.index(required):
            raise ValueError("Required transaction receipt is missing: "+str(receipt))
        if files.exists(journal) and not _temporary_only(journal):
            raise ValueError("Unrecognized transaction directory: "+str(journal))
        return False

    def _check_component_phase(self,phase,component,saved):
        if PHASES.index(phase)>=PHASES.index(component+"_staged"):
            allowed = ("staged","restored")
        elif PHASES.index(phase)>=PHASES.index(component+"_prepared"):
            allowed = ("prepared","staged","restored")
        else:
            return
        if saved["phase"] not in allowed:
            raise ValueError(f"{component.capitalize()} journal predates the lifecycle checkpoint.")

    def _clean(self,record):
        self.guard()
        journals = record["cleanup"]
        if not isinstance(journals,dict) or not set(journals)<={"prefix","game"}:
            raise ValueError("Invalid cleanup inventory.")
        for name,journal in (("prefix",self.prefix_journal),("game",self.game_journal)):
            if files.exists(journal):
                if identity := journals.get(name):
                    if game.identity(journal)!=identity or not journal.is_dir():
                        raise ValueError("Transaction journal was replaced: "+str(journal))
                else:
                    raise ValueError("Unexpected transaction journal: "+str(journal))
                # Journals are reserved private transaction directories (not live
                # game data). Cleanup is resumable using their persisted inodes.
                shutil.rmtree(journal)
                files.sync_dir(journal.parent)
        if files.exists(self.registry_journal):
            reg = registry.load(self.reg,self.registry_journal,record["transaction"],record["registry_before"])
            if reg["phase"]!="restored":
                raise ValueError("Cannot discard an active registry journal.")
            self.registry_journal.unlink()
            files.sync_dir(self.registry_journal.parent)
        if files.exists(self.preview):
            self._check_preview(record)
            self.preview.unlink()
            files.sync_dir(self.preview.parent)
        record["phase"] = "restored"
        files.atomic_json(self.receipt,record)
        return record

    def restore(self,*,preserve_replaced_configs=False,force_owned=False):
        """Undo installed changes using persistent evidence, without prepared assets.

        Opt in only after user approval to back up and remove regular files at
        known mutable configuration paths where an editor replaced the inode.
        No other externally replaced files are removed by this option.
        """
        with lock(self.root),lock(self.reg.prefix):
            self.guard()
            record = self._record()
            if record is None or record["phase"]=="restored":
                return record
            if record["phase"]=="cleaning":
                return self._clean(record)
            phase,transaction = record["phase"],record["transaction"]
            backup = self.receipt.parent/"recovery"/transaction
            before = record["registry_before"]
            cabinet_hashes = record["cabinet_hashes"]
            self._check_preview(record)
            has_game = self._component(self.game_journal,phase,"game_prepared")
            has_prefix = self._component(self.prefix_journal,phase,"prefix_prepared")
            has_registry = files.exists(self.registry_journal)
            if not has_registry and PHASES.index(phase)>=PHASES.index("registry_prepared"):
                raise ValueError("Required registry journal is missing.")
            if has_game:
                saved,_ = game.recovery_plan(self.root,self.game_journal,record["hashes"],transaction=transaction,
                                             backup=backup,preserve_replaced_configs=preserve_replaced_configs,force_owned=force_owned)
                self._check_component_phase(phase,"game",saved)
            if has_prefix:
                saved = prefix.recovery_plan(self.system,self.prefix_journal,transaction=transaction,
                                             expected=cabinet_hashes)
                self._check_component_phase(phase,"prefix",saved)
            if has_registry:
                registry.restore(self.reg,self.registry_journal,transaction=transaction,expected_before=before)
            elif self.reg.get(registry.VALUE)!=before:
                raise ValueError("Original Cabinet registry value changed without managed activation.")
            if has_prefix:
                prefix.recover(self.system,self.prefix_journal,None,self.guard,transaction=transaction,expected=cabinet_hashes)
            preserved = {}
            if has_game:
                restored = game.recover(self.root,self.game_journal,record["hashes"],self.guard,
                                        transaction=transaction,backup=backup,
                                        preserve_replaced_configs=preserve_replaced_configs,force_owned=force_owned)
                preserved = restored["preserved_configs"]
            if self.reg.get(registry.VALUE)!=before:
                raise ValueError("Original Cabinet registry value not restored.")
            cleanup = {n:game.identity(j) for n,j in (("game",self.game_journal),("prefix",self.prefix_journal))
                       if files.exists(j)}
            record.update(phase="cleaning",preserved_configs=preserved,cleanup=cleanup)
            files.atomic_json(self.receipt,record)
            return self._clean(record)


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
