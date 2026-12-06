#!/usr/bin/env python3
"""Read-only local extra-runtime inventory. Matching bytes are not a license grant."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.neuralhub09_live_install import EXTRA

LIMIT = 128*1024**2
BUDGET = 8*1024**3
MAX_ENTRIES = 200000
SIZES = {
    "amd_fidelityfx_framegeneration_dx12.dll":38246160,
    "amd_fidelityfx_upscaler_dx12.dll":41036800,
    "d3d12.dll":562910,
    "d3d12core.dll":20536109,
    "d3dcompiler_47.dll":4346120,
}


class Inventory:
    def __init__(self):
        self.matches = {name:[] for name in EXTRA}
        self.different = {name:0 for name in EXTRA}
        self.bytes = 0
        self.entries = 0
        self.errors = []

    def tick(self,n=1):
        self.entries += n
        if self.entries > MAX_ENTRIES:
            raise RuntimeError("Inventory entry budget exceeded.")

    def compare(self,name,size,stream,location,kind):
        if size!=SIZES[name]:
            self.different[name]+=1
            return
        if size>LIMIT or self.bytes+size>BUDGET:
            raise RuntimeError("Inventory byte budget exceeded.")
        h=hashlib.sha256()
        total=0
        while True:
            block=stream.read(1024**2)
            if not block:
                break
            total+=len(block)
            self.bytes+=len(block)
            if total>size or self.bytes>BUDGET:
                raise RuntimeError("Unexpected stream length.")
            h.update(block)
        if total!=size:
            raise ValueError("File length changed.")
        if h.hexdigest()==EXTRA[name]:
            self.matches[name].append({"location":location,"kind":kind,
                                       "sha256":EXTRA[name],"bytes":size,
                                       "provenance_verified":False})
        else:
            self.different[name]+=1

    def file(self,path):
        name=path.name.casefold()
        if name not in EXTRA and path.suffix.casefold()!=".zip":
            return
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return
            if name in EXTRA:
                self.compare(name,info.st_size,stream,str(path),"local_file")
            elif info.st_size<=2*1024**3:
                with zipfile.ZipFile(stream) as archive:
                    for member in archive.infolist():
                        self.tick()
                        name=member.filename.replace("\\","/").rsplit("/",1)[-1].casefold()
                        if name not in EXTRA or member.is_dir():
                            continue
                        if member.flag_bits&1 or stat.S_ISLNK(member.external_attr>>16):
                            continue
                        with archive.open(member) as incoming:
                            self.compare(name,member.file_size,incoming,
                                         str(path)+"::"+member.filename,"zip_member")

    def scan(self,root):
        root=root.expanduser().absolute()
        if any(p.is_symlink() for p in (root,*root.parents)):
            raise ValueError("Redirected scan root: "+str(root))
        if not root.exists():
            self.errors.append("Missing root: "+str(root))
            return
        if root.is_file():
            self.file(root)
            return
        def onerror(error):
            if len(self.errors)<100:
                self.errors.append(str(error))
        for folder,dirs,names in os.walk(root,followlinks=False,onerror=onerror):
            self.tick(len(dirs)+len(names))
            parent=Path(folder)
            dirs[:]=sorted(d for d in dirs if not (parent/d).is_symlink())
            for name in sorted(names):
                path=parent/name
                if path.is_symlink():
                    continue
                try:
                    self.file(path)
                except (OSError,ValueError,zipfile.BadZipFile,NotImplementedError) as error:
                    onerror(error)

    def report(self):
        missing=[name for name,items in self.matches.items() if not items]
        return {"status":"inventory_complete","exact_matches":self.matches,
                "different_candidates":self.different,"missing":missing,
                "all_exact_bytes_found":not missing,"entries_examined":self.entries,
                "bytes_hashed":self.bytes,"errors":self.errors,
                "provenance_verified":False,"redistribution_authorized":False,
                "game_modified":False,"prefix_modified":False,"downloaded":False,
                "install_ready":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,action="append",required=True)
    args=p.parse_args()
    inventory=Inventory()
    try:
        for root in args.root:
            print("Scanning "+str(root),file=sys.stderr,flush=True)
            inventory.scan(root)
        result=inventory.report()
    except (OSError,ValueError,RuntimeError,zipfile.BadZipFile) as error:
        result=inventory.report()
        result.update(status="inventory_incomplete",error=str(error))
    print(json.dumps(result,indent=2))
    return int(result["status"]!="inventory_complete")


if __name__=="__main__":
    sys.exit(main())
