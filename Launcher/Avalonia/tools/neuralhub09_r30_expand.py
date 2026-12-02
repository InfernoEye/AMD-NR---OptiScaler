#!/usr/bin/env python3
"""Expand a verified Host Link payload without touching game or prefix."""
from __future__ import annotations
import argparse
import configparser
import json
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_game_transaction as transaction
from tools import neuralhub09_r30_prepare as initial
from tools import neuralhub09_r30_resource_inventory as resources
from tools.neuralhub09_cabinet_transaction import copy_new, atomic_json

TREES = ("OptiScaler", "FSR4Fast", "dlssnr-amd", "Licenses", "Docs")
ROOT_FILES = ("AMDNRFinalImageFlow.dll", "LICENSE", "SOURCE-AVAILABILITY.txt",
              "MOCHI-README.txt", "MOCHI-SOURCE.txt", "NR-RESOLUTION-NOTES.txt")
PINS = {
    "OptiScaler.dll": check.R30,
    "OptiScaler.ini": "6a016cb7acfd0a5bef6b3376c27fb85d5a1e6863693c8261f53446340a9c4be5",
    "AMDNRFinalImageFlow.dll": "20a4fd84f99610703661388312210164e1b893c0c1e35c34229b3b39dae997a8",
    "FSR4Fast/desktop/lossy/amd_fidelityfx_upscaler_dx12.dll": "d945b51950d4cc71a334dbdca0fe7085ce4f81f40be020e1784b9bc697a7d8c5",
}


def source_pins(host_version: str) -> dict:
    # Configuration is validated structurally by configure(), not by the
    # bytes of one historical release. Republished R30 defaults are valid too.
    return {name: digest for name, digest in PINS.items() if name != "OptiScaler.ini"}


SETTINGS = {
    "DLSS": {"NeuralHubEnabled": "true", "NeuralHubNrSelected": "true",
             "NeuralHubNrEnabled": "true", "NeuralHubNrModel": "B",
             "NeuralHubSrModel": "game"},
    "DlssNr": {"NrBackend": "daniel", "Enabled": "auto"},
}


def configure(raw):
    # Preserve upstream comments, ordering and unrelated settings.
    section = None
    seen = set()
    output = []
    for line in raw.splitlines(keepends=True):
        header = re.match(r"^\s*\[([^\]]+)\]", line)
        if header:
            section = header[1]
        match = re.match(r"^(\s*)([A-Za-z0-9_]+)(\s*=\s*)([^;\r\n]*)(.*)$",
                         line.rstrip("\r\n"))
        if match and section in SETTINGS and match[2] in SETTINGS[section]:
            key = (section, match[2])
            if key in seen:
                raise ValueError("Duplicate setting: " + str(key))
            seen.add(key)
            ending = line[len(line.rstrip("\r\n")):]
            line = match[1] + match[2] + match[3] + SETTINGS[section][match[2]] + match[5] + ending
        output.append(line)
    required = {(s,k) for s, values in SETTINGS.items() for k in values}
    if seen != required:
        raise ValueError("Missing upstream settings: " + str(sorted(required-seen)))
    result = "".join(output)
    cfg = configparser.ConfigParser(interpolation=None, strict=False, inline_comment_prefixes=(";", "#"))
    cfg.read_string(result)
    for section, values in SETTINGS.items():
        for key, value in values.items():
            if cfg.get(section, key) != value:
                raise ValueError("Configuration verification failed: " + key)
    return result


def expand(runtime, payload, destination, approve=False):
    runtime = resources.safe_root(runtime)
    payload, hashes = transaction.verify_payload(payload)
    base_record = json.loads(check.checked(payload, "r30-preparation.json", maximum=262144).read_text())
    destination = destination.expanduser().absolute()
    if any(p.is_symlink() for p in (destination, *destination.parents)) or destination.exists():
        raise ValueError("Destination must be new and not redirected.")
    if any(destination.is_relative_to(p) or p.is_relative_to(destination) for p in (runtime,payload)):
        raise ValueError("Destination must be independent of sources.")
    # A private preparation workspace may live outside the original lab.
    # Preserve the old sibling rule for standalone use; additionally allow
    # a sibling of the verified base payload within its private workspace.
    if destination.parent not in (runtime.parent, payload.parent):
        raise ValueError("Choose a sibling of the runtime or verified base payload.")
    if not destination.parent.is_dir():
        raise ValueError("Destination parent must exist.")
    if base_record["schema"] == 1:
        for name, digest in source_pins(base_record["amdnr"]).items():
            check.checked(runtime, name, digest)
    else:
        check.checked(runtime, "OptiScaler.dll", hashes["version.dll"])
        for name in PINS:
            check.checked(runtime, name)
    check.checked(runtime, "OptiScaler.ini", maximum=4 * 1024**2)
    scan = resources.Scan()
    source_hashes = {}
    for folder in TREES:
        tree = resources.safe_root(runtime / folder)
        for name, info in scan.tree(tree).items():
            if info["kind"] != "file":
                raise ValueError("Nonregular resource: " + folder + "/" + name)
            source_hashes[folder + "/" + name] = info["sha256"]
    for name in ROOT_FILES:
        source_hashes[name] = check.digest(check.checked(runtime, name))
    if set(source_hashes) & set(hashes):
        raise ValueError("Resource overlap.")
    config = configure((runtime / "OptiScaler.ini").read_text(encoding="utf-8-sig"))
    report = {"status": "preview", "destination": str(destination),
              "base_files": len(hashes), "resource_files": len(source_hashes),
              "configuration": SETTINGS, "game_files_modified": False,
              "prefix_modified": False, "install_ready": False,
              "rendering_verified": False}
    if not approve:
        return report
    with tempfile.TemporaryDirectory(prefix=".r30-expand-", dir=destination.parent) as temp:
        staging = Path(temp) / "payload"
        staging.mkdir()
        final = {}
        for source, manifest in ((payload,hashes),(runtime,source_hashes)):
            for name, digest in manifest.items():
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                copy_new(source / name, target)
                if check.digest(target) != digest:
                    raise ValueError("Source changed during copy: " + name)
                final[name] = digest
        (staging / "OptiScaler.ini").write_text(config, encoding="utf-8")
        final["OptiScaler.ini"] = check.digest(staging / "OptiScaler.ini")
        # Preserve the selected release and verified model across stages.
        identity = {key: base_record[key] for key in ("schema", "amdnr", "runtime", "model")
                    if key in base_record}
        atomic_json(staging / "r30-expanded.json", {
            **identity, "files": final, "resource_source_sha256": source_hashes,
            "install_ready": False, "rendering_verified": False})
        destination.mkdir(mode=0o700)
        for item in staging.iterdir():
            item.rename(destination / item.name)
    return {**report, "status": "expanded_payload_prepared", "files": len(final)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--payload", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--approve", action="store_true")
    args = parser.parse_args()
    try:
        report = expand(args.runtime, args.payload, args.destination, args.approve)
    except (OSError, ValueError, KeyError, configparser.Error) as error:
        report = {"status": "blocked", "error": str(error)}
    print(json.dumps(report, indent=2))
    return int(report["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
