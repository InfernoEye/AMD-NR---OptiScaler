#!/usr/bin/env python3
"""Prepare all managed artifacts from explicitly selected local upstream inputs.

Acquisition of upstream inputs is separate. Never modifies Steam or a game.
A failed workspace is retained for diagnosis; use a new workspace for retry.
"""
from __future__ import annotations
import argparse
import configparser
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_r30_prepare as initial
from tools import neuralhub09_r30_expand as expanded
from tools import neuralhub09_runtime_payload as composite
from tools import neuralhub09_linux_prepare as linux
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_cabinet_transaction as files


def prepare(a):
    workspace = a.workspace.expanduser().absolute()
    if any(p.is_symlink() for p in (workspace,*workspace.parents)) or workspace.exists():
        raise ValueError("Choose a new non-redirected workspace.")
    inputs = {n:getattr(a,n).expanduser().resolve(strict=True)
              for n in ("runtime","vendor","d3d12","compiler","proton","native_hip")}
    if any(workspace.is_relative_to(p) or p.is_relative_to(workspace) for p in inputs.values()):
        raise ValueError("Workspace overlaps a source.")
    if not workspace.parent.is_dir():
        raise ValueError("Workspace parent must already exist.")
    v1,v2,v3,bundle = (workspace/n for n in ("payload-v1","payload-v2","payload-v3","linux"))
    report = {"schema":1,"status":"preview","workspace":str(workspace),
              "inputs":{n:str(p) for n,p in inputs.items()},
              "payload":str(v3),"linux_bundle":str(bundle),"game_modified":False,
              "prefix_modified":False,"steam_modified":False,
              "automatic_acquisition":False,"install_ready":False}
    # Validate the initial source layout even during preview.
    initial.plan(inputs["runtime"],inputs["vendor"])
    for n in ("d3d12.dll","d3d12core.dll"):
        composite.check.checked(inputs["d3d12"],n,composite.EXTRA[n])
    compiler = inputs["compiler"]
    composite.check.checked(compiler.parent,compiler.name,composite.EXTRA["d3dcompiler_47.dll"])
    if not a.approve:
        return report
    workspace.mkdir(mode=0o700)
    files.sync_dir(workspace.parent)
    receipt = workspace/"preparation.json"
    def step(name,fn,expected):
        print("Preparing "+name,file=sys.stderr,flush=True)
        report.update(status="preparing",step=name)
        files.atomic_json(receipt,report)
        result = fn()
        if result.get("status")!=expected:
            raise ValueError("Unexpected "+name+" result: "+str(result))
    try:
        step("base runtime",lambda:initial.prepare(inputs["runtime"],inputs["vendor"],v1,approved=True),
             "payload_prepared")
        step("R30 resources",lambda:expanded.expand(inputs["runtime"],v1,v2,True),
             "expanded_payload_prepared")
        step("D3D12 and compiler",lambda:composite.prepare(v2,inputs["d3d12"],compiler,v3,True),
             "prepared")
        step("Linux bridges",lambda:linux.prepare(inputs["proton"],inputs["native_hip"],bundle,approved=True),
             "compatibility_bundle_prepared")
        _,hashes = composite.verify(v3)
        _,count = launch.verify(bundle,inputs["proton"])
        report.update(status="prepared",step="complete",payload_files_verified=len(hashes),
                      bundle_files_verified=count)
        files.atomic_json(receipt,report)
        return report
    except Exception as error:
        report.update(status="blocked",error=str(error))
        files.atomic_json(receipt,report)
        raise


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("runtime","vendor","d3d12","compiler","proton","native-hip","workspace"):
        p.add_argument("--"+n,type=Path,required=True)
    p.add_argument("--approve",action="store_true")
    a=p.parse_args()
    try:
        report=prepare(a)
    except (OSError,ValueError,KeyError,RuntimeError,configparser.Error,subprocess.SubprocessError) as error:
        report={"status":"blocked","error":str(error),"workspace":str(a.workspace),
                "install_ready":False}
    print(json.dumps(report,indent=2))
    return int(report["status"]=="blocked")


if __name__=="__main__":
    sys.exit(main())
