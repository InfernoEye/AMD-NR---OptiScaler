#!/usr/bin/env python3
"""Download explicit official SDK candidates and inventory exact runtime bytes.
No extraction, execution, installation, or binary redistribution.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.request
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.neuralhub09_runtime_discovery import Inventory

BASE = "https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/"
PACKAGES = {
    "2.0.0": BASE+"releases/download/v2.0.0/FidelityFX-SDK-v2.0.0.zip",
    "2.1.0": BASE+"archive/refs/tags/v2.1.0.zip",
}
HOSTS = {"github.com","codeload.github.com","release-assets.githubusercontent.com",
         "objects.githubusercontent.com"}
LIMIT = 512*1024**2


def check_url(url):
    parsed=urlparse(url)
    if parsed.scheme!="https" or parsed.hostname not in HOSTS or parsed.username or parsed.password:
        raise ValueError("Unexpected SDK download host.")


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        check_url(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def download(url,target):
    check_url(url)
    opener=urllib.request.build_opener(Redirect())
    h=hashlib.sha256()
    size=0
    with opener.open(url,timeout=60) as response,target.open("xb") as out:
        check_url(response.geturl())
        while True:
            block=response.read(1024**2)
            if not block:
                break
            size+=len(block)
            if size>LIMIT:
                raise ValueError("SDK exceeds download limit.")
            h.update(block)
            out.write(block)
        out.flush()
        os.fsync(out.fileno())
    return {"url":url,"archive_sha256":h.hexdigest(),"bytes":size}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--download",action="store_true",help="Approve official SDK downloads")
    p.add_argument("--archive",type=Path,action="append",default=[])
    args=p.parse_args()
    reports={}
    if not args.download and not args.archive:
        print(json.dumps({"status":"preview","packages":PACKAGES},indent=2))
        return 0
    with tempfile.TemporaryDirectory(prefix="amdnr-sdk-inventory-") as work:
        for version,url in PACKAGES.items() if args.download else ():
            try:
                print("Downloading SDK "+version,file=sys.stderr,flush=True)
                target=Path(work)/("sdk-"+version+".zip")
                meta=download(url,target)
                inv=Inventory()
                inv.scan(target)
                reports[version]={**meta,**inv.report()}
            except (OSError,ValueError,RuntimeError) as error:
                reports[version]={"error":str(error),"url":url}
        for path in args.archive:
            inv=Inventory()
            try:
                inv.scan(path)
                reports[str(path)]=inv.report()
            except (OSError,ValueError,RuntimeError) as error:
                reports[str(path)]={"error":str(error)}
    names=("amd_fidelityfx_upscaler_dx12.dll","amd_fidelityfx_framegeneration_dx12.dll")
    found={name:any(r.get("exact_matches",{}).get(name) for r in reports.values()) for name in names}
    print(json.dumps({"packages":reports,"exact_fidelityfx_matches":found,
                      "both_found":all(found.values()),"temporary_downloads_removed":True,
                      "redistribution_authorized":False,"game_modified":False,
                      "prefix_modified":False,"install_ready":False},indent=2))
    return int(not all(found.values()))


if __name__=="__main__":
    sys.exit(main())
