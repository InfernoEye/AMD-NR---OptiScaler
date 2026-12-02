#!/usr/bin/env python3
"""Build a dedicated experimental HIP7 PE/Unix bridge for NeuralHub 0.9.

Uses the SHA-256-reviewed AMDNR-Linux source (GPL-3.0-or-later) and its
existing eight NeuralHub HIP forwards. Runs the exact upstream bridge build
in a disposable extraction, NEVER staging legacy hosts, Steam game files,
Wine installations or Daniel 0.6 packages. This is only an ABI prerequisite:
it does not import neural weights or prove actual gfx1030 neural rendering.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import community_bridge as bridge
from tools.neuralhub_pe_imports import inspect_pe, PeFormatError

NAME = "neuralhub09-hip7-bridge-v2"
RECEIPT = "NEURALHUB-090-HIP7-BRIDGE.json"
BINARIES = {
    "amdhip64_7.dll": "linux/build/x86_64-windows/amdhip64_7.dll",
    "amdhip64_7.so": "linux/build/x86_64-unix/amdhip64_7.so",
    "libamdnr_signal_guard.so": "linux/build/x86_64-unix/libamdnr_signal_guard.so",
}
MAX_RECEIPT = 16000
EXPECTED = tuple(name for name, _, _ in bridge.NEURALHUB_HIP_EXPORTS)


def destination(cache: Path | None = None) -> Path:
    return Path(cache) / NAME if cache is not None else bridge.cache_dir() / NAME


def _safe_destination(path: Path, cache: Path | None = None) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Refusing symlinked destination or parent.")
    expected = Path(cache) if cache is not None else bridge.cache_dir()
    if not path.absolute().is_relative_to(expected.absolute()):
        raise ValueError("Refusing output outside the NeuralHub experimental cache.")


def status(cache: Path | None = None) -> dict:
    """Verify all bytes and eight actual PE exports; no code execution."""
    dest = destination(cache)
    _safe_destination(dest, cache)
    marker = dest / RECEIPT
    if (dest.is_symlink() or not dest.is_dir() or marker.is_symlink()
            or not marker.is_file() or marker.stat().st_size > MAX_RECEIPT):
        return {"ready": False, "status": "not_built_or_unverified",
                "runtime": "0.9.0", "read_only": True}
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
        if (record.get("schema") != 1
                or record.get("kind") != "neuralhub09_dedicated_hip7"
                or record.get("reviewed_source_sha256") != bridge.SHA256
                or record.get("reviewed_source_version") != bridge.VERSION
                or set(record.get("binary_sha256", {})) != set(BINARIES)
                or set(record.get("required_exports", [])) != set(EXPECTED)):
            raise ValueError("Unexpected bridge source or receipt.")
        for name in BINARIES:
            path = dest / name
            digest = record["binary_sha256"][name]
            if (path.is_symlink() or not path.is_file()
                    or path.stat().st_size < 128
                    or bridge.file_hash(path) != digest):
                raise ValueError("Experimental bridge binary changed: " + name)
            with path.open("rb") as stream:
                header = stream.read(4)
            if not header.startswith(b"MZ" if name.endswith(".dll") else b"\x7fELF"):
                raise ValueError("Experimental HIP binary format mismatch: " + name)
        pe = inspect_pe(dest / "amdhip64_7.dll")
        missing = sorted(set(EXPECTED) - set(pe["exports"]))
        if pe["architecture"] != "x86_64" or missing:
            raise ValueError("Experimental HIP DLL lacks original NeuralHub exports: " +
                             ", ".join(missing))
        return {"ready": True, "status": "abi_exports_verified",
                "runtime": "0.9.0", "location": str(dest),
                "reviewed_source_version": bridge.VERSION,
                "experimental_hip_exports": list(EXPECTED),
                "binary_sha256": record["binary_sha256"],
                "model_import_verified": False, "gfx1030_gpu_execution_verified": False,
                "neural_rendered_frames_verified": False,
                "game_files_modified": False, "steam_prefix_modified": False,
                "read_only": True}
    except (ValueError, KeyError, TypeError, OSError, PeFormatError) as error:
        return {"ready": False, "status": "invalid_experimental_bridge",
                "error": str(error)[:350], "runtime": "0.9.0",
                "read_only": True}


def build(*, approved: bool = False, cache: Path | None = None,
          archive: Path | None = None) -> dict:
    if not approved:
        raise ValueError("The third-party HIP7 build requires explicit approval.")
    if os.geteuid() == 0:
        raise ValueError("Refusing to compile third-party code as root.")
    if bridge.VERSION != "0.3.7":
        raise ValueError("Only pinned AMDNR-Linux 0.3.7 source is reviewed for this build.")
    dest = destination(cache)
    _safe_destination(dest, cache)
    if dest.exists():
        existing = status(cache)
        if existing["ready"]:
            return {**existing, "status": "already_verified"}
        raise ValueError("Unverified HIP7 output exists; refusing overwrite. Inspect it manually.")
    base = dest.parent
    if any(path.is_symlink() for path in (base, *base.parents)):
        raise ValueError("Redirected HIP7 build workspace.")
    base.mkdir(parents=True, exist_ok=True)
    # Production can reuse the same pinned archive already acquired for D3D12.
    if archive is None:
        archive = bridge.fetch_verified()
    elif (any(path.is_symlink() for path in (archive, *archive.parents))
          or not archive.is_file() or not 0 < archive.stat().st_size <= bridge.MAX_ARCHIVE_BYTES
          or bridge.file_hash(archive) != bridge.SHA256):
        raise ValueError("Unverified local HIP7 source archive.")
    with tempfile.TemporaryDirectory(prefix=".neuralhub09-hip7-", dir=base) as temp:
        scratch = Path(temp)
        # The upstream extractor refuses an existing output directory;
        # use a new child, not TemporaryDirectory's already-created root.
        extraction = scratch / "verified-source"
        bridge.safe_extract(archive, extraction)
        source = extraction / bridge.SOURCE_ROOT
        if not (source / "linux/bridge/generate.py").is_file():
            raise ValueError("Verified release contains no original HIP7 generator.")
        result = bridge.rebuild_private_hip7_bridge(source)
        hashes = result.get("binary_sha256", {})
        if set(hashes) != set(BINARIES.values()):
            raise ValueError("NeuralHub HIP compiler did not produce all three bridge binaries.")
        output = scratch / "staged"
        output.mkdir(mode=0o700)
        for label, relative in BINARIES.items():
            src = source / relative
            if (src.is_symlink() or not src.is_file()
                    or bridge.file_hash(src) != hashes[relative]):
                raise ValueError("Compiled HIP7 bridge failed digest check: " + label)
            shutil.copyfile(src, output / label)
        pe = inspect_pe(output / "amdhip64_7.dll")
        if pe["architecture"] != "x86_64" or not set(EXPECTED).issubset(pe["exports"]):
            raise ValueError("Compiled Windows bridge is missing NeuralHub HIP entrypoints.")
        digest = {label: bridge.file_hash(output / label) for label in BINARIES}
        record = {
            "schema": 1, "kind": "neuralhub09_dedicated_hip7",
            "reviewed_source_version": bridge.VERSION,
            "reviewed_source_sha256": bridge.SHA256,
            "binary_sha256": digest,
            "required_exports": list(EXPECTED),
            "model_import_verified": False, "gpu_execution_verified": False,
        }
        (output / RECEIPT).write_text(
            json.dumps(record, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        _safe_destination(dest, cache)
        if dest.exists() or dest.is_symlink():
            raise ValueError("Bridge destination appeared during build; refusing overwrite.")
        # Atomic directory promotion. No game hooks and no legacy packages.
        os.rename(output, dest)
    validated = status(cache)
    if not validated["ready"]:
        raise ValueError("Locally compiled HIP7 binary failed post-build verification: " +
                         str(validated.get("error", validated["status"])))
    return {**validated, "status": "dedicated_hip7_compiled"}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--status", action="store_true", help="Verify actual binaries read-only")
    modes.add_argument("--build", action="store_true", help="Compile separate HIP7 bridge only")
    p.add_argument("--approve-build", action="store_true",
                   help="Approve compilation of checksum-pinned third-party source")
    args = p.parse_args()
    try:
        outcome = build(approved=args.approve_build) if args.build else status()
    except (ValueError, OSError, PeFormatError) as error:
        outcome = {"status": "neuralhub_hip7_error", "ready": False, "error": str(error)}
    print(json.dumps(outcome, ensure_ascii=False))
    return 0 if outcome.get("ready") or args.status else 1


if __name__ == "__main__":
    sys.exit(main())
