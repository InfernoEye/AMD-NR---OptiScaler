#!/usr/bin/env python3
"""Exercise reversible backend settings on disposable copies of R30 INI.

No live game path is accepted. Native backend auto selection is a fallback,
not a claim that a particular native implementation has been selected.
"""
from __future__ import annotations

import argparse
import configparser
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_r30_expand as expand
from tools import neuralhub09_expanded_transaction as expanded
from tools.neuralhub09_cabinet_transaction import atomic_json, sync_dir

# Only values observed in R30's working configuration or upstream defaults.
# Do not invent selectors for lmxxf, Mochizuki or NeuralHub 0.8.
HOST = {("DLSS", "NeuralHubEnabled"): "true",
        ("DLSS", "NeuralHubNrSelected"): "true",
        ("DLSS", "NeuralHubNrEnabled"): "true",
        ("DlssNr", "NrBackend"): "daniel",
        ("DlssNr", "Enabled"): "auto"}
NATIVE_AUTO = {("DLSS", "NeuralHubEnabled"): "false",
               ("DLSS", "NeuralHubNrSelected"): "auto",
               ("DLSS", "NeuralHubNrEnabled"): "false",
               ("DlssNr", "NrBackend"): "auto",
               ("DlssNr", "Enabled"): "auto"}
MODES = {"neuralhub09": HOST, "native-auto": NATIVE_AUTO}
KEYS = set(HOST)
SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*(?:[;#].*)?$")
ENTRY = re.compile(r"^(\s*)([A-Za-z0-9_]+)(\s*=\s*)(.*)$")


def slots(raw):
    lines = raw.splitlines(keepends=True)
    found = {}
    section = None
    canonical = {(s.casefold(), k.casefold()):(s,k) for s,k in KEYS}
    for i,line in enumerate(lines):
        body = line.rstrip("\r\n")
        header = SECTION.fullmatch(body)
        if header:
            section = header[1].casefold()
            continue
        match = ENTRY.fullmatch(body)
        if not match:
            continue
        key = canonical.get((section, match[2].casefold()))
        if key is None:
            continue
        if key in found:
            raise ValueError("Duplicate managed setting: " + str(key))
        value = re.fullmatch(r"([A-Za-z0-9_-]+)([ \t]*(?:[;#].*)?)",match[4])
        if value is None:
            raise ValueError("Unsupported managed setting format: " + str(key))
        found[key] = (i, match[1]+match[2]+match[3], value[1],
                      value[2]+line[len(body):])
    if set(found) != KEYS:
        raise ValueError("Missing managed settings.")
    return lines,found


def values(raw):
    return {key:row[2] for key,row in slots(raw)[1].items()}


def transform(raw, desired):
    lines,found = slots(raw)
    for key,value in desired.items():
        i,prefix,_,suffix = found[key]
        if not re.fullmatch(r"[A-Za-z0-9_-]+",value):
            raise ValueError("Unsupported value.")
        lines[i] = prefix+value+suffix
    result = "".join(lines)
    if any(values(result)[key] != value for key,value in desired.items()):
        raise ValueError("Setting verification failed.")
    return result


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4*1024*1024:
        raise ValueError("Unsafe fixture configuration.")
    return path.read_bytes().decode("utf-8")


def replace(path, before, after):
    if read(path) != before:
        raise ValueError("Configuration changed before write.")
    fd,name = tempfile.mkstemp(prefix=".backend-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(after.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name,path.stat().st_mode & 0o777)
        if read(path) != before:
            raise ValueError("Configuration changed during preparation.")
        os.replace(name,path)
        sync_dir(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def encode(mapping):
    return {s+"."+k:v for (s,k),v in mapping.items()}


def apply(path,journal,mode,interrupt=False):
    if journal.exists() or journal.is_symlink():
        raise ValueError("Existing transaction.")
    if mode not in MODES:
        raise ValueError("Unverified backend selector.")
    raw = read(path)
    before = values(raw)
    desired = MODES[mode]
    # Only switch between reviewed profiles. Unknown or partially edited
    # configurations are deliberately not silently normalized.
    if before not in MODES.values():
        raise ValueError("Unrecognized current backend settings.")
    after = transform(raw,desired)
    record = {"schema":1,"mode":mode,"before":encode(before),
              "after":encode(desired),"phase":"prepared"}
    atomic_json(journal,record)
    replace(path,raw,after)
    if not interrupt:
        record["phase"] = "installed"
        atomic_json(journal,record)


def restore(path,journal):
    record = json.loads(read(journal))
    if (record.get("schema") != 1 or record.get("mode") not in MODES
            or record.get("phase") not in ("prepared","installed","restored")):
        raise ValueError("Unexpected backend journal.")
    desired = MODES[record["mode"]]
    if record["after"] != encode(desired):
        raise ValueError("Invalid journal target.")
    originals = [p for p in MODES.values() if encode(p) == record["before"]]
    if len(originals) != 1:
        raise ValueError("Unrecognized journal origin.")
    original = originals[0]
    raw = read(path)
    current = values(raw)
    if current != original and current != desired:
        raise ValueError("Managed setting changed externally; refusing rollback.")
    if current != original:
        replace(path,raw,transform(raw,original))
    record["phase"] = "restored"
    atomic_json(journal,record)


def exercise(payload):
    payload,hashes = expanded.verify(payload)
    original = read(payload/"OptiScaler.ini")
    if values(original) != HOST:
        raise ValueError("Expected expanded NeuralHub profile.")
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-backend-fixture-") as work:
        root = Path(work)
        def fixture(label,raw=original):
            print("Testing "+label,file=sys.stderr,flush=True)
            folder = root/label
            folder.mkdir()
            path = folder/"OptiScaler.ini"
            path.write_bytes(raw.encode("utf-8"))
            return path,folder/"journal.json"

        for label,mode,raw,interrupt in (
            ("host_to_native_auto","native-auto",original,False),
            ("native_auto_to_host","neuralhub09",transform(original,NATIVE_AUTO),False),
            ("prepared_journal_recovery","native-auto",original,True),
            ("identical_profile","neuralhub09",original,False)):
            path,journal = fixture(label,raw)
            apply(path,journal,mode,interrupt)
            if values(read(path)) != MODES[mode]:
                raise ValueError("Switch verification failed.")
            restore(path,journal)
            restore(path,journal)
            if read(path) != raw:
                raise ValueError("Exact restoration failed.")
            results[label] = True

        label = "unrelated_settings_preserved"
        path,journal = fixture(label)
        apply(path,journal,"native-auto")
        addition = "\n; user comment\n[FixtureUser]\nCustomValue=42\n"
        path.write_bytes((read(path)+addition).encode("utf-8"))
        restore(path,journal)
        if read(path) != original+addition:
            raise ValueError("Unrelated edits lost.")
        results[label] = True

        label = "managed_external_change_preserved"
        path,journal = fixture(label)
        apply(path,journal,"native-auto")
        changed = transform(read(path),{("DlssNr","NrBackend"):"unknown"})
        path.write_bytes(changed.encode("utf-8"))
        try:
            restore(path,journal)
        except ValueError:
            if read(path) != changed:
                raise ValueError("External edit lost.")
        else:
            raise ValueError("External edit was not rejected.")
        results[label] = True

        for label,raw,mode in (
            ("duplicate_key_rejected",original+"\n[DLSS]\nNeuralHubEnabled=false\n","native-auto"),
            ("unknown_selector_rejected",original,"neuralhub08"),
            ("unknown_current_profile_rejected",transform(original,{("DlssNr","NrBackend"):"unknown"}),"native-auto")):
            path,journal = fixture(label,raw)
            try:
                apply(path,journal,mode)
            except ValueError:
                if journal.exists() or read(path) != raw:
                    raise ValueError("Rejected transaction modified configuration.")
            else:
                raise ValueError("Unsupported switch accepted.")
            results[label] = True
    return {"passed":all(results.values()),"tests":results,
            "payload_files_verified":len(hashes),"fixture_only":True,
            "real_game_modified":False,"real_prefix_modified":False,
            "native_backend_selection_verified":False,
            "neuralhub08_supported":False,"install_ready":False,
            "rendering_verified":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload",type=Path,required=True)
    args = parser.parse_args()
    try:
        report = exercise(args.payload)
    except (OSError,ValueError,KeyError,configparser.Error) as error:
        report = {"passed":False,"error":str(error)}
    print(json.dumps(report,indent=2))
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main())
