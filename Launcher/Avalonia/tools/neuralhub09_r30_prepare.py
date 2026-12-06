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
import re
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_r30_preflight as check
from tools.neuralhub_pe_imports import inspect_pe
import neuralhub_nr_input as nr

BASELINE_HOST_VERSION = "0.3.5.8.30"
HOST_LINK_RUNTIME = "0.9.0"
BASELINE_MODEL = {"sha256": check.MODEL, "file_version": "310.9.16.0"}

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


def model_identity(model: dict) -> dict:
    return {key: model[key] for key in BASELINE_MODEL}


def payload_model(receipt: dict) -> dict:
    schema, runtime, host = (receipt.get(k) for k in ("schema", "runtime", "amdnr"))
    if schema == 1 and runtime == HOST_LINK_RUNTIME and host == BASELINE_HOST_VERSION:
        return BASELINE_MODEL
    model = receipt.get("model")
    if (not isinstance(runtime, str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}", runtime)
            or tuple(map(int, runtime.split("."))) <= (0, 6, 0)
            or schema != 2 or not isinstance(host, str)
            or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2,4}(?:R[0-9]{1,6})?", host)
            or not isinstance(model, dict) or set(model) != set(BASELINE_MODEL)
            or not isinstance(model["sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", model["sha256"])
            or not isinstance(model["file_version"], str)
            or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){3}", model["file_version"])):
        raise ValueError("Unexpected Host Link payload identity.")
    return model


def verify_model_index(index_path: Path, model: dict) -> None:
    """Validate the vendor's NR entry semantically, preserving other metadata.

    Genuine imports may include other sections, keys and a different order
    or whitespace for the model list. None changes the verified NR identity.
    """
    index = check.ini(index_path)
    if not index.has_section("nr"):
        raise ValueError("Private model index is missing its [nr] section.")
    section = index["nr"]
    filename = f"nr-{model['sha256']}.dll"
    fields = {
        "file": section.get("file", "").strip(),
        "sha256": section.get("sha256", "").strip().lower(),
        "fileversion": section.get("fileversion", "").strip(),
    }
    expected = {"file": filename, "sha256": model["sha256"],
                "fileversion": model["file_version"]}
    for key, value in expected.items():
        if fields[key] != value:
            raise ValueError(f"Private model index NR {key} mismatch: expected {value}, got {fields[key]!r}.")
    models = {part.strip().upper() for part in section.get("models", "").split(",")}
    if not {"HT", "CC"} <= models:
        raise ValueError("Private model index NR model list lacks HT/CC: " + section.get("models", ""))


def verify_payload_model(root: Path, receipt: dict, model: dict) -> None:
    filename = f"nr-{model['sha256']}.dll"
    private = root / check.PRIVATE
    source = check.checked(private / "data", filename, model["sha256"])
    if receipt["schema"] == 2:
        nr.verify_host_link_model(source, expected=model)
        index_path = check.checked(private / "data", "index.ini", maximum=8192)
        verify_model_index(index_path, model)


def validate_loader(path: Path) -> Path:
    """Check the selected official archive loader, not a historical binary digest."""
    info = inspect_pe(path)
    required = {"GetFileVersionInfoA", "GetFileVersionInfoW", "GetFileVersionInfoSizeA", "GetFileVersionInfoSizeW", "VerQueryValueA", "VerQueryValueW"}
    if info["architecture"] != "x86_64" or not required <= set(info["exports"]):
        raise ValueError(f"AMDNR loader is not a compatible x64 version.dll proxy: {path}")
    return path


def plan(runtime: Path, vendor: Path, *, model: dict | None = None,
         runtime_version: str = HOST_LINK_RUNTIME) -> dict[str, Path]:
    if not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}", runtime_version):
        raise ValueError("Invalid NeuralHub runtime directory version.")
    loader = check.checked(runtime, "OptiScaler.dll", check.R30 if model is None else None)
    files = {"version.dll": loader if model is None else validate_loader(loader)}
    host = vendor / "runtime" / f"v{runtime_version}"
    private = check.PRIVATE + "/"
    files[private + "neuralhub_host.dll"] = check.checked(host, "neuralhub_host.dll", check.HOST)
    for name in COMPANIONS:
        files[private + name] = check.checked(host, name)
    # Copy the vendor payload marker, if supplied by the official installer.
    marker = host / ".nh_payload"
    if marker.exists() or marker.is_symlink():
        files[private + ".nh_payload"] = check.checked(host, ".nh_payload", maximum=65536)
    if model is None:
        index = check.ini(check.checked(vendor, "data/index.ini", maximum=1024 * 1024))
        name = "nr-" + check.MODEL + ".dll"
        if (index.get("nr", "File") != name or index.get("nr", "Sha256").lower() != check.MODEL
                or index.get("nr", "FileVersion") != BASELINE_MODEL["file_version"]
                or "CC" not in {x.strip() for x in index.get("nr", "Models").split(",")}):
            raise ValueError("Expected the hardware-tested imported CC model.")
        source = check.checked(vendor, "data/" + name, check.MODEL)
    else:
        source = Path(model["input"])
        verified = nr.verify_host_link_model(source, expected=model_identity(model))
        name = f"nr-{verified['sha256']}.dll"
    files[private + "data/" + name] = source
    files["OptiScaler.ini"] = check.checked(runtime, "OptiScaler.ini", maximum=4 * 1024 * 1024)
    return files


def prepare(runtime: Path, vendor: Path, destination: Path, *, approved: bool = False,
            host_version: str = BASELINE_HOST_VERSION, runtime_version: str = HOST_LINK_RUNTIME,
            model: dict | None = None, vendor_index: Path | None = None) -> dict:
    runtime, vendor, destination = (p.expanduser().absolute() for p in (runtime, vendor, destination))
    for root in (runtime, vendor, destination):
        if any(p.is_symlink() for p in (root, *root.parents)):
            raise ValueError("Redirected source or destination: " + str(root))
    if destination.exists():
        raise ValueError("Destination already exists; choose a fresh private staging directory.")
    if any(destination.is_relative_to(p) or p.is_relative_to(destination) for p in (runtime, vendor)):
        raise ValueError("Staging directory must be separate from both sources.")
    files = plan(runtime, vendor, model=model, runtime_version=runtime_version)
    hashes = {name: check.digest(path) for name, path in files.items()}
    identity = model_identity(model) if model is not None else BASELINE_MODEL
    model_name = f"nr-{identity['sha256']}.dll"
    if hashes[check.PRIVATE + "/data/" + model_name] != identity["sha256"]:
        raise ValueError("DLSS NR source changed during planning.")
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
        index["nr"] = {"File": model_name, "Sha256": identity["sha256"],
                       "FileVersion": identity["file_version"], "Models": "HT, CC"}
        if vendor_index is not None:
            source_index = check.checked(vendor_index.parent, vendor_index.name, maximum=8192)
            shutil.copyfile(source_index, private / "data/index.ini")
            verify_payload_model(pending, {"schema": 2}, identity)
        else:
            with (private / "data/index.ini").open("w", encoding="utf-8") as stream:
                index.write(stream, space_around_delimiters=False)
        # Keep upstream defaults intact: selecting 0.9 in the overlay was
        # required in the verified test. Do not invent a runtime selector key.
        receipt = {"schema": 1, "runtime": runtime_version, "amdnr": host_version,
                   "files": {p.relative_to(pending).as_posix(): check.digest(p)
                             for p in sorted(pending.rglob("*")) if p.is_file()},
                   "install_ready": False, "rendering_verified": False}
        if model is not None or host_version != BASELINE_HOST_VERSION or runtime_version != HOST_LINK_RUNTIME:
            receipt.update(schema=2, model=identity)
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
