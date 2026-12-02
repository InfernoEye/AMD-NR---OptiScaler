#!/usr/bin/env python3
"""Prepare a private R30 Host Link payload; never write into a game or prefix.

Uses the exact hardware-tested R30/host/model digests. Other versions remain
unsupported until validated. The upstream extracted runtime and the official
vendor lab must already exist. No proprietary assets are redistributed.
"""
from __future__ import annotations

import argparse
import configparser
import json
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_r30_preflight as check

COMPANIONS = ("ffx/amd_fidelityfx_upscaler_dx12.dll",
              "ffx/amd_fidelityfx_framegeneration_dx12.dll",
              "ffx/LICENSE_AMD_FSR_SDK.txt")
SETTINGS = """[Overlay]
ToggleKey=0xE8
"""
HOST_SETTINGS = """[Upscaling]
Provider=Passthrough
[RayReconstruction]
Provider=Passthrough
[Enhancement]
Provider=DLSS-NR
Position=Pre-upscale
[FrameGeneration]
Provider=Off
[DLSS-NR]
Model=CC
Quality=Fast
Style=Default
SkinStructureIntensity=0.8
ToneIntensity=0
[Compatibility]
GpuSpoof=Off
[Debug]
DlssNrPreHistory=0
DlssNrPassHistory=Last
"""


def plan(runtime: Path, vendor: Path) -> dict[str, Path]:
    files = {"version.dll": check.checked(runtime, "OptiScaler.dll", check.R30)}
    host = vendor / "runtime/v0.9.0"
    private = check.PRIVATE + "/"
    files[private + "neuralhub_host.dll"] = check.checked(host, "neuralhub_host.dll", check.HOST)
    for name in COMPANIONS:
        files[private + name] = check.checked(host, name)
    # Copy the vendor payload marker, if supplied by the official installer.
    marker = host / ".nh_payload"
    if marker.exists() or marker.is_symlink():
        files[private + ".nh_payload"] = check.checked(host, ".nh_payload", maximum=65536)
    index = check.ini(check.checked(vendor, "data/index.ini", maximum=1024 * 1024))
    name = "nr-" + check.MODEL + ".dll"
    if (index.get("nr", "File") != name or index.get("nr", "Sha256").lower() != check.MODEL
            or index.get("nr", "FileVersion") != "310.9.16.0"
            or "CC" not in {x.strip() for x in index.get("nr", "Models").split(",")}):
        raise ValueError("Expected the hardware-tested imported CC model.")
    files[private + "data/" + name] = check.checked(vendor, "data/" + name, check.MODEL)
    files["OptiScaler.ini"] = check.checked(runtime, "OptiScaler.ini", maximum=4 * 1024 * 1024)
    return files


def prepare(runtime: Path, vendor: Path, destination: Path, *, approved: bool = False) -> dict:
    runtime, vendor, destination = (p.expanduser().absolute() for p in (runtime, vendor, destination))
    for root in (runtime, vendor, destination):
        if any(p.is_symlink() for p in (root, *root.parents)):
            raise ValueError("Redirected source or destination: " + str(root))
    if destination.exists():
        raise ValueError("Destination already exists; choose a fresh private staging directory.")
    if any(destination.is_relative_to(p) or p.is_relative_to(destination) for p in (runtime, vendor)):
        raise ValueError("Staging directory must be separate from both sources.")
    files = plan(runtime, vendor)
    hashes = {name: check.digest(path) for name, path in files.items()}
    result = {"status": "preview", "destination": str(destination),
              "source_sha256": hashes, "game_files_modified": False,
              "prefix_modified": False, "install_ready": False,
              "rendering_verified": False}
    if not approved:
        return result
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".r30-prepare-", dir=destination.parent) as temp:
        pending = Path(temp) / "payload"
        pending.mkdir()
        for relative, source in files.items():
            target = pending / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            if check.digest(target) != hashes[relative]:
                raise ValueError("Source changed during copy: " + relative)
        private = pending / check.PRIVATE
        (private / "settings.ini").write_text(SETTINGS, encoding="utf-8")
        (private / "neuralhub.ini").write_text(HOST_SETTINGS, encoding="utf-8")
        index = configparser.ConfigParser(interpolation=None)
        index.optionxform = str
        index["nr"] = {"File": "nr-" + check.MODEL + ".dll", "Sha256": check.MODEL,
                       "FileVersion": "310.9.16.0", "Models": "HT, CC"}
        with (private / "data/index.ini").open("w", encoding="utf-8") as stream:
            index.write(stream, space_around_delimiters=False)
        # Keep upstream defaults intact: selecting 0.9 in the overlay was
        # required in the verified test. Do not invent a runtime selector key.
        receipt = {"schema": 1, "runtime": "0.9.0", "amdnr": "0.3.5.8.30",
                   "files": {p.relative_to(pending).as_posix(): check.digest(p)
                             for p in sorted(pending.rglob("*")) if p.is_file()},
                   "install_ready": False, "rendering_verified": False}
        (pending / "r30-preparation.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        # Reserve the destination exclusively. Move only into our own directory.
        destination.mkdir(mode=0o700)
        try:
            for path in pending.iterdir():
                path.rename(destination / path.name)
        except BaseException:
            # Preserve partial output for inspection rather than erase unknown files.
            raise
    return {**result, "status": "payload_prepared", "receipt": str(destination / "r30-preparation.json")}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runtime", type=Path, required=True)
    p.add_argument("--vendor", type=Path, required=True)
    p.add_argument("--destination", type=Path, required=True)
    p.add_argument("--approve", action="store_true")
    args = p.parse_args()
    try:
        result = prepare(args.runtime, args.vendor, args.destination, approved=args.approve)
    except (OSError, ValueError, configparser.Error) as error:
        result = {"status": "blocked", "error": str(error)}
    print(json.dumps(result, indent=2))
    return int(result["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
