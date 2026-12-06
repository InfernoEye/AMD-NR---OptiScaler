#!/usr/bin/env python3
"""Acquire reviewed upstream archives. No execution or game/prefix changes."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import urllib.error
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
REVIEWED_HOST_SPECS = {
    version: (spec["sha256"], spec.get("size"))
    for version, spec in community.HOST_SPECS.items()
}

HOSTS={"github.com","release-assets.githubusercontent.com","objects.githubusercontent.com"}
HOST_REPO = "3zwr1/AMD-NR---OptiScaler"
DANIEL_REPO = "danielblnc/DLSS-NR-on-AMD"
HOST_VERSION = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2,4}(?:R[0-9]{1,6})?")
DANIEL_VERSION = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}")
REVIEWED_SETUP_VERSIONS = ("0.9.0", "0.8.0")  # v0.8.0 is unlisted, but reachable by exact tag.


def _metadata(repo, suffix, opener=None):
    url = f"https://api.github.com/repos/{repo}/releases{suffix}"
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "AMDNR-Linux-launcher"})
    open_url = opener or urllib.request.build_opener(MetadataRedirect()).open
    with open_url(request, timeout=12) as response:
        data = response.read(2 * 1024**2 + 1)
    if len(data) > 2 * 1024**2:
        raise ValueError(f"Oversized release metadata for {repo}.")
    return json.loads(data)


def _asset(release, repo, tag, name, maximum):
    if not isinstance(release, dict) or release.get("tag_name") != tag or release.get("draft"):
        raise ValueError(f"Unsupported exact release {repo} {tag}.")
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError(f"Invalid asset listing for {repo} {tag}.")
    candidates = [asset for asset in assets if isinstance(asset, dict) and asset.get("name") == name]
    if len(candidates) != 1:
        raise ValueError(f"Unsupported asset for {repo} {tag}: expected exactly one {name}.")
    asset = candidates[0]
    url = f"https://github.com/{repo}/releases/download/{tag}/{name}"
    size, digest = asset.get("size"), asset.get("digest")
    if (asset.get("browser_download_url") != url or asset.get("state", "uploaded") != "uploaded"
            or type(size) is not int or not 0 < size <= maximum or not isinstance(digest, str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)):
        raise ValueError(f"Unsupported asset metadata for {name}: exact URL, size and SHA-256 are required.")
    return url, digest[7:], size, size


def _exact(repo, tag, name, maximum, opener=None):
    try:
        release = _metadata(repo, "/tags/" + tag, opener)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 404:
            raise ValueError(f"No published release/asset for {repo} {tag} ({name}).") from error
        raise
    return _asset(release, repo, tag, name, maximum)


def host_asset(version, *, opener=None):
    if not isinstance(version, str) or not HOST_VERSION.fullmatch(version):
        raise ValueError(f"Invalid AMDNR host version: {version!r}.")
    reviewed = REVIEWED_HOST_SPECS.get(version)
    if reviewed is None:
        raise ValueError(f"No reviewed AMDNR host archive identity for {version}.")
    name = f"AMDNR-v{version}.zip"
    spec = _exact(HOST_REPO, "Alpha" + version, name, 1024**3, opener)
    if spec[1] != reviewed[0] or (reviewed[1] is not None and spec[2] != reviewed[1]):
        raise ValueError(f"AMDNR {version} release asset differs from its reviewed archive identity.")
    return name, spec


def setup_asset(version, *, opener=None):
    if (not isinstance(version, str) or not DANIEL_VERSION.fullmatch(version)
            or tuple(map(int, version.split("."))) <= (0, 6, 0)):
        raise ValueError(f"Select a newer Daniel release (>0.6.0), not {version!r}.")
    name = f"NeuralHub_v{version}_setup.exe"
    return name, _exact(DANIEL_REPO, "v" + version, name, 256 * 1024**2, opener)


def discover_runtime_versions(*, opener=None):
    """List official setup assets, including known exact tags omitted from listings."""
    releases = _metadata(DANIEL_REPO, "?per_page=30", opener)
    if not isinstance(releases, list):
        raise ValueError("Invalid Daniel release listing.")
    versions = set(REVIEWED_SETUP_VERSIONS)
    for release in releases:
        tag = release.get("tag_name") if isinstance(release, dict) else None
        if not isinstance(tag, str) or not tag.startswith("v") or not DANIEL_VERSION.fullmatch(tag[1:]):
            continue
        version = tag[1:]
        if tuple(map(int, version.split("."))) <= (0, 6, 0):
            continue
        try:
            _asset(release, DANIEL_REPO, tag, f"NeuralHub_v{version}_setup.exe", 256 * 1024**2)
        except ValueError:
            continue
        versions.add(version)
    return tuple(sorted(versions, key=lambda version: tuple(map(int, version.split("."))), reverse=True))


def trusted(url):
    p=urlparse(url)
    if p.scheme!="https" or p.hostname not in HOSTS or p.username or p.password:
        raise ValueError("Unexpected download destination.")


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        trusted(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


class MetadataRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlparse(newurl).netloc != "api.github.com" or urlparse(newurl).scheme != "https":
            raise ValueError("Unexpected GitHub release metadata redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def acquire(path, spec, *, opener=None):
    url, digest, expected, limit = spec
    trusted(url)
    open_url = opener or urllib.request.build_opener(Redirect()).open
    h = hashlib.sha256()
    size = 0
    with tempfile.NamedTemporaryFile(prefix="." + path.name + "-", suffix=".partial",
                                     dir=path.parent, delete=False) as output:
        pending = Path(output.name)
        try:
            with open_url(url, timeout=60) as response:
                trusted(response.geturl())
                while block := response.read(1024**2):
                    size += len(block)
                    if size > limit:
                        raise ValueError("Download size limit exceeded: " + path.name)
                    h.update(block)
                    output.write(block)
            output.flush()
            os.fsync(output.fileno())
            if (expected is not None and size != expected) or h.hexdigest() != digest:
                raise ValueError("Release asset size or SHA-256 mismatch: " + path.name)
            os.link(pending, path)
            sync_dir(path.parent)
        finally:
            pending.unlink()
    return {"url": url, "sha256": digest, "bytes": size}


def ensure_cached(cache: Path, name: str, spec) -> Path:
    """Use a digest-addressed official archive, never replacing corrupt bytes."""
    _, digest, expected, limit = spec
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise ValueError("Invalid asset cache identity.")
    root = cache / digest
    path = root / name
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError("Redirected NeuralHub release asset cache.")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        try:
            acquire(path, spec)
            return path
        except FileExistsError:
            # Another verified download may have won exclusive publication.
            pass
    checked = check.checked(root, name, digest, maximum=limit)
    if expected is not None and checked.stat().st_size != expected:
        raise ValueError("Cached NeuralHub release asset size mismatch: " + name)
    return checked


def extract_zip(source, destination, *, pins=None):
    if pins is None:
        pins = r30.PINS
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
        raise ValueError("Unsupported AMDNR archive shape: expected one OptiScaler.dll root.")
    for name,digest in pins.items():
        check.checked(roots[0],name,digest)
    return roots[0]


def run(workspace,approve):
    workspace=workspace.expanduser().absolute()
    if any(p.is_symlink() for p in (workspace,*workspace.parents)) or workspace.exists():
        raise ValueError("Choose new non-redirected workspace.")
    if community.VERSION!="0.3.7":
        raise ValueError("Unreviewed community release version.")
    specs = dict(SPECS)
    for name, spec in (host_asset("0.3.5.8.30"), setup_asset("0.9.0")):
        specs[name] = spec
    report={"schema":1,"status":"preview","workspace":str(workspace),
            "packages":{n:{"url":s[0],"sha256":s[1],"expected_bytes":s[2]}
                        for n,s in specs.items()},
            "installer_executed":False,"game_modified":False,"prefix_modified":False,
            "install_ready":False}
    if not approve:
        return report
    workspace.mkdir(mode=0o700)
    sync_dir(workspace.parent)
    receipt=workspace/"acquisition.json"
    try:
        for name,spec in specs.items():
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
