#!/usr/bin/env python3
"""R30 Host Link preflight. Read-only; never changes the game or prefix.

First hardware-verified baseline: R30 + original NeuralHub 0.9 + CC
310.9.16.0 on gfx1030. This is not an installer or a GPU execution test.
"""
from __future__ import annotations

import argparse
import configparser
import hashlib
import json
from pathlib import Path
import sys

R30 = "2a116bbd160f95f57e3c2e81b10016ba266f89d524ede86b64926de937c91f38"
HOST = "2a45c7cd9714af30314997574237547f83d58f3b1f0c9bfcec48331f01b40c53"
MODEL = "2bc19bc09a7b89dd44f73e2ac0108fcc586e2154bdd0830f242f4f040e28789f"
PROXIES = frozenset(("version.dll", "dxgi.dll", "winmm.dll", "winhttp.dll",
                     "wininet.dll", "dbghelp.dll", "dinput8.dll", "dsound.dll",
                     "d3d9.dll", "d3d11.dll", "opengl32.dll", "optiscaler.dll"))
PRIVATE = "AMDNR-NeuralHub-090"


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            sha.update(chunk)
    return sha.hexdigest()


def checked(root: Path, relative: str, expected: str | None = None,
            maximum: int = 512 * 1024 * 1024) -> Path:
    path = root / relative
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError(f"Symlink not accepted: {part}")
        if part == root:
            break
    if not path.is_file() or not 0 < path.stat().st_size <= maximum:
        raise ValueError(f"Missing, empty or oversized file: {path}")
    if expected is not None and digest(path) != expected:
        raise ValueError(f"Unexpected SHA256: {path}")
    return path


def ini(path: Path) -> configparser.ConfigParser:
    cfg = configparser.ConfigParser(interpolation=None)
    with path.open(encoding="utf-8-sig") as stream:
        cfg.read_file(stream)
    return cfg


def proxy_inventory(root: Path) -> list[dict]:
    result = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        if entry.name.casefold() not in PROXIES:
            continue
        row = {"name": entry.name, "sha256": None, "classification": "unknown"}
        if not entry.is_symlink() and entry.is_file() and entry.stat().st_size <= 512 * 1024 * 1024:
            row["sha256"] = digest(entry)
            if row["sha256"] == R30:
                row["classification"] = "r30"
        result.append(row)
    return result


def inspect(exe: Path, baseline: Path) -> dict:
    exe = exe.expanduser().absolute()
    baseline = baseline.expanduser().absolute()
    root = exe.parent
    checked(root, exe.name)
    if exe.suffix.casefold() != ".exe":
        raise ValueError("Select the actual game executable.")
    checked(baseline, "version.dll", R30)
    checked(baseline, PRIVATE + "/neuralhub_host.dll", HOST)
    for name in ("settings.ini", "neuralhub.ini"):
        checked(baseline, PRIVATE + "/" + name, maximum=1024 * 1024)
    for name in ("amd_fidelityfx_upscaler_dx12.dll", "amd_fidelityfx_framegeneration_dx12.dll"):
        checked(baseline, PRIVATE + "/ffx/" + name)
    index = ini(checked(baseline, PRIVATE + "/data/index.ini", maximum=1024 * 1024))
    filename = "nr-" + MODEL + ".dll"
    if (index.get("nr", "File") != filename or index.get("nr", "Sha256").lower() != MODEL
            or index.get("nr", "FileVersion") != "310.9.16.0"
            or "CC" not in {x.strip() for x in index.get("nr", "Models").split(",")}):
        raise ValueError("Model index differs from hardware-tested baseline.")
    checked(baseline, PRIVATE + "/data/" + filename, MODEL)
    host_cfg = ini(baseline / PRIVATE / "neuralhub.ini")
    if host_cfg.get("Compatibility", "GpuSpoof", fallback="").casefold() != "off":
        raise ValueError("Expected known-good private host GpuSpoof=Off.")
    proxies = proxy_inventory(root)
    # Unknown proxies are deliberately not classified as safe: some may be
    # legitimate DXVK or game files. Never delete or rename them automatically.
    blockers = [p["name"] for p in proxies if p["name"].casefold() != "version.dll"
                or p["classification"] != "r30"]
    if sum(p["classification"] == "r30" for p in proxies) > 1:
        blockers.append("Multiple R30 proxy copies")
    return {"status": "blocked" if blockers else "baseline_preflight_passed",
            "game": str(exe), "baseline": str(baseline), "proxies": proxies,
            "blockers": blockers, "baseline_files_verified": True,
            "game_files_modified": False, "prefix_modified": False,
            "install_ready": False, "rendering_verified": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = inspect(args.game, args.baseline)
    except (OSError, ValueError, configparser.Error) as error:
        result = {"status": "blocked", "error": str(error),
                  "game_files_modified": False, "prefix_modified": False}
    print(json.dumps(result, indent=2))
    return int(result["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
