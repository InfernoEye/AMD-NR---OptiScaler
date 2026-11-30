# SPDX-License-Identifier: GPL-3.0-or-later
"""Locally stage the player's NeuralHub 0.9 runtime source, never redistribute it.

This is a *source preparation* transaction, NOT an enabled in-game runtime.
The separate Proton HIP/D3D12 backend still needs implementation and validation.
Only an explicitly selected user-owned setup or host is read; the game, Steam, and the
live Proton prefix are never modified. The staged receipt is content-addressed.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import urllib.request

from tools.neuralhub_pe_imports import inspect_pe, PeFormatError

MAX_HOST = 256 * 1024 * 1024
MAX_SETUP = 256 * 1024 * 1024
SETUP_FILENAME = "NeuralHub_v0.9.0_setup.exe"
OFFICIAL_SETUP_URL = (
    "https://github.com/danielblnc/DLSS-NR-on-AMD/releases/download/"
    "v0.9.0/NeuralHub_v0.9.0_setup.exe"
)
# Pinned from the publisher's GitHub v0.9.0 release asset metadata.
OFFICIAL_SETUP_SHA256 = "a8923446226db558c1c4662e0308b37ec9bf17f0c89a6fd70703e0b67f4d8df4"
OFFICIAL_SETUP_SIZE = 30925039
MAX_COMPANION = 256 * 1024 * 1024
MAX_COMPANIONS = 64
MAX_TOTAL = 512 * 1024 * 1024
RUNTIME_VERSION = "0.9.0"
RECEIPT = "NEURALHUB-090-SOURCE.json"


def _regular(path: Path, limit: int) -> bool:
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit
    except OSError:
        return False


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def fetch_official_setup(cache: Path, *, opener=None) -> Path:
    """Download only the exact pinned official v0.9.0 setup, never execute it.

    The GitHub release asset's size and SHA-256 are both required. Any
    unexpected bytes are deleted and no existing cached file is overwritten.
    """
    base = Path(cache).expanduser().absolute()
    if base.is_symlink():
        raise ValueError("Refusing symlinked NeuralHub official download cache.")
    base.mkdir(parents=True, exist_ok=True)
    target = base / SETUP_FILENAME
    if target.exists() or target.is_symlink():
        if (not _regular(target, MAX_SETUP) or
                target.stat().st_size != OFFICIAL_SETUP_SIZE or
                _digest(target) != OFFICIAL_SETUP_SHA256):
            raise ValueError("Official NeuralHub cached setup is modified; refusing overwrite.")
        return target
    open_url = opener if opener is not None else urllib.request.urlopen
    temp = None
    try:
        # Keep a partial download separate from the verified, reusable path.
        with tempfile.NamedTemporaryFile(prefix=".neuralhub-09-download-",
                                         suffix=".tmp", dir=base, delete=False) as pending:
            temp = Path(pending.name)
            sha = hashlib.sha256()
            count = 0
            with open_url(OFFICIAL_SETUP_URL, timeout=90) as response:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    count += len(chunk)
                    if count > OFFICIAL_SETUP_SIZE:
                        raise ValueError("Official NeuralHub download exceeded published asset size.")
                    pending.write(chunk)
                    sha.update(chunk)
            pending.flush()
            os.fsync(pending.fileno())
        if count != OFFICIAL_SETUP_SIZE or sha.hexdigest() != OFFICIAL_SETUP_SHA256:
            raise ValueError("Official NeuralHub setup SHA-256 or size mismatch.")
        with temp.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise ValueError("Official NeuralHub setup is not a PE executable.")
        if target.exists() or target.is_symlink():
            raise ValueError("Official setup cache target appeared during download.")
        temp.chmod(0o600)
        # Exclusive destination; do not replace even if another fetch won.
        os.link(temp, target)
        return target
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def find_host_in_proton_lab() -> Path | None:
    """Locate a single host in the existing isolated NeuralHub vendor lab.

    Do not traverse an installed game's Proton prefix. Never execute the
    vendor setup or treat a file found by name as proven version 0.9.
    """
    from tools import neuralhub09_persistent_proton_lab as lab
    root = lab.lab_location()
    lab._safe_lab(root)
    metadata = lab._read_marker(root)
    if metadata.get("installer_sha256") != OFFICIAL_SETUP_SHA256:
        raise ValueError("Isolated NeuralHub lab does not use the official pinned setup.")
    drive = root / "compatdata/pfx/drive_c"
    if drive.is_symlink() or not drive.is_dir():
        return None
    roots = (drive / "users", drive / "Program Files", drive / "Program Files (x86)")
    matches = []
    visited = 0
    for base in roots:
        if base.is_symlink() or not base.is_dir():
            continue
        for current, dirs, filenames in os.walk(base, followlinks=False):
            visited += 1
            if visited > 6000:
                raise ValueError("Isolated NeuralHub lab file traversal limit reached.")
            dirs[:] = [item for item in dirs if not (Path(current) / item).is_symlink()]
            for name in filenames:
                if name.casefold() == "neuralhub_host.dll":
                    candidate = Path(current) / name
                    if candidate.is_symlink() or not _regular(candidate, MAX_HOST):
                        raise ValueError("Isolated NeuralHub host is unsafe or outside size limit.")
                    matches.append(candidate)
                    if len(matches) > 1:
                        raise ValueError("Multiple NeuralHub hosts found in Proton lab; refusing ambiguous import.")
    return matches[0] if matches else None


def prepare_host_from_proton_lab(cache: Path) -> dict:
    """Import an already-installed vendor host to the private cache, not a game."""
    host = find_host_in_proton_lab()
    if host is None:
        raise ValueError("No neuralhub_host.dll was produced by the isolated official Proton installation.")
    result = prepare(host, Path(cache).expanduser().absolute() / "neuralhub-runtime-source")
    result["source_origin"] = "isolated_vendor_proton_lab"
    result["runtime_version_verified"] = False
    return result


def verify_experimental_gpu_interop(
    proton: Path, *, approved: bool = False, compiler: str = "winegcc",
    gpu_arch: str = "auto",
) -> dict:
    """Exercise imported-buffer texture creation and detected AMD HIP kernels.

    These are real compute/interop prerequisites, not proof of NeuralHub's
    proprietary model code, texture sampling, or finished in-game rendering.
    """
    if not approved:
        raise ValueError("Experimental GPU interop requires explicit approval.")
    import community_bridge
    from tools import proton_d3d12_hip_probe, neuralhub09_hip_kernel_smoke
    package = community_bridge.prepared_path(
        "lmxxf", community_bridge.DEFAULT_HOST_VERSION,
        experimental_hip7=True,
    )
    if community_bridge.experimental_hip7_receipt(package) is None:
        raise ValueError(
            "Prepare the checksum-verified experimental HIP7 bridge in the "
            "launcher before running D3D12/HIP interop.")
    buffer_result = proton_d3d12_hip_probe.probe(
        Path(proton), package=package, import_hip=True,
        d3d12_readback=True, bidirectional=True,
        texture_from_import=True, compiler=compiler,
    )
    if not buffer_result["passed"]:
        return {
            "status": "d3d12_hip_interop_failed", "gpu_interop_passed": False,
            "hip_kernel_execution_verified": False,
            "imported_buffer_texture_object_requested": True,
            "texture_sampling_verified": False, "neuralhub_09_rendering_verified": False,
            "installable": False, "runtime": RUNTIME_VERSION,
            "experimental_hip7": True, "game_files_modified": False,
            "steam_prefix_modified": False, "details": {"buffer": buffer_result},
        }
    kernel_result = neuralhub09_hip_kernel_smoke.probe(
        Path(proton), package, gpu_arch=gpu_arch, winegcc=compiler)
    passed = bool(kernel_result["passed"])
    return {
        "status": "gpu_prerequisites_passed" if passed else "hip_kernel_failed",
        "gpu_interop_passed": bool(buffer_result["passed"]),
        "hip_kernel_execution_verified": passed,
        "gpu_arch": kernel_result.get("gpu_arch"),
        "imported_buffer_texture_object_requested": True,
        "texture_sampling_verified": False,
        "neuralhub_09_rendering_verified": False,
        "installable": False, "runtime": RUNTIME_VERSION,
        "experimental_hip7": True, "game_files_modified": False,
        "steam_prefix_modified": False,
        "details": {"buffer": buffer_result, "kernel": kernel_result},
    }


def configure_isolated_lab_hip(*, approved: bool = False) -> dict:
    """Set NeuralHub HIP in the *marked isolated lab*, never in a game prefix.

    The same journaled transaction will be used by future managed installs.
    A publisher setup must already have created its own vendor directory.
    """
    if not approved:
        raise ValueError("Isolated NeuralHub HIP configuration requires explicit approval.")
    from tools import neuralhub09_persistent_proton_lab as lab
    import neuralhub_hip_config
    root = lab.lab_location()
    lab._safe_lab(root)
    metadata = lab._read_marker(root)
    if metadata.get("installer_sha256") != OFFICIAL_SETUP_SHA256:
        raise ValueError("Isolated NeuralHub lab does not use the official pinned setup.")
    prefix = root / "compatdata/pfx"
    settings = neuralhub_hip_config.settings_for_prefix(prefix)
    journal = root / "logs/neuralhub-hip-settings-recovery"
    report = neuralhub_hip_config.apply(settings, journal, approved=True)
    return {
        **report, "status": "isolated_lab_hip_config",
        "scope": "isolated_vendor_proton_lab",
        "runtime": RUNTIME_VERSION, "installable": False,
        "game_files_modified": False, "steam_prefix_modified": False,
    }


def restore_isolated_lab_hip() -> dict:
    """Restore the exact prior isolated vendor settings without touching Steam."""
    from tools import neuralhub09_persistent_proton_lab as lab
    import neuralhub_hip_config
    root = lab.lab_location()
    lab._safe_lab(root)
    metadata = lab._read_marker(root)
    if metadata.get("installer_sha256") != OFFICIAL_SETUP_SHA256:
        raise ValueError("Isolated NeuralHub lab does not use the official pinned setup.")
    prefix = root / "compatdata/pfx"
    settings = neuralhub_hip_config.settings_for_prefix(prefix)
    result = neuralhub_hip_config.restore(settings, root / "logs/neuralhub-hip-settings-recovery")
    return {
        **result, "status": "isolated_lab_hip_restored",
        "scope": "isolated_vendor_proton_lab",
        "runtime": RUNTIME_VERSION, "installable": False,
        "game_files_modified": False, "steam_prefix_modified": False,
    }


def execute_official_setup_in_lab(
    cache: Path, proton: Path, *, approved: bool = False,
    acknowledge_host_access: bool = False, timeout: int = 300,
) -> dict:
    """Run only the pinned original setup in the existing isolated Proton lab.

    This executes publisher code after two explicit approvals. Wine is NOT a
    security sandbox; its processes may access user files via mapped drives.
    Never pass a game directory or real Steam compatdata path to the vendor.
    """
    if not approved or not acknowledge_host_access:
        raise ValueError(
            "Official NeuralHub vendor execution requires approval and acknowledgement "
            "that Wine/Proton can access host files.")
    from tools import neuralhub09_persistent_proton_lab as lab
    root = Path(cache).expanduser().absolute()
    setup = fetch_official_setup(root / "official-download")
    report = lab.execute(setup, Path(proton), timeout)
    result = {
        "status": report["status"],
        "lab_report": report,
        # Registry setup can fail before the publisher installer begins.
        "vendor_code_executed": "installer_result" in report,
        "game_files_modified_by_launcher": False,
        "steam_prefix_modified_by_launcher": False,
        "installable": False,
        "host_staged": False,
        "runtime": RUNTIME_VERSION,
    }
    # Success here only means the setup subprocess returned; an installed,
    # compatible GPU host is a separate, independently verified condition.
    if report["status"] == "setup_test_completed":
        try:
            staged = prepare_host_from_proton_lab(root)
        except (ValueError, OSError) as error:
            result["host_import_blocker"] = str(error)
        else:
            result["host_staged"] = bool(staged["prepared"])
            result["host_source_receipt"] = staged["receipt"]
    return result


def prepare_official_setup(cache: Path, *, opener=None) -> dict:
    """Prepare publisher-pinned original setup in the private launcher cache."""
    root = Path(cache).expanduser().absolute()
    setup = fetch_official_setup(root / "official-download", opener=opener)
    report = prepare(setup, root / "neuralhub-runtime-source")
    report["release_asset_sha256_verified"] = True
    report["official_release"] = OFFICIAL_SETUP_URL
    report["publisher_signature_verified"] = False
    return report


def inventory(host_path: Path) -> dict:
    """Inspect a bounded original setup or host, without executing vendor code."""
    host = Path(host_path).expanduser().absolute()
    if host.name.casefold() == SETUP_FILENAME.casefold():
        if not _regular(host, MAX_SETUP) or host.stat().st_size < 64:
            raise ValueError("Select an existing, regular NeuralHub 0.9 setup executable.")
        with host.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise ValueError("NeuralHub setup is not a Windows PE executable.")
        if host.stat().st_size != OFFICIAL_SETUP_SIZE:
            raise ValueError("NeuralHub setup size does not match the official v0.9.0 release.")
        verified_digest = _digest(host)
        if verified_digest != OFFICIAL_SETUP_SHA256:
            raise ValueError("NeuralHub setup SHA-256 does not match the official v0.9.0 release.")
        return {
            "runtime": RUNTIME_VERSION, "host": str(host),
            "source_kind": "original_setup_executable",
            "staged_filename": SETUP_FILENAME,
            "host_sha256": verified_digest, "host_size": host.stat().st_size,
            "host_architecture": None, "host_imports": [], "host_exports": [],
            "companions": [], "total_bytes": host.stat().st_size,
            "runtime_source": "user_owned_local", "installable": False,
            "publisher_signature_verified": False, "runtime_version_verified": True,
            "release_asset_sha256_verified": True,
            "source_verification": "official_GitHub_release_SHA256",
            "install_blocker": "Official setup is staged intact; an isolated installation and verified Linux GPU bridge are still required.",
            "game_files_modified": False, "vendor_code_executed": False,
        }
    if host.name.casefold() != "neuralhub_host.dll" or not _regular(host, MAX_HOST):
        raise ValueError("Select an existing, regular neuralhub_host.dll (not a symlink).")
    host_pe = inspect_pe(host)
    if host_pe["architecture"] != "x86_64":
        raise ValueError("NeuralHub host must be 64-bit.")
    ffx = host.parent / "ffx"
    companions = []
    total = host.stat().st_size
    if ffx.exists() or ffx.is_symlink():
        if ffx.is_symlink() or not ffx.is_dir():
            raise ValueError("NeuralHub ffx folder must be a regular directory.")
        # Only direct DLL companions; never follow arbitrary files or subfolders.
        entries = list(ffx.iterdir())
        if len(entries) > MAX_COMPANIONS:
            raise ValueError("NeuralHub companion directory has too many entries.")
        for path in sorted(entries):
            if path.name.startswith(".") or path.is_symlink() or not path.is_file():
                raise ValueError("Unexpected NeuralHub companion entry (symlink or non-file).")
            is_license = path.name == "LICENSE_AMD_FSR_SDK.txt"
            is_dll = bool(re.fullmatch(r"[A-Za-z0-9._-]{1,120}\.dll", path.name, re.I))
            if not (is_license or is_dll):
                raise ValueError("Unexpected NeuralHub companion filename.")
            if not _regular(path, 1024 * 1024 if is_license else MAX_COMPANION):
                raise ValueError("NeuralHub companion exceeds local staging limit.")
            total += path.stat().st_size
            if total > MAX_TOTAL:
                raise ValueError("NeuralHub runtime exceeds bounded local staging size.")
            companions.append({"name": "ffx/" + path.name, "sha256": _digest(path),
                               "size": path.stat().st_size})
    if total > MAX_TOTAL:
        raise ValueError("NeuralHub runtime exceeds bounded local staging size.")
    return {
        "runtime": RUNTIME_VERSION, "host": str(host),
        "source_kind": "existing_host_directory",
        "staged_filename": "neuralhub_host.dll",
        "host_sha256": _digest(host), "host_size": host.stat().st_size,
        "host_architecture": host_pe["architecture"],
        "host_imports": host_pe["import_dlls"], "host_exports": host_pe["exports"],
        "companions": companions, "total_bytes": total,
        "runtime_source": "user_owned_local", "installable": False,
        "publisher_signature_verified": False, "runtime_version_verified": False,
        "source_verification": "local_SHA256_only",
        "install_blocker": "NeuralHub 0.9 Linux host/interop path has not passed validation.",
        "game_files_modified": False, "vendor_code_executed": False,
    }


def _verify_prepared_cache(folder: Path, source: dict) -> bool:
    """Only reuse a complete, unmodified private source receipt."""
    if folder.is_symlink() or not folder.is_dir():
        return False
    marker = folder / RECEIPT
    if not _regular(marker, 64 * 1024):
        return False
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return False
    if (record.get("runtime") != RUNTIME_VERSION
            or record.get("host_sha256") != source["host_sha256"]
            or record.get("companions") != source["companions"]
            or record.get("host_size") != source["host_size"]
            or record.get("source_kind") != source["source_kind"]
            or record.get("staged_filename") != source["staged_filename"]):
        return False
    # A cached directory may be reused only when every file is receipt-owned.
    expected = {source["staged_filename"], RECEIPT}
    expected.update(item["name"] for item in source["companions"])
    if source["companions"]:
        expected.add("ffx")
    try:
        actual = {item.name for item in folder.iterdir()}
        if "ffx" in actual:
            ffx = folder / "ffx"
            if ffx.is_symlink() or not ffx.is_dir():
                return False
            actual.update("ffx/" + item.name for item in ffx.iterdir())
        if actual != expected:
            return False
    except OSError:
        return False
    if (record.get("installable") is not False or
            record.get("runtime_version_verified") is not source["runtime_version_verified"] or
            record.get("source_verification") != source["source_verification"]):
        return False
    host = folder / source["staged_filename"]
    max_size = MAX_SETUP if source["source_kind"] == "original_setup_executable" else MAX_HOST
    if not _regular(host, max_size) or _digest(host) != source["host_sha256"]:
        return False
    for companion in source["companions"]:
        path = folder / companion["name"]
        if not _regular(path, MAX_COMPANION) or _digest(path) != companion["sha256"]:
            return False
    return True


def prepare(host_path: Path, cache: Path) -> dict:
    """Stage local, checksum-verified assets atomically for a future launcher install.

    The cache entry must not exist; callers must never replace a verified stage
    implicitly. A staging failure removes the incomplete temp directory.
    """
    source = inventory(host_path)
    root = Path(cache).expanduser().absolute()
    if root.is_symlink():
        raise ValueError("Refusing symlinked NeuralHub source cache.")
    root.mkdir(parents=True, exist_ok=True)
    name = "neuralhub-0.9.0-" + (
        "installer-" if source["source_kind"] == "original_setup_executable"
        else "source-") + source["host_sha256"][:16]
    dest = root / name
    if dest.exists() or dest.is_symlink():
        if not _verify_prepared_cache(dest, source):
            raise ValueError("Existing NeuralHub cache entry is modified or incomplete; refusing replacement.")
        return {"prepared": True, "reused": True, "location": str(dest),
                "receipt": str(dest / RECEIPT), "runtime": RUNTIME_VERSION,
                "source_kind": source["source_kind"],
                "installable": False, "game_files_modified": False,
                "vendor_code_executed": False}
    folder = Path(tempfile.mkdtemp(prefix=".neuralhub-source-", dir=root))
    try:
        host = Path(source["host"])
        files = [(host, folder / source["staged_filename"], source["host_sha256"])]
        if source["companions"]:
            (folder / "ffx").mkdir()
            files.extend(
                (host.parent / item["name"], folder / item["name"], item["sha256"])
                for item in source["companions"]
            )
        for src, dst, checksum in files:
            limit = (MAX_HOST if src == host else
                     1024 * 1024 if src.name == "LICENSE_AMD_FSR_SDK.txt"
                     else MAX_COMPANION)
            if not _regular(src, limit):
                raise ValueError("NeuralHub source changed during staging.")
            with src.open("rb") as incoming, dst.open("xb") as outgoing:
                shutil.copyfileobj(incoming, outgoing, 1024 * 1024)
            if _digest(dst) != checksum:
                raise ValueError("NeuralHub source checksum changed during staging.")
        manifest = {k: v for k, v in source.items() if k != "host"}
        manifest["source_path_recorded"] = str(host)
        (folder / RECEIPT).write_text(json.dumps(manifest, indent=2) + "\n",
                                       encoding="utf-8")
        folder.rename(dest)
        return {"prepared": True, "reused": False, "location": str(dest), "receipt": str(dest / RECEIPT),
                "runtime": RUNTIME_VERSION, "source_kind": source["source_kind"],
                "installable": False,
                "game_files_modified": False, "vendor_code_executed": False}
    finally:
        if folder.exists():
            shutil.rmtree(folder)
