#!/usr/bin/env python3
"""Experimental live clean-game staging/recovery, never edits Steam options.

Requires a verified composite runtime payload; acquisition is separate.
Root FidelityFX copies are optional pending a clean-game rendering test.
Proton registry helper may perform normal prefix maintenance. No promise of
whole-prefix rollback. Do not launch until the generated profile is reviewed.
"""
from __future__ import annotations
import argparse
import configparser
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_managed_lifecycle as lifecycle
from tools import neuralhub09_managed_game as game
from tools import neuralhub09_managed_prefix as prefix
from tools import neuralhub09_managed_registry as registry
from tools import neuralhub09_registry_transaction as base
from tools import neuralhub09_runtime_payload as runtime_payload
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_cabinet_transaction as files

MARKER = ".amdnr-neuralhub-lifecycle"
EXTRA = {
    "amd_fidelityfx_framegeneration_dx12.dll":"8deaf970b84dac8f761fefa546e73517e02b34a6bb05a590a74e7faea03baa4a",
    "amd_fidelityfx_upscaler_dx12.dll":"c7720bc16bede334f59a1a32cd22edbcbbb159685ed5240e61350a5fb0bc8a94",
    "d3d12.dll":"8c95117f66267fadfcc5c31bbeb59c55a0efe5d60b7d64e7e1ba7644ade3bc34",
    "d3d12core.dll":"2ca8ce3be367a55ce4a8acd9f4a20068059ee75c481d6010e149260d2345c8a0",
    "d3dcompiler_47.dll":"4432bbd1a390874f3f0a503d45cc48d346abc3a8c0213c289f4b615bf0ee84f3",
}


class ExistingRegistry(base.Registry):
    def __init__(self,proton,scratch,exe,pfx,appid,guard,*,steam_client=None):
        self.proton,self.scratch,self.prefix = proton,scratch,pfx
        self.key = registry.key_for(exe.name)
        self.guard_fn = guard
        self.env = {k:v for k,v in os.environ.items()
                    if not k.startswith(("WINE","PROTON_","STEAM_COMPAT_","AMDNR_","LD_"))}
        self.env.update({"STEAM_COMPAT_DATA_PATH":str(pfx.parent),
                         "STEAM_COMPAT_CLIENT_INSTALL_PATH":str(steam_client or Path.home()/".steam/root"),
                         "WINEPREFIX":str(pfx),"SteamAppId":appid,"SteamGameId":appid})
        source = scratch/"registry-helper.c"
        self.exe = scratch/"registry-helper.exe"
        source.write_text(base.GUEST.replace("amdnr-registry-test.exe",exe.name))
        subprocess.run(["x86_64-w64-mingw32-gcc","-O2",str(source),"-o",str(self.exe),"-ladvapi32"],
                       check=True,capture_output=True,text=True,timeout=90)

    def call(self,operation,name,*args):
        if name != registry.VALUE:
            raise ValueError("Only the scoped Cabinet value is supported.")
        self.guard_fn()
        return super().call(operation,name,*args)


class LiveLifecycle(lifecycle.Lifecycle):
    def __init__(self,exe,pfx,appid,roots,reg,payload,hashes,sources,options,bundle,proton):
        super().__init__(exe.parent,reg,payload,hashes,sources,options)
        self.exe,self.appid,self.roots = exe,appid,roots
        self.expected_prefix = pfx
        self.root_id,self.prefix_id = game.identity(self.root),game.identity(pfx)
        self.bundle,self.proton = bundle,proton
        self.control = self.root/MARKER
        self.receipt = self.control/"receipt.json"
        self.registry_journal = self.control/"registry.json"
        self.preview = self.control/"launch-options.json"

    def guard(self):
        if game.guard(self.exe,self.appid,self.roots)!=(self.exe,self.expected_prefix):
            raise ValueError("Game or prefix resolution changed.")
        if (game.identity(self.root)!=self.root_id or game.identity(self.expected_prefix)!=self.prefix_id
                or prefix.safe_system(self.expected_prefix)!=self.system):
            raise ValueError("Game or prefix identity changed.")
        if any(p.is_symlink() for p in (self.control,self.game_journal,self.prefix_journal,
                                        self.receipt,self.registry_journal,self.preview)):
            raise ValueError("Redirected transaction path.")

    def binding(self):
        return {**super().binding(),"appid":self.appid,"executable":str(self.exe),
                "bundle":str(self.bundle),"proton":str(self.proton),
                "bundle_receipt_sha256":check.digest(self.bundle/"linux-compatibility.json"),
                "launch_options":self.options}


def inspect(args):
    roots = args.steam_root or [Path.home()/".steam/root",Path.home()/".local/share/Steam",
                              Path.home()/".var/app/com.valvesoftware.Steam/.local/share/Steam"]
    exe,pfx = game.guard(args.game,args.appid,roots)
    root = exe.parent
    payload,hashes = runtime_payload.verify(args.payload)
    bundle,count = launch.verify(args.linux_bundle,args.proton)
    proton = args.proton.expanduser().resolve(strict=True)
    for target in (root,pfx):
        if any(p.is_symlink() for p in (target,*target.parents)):
            raise ValueError("Redirected deployment root.")
        if any(target.is_relative_to(s) or s.is_relative_to(target) for s in (payload.parent,bundle)):
            raise ValueError("Deployment and source overlap.")
    if root.is_relative_to(pfx) or pfx.is_relative_to(root):
        raise ValueError("Game and prefix overlap.")
    options = launch.generate(bundle,args.existing)
    return roots,exe,pfx,payload,hashes,bundle,count,proton,options


def run(args):
    roots,exe,pfx,payload,hashes,bundle,count,proton,options = inspect(args)
    root = exe.parent
    control = root/MARKER
    if control.is_symlink():
        raise ValueError("Redirected lifecycle journal.")
    sources = files.sources_for(bundle)
    blockers = []
    if args.action != "recover":
        if control.exists():
            blockers.append("Existing lifecycle journal; recover or inspect first.")
        try:
            game.plan(root,payload,hashes)
        except (OSError,ValueError) as error:
            blockers.append(str(error))
        try:
            prefix.plan(prefix.safe_system(pfx),pfx/prefix.MARKER)
        except (OSError,ValueError) as error:
            blockers.append(str(error))
        for name,digest in EXTRA.items():
            if name.startswith("amd_fidelityfx_"):
                # The verified R30 resource tree already supplies FFX variants.
                # Root copies in the manual reference are not proven prerequisites.
                # Existing root copies still need review; never overwrite them.
                if files.exists(root/name):
                    try:
                        check.checked(root,name,digest)
                    except (OSError,ValueError):
                        blockers.append("Unreviewed root FidelityFX DLL: "+name)
                continue
            # Required D3D12/compiler files are now in the managed payload.
            # game.plan checks conflicts and borrows only identical files.
            if hashes.get(name)!=digest:
                blockers.append("Missing reviewed runtime payload entry: "+name)
    report = {"game":str(exe),"prefix":str(pfx),"payload_files_verified":len(hashes),
              "bundle_files_verified":count,"blockers":blockers,"launch_preview":options,
              "steam_modified":False,"install_ready":False,"rendering_verified":False,
              "fidelityfx_policy":"use_verified_r30_resources_root_copies_optional"}
    if blockers or args.action=="preview":
        return {**report,"status":"blocked" if blockers else "preview_ready",
                "game_modified":False,"prefix_modified":False}
    if not args.approve or os.geteuid()==0:
        raise ValueError("Explicit non-root approval required.")
    # No Wine invocation before the selected roots and transaction paths
    # are checked. Coordinator acquires both advisory locks for operations.
    with tempfile.TemporaryDirectory(prefix="amdnr-live-registry-") as work:
        def guard():
            if game.guard(exe,args.appid,roots)!=(exe,pfx):
                raise ValueError("Game or prefix changed or is active.")
        reg = ExistingRegistry(proton,Path(work),exe,pfx,args.appid,guard)
        tx = LiveLifecycle(exe,pfx,args.appid,roots,reg,payload,hashes,sources,options,bundle,proton)
        if args.action=="stage":
            control.mkdir(mode=0o700)
            files.sync_dir(root)
            try:
                tx.install()
            except Exception:
                # Retain all journals; do not silently attempt a destructive
                # recovery when external processes or files may have changed.
                print("Stage stopped; retain journals and use recovery after inspection.",file=sys.stderr)
                raise
            status = "staged_unverified"
        else:
            if not tx.receipt.is_file():
                raise ValueError("No complete lifecycle journal to recover.")
            tx.restore()
            status = "restored"
    return {**report,"status":status,"journal":str(control),
            "game_modified":True,"prefix_modified":True}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("game","payload","linux-bundle","proton"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--appid",required=True)
    p.add_argument("--existing",default="")
    p.add_argument("--steam-root",type=Path,action="append",default=[])
    p.add_argument("--action",choices=("preview","stage","recover"),default="preview")
    p.add_argument("--approve",action="store_true")
    args = p.parse_args()
    try:
        report = run(args)
    except (OSError,ValueError,KeyError,RuntimeError,configparser.Error,subprocess.SubprocessError) as error:
        report = {"status":"blocked","error":str(error),"install_ready":False,
                  "changes_may_require_recovery":args.action!="preview"}
    print(json.dumps(report,indent=2))
    return int(report["status"]=="blocked")


if __name__=="__main__":
    sys.exit(main())
