# SPDX-License-Identifier: GPL-3.0-or-later
"""Attempt read-only extraction of a NeuralHub host from an official installer.

The publisher's v0.8 NSIS manager embeds the in-game host as a PE image.
The 0.9 layout is NOT assumed: inspect the pinned v0.9 setup, unpack only
neuralhub.exe through 7z stdout, and accept a candidate only if its actual
PE exports include NeuralHub_HostStart. Proprietary bytes remain solely in
the player's private cache. No publisher executable or Wine code is run.
"""
from __future__ import annotations

import os
from pathlib import Path
import select
import shutil
import struct
import subprocess
import tempfile
import time

import neuralhub_runtime_source as hub
from tools.neuralhub_pe_imports import inspect_pe, PeFormatError

MAX_MANAGER = 512 * 1024 * 1024
MAX_HOST_IMAGE = 256 * 1024 * 1024
MAX_HEADERS = 1024 * 1024
MAX_MARKERS = 128
EXTRACT_TIMEOUT = 120
DOS_MESSAGE = b"This program cannot be run in DOS mode"


def _manager_from_setup(setup: Path) -> bytes:
    """Extract exactly neuralhub.exe to a bounded stream, never execute it."""
    seven_zip = shutil.which("7z") or shutil.which("7zz")
    if not seven_zip:
        raise ValueError("Offline host extraction requires 7z/7zz installed on the Linux host.")
    process = subprocess.Popen(
        [seven_zip, "e", "-so", str(setup), "neuralhub.exe"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, cwd=setup.parent)
    pieces: list[bytes] = []
    total = 0
    deadline = time.monotonic() + EXTRACT_TIMEOUT
    try:
        assert process.stdout is not None
        fd = process.stdout.fileno()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("Official NeuralHub manager extraction timed out.")
            readable, _, _ = select.select([fd], [], [], remaining)
            if not readable:
                raise ValueError("Official NeuralHub manager extraction timed out.")
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_MANAGER:
                raise ValueError("NeuralHub manager extraction exceeded size limit.")
            pieces.append(chunk)
        process.wait(timeout=max(1, deadline - time.monotonic()))
        if process.returncode:
            raise ValueError("Official setup did not contain an extractable neuralhub.exe.")
        if total < 1024:
            raise ValueError("Official setup produced an empty or truncated manager.")
        return b"".join(pieces)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        if process.stdout is not None:
            process.stdout.close()


def _embedded_pe_end(data: bytes, start: int) -> int | None:
    """Return bounded PE raw-image extent, without trusting embedded lengths."""
    try:
        if data[start:start + 2] != b"MZ" or start + 64 > len(data):
            return None
        pe = struct.unpack_from("<I", data, start + 0x3c)[0]
        if pe < 64 or pe > MAX_HEADERS or start + pe + 24 > len(data):
            return None
        if data[start + pe:start + pe + 4] != bytes((80, 69, 0, 0)):
            return None
        count, optional_size = struct.unpack_from("<HH", data, start + pe + 6)[0], struct.unpack_from("<H", data, start + pe + 20)[0]
        if not 1 <= count <= 96 or not 112 <= optional_size <= 1024:
            return None
        section = start + pe + 24 + optional_size
        if section + count * 40 > len(data):
            return None
        optional = start + pe + 24
        if struct.unpack_from("<H", data, optional)[0] != 0x20b:
            return None
        end = struct.unpack_from("<I", data, optional + 60)[0]
        for index in range(count):
            at = section + index * 40
            raw_size, raw_at = struct.unpack_from("<II", data, at + 16)
            if raw_size:
                if raw_at + raw_size > MAX_HOST_IMAGE:
                    return None
                end = max(end, raw_at + raw_size)
        if not 256 <= end <= MAX_HOST_IMAGE or start + end > len(data):
            return None
        return start + end
    except (ValueError, struct.error):
        return None


def _find_embedded_host(manager: bytes, scratch: Path) -> Path:
    """Find one real in-game host based on PE export, not a filename/strings."""
    if len(manager) > MAX_MANAGER:
        raise ValueError("Publisher manager exceeds bounded extraction limit.")
    seen: set[int] = set()
    matches: list[Path] = []
    offset = 0
    checked = 0
    while True:
        marker = manager.find(DOS_MESSAGE, offset)
        if marker < 0:
            break
        offset = marker + len(DOS_MESSAGE)
        candidate = manager.rfind(b"MZ", max(0, marker - 0x100), marker)
        if candidate < 0 or candidate in seen:
            continue
        seen.add(candidate)
        checked += 1
        if checked > MAX_MARKERS:
            raise ValueError("Manager contains too many embedded PE candidates.")
        end = _embedded_pe_end(manager, candidate)
        if end is None:
            continue
        candidate_bytes = manager[candidate:end]
        if b"NeuralHub_HostStart" not in candidate_bytes:
            continue
        possible = scratch / ("candidate-" + str(candidate) + ".dll")
        possible.write_bytes(candidate_bytes)
        try:
            actual = inspect_pe(possible)
        except (PeFormatError, OSError):
            possible.unlink(missing_ok=True)
            continue
        if (actual["architecture"] != "x86_64" or
                "NeuralHub_HostStart" not in actual["exports"]):
            possible.unlink(missing_ok=True)
            continue
        matches.append(possible)
        if len(matches) > 1:
            raise ValueError("More than one embedded NeuralHub host; refusing ambiguous extraction.")
    if not matches:
        raise ValueError(
            "No verified embedded NeuralHub host found in official v0.9 manager; "
            "the publisher may use a different installation layout.")
    return matches[0]


def prepare_official_embedded_host(cache: Path) -> dict:
    """Stage an embedded host using the existing private, receipt-checked path.

    No game installation, proprietary model import, or Wine execution is
    authorized by this source-only operation.
    """
    base = Path(cache).expanduser().absolute()
    if base.is_symlink():
        raise ValueError("Refusing symlinked NeuralHub extraction cache.")
    base.mkdir(parents=True, mode=0o700, exist_ok=True)
    setup = hub.fetch_official_setup(base / "official-download")
    if not hub._regular(setup, hub.MAX_SETUP):
        raise ValueError("The original official NeuralHub setup is missing.")
    if (setup.stat().st_size != hub.OFFICIAL_SETUP_SIZE or
            hub._digest(setup) != hub.OFFICIAL_SETUP_SHA256):
        raise ValueError("Original NeuralHub setup checksum mismatch.")
    manager = _manager_from_setup(setup)
    with tempfile.TemporaryDirectory(prefix=".neuralhub-host-extract-", dir=base) as folder:
        scratch = Path(folder)
        extracted = _find_embedded_host(manager, scratch)
        host = scratch / "neuralhub_host.dll"
        extracted.rename(host)
        staged = hub.prepare(host, base / "neuralhub-runtime-source")
    staged.update({
        "source_origin": "verified_official_setup_embedded_pe",
        "original_setup_sha256_verified": True,
        "host_export_verified": True,
        "publisher_signature_verified": False,
        "runtime_version_verified": False,
        "vendor_code_executed": False, "game_files_modified": False,
        "installable": False,
    })
    return staged
