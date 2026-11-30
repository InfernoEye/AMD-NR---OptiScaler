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

from tools.neuralhub_pe_imports import inspect_pe, PeFormatError

MAX_HOST = 256 * 1024 * 1024
MAX_SETUP = 256 * 1024 * 1024
SETUP_FILENAME = "NeuralHub_v0.9.0_setup.exe"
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


def inventory(host_path: Path) -> dict:
    """Inspect a bounded original setup or host, without executing vendor code."""
    host = Path(host_path).expanduser().absolute()
    if host.name.casefold() == SETUP_FILENAME.casefold():
        if not _regular(host, MAX_SETUP) or host.stat().st_size < 64:
            raise ValueError("Select an existing, regular NeuralHub 0.9 setup executable.")
        with host.open("rb") as stream:
            if stream.read(2) != b"MZ":
                raise ValueError("NeuralHub setup is not a Windows PE executable.")
        return {
            "runtime": RUNTIME_VERSION, "host": str(host),
            "source_kind": "original_setup_executable",
            "staged_filename": SETUP_FILENAME,
            "host_sha256": _digest(host), "host_size": host.stat().st_size,
            "host_architecture": None, "host_imports": [], "host_exports": [],
            "companions": [], "total_bytes": host.stat().st_size,
            "runtime_source": "user_owned_local", "installable": False,
            "publisher_signature_verified": False, "runtime_version_verified": False,
            "source_verification": "local_SHA256_only",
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
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}\.dll", path.name, re.I):
                raise ValueError("Unexpected NeuralHub companion filename.")
            if not _regular(path, MAX_COMPANION):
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
    if record.get("installable") is not False or record.get("runtime_version_verified") is not False:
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
            if not _regular(src, MAX_COMPANION if src != host else MAX_HOST):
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
