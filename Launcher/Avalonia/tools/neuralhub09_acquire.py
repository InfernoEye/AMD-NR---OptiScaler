#!/usr/bin/env python3
"""Acquire reviewed upstream archives. No execution or game/prefix changes."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys
import urllib.request
from urllib.parse import urlparse
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import community_bridge as community
from tools import neuralhub09_r30_expand as r30
from tools import neuralhub09_runtime_payload as runtime
from tools import neuralhub09_r30_preflight as check
from tools.neuralhub09_cabinet_transaction import atomic_json,sync_dir

R30="AMDNR-v0.3.5.8.30.zip"
SETUP="NeuralHub_v0.9.0_setup.exe"
SPECS={
    R30:("https://github.com/3zwr1/AMD-NR---OptiScaler/releases/download/Alpha0.3.5.8.30/"+R30,
         "fb8aa58dbe179ff33e25659dfbcdb706a14501f9dc5fb78d265b77fd1f58b3fc",551551048,551551048),
    community.ARCHIVE:(community.URL,community.SHA256,None,community.MAX_ARCHIVE_BYTES),
    SETUP:("https://github.com/danielblnc/DLSS-NR-on-AMD/releases/download/v0.9.0/"+SETUP,
           "a8923446226db558c1c4662e0308b37ec9bf17f0c89a6fd70703e0b67f4d8df4",30925039,30925039),
}
HOSTS={"github.com","release-assets.githubusercontent.com","objects.githubusercontent.com"}


def trusted(url):
    p=urlparse(url)
    if p.scheme!="https" or p.hostname not in HOSTS or p.username or p.password:
        raise ValueError("Unexpected download destination.")


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        trusted(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def acquire(path,spec):
    url,digest,expected,limit=spec
    trusted(url)
    opener=urllib.request.build_opener(Redirect())
    h=hashlib.sha256()
    size=0
    pending=path.with_suffix(path.suffix+".partial")
    with opener.open(url,timeout=60) as response,pending.open("xb") as output:
        trusted(response.geturl())
        while True:
            block=response.read(1024**2)
            if not block:
                break
            size+=len(block)
            if size>limit:
                raise ValueError("Download size limit exceeded.")
            h.update(block)
            output.write(block)
        output.flush()
        os.fsync(output.fileno())
    if (expected is not None and size!=expected) or h.hexdigest()!=digest:
        raise ValueError("Pinned archive mismatch: "+path.name)
    os.link(pending,path)
    pending.unlink()
    sync_dir(path.parent)
    return {"url":url,"sha256":digest,"bytes":size}


def extract_zip(source,destination):
    with zipfile.ZipFile(source) as archive:
        entries=archive.infolist()
        if len(entries)>10000:
            raise ValueError("Too many archive entries.")
        total=0
        seen=set()
        for member in entries:
            name=PurePosixPath(member.filename)
            kind=stat.S_IFMT(member.external_attr>>16)
            if (not name.parts or name.is_absolute() or ".." in name.parts
                    or "\\" in member.filename or ":" in member.filename
                    or kind not in (0,stat.S_IFREG,stat.S_IFDIR)
                    or member.flag_bits&1):
                raise ValueError("Unsafe ZIP entry: "+member.filename)
            folded=name.as_posix().casefold()
            if folded in seen:
                raise ValueError("Duplicate ZIP path.")
            seen.add(folded)
            total+=member.file_size
            if total>3*1024**3:
                raise ValueError("ZIP expansion limit exceeded.")
        destination.mkdir(mode=0o700)
        for member in entries:
            target=destination.joinpath(*PurePosixPath(member.filename).parts)
            if member.is_dir():
                target.mkdir(parents=True,exist_ok=True)
            else:
                target.parent.mkdir(parents=True,exist_ok=True)
                with archive.open(member) as incoming,target.open("xb") as outgoing:
                    shutil.copyfileobj(incoming,outgoing)
    candidates=[destination,*[p for p in destination.iterdir() if p.is_dir()]]
    roots=[p for p in candidates if (p/"OptiScaler.dll").is_file()]
    if len(roots)!=1:
        raise ValueError("Unexpected R30 archive layout.")
    for name,digest in r30.PINS.items():
        check.checked(roots[0],name,digest)
    return roots[0]


def run(workspace,approve):
    workspace=workspace.expanduser().absolute()
    if any(p.is_symlink() for p in (workspace,*workspace.parents)) or workspace.exists():
        raise ValueError("Choose new non-redirected workspace.")
    if community.VERSION!="0.3.7":
        raise ValueError("Unreviewed community release version.")
    report={"schema":1,"status":"preview","workspace":str(workspace),
            "packages":{n:{"url":s[0],"sha256":s[1],"expected_bytes":s[2]}
                        for n,s in SPECS.items()},
            "installer_executed":False,"game_modified":False,"prefix_modified":False,
            "install_ready":False}
    if not approve:
        return report
    workspace.mkdir(mode=0o700)
    sync_dir(workspace.parent)
    receipt=workspace/"acquisition.json"
    try:
        for name,spec in SPECS.items():
            print("Acquiring "+name,file=sys.stderr,flush=True)
            report["status"]="acquiring"
            atomic_json(receipt,report)
            report["packages"][name]=acquire(workspace/name,spec)
        print("Extracting verified R30 and community archives",file=sys.stderr,flush=True)
        host=extract_zip(workspace/R30,workspace/"r30")
        bridge=community.safe_extract(workspace/community.ARCHIVE,workspace/"community")
        d3d12=bridge/"linux/build"
        for name in ("d3d12.dll","d3d12core.dll"):
            check.checked(d3d12,name,runtime.EXTRA[name])
        report.update(status="acquired",runtime=str(host),d3d12=str(d3d12),
                      neuralhub_setup=str(workspace/SETUP),model_imported=False)
        atomic_json(receipt,report)
        return report
    except Exception as error:
        report.update(status="blocked",error=str(error))
        atomic_json(receipt,report)
        raise


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workspace",type=Path,required=True)
    p.add_argument("--approve",action="store_true")
    a=p.parse_args()
    try:
        report=run(a.workspace,a.approve)
    except (OSError,ValueError,RuntimeError,zipfile.BadZipFile) as error:
        report={"status":"blocked","error":str(error),"workspace":str(a.workspace),"install_ready":False}
    print(json.dumps(report,indent=2))
    return int(report["status"]=="blocked")


if __name__=="__main__":
    sys.exit(main())
