#!/usr/bin/env python3
"""Read-only NeuralHub 0.9 game installation readiness assessment.

NeuralHub v0.9.0 is a separate Windows installer, not an AMDNR v0.6.0
three-DLL runtime zip. Its publisher currently lists Windows 11, and
its license restricts redistribution/modification. Never treat the
verified lmxxf HIP7 package as a NeuralHub 0.9 runtime package.
Nothing here downloads, executes, unpacks, edits, or installs software.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import amdnr_launcher
import community_bridge
from tools.neuralhub_pe_imports import inspect_pe, PeFormatError

OFFICIAL_RELEASES = "https://github.com/danielblnc/DLSS-NR-on-AMD/releases/tag/v0.9.0"
REQUIRED_VERSION = "0.9.0"
KNOWN_HOOKS = ("dxgi.dll", "winmm.dll", "version.dll", "d3d12.dll",
               "d3d12core.dll", "OptiScaler.ini", "ReShade.ini")
MAX_INSTALLER_BYTES = 2 * 1024 * 1024 * 1024


def _installer_inventory(installer: Path | None) -> dict:
    if installer is None:
        return {"provided": False, "trusted": False, "reason": "Not supplied; only official publisher downloads should be used."}
    installer = installer.expanduser()
    if (not installer.is_file() or installer.is_symlink() or
            not installer.name.lower().endswith(".exe")):
        raise ValueError("Installer must be an existing regular .exe, not a symlink.")
    size = installer.stat().st_size
    if not (64 <= size <= MAX_INSTALLER_BYTES):
        raise ValueError("Installer size is outside the safe inspection bounds.")
    with installer.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError("Installer is not a Windows PE-format file.")
        stream.seek(0)
        hasher = hashlib.sha256()
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
        digest = hasher.hexdigest()
    return {
        "provided": True, "path": str(installer.resolve()),
        "filename": installer.name, "size_bytes": size,
        "sha256": digest,
        "trusted": False,
        "reason": ("File header and local checksum only. No official release hash "
                   "or signature has been verified; version and provenance remain unconfirmed."),
    }


def assess(exe: Path, installer: Path | None = None, host_dll: Path | None = None) -> dict:
    exe = exe.expanduser()
    if not exe.is_file() or exe.is_symlink() or exe.suffix.casefold() != ".exe":
        raise ValueError("Game must be an existing regular Windows .exe file.")
    exe = exe.resolve()
    folder = exe.parent
    legacy_or_community = amdnr_launcher.installation_report(exe)
    bridge = community_bridge.status(
        exe, "lmxxf", community_bridge.DEFAULT_HOST_VERSION,
        experimental_hip7=True)
    package_ready = bool(bridge.get("prepared") and bridge.get("experimental_hip7"))
    hooks = [name for name in KNOWN_HOOKS
             if (folder / name).exists() or (folder / name).is_symlink()]
    # A local user-provided 0.9 installer is *not* enough to establish
    # a tested Linux backend or to authorize overwriting existing hooks.
    blockers = [
        "NeuralHub 0.9 Linux/Proton installer integration has not been validated.",
        "The publisher currently documents Windows 11 and lists Linux support as planned.",
        "A successful lmxxf HIP7 GPU test does not validate NeuralHub 0.9 kernels, textures, or runtime loading.",
        "NeuralHub's published license restricts redistribution and modification; use the official installer unmodified.",
    ]
    if legacy_or_community.get("installed"):
        blockers.append("Existing AMDNR installation must be managed through its matching uninstaller and recovery journal before replacement.")
    if legacy_or_community.get("modified"):
        blockers.append("Existing managed files have changed; preserve them before invoking managed removal.")
    if not package_ready:
        blockers.append("A verified, prepared experimental HIP7 package is not available for comparison.")
    host_imports = inspect_pe(host_dll) if host_dll is not None else None
    if host_imports is not None:
        dlls = {name.casefold() for name in host_imports["import_dlls"]}
        host_imports["requires_windows_amd_driver_statically"] = "amdxc64.dll" in dlls
        host_imports["static_hip_functions"] = sorted({
            symbol for item in host_imports["imports"]
            if item["dll"].casefold().startswith("amdhip64")
            for symbol in item["symbols"] if not symbol.startswith("#")})
    return {
        "runtime_target": REQUIRED_VERSION,
        "status": "blocked_for_automatic_install",
        "game_exe": str(exe),
        "game_folder": str(folder),
        "existing_install": legacy_or_community,
        "bridge_package_prepared": package_ready,
        "bridge_package": bridge.get("prepared_package"),
        "bridge_selected_runtime": "lmxxf (not NeuralHub 0.9)",
        "current_game_hooks": hooks,
        "official_release": OFFICIAL_RELEASES,
        "publisher_installer": _installer_inventory(installer),
        "neuralhub_host_imports": host_imports,
        "blockers": blockers,
        "next_safe_action": ("Review the original NeuralHub 0.9 installer behavior and obtain an authorized "
                             "Proton-specific integration method; do not overwrite or uninstall the current game setup."),
        "read_only": True, "steam_modified": False, "game_files_modified": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path,
                        help="Existing game's Windows executable")
    parser.add_argument("--installer", type=Path,
                        help="Optional locally obtained official setup .exe; checks PE marker and local SHA only")
    parser.add_argument("--host-dll", type=Path,
                        help="Optional user-owned NeuralHub host DLL for read-only PE import inspection")
    args = parser.parse_args()
    try:
        result = assess(args.exe, args.installer, args.host_dll)
    except (ValueError, OSError, TypeError, PeFormatError) as error:
        print(json.dumps({"status": "preflight_error", "error": str(error)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
