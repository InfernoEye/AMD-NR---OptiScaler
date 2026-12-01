# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only, fail-closed summary for the native NeuralHub 0.9 launcher page.

No commands, downloads, installations, Proton processes or GPU operations are
started by this report. All available source receipts are verified against
their cached bytes; the actual proprietary model import and rendering path
remain explicit, independent blockers.
"""
from __future__ import annotations

import json
import configparser
import hashlib
import stat
from pathlib import Path
import re

import community_bridge
import neuralhub_nr_input as nr
import neuralhub_runtime_source as hub
from tools import neuralhub_hip_bundle_inventory as bundles
from tools import neuralhub09_hip7_bridge as dedicated_hip7

MAX_ITEMS = 128
MAX_RECEIPT_BYTES = 64 * 1024


def _receipt(path: Path) -> dict | None:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_RECEIPT_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (ValueError, OSError, UnicodeError):
        return None


def _folders(folder: Path) -> list[Path]:
    if folder.is_symlink() or not folder.is_dir():
        return []
    try:
        entries = list(folder.iterdir())
        if len(entries) > MAX_ITEMS:
            return []
        return sorted(
            (entry for entry in entries if entry.is_dir() and not entry.is_symlink()),
            key=lambda entry: entry.name)
    except OSError:
        return []



def inspect_vendor_model_import() -> dict:
    """Verify the publisher-written index and imported DLL without mutation.

    Only the marked isolated lab's fixed AppData path is examined. A matching
    index and DLL proves import, not extracted weights or in-game rendering.
    """
    from tools import neuralhub09_persistent_proton_lab as lab
    result = {"verified": False, "model_version": None,
              "models": [], "sha256": None}
    root = lab.lab_location()
    try:
        lab._safe_lab(root)
        marker = lab._read_marker(root)
        if marker.get("installer_sha256") != hub.OFFICIAL_SETUP_SHA256:
            return result
        prefix = root / "compatdata/pfx"
        data = (prefix / "drive_c/users/steamuser/AppData/Local" /
                "Danielblnc/NeuralHub/data")
        current = prefix
        if current.is_symlink():
            return result
        for part in data.relative_to(prefix).parts:
            current = current / part
            if current.is_symlink():
                return result
        index = data / "index.ini"
        if index.is_symlink() or not index.is_file() or index.stat().st_size > 8192:
            return result
        parser = configparser.ConfigParser(interpolation=None, strict=True)
        parser.optionxform = str
        parser.read_string(index.read_text(encoding="utf-8-sig"))
        if not parser.has_section("nr"):
            return result
        section = parser["nr"]
        digest = section.get("Sha256", "")
        filename = section.get("File", "")
        version = section.get("FileVersion", "")
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            return result
        if filename != f"nr-{digest}.dll" or not re.fullmatch(
                r"[0-9]+(?:\.[0-9]+){3}", version):
            return result
        models = [part.strip() for part in section.get("Models", "").split(",")]
        if not models or any(part not in ("HT", "CC") for part in models) or len(models) != len(set(models)):
            return result
        dll = data / filename
        if dll.is_symlink() or not dll.is_file():
            return result
        info = dll.stat()
        if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= 512 * 1024 * 1024:
            return result
        sha = hashlib.sha256()
        with dll.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(chunk)
        if sha.hexdigest() != digest:
            return result
        result.update({"verified": True, "model_version": version,
                       "models": models, "sha256": digest})
    except (OSError, ValueError, UnicodeError, configparser.Error):
        pass
    return result


def inspect(cache: Path | None = None) -> dict:
    """Return bounded, non-mutating readiness evidence from private launcher cache."""
    root = Path(cache if cache is not None else community_bridge.cache_dir()).expanduser()
    official = root / "official-download" / hub.SETUP_FILENAME
    official_verified = False
    if (not root.is_symlink() and not official.parent.is_symlink()
            and hub._regular(official, hub.MAX_SETUP)):
        try:
            official_verified = (
                official.stat().st_size == hub.OFFICIAL_SETUP_SIZE
                and hub._digest(official) == hub.OFFICIAL_SETUP_SHA256)
        except OSError:
            pass

    source_dir = root / "neuralhub-runtime-source"
    staged_setup, staged_host = False, False
    host_gpu_targets = set()
    gfx1030_code_objects_present = False
    gfx1030_code_object_count = 0
    hip_fat_inventory_error = None
    for folder in _folders(source_dir):
        record = _receipt(folder / hub.RECEIPT)
        if record is None or record.get("runtime") != hub.RUNTIME_VERSION:
            continue
        kind = record.get("source_kind")
        if kind not in ("original_setup_executable", "existing_host_directory"):
            continue
        expected_filename = (hub.SETUP_FILENAME if kind == "original_setup_executable"
                             else "neuralhub_host.dll")
        if record.get("staged_filename") != expected_filename:
            continue
        if not isinstance(record.get("host_sha256"), str) or not re.fullmatch(
                r"[0-9a-f]{64}", record["host_sha256"]):
            continue
        if not isinstance(record.get("companions"), list) or not isinstance(
                record.get("host_size"), int):
            continue
        # A receipt is user-modifiable JSON; never allow its relative names to
        # escape the private source folder or request hashing arbitrary files.
        safe_companions = True
        for item in record["companions"]:
            if not isinstance(item, dict):
                safe_companions = False
                break
            name = item.get("name")
            if not isinstance(name, str) or not re.fullmatch(
                    r"ffx/(?:[A-Za-z0-9._-]{1,120}\.dll|LICENSE_AMD_FSR_SDK\.txt)",
                    name, re.I):
                safe_companions = False
                break
            if (not isinstance(item.get("sha256"), str) or
                    not re.fullmatch(r"[0-9a-f]{64}", item["sha256"])):
                safe_companions = False
                break
        if not safe_companions or len(record["companions"]) > hub.MAX_COMPANIONS:
            continue
        if not hub._verify_prepared_cache(folder, record):
            continue
        if kind == "original_setup_executable":
            staged_setup = (
                staged_setup or
                (record["host_sha256"] == hub.OFFICIAL_SETUP_SHA256
                 and record["host_size"] == hub.OFFICIAL_SETUP_SIZE
                 and record.get("release_asset_sha256_verified") is True))
        else:
            staged_host = True
            try:
                host_code = bundles.inspect_host(folder / "neuralhub_host.dll")
                host_gpu_targets.update(host_code.get("gpu_targets", []))
                if host_code["gfx1030_code_object_present"]:
                    gfx1030_code_objects_present = True
                    gfx1030_code_object_count = max(
                        gfx1030_code_object_count, host_code["gfx1030_code_object_count"])
            except (bundles.BundleFormatError, OSError, ValueError) as error:
                # The host may be from an unknown layout. Never treat missing
                # or malformed code objects as a successful GPU readiness gate.
                hip_fat_inventory_error = str(error)[:250]

    model = None
    for folder in _folders(root / "neuralhub-nr-input"):
        record = _receipt(folder / nr.RECEIPT)
        if record is None or record.get("installable") is not False:
            continue
        if not isinstance(record.get("sha256"), str) or not re.fullmatch(
                r"[0-9a-f]{64}", record["sha256"]):
            continue
        if not nr._verified_cache(folder, record):
            continue
        try:
            actual = nr.inventory(folder / nr.MODEL_NAME)
        except (ValueError, OSError):
            continue
        if actual["sha256"] != record["sha256"] or (
                actual["file_version"] != record.get("file_version")):
            continue
        if model is None or actual["version_components"] > model["version_components"]:
            model = actual

    vendor_import = inspect_vendor_model_import()

    # A bridge receipt verifies output bytes, NOT their ability to drive the GPU.
    package = community_bridge.prepared_path(
        "lmxxf", community_bridge.DEFAULT_HOST_VERSION,
        experimental_hip7=True)
    bridge_verified = (
        community_bridge.experimental_hip7_receipt(package) is not None
        and community_bridge.package_is_ready(
            package, "lmxxf", community_bridge.DEFAULT_HOST_VERSION)
    )
    dedicated_report = dedicated_hip7.status(cache=root)
    dedicated_verified = dedicated_report["ready"]
    steps = [
        {"id": "official_setup", "available": official_verified or staged_setup,
         "description": "Original publisher NeuralHub 0.9 setup, pinned by SHA-256"},
        {"id": "staged_host", "available": staged_host,
         "description": "Existing NeuralHub host and companions, locally hashed; ABI unverified"},
        {"id": "host_gpu_code_objects",
         "available": bool(host_gpu_targets),
         "description": "Host contains original AMD HIP code objects for listed targets; not executed"},
        {"id": "owned_nr_input", "available": model is not None,
         "description": "User-owned, x64, versioned nvngx_dlssnr.dll, not yet imported"},
        {"id": "experimental_hip7_bridge",
         "available": bridge_verified or dedicated_verified,
         "description": ("Original dedicated NeuralHub 0.9 experimental PE/Unix HIP7 bridge; "
                         "actual HIP GPU execution unverified")},
        {"id": "vendor_model_import", "available": vendor_import["verified"],
         "description": "Publisher-generated index and imported DLL hash verified; weights extracted only on first game use"},
        {"id": "gpu_rendering", "available": False,
         "description": "NeuralHub texture/model execution and Subnautica 2 rendering not validated"},
    ]
    return {
        "runtime": hub.RUNTIME_VERSION,
        "read_only": True, "installable": False,
        "game_files_modified": False, "vendor_code_executed": False,
        "official_setup_verified": official_verified or staged_setup,
        "staged_host_available": staged_host,
        "host_gpu_targets": sorted(host_gpu_targets),
        "gfx1030_host_code_objects_present": gfx1030_code_objects_present,
        "gfx1030_host_code_object_count": gfx1030_code_object_count,
        "hip_fat_inventory_error": hip_fat_inventory_error,
        "owned_nr_model_available": model is not None,
        "vendor_model_import_verified": vendor_import["verified"],
        "vendor_model_import_file_version": vendor_import["model_version"],
        "vendor_model_import_models": vendor_import["models"],
        "vendor_model_import_sha256": vendor_import["sha256"],
        "owned_nr_model_file_version": model["file_version"] if model else None,
        "cc_model_source_eligible": model["cc_model_eligible"] if model else False,
        "experimental_hip7_package_verified": bridge_verified,
        "neuralhub_dedicated_hip7_bridge_verified": dedicated_verified,
        "neuralhub_dedicated_hip7_bridge_location": (
            dedicated_report.get("location") if dedicated_verified else None),
        "real_gpu_execution_verified": False,
        "neuralhub_09_rendering_verified": False,
        "steps": steps,
        "missing": [step["id"] for step in steps if not step["available"]],
        "next_action": (
            "Verified vendor model import; configure isolated HIP and validate first in-game GPU frame"
            if vendor_import["verified"]
            else "Prepare original NeuralHub 0.9 setup through the launcher"
            if not (official_verified or staged_setup)
            else "Find a compatible NR DLL in owned games through the launcher"
            if model is None
            else "Prepare and validate the experimental HIP7 bridge in the launcher"
            if not (bridge_verified or dedicated_verified)
            else "Open the publisher NeuralHub manager and import the owned NR DLL"),
    }
