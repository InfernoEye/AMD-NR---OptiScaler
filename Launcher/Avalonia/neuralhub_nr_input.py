# SPDX-License-Identifier: GPL-3.0-or-later
"""Local-only user-owned NVIDIA DLSS 5 NR model source for NeuralHub 0.9.

The official NeuralHub manager requires an nvngx_dlssnr.dll imported from
a game the player owns. Never download, generate, or redistribute it.
Staging verifies the PE's own version resource but does not claim an
independent publisher Authenticode signature validation or finished model
import into NeuralHub's proprietary data index.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

from tools.neuralhub_pe_imports import inspect_pe, PeFormatError

MODEL_NAME = "nvngx_dlssnr.dll"
MIN_VERSION = (310, 8, 0, 0)
CC_VERSION = (310, 9, 16, 0)
RECEIPT = "NEURALHUB-090-NR-INPUT.json"
MAX_GAME_DIRECTORIES = 256
MAX_SCAN_ENTRIES = 1000000
MAX_SCAN_DEPTH = 12
# Game assets, shader caches and Git metadata are enormous on real libraries
# and are not install locations for a Windows NR runtime DLL.
UNLIKELY_MODEL_DIRS = frozenset({
    '.git', 'shadercache', 'shader cache', 'paks', 'pak', 'movies',
    'cutscenes', 'screenshots', 'logs', 'saved', 'cache', 'caches',
})
MAX_INPUT_SIZE = 256 * 1024 * 1024


def _regular(path: Path) -> bool:
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and 256 <= info.st_size <= MAX_INPUT_SIZE
    except OSError:
        return False


def _checksum(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def inventory(path: Path) -> dict:
    src = Path(path).expanduser().absolute()
    if src.name.casefold() != MODEL_NAME or not _regular(src):
        raise ValueError("Select an existing, regular nvngx_dlssnr.dll from a game you own.")
    info = inspect_pe(src)
    if info["architecture"] != "x86_64":
        raise ValueError("NVIDIA DLSS NR input must be an x64 PE DLL.")
    version = info.get("file_version")
    if version is None:
        raise ValueError("NVIDIA DLSS NR DLL has no verifiable Windows file version resource.")
    try:
        parts = tuple(int(piece) for piece in version.split("."))
    except (ValueError, AttributeError) as error:
        raise ValueError("NVIDIA DLSS NR version resource is invalid.") from error
    if len(parts) != 4 or parts < MIN_VERSION or any(n < 0 or n > 65535 for n in parts):
        raise ValueError("NeuralHub 0.9 requires DLSS NR version 310.8.0.0 or newer.")
    cc = parts >= CC_VERSION
    return {
        "input": str(src), "filename": MODEL_NAME,
        "sha256": _checksum(src), "size_bytes": src.stat().st_size,
        "file_version": version, "version_components": list(parts),
        "neuralhub_model": "CC_eligible" if cc else "HT_only",
        "cc_model_eligible": cc,
        "publisher_signature_verified": False,
        "source": "user_owned_game", "model_imported_to_neuralhub": False,
        "installable": False, "game_files_modified": False,
        "code_executed": False,
        "note": "The original DLL is locally versioned, not publisher-signed or imported into NeuralHub's proprietary model index.",
    }


def _verified_cache(folder: Path, source: dict) -> bool:
    if folder.is_symlink() or not folder.is_dir():
        return False
    receipt = folder / RECEIPT
    model = folder / MODEL_NAME
    if receipt.is_symlink() or not receipt.is_file() or not _regular(model):
        return False
    try:
        record = json.loads(receipt.read_text(encoding="utf-8"))
        if {item.name for item in folder.iterdir()} != {MODEL_NAME, RECEIPT}:
            return False
        return (record.get("sha256") == source["sha256"]
                and record.get("file_version") == source["file_version"]
                and record.get("installable") is False
                and record.get("model_imported_to_neuralhub") is False
                and _checksum(model) == source["sha256"])
    except (OSError, ValueError, UnicodeError):
        return False


def prepare(path: Path, cache: Path) -> dict:
    """Stage an owned model in private cache; never install into game."""
    data = inventory(path)
    root = Path(cache).expanduser().absolute()
    if root.is_symlink():
        raise ValueError("Refusing symlinked NeuralHub model cache.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder = root / ("nvidia-nr-" + data["sha256"][:16])
    if folder.exists() or folder.is_symlink():
        if not _verified_cache(folder, data):
            raise ValueError("Existing NVIDIA NR source cache was modified or incomplete.")
        return {"prepared": True, "reused": True, "location": str(folder),
                "receipt": str(folder / RECEIPT),
                "file_version": data["file_version"], "cc_model_eligible": data["cc_model_eligible"],
                "installable": False, "game_files_modified": False}
    temp = Path(tempfile.mkdtemp(prefix=".nvidia-nr-source-", dir=root))
    try:
        source = Path(data["input"])
        if not _regular(source):
            raise ValueError("NVIDIA NR input changed during staging.")
        with source.open("rb") as input_stream, (temp / MODEL_NAME).open("xb") as output_stream:
            shutil.copyfileobj(input_stream, output_stream, 1024 * 1024)
        if _checksum(temp / MODEL_NAME) != data["sha256"]:
            raise ValueError("NVIDIA NR source changed during local copy.")
        (temp / MODEL_NAME).chmod(0o600)
        receipt_data = {key: value for key, value in data.items() if key != "input"}
        (temp / RECEIPT).write_text(json.dumps(receipt_data, indent=2) + "\n", encoding="utf-8")
        temp.rename(folder)
        return {"prepared": True, "reused": False, "location": str(folder),
                "receipt": str(folder / RECEIPT),
                "file_version": data["file_version"], "cc_model_eligible": data["cc_model_eligible"],
                "installable": False, "game_files_modified": False}
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def verify_host_link_model(path: Path, *, expected: dict | None = None) -> dict:
    """Verify CC eligibility for the reviewed Host Link selector and model index."""
    path = Path(path).expanduser().absolute()
    if any(item.is_symlink() for item in (path, *path.parents)) or not _regular(path):
        raise ValueError("Missing or redirected DLSS NR model source.")
    if path.name.casefold() == MODEL_NAME:
        data = inventory(path)
    else:
        # The publisher and Host Link both rename the original DLL by its
        # SHA-256. Verify the PE itself independent of index claims.
        info = inspect_pe(path)
        version = info.get("file_version")
        if info.get("architecture") != "x86_64" or not isinstance(version, str):
            raise ValueError("Imported DLSS NR model is not a versioned x64 PE DLL.")
        digest = _checksum(path)
        if path.name != f"nr-{digest}.dll":
            raise ValueError("Imported DLSS NR model filename does not match its SHA-256.")
        data = {"input": str(path), "sha256": digest, "file_version": version}
    version = data["file_version"]
    try:
        parts = tuple(int(part) for part in version.split("."))
    except ValueError as error:
        raise ValueError("Invalid DLSS NR PE version.") from error
    if len(parts) != 4 or parts < CC_VERSION or any(not 0 <= part <= 65535 for part in parts):
        raise ValueError("This Host Link configuration requires a CC model (DLSS NR 310.9.16.0 or newer).")
    verified = {"sha256": data["sha256"], "file_version": version}
    if expected is not None and verified != expected:
        raise ValueError("DLSS NR model SHA-256 or PE version differs from the model receipt.")
    return {**verified, "input": str(path)}


def find_in_installed_steam_games() -> list[dict]:
    """Find a user-owned NR DLL without reading every large game asset tree.

    Bounded real-game search; never follow links or read arbitrary game file
    contents. The global budget is shared, but known asset/cache directories
    and obvious non-DLL files need no PE parsing. If exhausted, distinguish
    an incomplete search from evidence that the file is absent.
    """
    import amdnr_launcher
    games = amdnr_launcher.steam_games()
    candidates = []
    visited = 0
    truncated = False
    for _game_name, folder in games[:MAX_GAME_DIRECTORIES]:
        game = Path(folder)
        if game.is_symlink() or not game.is_dir():
            continue
        game_root = game.resolve()
        for current, dirs, filenames in os.walk(game, followlinks=False):
            node = Path(current)
            depth = len(node.relative_to(game).parts)
            # Avoid pathological asset trees, but continue on to other games
            # while there is still a global scan budget.
            if depth >= MAX_SCAN_DEPTH:
                dirs[:] = []
            else:
                dirs[:] = [
                    name for name in dirs
                    if name.casefold() not in UNLIKELY_MODEL_DIRS
                    and not (node / name).is_symlink()
                    and (node / name).resolve().is_relative_to(game_root)
                ]
            visited += len(dirs) + len(filenames)
            if visited > MAX_SCAN_ENTRIES:
                truncated = True
                dirs[:] = []
                break
            for name in filenames:
                if name.casefold() != MODEL_NAME:
                    continue
                path = node / name
                if path.is_symlink() or not path.resolve().is_relative_to(game_root):
                    continue
                try:
                    candidate = inventory(path)
                except (ValueError, OSError, PeFormatError):
                    continue
                candidates.append(candidate)
                if len(candidates) >= 24:
                    return sorted(candidates, key=lambda x: x["version_components"], reverse=True)
        if truncated:
            break
    if truncated and not candidates:
        raise ValueError(
            "No compatible nvngx_dlssnr.dll found before the "
            "1,000,000-entry scan limit. Search was incomplete; "
            "select a specific owned DLSS 5 game's nvngx_dlssnr.dll.")
    return sorted(candidates, key=lambda x: x["version_components"], reverse=True)


def prepare_best_installed(cache: Path) -> dict:
    matches = find_in_installed_steam_games()
    if not matches:
        raise ValueError(
            "No compatible nvngx_dlssnr.dll was found in installed Steam games. "
            "Choose a copy from a DLSS 5 game you own using the launcher.")
    result = prepare(Path(matches[0]["input"]), cache)
    result["source_selected_automatically"] = True
    result["candidate_count"] = len(matches)
    return result
