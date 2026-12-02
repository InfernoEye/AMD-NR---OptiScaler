#!/usr/bin/env python3
"""Exercise coordinated INI and launch-profile transactions, fixture only.

Launch profiles are plain temporary text files, not Steam configuration.
Native baseline is supplied explicitly; its runtime readiness is not inferred.
"""
from __future__ import annotations

import argparse
import configparser
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_backend_transaction as backend
from tools import neuralhub09_expanded_transaction as expanded
from tools import neuralhub09_launch_options as launch
from tools.neuralhub09_cabinet_transaction import atomic_json


class Fixture:
    def __init__(self,root,raw,profiles,mode):
        root.mkdir()
        self.ini = root/"OptiScaler.ini"
        self.options = root/"launch-options.txt"
        self.journal = root/"profile-journal.json"
        self.profiles = profiles
        self.ini.write_bytes(backend.transform(raw,backend.MODES[mode]).encode("utf-8"))
        self.options.write_text(profiles[mode])

    def snapshot(self):
        return backend.read(self.ini),backend.read(self.options)

    def switch(self,mode,stop=None):
        if self.journal.exists() or mode not in self.profiles:
            raise ValueError("Existing transaction or unknown target profile.")
        raw,options = self.snapshot()
        current = [m for m in self.profiles if backend.values(raw) == backend.MODES[m]
                   and options == self.profiles[m]]
        if len(current) != 1:
            raise ValueError("INI and launch environment do not match a reviewed profile.")
        record = {"schema":1,"before":current[0],"after":mode,
                  "launch_before":options,"launch_after":self.profiles[mode],
                  "phase":"prepared"}
        atomic_json(self.journal,record)
        if stop == 0:
            return
        backend.replace(self.ini,raw,backend.transform(raw,backend.MODES[mode]))
        if stop == 1:
            return
        backend.replace(self.options,options,self.profiles[mode])
        if stop == 2:
            return
        record["phase"] = "installed"
        atomic_json(self.journal,record)

    def restore(self):
        record = json.loads(backend.read(self.journal))
        if (record.get("schema") != 1 or record.get("phase") not in
                ("prepared","installed","restored")):
            raise ValueError("Invalid journal.")
        before,after = record["before"],record["after"]
        if (before not in self.profiles or after not in self.profiles
                or record["launch_before"] != self.profiles[before]
                or record["launch_after"] != self.profiles[after]):
            raise ValueError("Unexpected launch profile journal.")
        raw,options = self.snapshot()
        current = backend.values(raw)
        # Validate both resources before changing either. An unrelated INI
        # edit is allowed; launch text is owned as a complete field.
        if current not in (backend.MODES[before],backend.MODES[after]):
            raise ValueError("Managed INI changed externally.")
        if options not in (self.profiles[before],self.profiles[after]):
            raise ValueError("Launch environment changed externally.")
        if options != self.profiles[before]:
            backend.replace(self.options,options,self.profiles[before])
        if current != backend.MODES[before]:
            backend.replace(self.ini,raw,backend.transform(raw,backend.MODES[before]))
        record["phase"] = "restored"
        atomic_json(self.journal,record)


def exercise(payload,bundle,proton,native):
    payload,hashes = expanded.verify(payload)
    bundle,count = launch.verify(bundle,proton)
    # A conservative baseline accepted by the existing generator; legacy
    # wrappers and custom Wine overrides still require manual review.
    launch.parse_existing(native)
    profiles = {"native-auto":native,"neuralhub09":launch.generate(bundle,native)}
    raw = backend.read(payload/"OptiScaler.ini")
    if backend.values(raw) != backend.HOST:
        raise ValueError("Unexpected expanded profile.")
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-profile-fixture-") as work:
        root = Path(work)
        def fixture(label,mode="native-auto"):
            print("Testing "+label,file=sys.stderr,flush=True)
            return Fixture(root/label,raw,profiles,mode)

        for label,start,target,stop in (
            ("native_to_host","native-auto","neuralhub09",None),
            ("host_to_native","neuralhub09","native-auto",None),
            ("prepared_only","native-auto","neuralhub09",0),
            ("interrupted_after_ini","native-auto","neuralhub09",1),
            ("interrupted_after_launch","native-auto","neuralhub09",2),
            ("identical_profile","neuralhub09","neuralhub09",None)):
            f = fixture(label,start)
            before = f.snapshot()
            f.switch(target,stop)
            if stop is None:
                ini,options = f.snapshot()
                if backend.values(ini) != backend.MODES[target] or options != profiles[target]:
                    raise ValueError("Switch verification failed.")
            f.restore()
            f.restore()
            if f.snapshot() != before:
                raise ValueError("Restoration mismatch: "+label)
            results[label] = True

        label = "unrelated_ini_edit_preserved"
        f = fixture(label)
        before = f.snapshot()
        f.switch("neuralhub09")
        addition = "\n[FixtureUser]\nCustomValue=42\n"
        f.ini.write_bytes((backend.read(f.ini)+addition).encode("utf-8"))
        f.restore()
        if f.snapshot() != (before[0]+addition,before[1]):
            raise ValueError("Unrelated edit lost.")
        results[label] = True

        for label,field in (("external_launch_edit_preserved","launch"),
                            ("external_backend_edit_preserved","ini")):
            f = fixture(label)
            f.switch("neuralhub09")
            if field == "launch":
                f.options.write_text(profiles["neuralhub09"]+" -user-change")
            else:
                f.ini.write_bytes(backend.transform(backend.read(f.ini),
                    {("DlssNr","NrBackend"):"unknown"}).encode("utf-8"))
            before = f.snapshot()
            try:
                f.restore()
            except ValueError:
                if f.snapshot() != before:
                    raise ValueError("Conflict changed.")
            else:
                raise ValueError("External edit accepted.")
            results[label] = True

        label = "mismatched_profile_rejected"
        f = fixture(label)
        f.options.write_text(profiles["neuralhub09"])
        before = f.snapshot()
        try:
            f.switch("neuralhub09")
        except ValueError:
            if f.snapshot() != before or f.journal.exists():
                raise ValueError("Rejected switch modified state.")
        else:
            raise ValueError("Mismatched profile accepted.")
        results[label] = True

        label = "legacy_wrapper_rejected"
        try:
            launch.generate(bundle,'"/tmp/amdnr-linux/run.sh" %command%')
        except ValueError:
            results[label] = True
        else:
            raise ValueError("Legacy wrapper accepted.")
    return {"passed":all(results.values()),"tests":results,
            "payload_files_verified":len(hashes),"bundle_files_verified":count,
            "fixture_only":True,"steam_modified":False,"real_game_modified":False,
            "real_prefix_modified":False,"prefix_dependency_switch_verified":False,
            "native_rendering_verified":False,"install_ready":False,
            "rendering_verified":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload",type=Path,required=True)
    parser.add_argument("--linux-bundle",type=Path,required=True)
    parser.add_argument("--proton",type=Path,required=True)
    parser.add_argument("--native-launch",required=True)
    args = parser.parse_args()
    try:
        report = exercise(args.payload,args.linux_bundle,args.proton,args.native_launch)
    except (OSError,ValueError,KeyError,configparser.Error) as error:
        report = {"passed":False,"error":str(error)}
    print(json.dumps(report,indent=2))
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main())
