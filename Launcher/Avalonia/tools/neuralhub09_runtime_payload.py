#!/usr/bin/env python3
"""Build a local composite payload; no downloads or redistribution."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
import tempfile
import os

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_expanded_transaction as expanded
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_game_transaction as basic
from tools.neuralhub09_cabinet_transaction import atomic_json,copy_new,sync_dir

EXTRA = {
    "d3d12.dll":"8c95117f66267fadfcc5c31bbeb59c55a0efe5d60b7d64e7e1ba7644ade3bc34",
    "d3d12core.dll":"2ca8ce3be367a55ce4a8acd9f4a20068059ee75c481d6010e149260d2345c8a0",
    "d3dcompiler_47.dll":"4432bbd1a390874f3f0a503d45cc48d346abc3a8c0213c289f4b615bf0ee84f3",
}
RECEIPT = "runtime-payload.json"


def verify(path):
    path = path.expanduser().absolute()
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError("Redirected runtime payload.")
    record = json.loads(check.checked(path,RECEIPT,maximum=262144).read_text())
    if record != {"schema":1,"extra":EXTRA}:
        raise ValueError("Unexpected runtime receipt.")
    _,hashes = expanded.verify(path/"r30")
    if set(hashes)&set(EXTRA):
        raise ValueError("Overlapping runtime resources.")
    all_hashes = {**hashes,**EXTRA}
    for name,digest in all_hashes.items():
        check.checked(path/"files",name,digest)
    if set(basic.inventory(path/"files")["files"])!=set(all_hashes):
        raise ValueError("Unexpected composite payload files.")
    return path/"files",all_hashes


def prepare(payload,d3d12,compiler,destination,approve):
    payload,hashes = expanded.verify(payload)
    d3d12 = d3d12.expanduser().absolute()
    compiler = compiler.expanduser().absolute()
    sources = {n:check.checked(d3d12,n,EXTRA[n]) for n in ("d3d12.dll","d3d12core.dll")}
    sources["d3dcompiler_47.dll"] = check.checked(compiler.parent,compiler.name,EXTRA["d3dcompiler_47.dll"])
    destination = destination.expanduser().absolute()
    if any(p.is_symlink() for p in (destination,*destination.parents)) or destination.exists():
        raise ValueError("Destination must be new and non-redirected.")
    if any(destination.is_relative_to(p) or p.is_relative_to(destination)
           for p in (payload,d3d12,compiler)):
        raise ValueError("Source and destination overlap.")
    report = {"status":"preview","files":len(hashes)+len(EXTRA),
              "extra_sources":{n:str(p) for n,p in sources.items()},
              "destination":str(destination),"game_modified":False,
              "redistribution_authorized":False,"install_ready":False}
    if not approve:
        return report
    with tempfile.TemporaryDirectory(prefix=".runtime-payload-",dir=destination.parent) as work:
        staging = Path(work)/"payload"
        staging.mkdir()
        for name in (*hashes,expanded.RECEIPT):
            dest = staging/"r30"/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            copy_new(payload/name,dest)
        for name,source in {**{n:payload/n for n in hashes},**sources}.items():
            dest=staging/"files"/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            copy_new(source,dest)
        atomic_json(staging/RECEIPT,{"schema":1,"extra":EXTRA})
        verify(staging)
        for directory in sorted((p for p in staging.rglob("*") if p.is_dir()),key=lambda p:len(p.parts),reverse=True):
            sync_dir(directory)
        sync_dir(staging)
        if destination.exists() or destination.is_symlink():
            raise ValueError("Destination appeared.")
        os.rename(staging,destination)
        sync_dir(destination.parent)
    report["status"]="prepared"
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("payload","d3d12","compiler","destination"):
        p.add_argument("--"+n,type=Path,required=True)
    p.add_argument("--approve",action="store_true")
    a=p.parse_args()
    try:
        report=prepare(a.payload,a.d3d12,a.compiler,a.destination,a.approve)
    except (OSError,ValueError,KeyError) as error:
        report={"status":"blocked","error":str(error)}
    print(json.dumps(report,indent=2))
    return int(report["status"]=="blocked")


if __name__=="__main__":
    sys.exit(main())
