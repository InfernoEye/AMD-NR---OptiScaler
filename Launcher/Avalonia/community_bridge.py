#!/usr/bin/env python3
"""Opt-in adapter for the separately maintained AMDNR-Linux GPL-3.0+ bridge.

No third-party source is copied into this repository. A checksum-pinned published
release is downloaded only on explicit Prepare. Its reviewed setup/manage CLI
does the staging and installation with its own backup and recovery records.

This module never writes Steam settings, Proton configurations or game files
without a separate --approve-bridge-install / --approve-bridge-remove action.
"""
from __future__ import annotations

import daniel_strategy

import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

# Only releases reviewed against the setup/manage interface may be executed.
# To approve a future release, review the release diff, verify the downloaded
# source archive hash independently, and add its version/digest here.
SUPPORTED_RELEASES = {
    "0.3.7": "7e4ddb01a352a824bbf6009cfd8a1c0728267679e4a170d33fc8e01f91b84423",
}
VERSION = max(SUPPORTED_RELEASES, key=lambda version: tuple(map(int, version.split("."))))
ARCHIVE = f"AMDNR-Linux-v{VERSION}.tar.gz"
URL = f"https://github.com/hassanm0301/AMDNR-Linux/releases/download/linux-v{VERSION}/{ARCHIVE}"
SHA256 = SUPPORTED_RELEASES[VERSION]
RELEASES_API = "https://api.github.com/repos/hassanm0301/AMDNR-Linux/releases?per_page=30"
RELEASE_TAG = re.compile(r"^linux-v(\d+)\.(\d+)\.(\d+)$")
PROJECT = "https://github.com/hassanm0301/AMDNR-Linux"
SOURCE_ROOT = f"AMDNR-Linux-v{VERSION}"
MAX_ARCHIVE_BYTES = 90 * 1024 * 1024
MAX_UNPACKED_BYTES = 450 * 1024 * 1024
OWN_RECORD = ".amdnr-linux-install.json"  # used by both installers, with incompatible formats

# The latest native lmxxf AMDNR host is separate from the Linux bridge release.
# Exact SHA-256 digests and sizes from the publisher's GitHub release assets.
# No Daniel/NeuralHub runtime is selected or fetched.
HOST_VERSION = "0.3.5.8.29"
HOST_SHA256 = "73f245ebb515b94e6f7ace5edac07e9772d826d6fe773993af8e043b7846be14"
HOST_SIZE = 551338807
LMXXF_VERSION = "0.4.6.2"
LMXXF_SHA256 = "a0c7344a615be5a810c601f3151d28d4bd22c728353ff2a9bbb31baf6f13b498"
LMXXF_SIZE = 794752422
HOST_ARCHIVE = f"AMDNR-v{HOST_VERSION}.zip"
LMXXF_ARCHIVE = f"AMDNR-lmxxf-{LMXXF_VERSION}.zip"
HOST_RELEASE_URL = f"https://github.com/3zwr1/AMD-NR---OptiScaler/releases/download/Alpha{HOST_VERSION}"
# Published/pinned by AMDNR-Linux v0.3.7. Every selected runtime is
# verified again by manage.stage against the actual host's pass DLL hashes.
DANIEL_VERSIONS = ("0.6.0", "0.5.1", "0.5.0", "0.4.3", "0.4.1", "0.4.0")
# Offline release identities; refreshing the catalog adds other upstream releases.
NEURALHUB_RELEASES = ("0.9.0", "0.8.0")

# Reviewed host archives from AMDNR-Linux v0.3.7's manage.RELEASES.
# The additional 0.3.5.8.28 pin is supplied by our narrowly reviewed source
# compatibility patch. This is a data-driven registry, not a claim that every
# future host or GPU has been tested with Proton.
HOST_SPECS = {
    "0.3.4.2": {"sha256": "013081a3a225ef927d96d8996b64910d62f796022b20bef6a6ea102670b0cb63",
                "daniel": ("0.5.0", "0.4.3", "0.4.1", "0.4.0"), "lmxxf": None},
    "0.3.5.5R4": {"sha256": "725cef9da0608621fe3233a7127e6511b9543061fcecaba8348b2c55c608d448",
                   "daniel": DANIEL_VERSIONS, "lmxxf": None},
    "0.3.5.6": {"sha256": "e7ffc09696f1a4e06d26dc0c228d15a9c74a0e56e3d24be6a130a0f5e49968d8",
                 "daniel": DANIEL_VERSIONS, "lmxxf": None},
    "0.3.5.8": {"sha256": "5be27149c19442c4b022e993c679fdd17879fa68a5b472afa4521205e1e90695",
                 "daniel": DANIEL_VERSIONS, "lmxxf": None},
    "0.3.5.8R2": {"sha256": "a11143327ede14ff4d7fe50ea0ce9d148320aeec4cd163f11c8c9973c944a97d",
                   "daniel": DANIEL_VERSIONS, "lmxxf": (
                       "0.3.5.8R2", "58ccdf75c1caace59826433c77a23a00c2c77dc9842868917bfc3be9a10f9607")},
    "0.3.5.8.28": {"sha256": "94cd51e77676156d5f8c2ad760e6ae2347da9a03fdacf29e3b29d0a6d5895aa9",
                   "daniel": DANIEL_VERSIONS, "lmxxf": (LMXXF_VERSION, LMXXF_SHA256)},
    HOST_VERSION: {"sha256": HOST_SHA256, "daniel": DANIEL_VERSIONS,
                   "lmxxf": (LMXXF_VERSION, LMXXF_SHA256)},
}
# R30 is the reviewed Host Link baseline. Keep its official archive identities
# available offline as well as discovering later AMDNR releases dynamically.
HOST_SPECS["0.3.5.8.30"] = {
    "sha256": "fb8aa58dbe179ff33e25659dfbcdb706a14501f9dc5fb78d265b77fd1f58b3fc",
    "size": 551551048, "daniel": DANIEL_VERSIONS,
    "lmxxf": (LMXXF_VERSION, "82dc39f09dc1bb4f1862ce0ef5a4f39b3a45a500d5282261870fb3bbe502d92f"),
}
DEFAULT_HOST_VERSION = HOST_VERSION
BRIDGE_PROXIES = ("auto", "winmm.dll", "version.dll", "dbghelp.dll", "wininet.dll", "winhttp.dll")


def validate_proxy(proxy: str) -> str:
    if proxy not in BRIDGE_PROXIES:
        raise ValueError("Unsupported Linux bridge proxy: " + repr(proxy))
    return proxy


def installed_proxy(exe: Path) -> str | None:
    record = exe.parent / OWN_RECORD
    config = exe.parent / "amdnr-linux/proxy.json"
    try:
        if record.is_symlink() or not record.is_file() or record.stat().st_size > 4 * 1024 * 1024:
            return None
        data = json.loads(record.read_text(encoding="utf-8"))
        proxy = data.get("launcher", {}).get("proxy_name", "winmm.dll")
        if proxy not in BRIDGE_PROXIES[1:] or proxy not in data.get("installed", []):
            return None
        if config.is_symlink():
            return None
        if config.exists():
            if not config.is_file() or config.stat().st_size > 4096 or json.loads(config.read_text(encoding="utf-8")) != {"proxy": proxy}:
                return None
        elif proxy != "winmm.dll":
            return None
        if not (exe.parent / proxy).is_file() or (exe.parent / proxy).is_symlink():
            return None
        return proxy
    except (OSError, ValueError, TypeError, AttributeError):
        return None



def discover_host_specs(*, opener=None) -> dict:
    """Discover official host/lmxxf pairs; legacy Daniel compatibility is checked during staging."""
    opener = opener or urllib.request.urlopen
    request = urllib.request.Request(
        "https://api.github.com/repos/3zwr1/AMD-NR---OptiScaler/releases?per_page=30",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "AMDNR-Linux-launcher"})
    with opener(request, timeout=12) as response:
        payload = response.read(2 * 1024 * 1024 + 1)
    if len(payload) > 2 * 1024 * 1024:
        raise ValueError("Host release metadata exceeds size limit.")
    records = json.loads(payload)
    if not isinstance(records, list):
        raise ValueError("Invalid host release metadata.")
    found = {}
    for record in records:
        if not isinstance(record, dict) or record.get("draft") or record.get("prerelease"):
            continue
        tag = record.get("tag_name")
        if not isinstance(tag, str) or not re.fullmatch(r"Alpha[0-9]+(?:\.[0-9]+){4}", tag):
            continue
        host = tag[5:]
        if host in HOST_SPECS:
            continue
        assets = record.get("assets")
        if not isinstance(assets, list):
            continue
        def valid(asset):
            return (isinstance(asset, dict) and isinstance(asset.get("name"), str)
                    and type(asset.get("size")) is int and 0 < asset["size"] <= 1024**3
                    and isinstance(asset.get("digest"), str)
                    and re.fullmatch(r"sha256:[0-9a-f]{64}", asset["digest"]))
        core = [a for a in assets if valid(a) and a["name"] == f"AMDNR-v{host}.zip"]
        lmxxf = [a for a in assets if valid(a) and
                 re.fullmatch(r"AMDNR-lmxxf-[0-9]+(?:\.[0-9]+){2,4}\.zip", a["name"])]
        if len(core) != 1 or len(lmxxf) != 1:
            continue
        runtime = lmxxf[0]
        version = runtime["name"][len("AMDNR-lmxxf-"):-4]
        found[host] = {"sha256": core[0]["digest"][7:], "size": core[0]["size"],
                       "daniel": DANIEL_VERSIONS, "lmxxf": (version, runtime["digest"][7:]),
                       "lmxxf_size": runtime["size"], "status": "upstream_discovered"}
    return found


def load_discovered_hosts() -> None:
    """Load bounded, strictly validated release metadata for offline rollback."""
    path = cache_dir() / "discovered-hosts.json"
    if not path.exists():
        return
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ValueError("Unsafe discovered host metadata cache.")
    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, dict):
        raise ValueError("Invalid discovered host metadata cache.")
    for host, spec in records.items():
        if host in HOST_SPECS:
            continue
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+){4}", host) or not isinstance(spec, dict):
            raise ValueError("Invalid cached host profile.")
        runtime = spec.get("lmxxf")
        if (not isinstance(runtime, list) or len(runtime) != 2 or
                not all(isinstance(x, str) for x in runtime) or
                not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,4}", runtime[0]) or
                not re.fullmatch(r"[0-9a-f]{64}", runtime[1]) or
                not isinstance(spec.get("sha256"), str) or
                not re.fullmatch(r"[0-9a-f]{64}", spec["sha256"]) or
                any(type(spec.get(k)) is not int or not 0 < spec[k] <= 1024**3
                    for k in ("size", "lmxxf_size"))):
            raise ValueError("Invalid cached host archive metadata.")
        HOST_SPECS[host] = {"sha256": spec["sha256"], "size": spec["size"],
                            "lmxxf": tuple(runtime), "lmxxf_size": spec["lmxxf_size"],
                            "daniel": DANIEL_VERSIONS, "status": "upstream_discovered"}


def refresh_host_specs() -> dict:
    """Retain the first observed digest for each host to preserve rollback identity."""
    load_discovered_hosts()
    discovered = discover_host_specs()
    if not discovered:
        return discovered
    HOST_SPECS.update(discovered)
    records = {host: spec for host, spec in HOST_SPECS.items()
               if spec.get("status") == "upstream_discovered"}
    directory = cache_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "discovered-hosts.json"
    if path.is_symlink():
        raise ValueError("Redirected host metadata cache.")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(records, stream, sort_keys=True)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return discovered


def validate_host(host: str) -> str:
    if host not in HOST_SPECS:
        raise ValueError(f"AMDNR {host!r} has no reviewed Linux bridge profile.")
    return host


def neuralhub_versions() -> tuple[str, ...]:
    versions = set(NEURALHUB_RELEASES)
    path = cache_dir() / "discovered-neuralhub.json"
    try:
        if path.is_file() and not path.is_symlink() and path.stat().st_size <= 16_384:
            entries = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(entries, list):
                versions.update(v for v in entries if isinstance(v, str)
                                and daniel_strategy.installation_strategy(v) == daniel_strategy.NEURALHUB)
    except (OSError, ValueError):
        pass
    return tuple(sorted(versions, key=daniel_strategy.version_key, reverse=True))


def refresh_neuralhub_versions() -> None:
    from neuralhub_prepare import discover_runtime_versions
    from tools.neuralhub09_cabinet_transaction import atomic_json
    versions = discover_runtime_versions()
    root = cache_dir()
    root.mkdir(parents=True, exist_ok=True)
    atomic_json(root / "discovered-neuralhub.json", sorted(set(versions) | set(neuralhub_versions())))


def compatible_runtimes(host: str, *, modern: tuple[str, ...] | None = None) -> tuple[str, ...]:
    spec = HOST_SPECS[validate_host(host)]
    if modern is None:
        modern = neuralhub_versions()
    return (("lmxxf",) if spec["lmxxf"] is not None else ()) + tuple(spec["daniel"]) + modern + ("latest",)


def validate_pair(host: str, runtime: str) -> tuple[str, str]:
    host = validate_host(host)
    choices = tuple(v for v in compatible_runtimes(host) if v != "latest")
    try:
        version, _strategy = daniel_strategy.resolve(runtime, choices)
    except daniel_strategy.RuntimeUnavailable as error:
        raise ValueError(f"Unsupported neural runtime {runtime} for AMDNR {host}: {error}") from error
    return host, version


def is_neuralhub(runtime: str) -> bool:
    return daniel_strategy.installation_strategy(runtime) == daniel_strategy.NEURALHUB


def hosts_catalog() -> dict:
    versions = sorted(HOST_SPECS, key=lambda version: (
        tuple(int(part) for part in re.findall(r"[0-9]+", version)),
        1 if "R" not in version else 2), reverse=True)
    modern = neuralhub_versions()
    return {"default": versions[0],
            "bridge_version": VERSION, "hosts": [
                {"version": version, "sha256": HOST_SPECS[version]["sha256"],
                 "runtime_choices": compatible_runtimes(version, modern=modern),
                 "default_runtime": compatible_runtimes(version, modern=modern)[0],
                 "status": HOST_SPECS[version].get("status", "reviewed_archive_compatibility"),
                 "runtime_verified_during_staging": True}
                for version in versions],
            "newer_runtime_options": [
                {"version": version, "name": "Daniel NeuralHub " + version,
                 "installable": True, "reason": "Eligible for NeuralHub preparation, not a compatibility guarantee. "
                 "Exact host assets, model data and Proton compatibility must be verified; "
                 "hardware rendering requires a game test."}
                for version in modern]}


def validate_runtime(runtime: str) -> str:
    return validate_pair(DEFAULT_HOST_VERSION, runtime)[1]




def check_releases(*, opener=None) -> dict:
    """Read-only update discovery. Discovery never authorizes third-party code.

    Only SHA-256-reviewed releases in SUPPORTED_RELEASES may be prepared.
    Network errors are surfaced to the caller; no update is silently selected.
    """
    opener = opener or urllib.request.urlopen
    request = urllib.request.Request(
        RELEASES_API,
        headers={"Accept": "application/vnd.github+json",
                 "User-Agent": "AMDNR-Avalonia-bridge-release-check"},
    )
    with opener(request, timeout=15) as response:
        if not response.geturl().startswith("https://"):
            raise ValueError("Release lookup redirected to an insecure URL.")
        payload = response.read(256 * 1024 + 1)
        if len(payload) > 256 * 1024:
            raise ValueError("GitHub release listing exceeds size limit.")
    items = json.loads(payload)
    if not isinstance(items, list):
        raise ValueError("GitHub release listing has an unexpected format.")
    releases = []
    seen = set()
    for entry in items:
        if not isinstance(entry, dict) or entry.get("draft") or entry.get("prerelease"):
            continue
        tag = entry.get("tag_name")
        if not isinstance(tag, str) or not RELEASE_TAG.fullmatch(tag) or tag in seen:
            continue
        seen.add(tag)
        version = tag.removeprefix("linux-v")
        filename = f"AMDNR-Linux-v{version}.tar.gz"
        assets = entry.get("assets", [])
        has_source = isinstance(assets, list) and any(
            isinstance(asset, dict) and asset.get("name") == filename
            for asset in assets
        )
        if not has_source:
            continue
        approved = version in SUPPORTED_RELEASES
        releases.append({
            "version": version,
            "tag": tag,
            "approved": approved,
            "compatibility": "reviewed" if approved else "requires_review",
            "download_allowed": approved,
            "published_at": entry.get("published_at"),
        })
    releases.sort(key=lambda item: tuple(map(int, item["version"].split("."))), reverse=True)
    latest = releases[0]["version"] if releases else None
    return {
        "provider": "hassanm0301/AMDNR-Linux",
        "installed_adapter_version": VERSION,
        "approved_versions": sorted(SUPPORTED_RELEASES, key=lambda v: tuple(map(int, v.split("."))), reverse=True),
        "latest_upstream_version": latest,
        "newer_upstream_available": bool(latest and
            tuple(map(int, latest.split("."))) > tuple(map(int, VERSION.split(".")))),
        "releases": releases,
        "updated_automatically": False,
        "notice": "New upstream versions require archive checksum and setup/manage API review before preparation. "
                  "Discovering a release does not establish GPU, Proton or game compatibility.",
    }


def cache_dir() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "amdnr-linux" / "community-bridge" / VERSION


def file_hash(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def source_path() -> Path:
    return cache_dir() / "source" / SOURCE_ROOT


def prepared_path(runtime: str = "lmxxf", host: str = DEFAULT_HOST_VERSION,
                  *, experimental_hip7: bool = False) -> Path:
    """Use a separate cache entry for a locally compiled experimental bridge."""
    host, runtime = validate_pair(host, runtime)
    if is_neuralhub(runtime):
        raise ValueError(f"Daniel {runtime} cannot use the legacy AMDNR package or HIP bridge.")
    suffix = "-experimental-hip7" if experimental_hip7 else ""
    return cache_dir() / f"package-amdnr-{host}-{runtime}{suffix}"


def experimental_hip7_receipt(package: Path) -> dict | None:
    """Verify that a prepared package actually contains the rebuilt HIP pair."""
    marker = package / "amdnr-linux/EXPERIMENTAL-HIP7.json"
    if not marker.is_file() or marker.is_symlink() or marker.stat().st_size > 8192:
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        if data.get("schema") != 1 or data.get("kind") != "locally_compiled_hip7":
            return None
        checksums = data.get("binary_sha256")
        if not isinstance(checksums, dict) or set(checksums) != set(_HIP_BRIDGE_BINARIES):
            return None
        for name, checksum in checksums.items():
            relative = Path(name).relative_to("linux/build")
            path = package / "amdnr-linux" / relative
            if (not path.is_file() or path.is_symlink() or
                    not re.fullmatch(r"[0-9a-f]{64}", checksum) or
                    file_hash(path) != checksum):
                return None
        return data
    except (OSError, ValueError, UnicodeError, TypeError):
        return None


def package_is_ready(package: Path, runtime: str = "lmxxf",
                     host: str = DEFAULT_HOST_VERSION) -> bool:
    """Require the selected reviewed host and runtime in the staged receipt."""
    try:
        host, runtime = validate_pair(host, runtime)
        if is_neuralhub(runtime):
            return False
    except ValueError:
        return False
    marker = package / "amdnr-linux/SOURCE.txt"
    components = package / "amdnr-linux/components.json"
    try:
        if not (package / "amdnr-linux/run.sh").is_file() or not (package / "d3d12.dll").is_file():
            return False
        if not marker.is_file() or marker.is_symlink() or not components.is_file():
            return False
        experimental_marker = package / "amdnr-linux/EXPERIMENTAL-HIP7.json"
        if (experimental_marker.exists() or experimental_marker.is_symlink()) and (
                experimental_hip7_receipt(package) is None):
            return False
        description = marker.read_text(encoding="utf-8")
        config = json.loads(components.read_text(encoding="utf-8"))
        runtime_archive = HOST_SPECS[host]["lmxxf"]
        return (f"Host/runtime: AMDNR {host}," in description and
                f"Archive SHA-256: {HOST_SPECS[host]['sha256']}" in description and
                (runtime_archive is None or f"SHA-256 {runtime_archive[1]}" in description) and
                config.get("neural_runtime") == ("lmxxf" if runtime == "lmxxf" else "daniel") and
                (runtime == "lmxxf" or (
                    isinstance(config.get("daniel"), dict)
                    and config["daniel"].get("version") == runtime)))
    except (OSError, ValueError, UnicodeError):
        return False


def _game_directory(exe: Path) -> Path:
    if not exe.is_file() or exe.is_symlink() or exe.suffix.casefold() != ".exe":
        raise ValueError("Select an existing, regular Windows game executable.")
    return exe.resolve().parent


def game_conflicts(exe: Path) -> list[str]:
    """Fail closed for our installations, existing ReShade and unmanaged hooks."""
    target = _game_directory(exe)
    problems = []
    # Our own recorded installations can be at the top-level Steam launcher,
    # even when the real Unreal executable is in a nested Win64 directory.
    ancestor = target
    for _ in range(7):
        marker = ancestor / OWN_RECORD
        if marker.exists() or marker.is_symlink():
            problems.append(f"Existing AMDNR installation record: {marker}")
        backup = ancestor / "AMDNR_backup"
        if backup.exists() or backup.is_symlink():
            problems.append(f"Existing launcher backup: {backup}")
        if ancestor.name.lower() == "common" or ancestor == ancestor.parent:
            break
        ancestor = ancestor.parent
    wrapper_dir = target / "amdnr-linux"
    backup_dir = target / ".amdnr-linux-backup"
    only_logs = (wrapper_dir.is_dir() and not wrapper_dir.is_symlink() and all(
        item.is_file() and not item.is_symlink() and re.fullmatch(r"launch\.log(?:\.[0-9]+)?", item.name)
        for item in wrapper_dir.iterdir()))
    if ((wrapper_dir.exists() or wrapper_dir.is_symlink()) and not only_logs
            or backup_dir.exists() or backup_dir.is_symlink()):
        problems.append("An existing community bridge installation or backup is present.")
    # Existing ReShade is especially relevant to Subnautica 2. Do not mix hooks.
    for item in ("ReShade.ini", "ReShade.log", "ReShadePreset.ini", "dxgi.dll",
                 "winmm.dll", "version.dll", "dbghelp.dll", "wininet.dll", "winhttp.dll",
                 "d3d12.dll", "d3d12core.dll", "OptiScaler.ini"):
        if (target / item).exists() or (target / item).is_symlink():
            problems.append(f"Existing game DLL/mod configuration: {item}")
    return problems


def status(exe: Path | None = None, runtime: str = "lmxxf",
           host: str = DEFAULT_HOST_VERSION, *, experimental_hip7: bool = False,
           proton: Path | None = None, appid: str | None = None,
           model: Path | None = None) -> dict:
    from neuralhub_game import game_upscaler_warnings, inventory, prepared, runtime_warnings
    from neuralhub_transition import pending_switch

    host, runtime = validate_pair(host, runtime)
    modern = is_neuralhub(runtime)
    if modern and experimental_hip7:
        raise ValueError("NeuralHub requires its dedicated HIP7 bundle, not --bridge-experimental-hip7.")
    src = source_path()
    package = None if modern else prepared_path(runtime, host, experimental_hip7=experimental_hip7)
    archive = cache_dir() / ARCHIVE
    report = {
        "provider": "hassanm0301/AMDNR-Linux",
        "source": PROJECT,
        "version": VERSION,
        "approved_versions": sorted(SUPPORTED_RELEASES),
        "release_approval": "reviewed_sha256_pin",
        "updates_checked_online": False,
        "license": "GPL-3.0-or-later; LGPL vkd3d; upstream third-party notices",
        "archive_sha256": SHA256,
        "release_verified": archive.is_file() and not archive.is_symlink()
            and file_hash(archive) == SHA256,
        "source_ready": (src / "RELEASE-MANIFEST.json").is_file()
            and (src / "linux/setup.py").is_file(),
        "prepared": (prepared(cache_dir(), host, runtime, exe=exe, proton=proton, appid=appid, model=model)
                     if modern else package_is_ready(package, runtime, host)),
        "experimental_hip7": package is not None and experimental_hip7_receipt(package) is not None,
        "package_variant": "neuralhub" if modern else "experimental_hip7" if experimental_hip7 else "reviewed",
        "prepared_package": str(package) if package else None,
        "runtime_strategy": daniel_strategy.installation_strategy(runtime).kind,
        "rendering_verified": False,
        "configuration_warnings": runtime_warnings(runtime) if modern else [],
        "selected_runtime": runtime,
        "runtime_choices": compatible_runtimes(host),
        "host_version": host,
        "default_host_version": DEFAULT_HOST_VERSION,
        "host_catalog": hosts_catalog()["hosts"],
        "lmxxf_version": LMXXF_VERSION,
        "legacy_prepared": (cache_dir() / "package/amdnr-linux/run.sh").is_file(),
        "required_proton": "Wine 11-based Proton (tested GE-Proton11-9)",
        "tested_gpu": "RX 9070 XT; other GPUs not validated",
        "steam_options_unchanged": True,
    }
    if exe is not None:
        if modern:
            try:
                import neuralhub_steam
                from neuralhub_provision import status as provision_status
                ctx = neuralhub_steam.resolve(exe, proton=proton, appid=appid)
                report["configuration_warnings"].extend(game_upscaler_warnings(ctx.prefix, ctx.appid))
                report["vendor_provision"] = provision_status(cache_dir(), ctx, host, runtime, model=model)
            except (OSError, ValueError, RuntimeError) as error:
                report["vendor_provision"] = {"phase": "unavailable", "error": str(error)}
        from bridge_migration import pending_snapshot
        pending = pending_snapshot(exe)
        report["migration_pending"] = pending is not None
        report["migration_snapshot"] = str(pending) if pending else None
        report["recovery_pending"] = pending_switch(exe) is not None
        report["exe"] = str(exe)
        managed = inventory(exe)
        if managed is not None:
            report["recovery_pending"] |= managed["recovery_pending"]
            report.update({k: v for k, v in managed.items() if k != "recovery_pending"})
            report.update(community_installed=True, proxy_choices=(managed["installed_proxy"],),
                          rollback_prepared=None, conflicts=["Managed NeuralHub is already installed."],
                          can_install=False)
            return report
        report["community_installed"] = (exe.parent / "amdnr-linux/run.sh").is_file()
        report["installed_proxy"] = installed_proxy(exe) if report["community_installed"] else None
        report["proxy_choices"] = BRIDGE_PROXIES
        report["installed_runtime"] = None
        report["installed_host_version"] = None
        installed_source = exe.parent / "amdnr-linux/SOURCE.txt"
        if report["community_installed"] and installed_source.is_file() and not installed_source.is_symlink():
            try:
                description = installed_source.read_text(encoding="utf-8")
                found = re.search(r"^Host/runtime: AMDNR ([^,\\s]+),", description, re.MULTILINE)
                if found and found.group(1) in HOST_SPECS and (
                        f"Archive SHA-256: {HOST_SPECS[found.group(1)]['sha256']}" in description):
                    report["installed_host_version"] = found.group(1)
            except (OSError, UnicodeError):
                pass
        components = exe.parent / "amdnr-linux/components.json"
        if report["community_installed"] and components.is_file() and not components.is_symlink():
            try:
                config = json.loads(components.read_text(encoding="utf-8"))
                neural = config.get("neural_runtime")
                if neural == "lmxxf":
                    report["installed_runtime"] = "lmxxf"
                elif neural == "daniel" and isinstance(config.get("daniel"), dict):
                    version = config["daniel"].get("version")
                    if version in DANIEL_VERSIONS:
                        report["installed_runtime"] = version
            except (OSError, ValueError, UnicodeError):
                pass
        installed_host = report["installed_host_version"]
        installed_runtime = report["installed_runtime"]
        report["rollback_prepared"] = bool(
            installed_host in HOST_SPECS and
            installed_runtime in compatible_runtimes(installed_host) and
            package_is_ready(prepared_path(installed_runtime, installed_host),
                             installed_runtime, installed_host))
        if not exe.is_file():
            report["conflicts"] = ["Selected Windows executable is missing."]
        else:
            report["conflicts"] = game_conflicts(exe)
        report["can_install"] = report["prepared"] and not report["conflicts"]
    return report


def safe_extract(archive: Path, destination: Path) -> Path:
    """Whitelist regular entries beneath the single expected source root."""
    if destination.exists():
        raise ValueError("Source destination already exists. Refusing to overwrite it.")
    entries = []
    total = 0
    with tarfile.open(archive, "r:gz") as opened:
        for member in opened:
            name = PurePosixPath(member.name)
            if (name.is_absolute() or ".." in name.parts or
                    not name.parts or name.parts[0] != SOURCE_ROOT or
                    not (member.isfile() or member.isdir())):
                raise ValueError(f"Unsafe or unsupported archive entry: {member.name}")
            if member.isfile():
                total += member.size
                if total > MAX_UNPACKED_BYTES or member.size < 0:
                    raise ValueError("Community release expands beyond safe size limit.")
            entries.append(member)
        if not any(member.name == SOURCE_ROOT + "/RELEASE-MANIFEST.json"
                   for member in entries):
            raise ValueError("Expected community release manifest is missing.")
        destination.mkdir(parents=True)
        for member in entries:
            target = destination.joinpath(*PurePosixPath(member.name).parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with opened.extractfile(member) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)
                # The release's CLI may include executable shell scripts.
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
    return destination / SOURCE_ROOT


def fetch_verified() -> Path:
    destination = cache_dir()
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / ARCHIVE
    if archive.is_file() and not archive.is_symlink() and file_hash(archive) == SHA256:
        return archive
    if archive.exists() or archive.is_symlink():
        raise ValueError("Cached community release failed SHA-256; inspect/remove it manually.")
    handle, tmp = tempfile.mkstemp(prefix=".download-", dir=destination)
    try:
        with os.fdopen(handle, "wb") as file, urllib.request.urlopen(URL, timeout=40) as response:
            if response.geturl().split("/")[0] not in ("https:",):
                raise ValueError("Unexpected insecure download redirect.")
            size = 0
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                size += len(block)
                if size > MAX_ARCHIVE_BYTES:
                    raise ValueError("Community release download exceeds size limit.")
                file.write(block)
        if file_hash(Path(tmp)) != SHA256:
            raise ValueError("Pinned community release SHA-256 mismatch.")
        os.replace(tmp, archive)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return archive


# Versioned compatibility fix for the exact v0.3.7 release. Both the
# downloaded Debian archive and this source release are checksum-verified.
# Only this precise dependency entry is changed, and only in the private cache.
UPSTREAM_LIBELF_PIN = (
    'e/elfutils/libelf1_0.186-1ubuntu0.1_amd64.deb", '
    '"2cc781614b045b450a1e073ee3b0902f393ee58ede1d2ea4526ad805fcccf538"'
)
REVIEWED_LIBELF_PIN = (
    'e/elfutils/libelf1_0.188-1~bpo22.04.1_amd64.deb", '
    '"280b71b2f310fa637e325a4923db4c634964994de1a75f5e5770ef6247179c55"'
)


def apply_reviewed_libelf_pin(src: Path) -> bool:
    """Patch one old upstream dependency tuple, never relax SHA-256 checking.

    Returns True when an update was applied and False if already updated.
    Rejects unknown upstream script layouts instead of guessing at a patch.
    """
    if VERSION != "0.3.7":
        raise ValueError("libelf compatibility patch is only reviewed for linux-v0.3.7")
    script = src / "linux/fetch-rocm.py"
    if not script.is_file() or script.is_symlink():
        raise ValueError("Expected regular upstream linux/fetch-rocm.py is missing.")
    content = script.read_text(encoding="utf-8")
    if content.count(REVIEWED_LIBELF_PIN) == 1 and UPSTREAM_LIBELF_PIN not in content:
        return False
    if content.count(UPSTREAM_LIBELF_PIN) != 1 or REVIEWED_LIBELF_PIN in content:
        raise ValueError("Unrecognized upstream libelf pin; refusing to alter source.")
    revised = content.replace(UPSTREAM_LIBELF_PIN, REVIEWED_LIBELF_PIN, 1)
    # This script lives only under the verified release's private extraction.
    script.write_text(revised, encoding="utf-8")
    return True


# Upstream v0.3.7 stages only older hosts. This narrowly updates its
# verified, private source copy; no upstream archive, game or system file is
# changed. Any unexpected upstream layout is rejected.
UPSTREAM_DEFAULT_HOST = 'RELEASE_VERSION = "0.3.5.6"'
UPDATED_DEFAULT_HOST = f'RELEASE_VERSION = "{HOST_VERSION}"'
UPSTREAM_HOST_ENTRY = '    "a11143327ede14ff4d7fe50ea0ce9d148320aeec4cd163f11c8c9973c944a97d": "0.3.5.8R2",'
UPDATED_HOST_ENTRY = f'    "{HOST_SHA256}": "{HOST_VERSION}",'
UPSTREAM_LMXXF_ENTRY = 'LMXXF_ARCHIVES = {'
UPDATED_LMXXF_ENTRY = (
    'LMXXF_ARCHIVES = {\n'
    f'    "{HOST_VERSION}": runtimes.Download(\n'
    f'        "{LMXXF_ARCHIVE}", "{LMXXF_VERSION}",\n'
    f'        "{HOST_RELEASE_URL}/{LMXXF_ARCHIVE}",\n'
    f'        "{LMXXF_SHA256}", {LMXXF_SIZE}),'
)


def apply_current_amdnr_pin(src: Path, host: str = DEFAULT_HOST_VERSION) -> bool:
    """Configure a reviewed AMDNR host in the private, verified bridge source.

    Older hosts are already SHA-256 pinned by upstream. Our newest host adds a
    reviewed digest and separate lmxxf tuple. The upstream setup default is
    changed only between known versions, never arbitrary user input.
    """
    host = validate_host(host)
    if VERSION != "0.3.7":
        raise ValueError("Host compatibility patches are reviewed for bridge v0.3.7 only.")
    manager = src / "linux/manage.py"
    setup = src / "linux/setup.py"
    for path in (manager, setup):
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Missing regular verified upstream script: {path.name}")
    original_manager = manager.read_text(encoding="utf-8")
    original_setup = setup.read_text(encoding="utf-8")
    if original_manager.count(UPSTREAM_HOST_ENTRY) != 1 or original_manager.count(UPSTREAM_LMXXF_ENTRY) != 1:
        raise ValueError("Unexpected upstream host-staging interface; refusing current AMDNR override.")
    amended_manager = original_manager
    if host in ("0.3.5.8.28", HOST_VERSION) or HOST_SPECS[host].get("status") == "upstream_discovered":
        digest = HOST_SPECS[host]["sha256"]
        host_entry = f'    "{digest}": "{host}",'
        lmxxf_version, lmxxf_digest = HOST_SPECS[host]["lmxxf"]
        lmxxf_name = f"AMDNR-lmxxf-{lmxxf_version}.zip"
        lmxxf_entry = (
            'LMXXF_ARCHIVES = {\n'
            f'    "{host}": runtimes.Download(\n'
            f'        "{lmxxf_name}", "{lmxxf_version}",\n'
            f'        "https://github.com/3zwr1/AMD-NR---OptiScaler/releases/download/Alpha{host}/{lmxxf_name}",\n'
            f'        "{lmxxf_digest}", {HOST_SPECS[host].get("lmxxf_size", LMXXF_SIZE)}),')
        if host_entry not in amended_manager:
            amended_manager = amended_manager.replace(
                UPSTREAM_HOST_ENTRY, UPSTREAM_HOST_ENTRY + "\n" + host_entry, 1)
        if f'    "{host}": runtimes.Download(' not in amended_manager:
            amended_manager = amended_manager.replace(
                UPSTREAM_LMXXF_ENTRY, lmxxf_entry, 1)
    # Verify older profiles are actually supported by the upstream source,
    # even if the Python registry was altered independently.
    elif f'"{HOST_SPECS[host]["sha256"]}": "{host}"' not in amended_manager:
        raise ValueError("Selected version is not in the reviewed upstream host registry.")
    match = re.search(r'^RELEASE_VERSION = "([^"]+)"', original_setup, re.MULTILINE)
    if not match or match.group(1) not in HOST_SPECS:
        raise ValueError("Unexpected upstream setup release default; refusing modification.")
    revised_setup = original_setup[:match.start()] + f'RELEASE_VERSION = "{host}"' + original_setup[match.end():]
    if amended_manager == original_manager and revised_setup == original_setup:
        return False
    # Change only privately extracted, pinned scripts. Preparation itself
    # verifies SHA-256 and the host's runtime pass digests.
    manager.write_text(amended_manager, encoding="utf-8")
    setup.write_text(revised_setup, encoding="utf-8")
    return True


# NeuralHub's HIP compute path requires these eight additional public HIP 7
# entrypoints. The reviewed upstream generator already creates a typed Windows
# export, a Wine unix-call descriptor, and a native dlsym forward for every API
# entry. Extend that generator in our private extracted v0.3.7 copy only.
# This is not a D3D12 amdxc64.dll emulation or proof that NeuralHub can render.
NEURALHUB_HIP_EXPORTS = (
    ('hipCreateTextureObject', 'hipTextureObject_t *object, const hipResourceDesc *resource, '
     'const hipTextureDesc *texture, const struct hipResourceViewDesc *view', 'ptr ptr ptr ptr'),
    ('hipDestroyTextureObject', 'hipTextureObject_t object', 'int64'),
    ('hipMallocPitch', 'void **pointer, size_t *pitch, size_t width, size_t height',
     'ptr ptr int64 int64'),
    ('hipMemcpy2D', 'void *dst, size_t dpitch, const void *src, size_t spitch, '
     'size_t width, size_t height, hipMemcpyKind kind', 'ptr int64 ptr int64 int64 int64 long'),
    ('hipMemset2D', 'void *dst, size_t pitch, int value, size_t width, size_t height',
     'ptr int64 long int64 int64'),
    ('hipMemset2DAsync', 'void *dst, size_t pitch, int value, size_t width, '
     'size_t height, hipStream_t stream', 'ptr int64 long int64 int64 ptr'),
    ('hipMemsetD16Async', 'hipDeviceptr_t dst, unsigned short value, size_t count, '
     'hipStream_t stream', 'ptr long int64 ptr'),
    ('hipModuleOccupancyMaxActiveBlocksPerMultiprocessor',
     'int *numBlocks, hipFunction_t f, int blockSize, size_t dynSharedMemPerBlk',
     'ptr ptr long int64'),
)
# Exact v0.3.7 line: reject changed generator interfaces rather than injecting
# an unreviewed API layout into a newer HIP or Wine implementation.
_HIP_GENERATOR_ANCHOR = (
    '    ("hipMemcpy2DAsync", "void *dst, size_t dpitch, const void *src, '
    'size_t spitch, size_t width, size_t height, hipMemcpyKind kind, '
    'hipStream_t stream", "ptr int64 ptr int64 int64 int64 long ptr"),'
)
_HIP_GENERATOR_SENTINEL = '    # AMDNR launcher reviewed NeuralHub HIP 7 forwards (not D3D12 support).'


def apply_neuralhub_hip_exports(src: Path) -> bool:
    """Add the eight audited HIP call-throughs; never patch unknown bridge code.

    Forwarding directly to Linux HIP uses existing upstream typed Wine
    boundaries. The user's installed HIP runtime determines whether exports
    exist. Does not install NeuralHub or change a game/Steam/Proton prefix.
    """
    if VERSION != "0.3.7":
        raise ValueError("NeuralHub HIP forwarding reviewed only for linux-v0.3.7")
    script = src / "linux/bridge/generate.py"
    if not script.is_file() or script.is_symlink():
        raise ValueError("Verified upstream HIP generator is missing or unsafe.")
    content = script.read_text(encoding="utf-8")
    entries = [
        f'    ("{name}", "{args}", "{spec}"),'
        for name, args, spec in NEURALHUB_HIP_EXPORTS
    ]
    if _HIP_GENERATOR_SENTINEL in content:
        if content.count(_HIP_GENERATOR_SENTINEL) != 1 or any(
                content.count(entry) != 1 for entry in entries):
            raise ValueError("HIP forwarding patch is incomplete or modified.")
        return False
    if content.count(_HIP_GENERATOR_ANCHOR) != 1 or any(
            f'("{name}",' in content for name, _, _ in NEURALHUB_HIP_EXPORTS):
        raise ValueError("Unexpected HIP generator layout; refusing source patch.")
    patched = content.replace(
        _HIP_GENERATOR_ANCHOR,
        _HIP_GENERATOR_ANCHOR + "\n" + _HIP_GENERATOR_SENTINEL + "\n" +
        "\n".join(entries), 1)
    # Verify well-formed Python before replacing this executable generator.
    compile(patched, str(script), "exec")
    script.write_text(patched, encoding="utf-8")
    return True


# Native PE/Unix HIP binaries from the reviewed v0.3.7 release. Unlike a
# source-only generator patch, these are what manage.stage actually installs.
_HIP_BRIDGE_BINARIES = (
    "linux/build/x86_64-windows/amdhip64_7.dll",
    "linux/build/x86_64-unix/amdhip64_7.so",
    "linux/build/x86_64-unix/libamdnr_signal_guard.so",
)
_ALL_RELEASE_BINARIES = (
    "linux/build/d3d12.dll", "linux/build/d3d12core.dll",
    *_HIP_BRIDGE_BINARIES,
)


def rebuild_private_hip7_bridge(src: Path) -> dict:
    """Explicit experimental build of both bridge halves, with recovery.

    Upstream v0.3.7 setup verifies *precompiled* files, so only patching its
    Python generator does nothing. First verify the published five binary
    hashes, compile an isolated PE/Unix pair, and update the extracted private
    manifest for exactly the locally compiled three files. Preserve the two
    published D3D12 binaries. Never modify a game, system library or Steam.
    """
    if VERSION != "0.3.7":
        raise ValueError("HIP7 rebuild is only reviewed for linux-v0.3.7")
    root = src.resolve()
    sums = root / "BINARY-SHA256SUMS"
    build = root / "linux/build.sh"
    if not sums.is_file() or sums.is_symlink() or not build.is_file() or build.is_symlink():
        raise ValueError("Expected reviewed bridge build script or checksum manifest is missing.")
    entries = {}
    for line in sums.read_text(encoding="ascii").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  (linux/build/[^\n]+)", line)
        if not match or match.group(2) in entries:
            raise ValueError("Unexpected bridge binary checksum manifest.")
        entries[match.group(2)] = match.group(1)
    if set(entries) != set(_ALL_RELEASE_BINARIES):
        raise ValueError("Unexpected binary set; refusing experimental HIP rebuild.")
    for name, digest in entries.items():
        binary = root / name
        if not binary.is_file() or binary.is_symlink() or file_hash(binary) != digest:
            raise ValueError(f"Local bridge binary changed or failed checksum: {name}")
    # Keep scratch output next to this private source tree. In particular,
    # NeuralHub preparation must not depend on a writable legacy cache.
    with tempfile.TemporaryDirectory(prefix="amdnr-hip7-", dir=root.parent) as workspace:
        temp = Path(workspace)
        # A fresh isolated output prevents a failed build from touching the
        # reviewed prebuilt PE/Unix files or their manifest.
        # Build-time generator customization must not survive a failed build,
        # or contaminate another requested runtime. Restore it even on success;
        # only validated compiled outputs and their checksums are retained.
        generator = root / "linux/bridge/generate.py"
        if not generator.is_file() or generator.is_symlink():
            raise ValueError("Verified upstream HIP generator is missing or unsafe.")
        original_generator = generator.read_bytes()
        try:
            apply_neuralhub_hip_exports(root)
            output = temp / "build"
            env = os.environ.copy()
            env["AMDNR_BUILD_DIR"] = str(output)
            try:
                completed = subprocess.run(
                    ["bash", str(build)], cwd=root / "linux", env=env,
                    capture_output=True, text=True, timeout=1200, check=False)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise ValueError(f"HIP7 bridge toolchain/build unavailable: {error}") from error
            if completed.returncode:
                raise ValueError("HIP7 bridge build failed; reviewed binaries preserved: " +
                                 (completed.stdout + "\n" + completed.stderr)[-3000:])
            produced = {}
            for name in _HIP_BRIDGE_BINARIES:
                relative = Path(name).relative_to("linux/build")
                path = output / relative
                if not path.is_file() or path.is_symlink():
                    raise ValueError("HIP7 build did not produce: " + name)
                with path.open("rb") as stream:
                    magic = stream.read(4)
                expected = b"MZ" if name.endswith(".dll") else b"\x7fELF"
                if not magic.startswith(expected):
                    raise ValueError("HIP7 build produced invalid PE/ELF binary: " + name)
                produced[name] = file_hash(path)
            # A PE signature alone does not establish that the generated
            # HIP7 Windows bridge exposes the required ABI. Inspect the
            # actual compiled export directory before replacing any reviewed
            # binary. A missing function would otherwise fail only at runtime.
            from tools.neuralhub_pe_imports import inspect_pe, PeFormatError
            windows_dll = output / "x86_64-windows/amdhip64_7.dll"
            try:
                pe = inspect_pe(windows_dll)
            except PeFormatError as error:
                raise ValueError("HIP7 build has an invalid PE export table: " +
                                 str(error)) from error
            required_exports = {name for name, _, _ in NEURALHUB_HIP_EXPORTS}
            actual_exports = set(pe["exports"])
            missing_exports = sorted(required_exports - actual_exports)
            if pe["architecture"] != "x86_64" or missing_exports:
                raise ValueError(
                    "HIP7 Windows DLL is not x64 or is missing required exports: " +
                    ", ".join(missing_exports))
            # Keep a reversible copy of the exact old three binaries and manifest.
            backup = temp / "original"
            backup.mkdir()
            shutil.copy2(sums, backup / "BINARY-SHA256SUMS")
            for index, name in enumerate(_HIP_BRIDGE_BINARIES):
                shutil.copy2(root / name, backup / str(index))
            try:
                for name in _HIP_BRIDGE_BINARIES:
                    shutil.copy2(output / Path(name).relative_to("linux/build"), root / name)
                lines = [f"{produced.get(name, entries[name])}  {name}"
                         for name in _ALL_RELEASE_BINARIES]
                sums.write_text("\n".join(lines) + "\n", encoding="ascii")
                if any(file_hash(root / name) != (produced.get(name) or entries[name])
                       for name in _ALL_RELEASE_BINARIES):
                    raise ValueError("Post-build checksum verification failed.")
            except Exception:
                for index, name in enumerate(_HIP_BRIDGE_BINARIES):
                    shutil.copy2(backup / str(index), root / name)
                shutil.copy2(backup / "BINARY-SHA256SUMS", sums)
                raise
            return {"source": "locally_compiled_experimental", "exports": [
                        name for name, _, _ in NEURALHUB_HIP_EXPORTS],
                    "binary_sha256": produced,
                    "warning": "HIP7 exports compiled; NeuralHub D3D12 AMD driver APIs and in-game "
                               "neural rendering remain unimplemented/unverified."}
        finally:
            if generator.read_bytes() != original_generator:
                generator.write_bytes(original_generator)


def preparer_python() -> str:
    """Find an existing Python 3.12+ with zstd support, without installing packages."""
    candidates = [sys.executable, shutil.which("python3.14"), shutil.which("python3.13"),
                  shutil.which("python3.12"), "/usr/bin/python3", shutil.which("python3")]
    checked = set()
    for candidate in candidates:
        if not candidate or candidate in checked or not Path(candidate).is_file():
            continue
        checked.add(candidate)
        try:
            test = subprocess.run(
                [str(candidate), "-c",
                 "import sys; assert sys.version_info >= (3,12); "
                 "import importlib.util; "
                 "assert sys.version_info >= (3,14) or importlib.util.find_spec('zstandard') is not None"],
                capture_output=True, timeout=7, check=False)
            if test.returncode == 0:
                return str(candidate)
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise ValueError(
        "Community preparation needs Python 3.12+ with the 'zstandard' module "
        "(or Python 3.14+ with built-in compression.zstd). Install that module "
        "for your system Python and retry; no system packages are installed automatically.")


def prepare(compiler: Path, runtime: str = "lmxxf",
            host: str = DEFAULT_HOST_VERSION, *,
            experimental_hip7: bool = False) -> dict:
    host, runtime = validate_pair(host, runtime)
    interpreter = preparer_python()
    from bridge_discovery import compiler_is_candidate
    if not compiler_is_candidate(compiler):
        raise ValueError("The chosen d3dcompiler_47.dll is not a regular x64 PE file. "
                         "Choose a native x64 compiler from software you own.")
    output_package = prepared_path(runtime, host, experimental_hip7=experimental_hip7)
    if output_package.exists() or output_package.is_symlink():
        raise ValueError("Selected bridge package already exists. Review this variant instead of overwriting.")
    archive = fetch_verified()
    src = source_path()
    if not src.exists():
        safe_extract(archive, src.parent)
    if not (src / "linux/setup.py").is_file() or not (src / "RELEASE-MANIFEST.json").is_file():
        raise ValueError("Downloaded release does not have the expected source layout.")
    manifest = json.loads((src / "RELEASE-MANIFEST.json").read_text())
    if manifest.get("release") != "linux-v" + VERSION:
        raise ValueError("Community release manifest identifies a different release.")
    # The verified upstream release has an unavailable libelf1 0.186 pin.
    # Fetch a replacement under a reviewed SHA-256 pin, then update the exact
    # matching upstream fetch-rocm tuple in the private extracted source.
    # Other upstream dependencies and integrity checking remain unchanged.
    from bridge_deps import reuse_or_fetch_pinned_ubuntu_packages
    dependency_actions = reuse_or_fetch_pinned_ubuntu_packages(cache_dir() / "upstream-cache")
    if apply_reviewed_libelf_pin(src):
        dependency_actions.append("Applied reviewed libelf1 0.188 pin to private upstream fetch script")
    if apply_current_amdnr_pin(src, host):
        dependency_actions.append(f"Configured reviewed AMDNR {host} host profile")
    # Build experimental HIP7 in an isolated copy. The normal trusted release
    # source and its prebuilt checksum manifest must remain unchanged.
    with tempfile.TemporaryDirectory(prefix="amdnr-stage-", dir=cache_dir()) as work:
        staging_source = src
        if experimental_hip7:
            staging_source = Path(work) / SOURCE_ROOT
            shutil.copytree(src, staging_source, symlinks=False)
            rebuilt = rebuild_private_hip7_bridge(staging_source)
            dependency_actions.append(
                "Locally compiled experimental HIP7 PE/Unix bridge; "
                "NeuralHub D3D12 interop remains unavailable")
        command = [interpreter, str(staging_source / "linux/setup.py"), "prepare",
                   "--compiler", str(compiler.resolve()),
                   "--output", str(output_package),
                   "--cache", str(cache_dir() / "upstream-cache")]
        if runtime != "lmxxf":
            command.extend(["--daniel-runtime", runtime])
        # Running reviewed third-party GPL setup requires explicit Prepare.
        finished = subprocess.run(command, cwd=staging_source, text=True,
                                  capture_output=True, timeout=2400, check=False)
    if finished.returncode:
        raise ValueError("Community setup failed (exit %d): %s" %
                         (finished.returncode, (finished.stdout + "\n" + finished.stderr)[-5000:]))
    if not package_is_ready(output_package, runtime, host):
        raise ValueError("Community setup did not stage the requested AMDNR host/runtime package.")
    if experimental_hip7:
        package = output_package
        receipt_path = package / "amdnr-linux/EXPERIMENTAL-HIP7.json"
        receipt = {"schema": 1, "kind": "locally_compiled_hip7",
                   "binary_sha256": rebuilt["binary_sha256"],
                   "warning": "Additional HIP entrypoints only; NeuralHub rendering not verified"}
        receipt_path.write_text(json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8")
        if experimental_hip7_receipt(package) is None:
            receipt_path.unlink(missing_ok=True)
            raise ValueError("Experimental PE/Unix bridge was not staged with its rebuilt SHA-256 files.")
    return {"prepared": True, "package": str(output_package), "host_version": host,
            "selected_runtime": runtime,
            "provider": PROJECT, "dependency_actions": dependency_actions,
            "experimental_hip7": experimental_hip7,
            "output": finished.stdout[-1500:]}


def _install_legacy(exe: Path, approved: bool, runtime: str = "lmxxf", *,
            replace_existing: bool = False, host: str = DEFAULT_HOST_VERSION,
            experimental_hip7: bool = False, proxy: str = "auto") -> dict:
    proxy = validate_proxy(proxy)
    host, runtime = validate_pair(host, runtime)
    if not approved:
        raise ValueError("Bridge installation requires explicit user approval.")
    folder = _game_directory(exe)
    package = prepared_path(runtime, host, experimental_hip7=experimental_hip7)
    report = status(exe, runtime, host, experimental_hip7=experimental_hip7)
    if experimental_hip7 and experimental_hip7_receipt(package) is None:
        raise ValueError("Experimental HIP7 bridge package has no verified local build receipt.")
    if not report["prepared"]:
        raise ValueError("Prepare the checksum-verified community package first.")
    if report.get("community_installed"):
        raise ValueError("An existing community bridge is installed. Restore it using its managed "
                         "uninstaller before installing a different runtime.")
    from bridge_migration import pending_snapshot
    pending = pending_snapshot(exe)
    if pending is not None:
        raise ValueError(f"Unfinished migration at {pending}; recover it before installation.")
    if report["conflicts"] and not replace_existing:
        raise ValueError("Existing game hooks require explicit backup-and-replace approval:\n" +
                         "\n".join(report["conflicts"]))
    manager = source_path() / "linux/manage.py"
    if not manager.is_file():
        raise ValueError("Verified community management tool is missing.")
    # Recheck just before writing; deliberate replacement is a separate action.
    if game_conflicts(exe) and not replace_existing:
        raise ValueError("Files changed since preview. Reopen compatibility checks.")
    snapshot = None
    if replace_existing:
        from launcher_maintenance import _ensure_not_running
        _ensure_not_running(exe)
        from bridge_migration import snapshot_existing
        snapshot = snapshot_existing(exe).get("snapshot")
    command = [sys.executable, str(manager), "install", str(package),
               str(folder), "--exe", str(exe.resolve()), "--proxy", proxy]
    try:
        finished = subprocess.run(command, cwd=source_path(), text=True,
                                  capture_output=True, timeout=300, check=False)
        if finished.returncode:
            raise ValueError("Community manager refused installation:\n" +
                             (finished.stdout + "\n" + finished.stderr)[-4000:])
    except Exception as error:
        if snapshot is not None:
            from bridge_migration import restore_snapshot
            restored = restore_snapshot(Path(snapshot))
            if restored["blocked"]:
                raise ValueError(
                    f"Installation failed; original files retained in {snapshot}. "
                    "Bridge files occupy some original paths. Review managed uninstall "
                    "and recover the migration before retrying. " +
                    "; ".join(restored["blocked"])) from error
        raise
    if snapshot is not None:
        from bridge_migration import mark_installed
        mark_installed(Path(snapshot))
    wrapper = folder / "amdnr-linux/run.sh"
    return {"installed": True, "installed_proxy": installed_proxy(exe), "exe": str(exe), "manager": PROJECT, "host_version": host,
            "selected_runtime": runtime,
            "experimental_hip7": experimental_hip7,
            "migration_snapshot": snapshot,
            "launch_option_preview": f'"{wrapper}" %command%',
            "steam_modified": False,
            "warning": "Copy launch option manually. On first game launch the wrapper "
                       "will modify the existing Proton prefix with journaled HIP/compiler files. "
                       "Preserve the community installation folder and backups.",
            "output": finished.stdout[-1600:]}


def _switch_legacy(exe: Path, approved: bool, runtime: str,
                   host: str = DEFAULT_HOST_VERSION) -> dict:
    """Switch an installed bridge to a staged, pinned AMDNR host with rollback.

    The new package and the exact installed host/runtime recovery package are
    verified *before* touching any game files. Upstream's recorded manager
    restores the original hooks, then installs the selected package. If the
    second step fails, the previous staged package is reinstalled. Previously
    migrated game files remain in their on-disk recovery snapshot.
    """
    host, runtime = validate_pair(host, runtime)
    if not approved:
        raise ValueError("AMDNR version changes require explicit installation approval.")
    folder = _game_directory(exe)
    report = status(exe, runtime, host)
    if not report["community_installed"] or report.get("migration_pending"):
        raise ValueError("A healthy, managed installed Linux bridge is needed for an update.")
    old_host = report.get("installed_host_version")
    old_runtime = report.get("installed_runtime")
    if old_host not in HOST_SPECS or old_runtime not in compatible_runtimes(old_host):
        raise ValueError("Installed bridge version/runtime could not be verified. "
                         "Use the managed recovery tools rather than replacing unknown files.")
    if (old_host, old_runtime) == (host, runtime):
        return {"updated": False, "reason": "The selected host and runtime are already installed.",
                "host_version": host, "selected_runtime": runtime}
    current = prepared_path(old_runtime, old_host)
    requested = prepared_path(runtime, host)
    if not package_is_ready(requested, runtime, host):
        raise ValueError("Prepare the chosen AMDNR version before starting the update.")
    if not package_is_ready(current, old_runtime, old_host):
        raise ValueError("Rollback requires the original verified staging package for AMDNR " +
                         old_host + " / " + old_runtime + ". Restore it before updating.")
    record = folder / OWN_RECORD
    if not record.is_file() or record.is_symlink() or record.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("Missing or unsafe managed bridge installation record.")
    data = json.loads(record.read_text(encoding="utf-8"))
    if data.get("version") != 1 or not isinstance(data.get("launcher"), dict):
        raise ValueError("Bridge installation record cannot be verified for an update.")
    old_proxy = installed_proxy(exe)
    if old_proxy is None:
        raise ValueError("Cannot verify installed proxy; recover the managed installation before updating.")
    manager = source_path() / "linux/manage.py"
    if not manager.is_file() or manager.is_symlink():
        raise ValueError("Reviewed bridge manager is missing.")
    from launcher_maintenance import _ensure_not_running
    _ensure_not_running(exe)
    # Prevent an updated host from silently clobbering independently tracked
    # add-on files. Their checkboxes and managed backup records remain valid.
    from amdnr_launcher import _component_records
    owned = set()
    for entry in _component_records(exe).values():
        if isinstance(entry, dict):
            owned.update(entry.get("files", {}))
            owned.update(entry.get("replaced", {}))
    if owned:
        previous_owned = data.get("installed", [])
        if not isinstance(previous_owned, list) or not all(
                isinstance(name, str) for name in previous_owned):
            raise ValueError("Malformed bridge-owned file list; refusing version update.")
        overlap = owned.intersection(previous_owned)
        for candidate in requested.rglob("*"):
            if candidate.is_file():
                relative = candidate.relative_to(requested).as_posix()
                if relative == "winmm.dll":
                    relative = data["launcher"].get("proxy_name", "winmm.dll")
                if relative in owned:
                    overlap.add(relative)
        if overlap:
            raise ValueError("The chosen AMDNR host overlaps tracked add-on files: " +
                             ", ".join(sorted(overlap)[:12]) +
                             ". Uncheck/remove those add-ons first to retain their backups.")
    # Keep a recovery copy of changed managed bridge bytes even though the
    # upstream manager is explicitly asked to restore with --force.
    from bridge_force_remove import preserve_changed_bridge_files
    preserved = preserve_changed_bridge_files(folder, data)
    remove_command = [sys.executable, str(manager), "uninstall", str(folder), "--force"]
    remove_result = subprocess.run(remove_command, cwd=source_path(), text=True,
                                   capture_output=True, timeout=300)
    if remove_result.returncode:
        raise ValueError("AMDNR update stopped before installation: the old bridge could not "
                         "be restored. Recovery bytes: " + str(preserved.get("snapshot")) +
                         "\n" + (remove_result.stdout + remove_result.stderr)[-2500:])
    def stage_install(package: Path):
        return subprocess.run(
            [sys.executable, str(manager), "install", str(package), str(folder),
             "--exe", str(exe.resolve()), "--proxy", old_proxy],
            cwd=source_path(), text=True, capture_output=True, timeout=300)
    try:
        finished = stage_install(requested)
        if finished.returncode:
            raise ValueError((finished.stdout + "\n" + finished.stderr)[-3000:])
    except Exception as error:
        # Never leave this without attempting recovery. On failure, include
        # both failures and point to retained staged packages and backups.
        try:
            rollback = stage_install(current)
        except Exception as rollback_error:
            raise ValueError("AMDNR update failed; rollback also raised an error. "
                             f"Old verified package: {current}; changed-file snapshot: "
                             f"{preserved.get('snapshot')}. Cause: {error}; "
                             f"rollback: {rollback_error}") from error
        if rollback.returncode:
            raise ValueError("AMDNR update failed; previous version could not be reinstalled. "
                             f"Old verified package: {current}; recovery snapshot: "
                             f"{preserved.get('snapshot')}. Install error: {error}; "
                             "rollback error: " + rollback.stderr[-1500:]) from error
        raise ValueError(f"AMDNR update failed; previous AMDNR {old_host} / {old_runtime} "
                         "was restored automatically. New install error: " + str(error)) from error
    return {"updated": True, "old_host_version": old_host, "host_version": host,
            "old_runtime": old_runtime, "selected_runtime": runtime,
            "previous_package": str(current), "new_package": str(requested),
            "preserved_modified": preserved, "steam_modified": False,
            "note": "The current Steam launch option remains unchanged; only the managed "
                    "AMDNR host/runtime was replaced. Proton compatibility is not guaranteed."}


def switch_proxy(exe: Path, approved: bool, proxy: str) -> dict:
    from neuralhub_game import active
    from neuralhub_transition import require_idle
    require_idle(exe)
    if active(exe):
        raise ValueError("NeuralHub uses its verified version.dll host proxy; it is not switchable.")
    proxy = validate_proxy(proxy)
    if proxy == "auto":
        raise ValueError("Choose a specific proxy for an installed game.")
    if not approved:
        raise ValueError("Proxy changes require explicit approval.")
    folder = _game_directory(exe)
    from bridge_migration import pending_snapshot
    from launcher_maintenance import _ensure_not_running
    if pending_snapshot(exe) is not None:
        raise ValueError("Recover the interrupted migration before changing the proxy.")
    _ensure_not_running(exe)
    old = installed_proxy(exe)
    if old is None:
        raise ValueError("Cannot verify the current managed proxy.")
    if old == proxy:
        return {"updated": False, "installed_proxy": old, "steam_modified": False}
    manager = source_path() / "linux/manage.py"
    if not manager.is_file() or manager.is_symlink():
        raise ValueError("Reviewed bridge manager is missing.")
    from amdnr_launcher import _component_records
    for entry in _component_records(exe).values():
        if isinstance(entry, dict):
            owned = set(entry.get("files", {})) | set(entry.get("replaced", {}))
            if any(name.casefold() in (old, proxy, "amdnr-linux/proxy.json") for name in owned):
                raise ValueError("The proxy or its configuration overlaps a separately managed component.")
    # Use the pinned controller under its normal global operation lock. The
    # manage.py CLI rejects pending operations before the controller can recover.
    # This adapter intentionally never changes Steam launch settings.
    script = """
import fcntl
import json
import os
from pathlib import Path
import sys
from native_launcher.controller import Controller
from native_launcher.steam import SteamGame

root, directory, executable, proxy, launcher_path = sys.argv[1:]
folder = Path(directory).resolve()
controller = Controller(Path(root))
game = SteamGame("", folder.name, folder, Path(), folder, folder)
# The upstream scanner treats every process with a game .exe argument as
# Wine, including our Python CLI parent. Exclude only that verified parent.
parent = os.getppid()
proc = Path("/proc") / str(parent)
try:
    args = (proc / "cmdline").read_bytes().split(b"\\0")
    is_launcher = (
        (proc / "exe").resolve(strict=True) == Path(sys.executable).resolve(strict=True)
        and len(args) > 2
        and Path(os.fsdecode(args[1])).resolve() == Path(launcher_path).resolve()
        and b"--bridge-switch-proxy" in args[2:]
        and b"--approve-bridge-install" in args[2:]
    )
except (OSError, ValueError):
    is_launcher = False
if is_launcher:
    original_running = controller.backend._running
    def running_without_launcher(game_dir, *args, **kwargs):
        return [pid for pid in original_running(game_dir, *args, **kwargs) if pid != parent]
    controller.backend._running = running_without_launcher
controller.data_dir.mkdir(parents=True, exist_ok=True)
with (controller.data_dir / "operation.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if controller.pending_operation(game):
        marker = controller.operation_path(game)
        if marker.is_symlink() or marker.stat().st_size > 65536:
            raise ValueError("Unsafe interrupted-operation marker.")
        operation = json.loads(marker.read_text())
        if operation.get("action") != "switch_proxy":
            raise ValueError("A non-proxy upstream operation needs recovery in the original launcher.")
        if any((controller.data_dir / "steam").glob("*/*.transaction.json")):
            raise ValueError("A pending Steam transaction needs recovery in the original launcher; no Steam files were changed.")
        controller.recover_operation(game)
    controller.backend.recover(folder)
    controller.backend.switch_proxy(folder, proxy=proxy, executable=Path(executable))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(source_path()), str(folder),
         str(exe.resolve()), proxy, str(Path(__file__).with_name("amdnr_launcher.py").resolve())],
        cwd=manager.parent, text=True, capture_output=True, timeout=300, check=False)
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        reason = detail[-1] if detail else result.stdout.strip()
        raise ValueError("Upstream proxy switch/recovery stopped: " + reason[-1500:])
    if installed_proxy(exe) != proxy:
        raise ValueError("Proxy switch completed without a matching managed receipt; inspect recovery status.")
    return {"updated": True, "installed_proxy": proxy, "steam_modified": False}


def steam_launch_preview(exe: Path, *, steam_report: dict | None = None,
                         manual_options: str | None = None) -> dict:
    """Read-only bridge launch preview using Steam's active userdata when unambiguous.

    Existing launch options are never written. Only aliases from verified v1
    records preserved in the migration snapshot may be dropped automatically.
    """
    from bridge_migration import game_root, latest_installed_snapshot
    from steam_user_launch import preview_bridge_launch
    if not exe.is_file() or exe.is_symlink():
        raise ValueError("Selected game executable is missing.")
    wrapper = exe.resolve().parent / "amdnr-linux/run.sh"
    aliases = set()
    snapshot = latest_installed_snapshot(exe)
    if snapshot is not None:
        original = snapshot / "original"
        for record in original.rglob(".amdnr-linux-install.json"):
            if record.is_symlink() or not record.is_file() or not record.resolve().is_relative_to(original.resolve()):
                continue
            if record.stat().st_size > 4 * 1024 * 1024:
                continue
            try:
                payload = json.loads(record.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeError):
                continue
            if payload.get("format") != 1 or not isinstance(payload.get("files"), list):
                continue
            alias = payload.get("alias")
            if isinstance(alias, str) and alias.casefold() in (
                    "dxgi.dll", "version.dll", "winmm.dll", "winhttp.dll",
                    "wininet.dll", "dbghelp.dll", "d3d12.dll"):
                aliases.add(alias)
    if steam_report is None:
        steam_report = {"status": "unavailable", "existing": None}
    steam_status = steam_report.get("status", "unavailable")
    current = manual_options if manual_options is not None else (
        steam_report.get("existing") if steam_status in ("found", "empty") else None)
    if current is not None and not isinstance(current, str):
        raise ValueError("Unexpected launch options type.")
    result = preview_bridge_launch(current, str(wrapper), tuple(sorted(aliases)))
    result.update({
        "steam_status": "manual" if manual_options is not None else steam_status,
        "existing": current,
        "managed_aliases": sorted(aliases),
        "wrapper": str(wrapper),
        "steam_modified": False,
        "proton_modified": False,
        "instruction": "Paste the reviewed final preview into Steam > Game Properties > General > Launch Options.",
    })
    return result


def recover_migration(exe: Path, approved: bool) -> dict:
    if not approved:
        raise ValueError("Migration recovery requires explicit user approval.")
    import neuralhub_game
    from neuralhub_transition import operation, pending_switch, recover
    from bridge_migration import recover_pending, pending_snapshot
    with operation(cache_dir(), exe):
        if journal := pending_switch(exe):
            return recover(exe, journal)
        if neuralhub_game.active(exe):
            record = neuralhub_game.state(exe)
            pending = pending_snapshot(exe)
            if record.get("phase") == "staged" and pending is None:
                raise ValueError("Use Repair or Uninstall for a completed NeuralHub installation.")
            result = neuralhub_game.restore(exe)
            if pending is not None:
                result["migration_restoration"] = recover_pending(exe)
            return {**result, "recovered": True}
        return recover_pending(exe)


def _remove_legacy(exe: Path, approved: bool, *, restore_previous: bool = True,
                   force: bool = False, keep_migration: bool = False,
                   allow_fallback: bool = True) -> dict:
    if not approved:
        raise ValueError("Community bridge removal requires explicit consent.")
    if force and restore_previous:
        raise ValueError("Force removal cannot automatically restore a previous AMDNR installation.")
    folder = _game_directory(exe)
    if not force and not (folder / "amdnr-linux/run.sh").is_file():
        raise ValueError("No community bridge wrapper; refusing removal.")
    record = folder / OWN_RECORD
    if not record.is_file() or record.is_symlink():
        raise ValueError("No trusted community installation record; refusing removal.")
    data = json.loads(record.read_text())
    if not isinstance(data.get("launcher"), dict):
        raise ValueError("Record is not a community-managed installation; refusing removal.")
    manager = source_path() / "linux/manage.py"
    if not manager.is_file() and not force:
        raise ValueError("Original community manager missing; cannot restore backups.")
    if force:
        from launcher_maintenance import _ensure_not_running
        _ensure_not_running(exe)
        from bridge_force_remove import preserve_changed_bridge_files
        preserved_bridge = preserve_changed_bridge_files(folder, data)
    else:
        preserved_bridge = None
    command = [sys.executable, str(manager), "uninstall", str(folder)]
    if force:
        command.append("--force")  # reviewed v0.3.7 manager's explicit force mode
    if manager.is_file():
        finished = subprocess.run(command,
                                  cwd=source_path(), text=True, capture_output=True, timeout=300)
    else:
        finished = subprocess.CompletedProcess(
            command, 1, "", "Verified upstream manager is not available.")
    fallback = None
    if finished.returncode:
        if not force or not allow_fallback:
            raise ValueError("Uninstall stopped; inspect changed files before retrying: " +
                             (finished.stdout + "\n" + finished.stderr)[-4000:])
        from bridge_force_remove import quarantine_recorded_bridge
        fallback = quarantine_recorded_bridge(folder, data)
    migration = None
    from bridge_migration import (latest_installed_snapshot, restore_snapshot,
                                  retain_after_full_uninstall)
    if force and not restore_previous and not keep_migration:
        from bridge_migration import retain_all_for_force_remove
        migration = retain_all_for_force_remove(exe)
        old_snapshot = None
    elif keep_migration:
        # Runtime switches do not restore historical hooks. Preserve ambiguous
        # old migration histories without selecting an arbitrary original.
        from bridge_migration import retain_ambiguous_history
        retain_ambiguous_history(exe)
        old_snapshot = None
    else:
        old_snapshot = latest_installed_snapshot(exe)
    if old_snapshot is not None:
        migration = (restore_snapshot(old_snapshot) if restore_previous
                     else retain_after_full_uninstall(old_snapshot))
        if restore_previous and migration["blocked"]:
            raise ValueError("Bridge uninstalled, but some original files could not be restored. "
                             f"Recovery snapshot: {old_snapshot}; blocked: " +
                             ", ".join(migration["blocked"]))
    return {"removed": True, "migration_restoration": migration, "steam_modified": False,
            "preserved_bridge": preserved_bridge, "forced": force,
            "fallback": fallback, "prefix_recovery_required": bool(fallback),
            "previous_install_restored": restore_previous,
            "warning": ("Remove the bridge wrapper from Steam launch options manually. " +
                        ("Upstream force removal failed; owned files were quarantined, but Proton "
                         "prefix recovery requires manual review." if fallback else "")),
            "output": finished.stdout[-1000:]}



def prepare_neuralhub(exe: Path, approved: bool, runtime: str, host: str, *,
                      proton=None, appid=None, model=None, compiler=None, native_hip=None) -> dict:
    import neuralhub_game
    import neuralhub_steam
    host, runtime = validate_pair(host, runtime)
    if not is_neuralhub(runtime):
        raise ValueError("Select a Daniel release above 0.6.0 for NeuralHub preparation.")
    if not approved:
        raise ValueError("NeuralHub preparation requires explicit approval.")
    ctx = neuralhub_steam.resolve(exe, proton=proton, appid=appid)
    from neuralhub_provision import provision
    from neuralhub_transition import operation, require_idle
    with operation(cache_dir(), exe):
        require_idle(exe)
        result = provision(cache_dir(), ctx, host, runtime, model=model, compiler=compiler,
                           native_hip=native_hip, approved=approved)
    return {**result, "host_version": host, "selected_runtime": runtime,
            "steam_modified": False, "rendering_verified": False}


def validate_neuralhub_gpu(exe: Path, approved: bool, runtime: str, host: str, *,
                           proton=None, appid=None, model=None) -> dict:
    import neuralhub_steam
    from neuralhub_provision import gpu_smoke
    from neuralhub_transition import operation, require_idle
    host, runtime = validate_pair(host, runtime)
    if not is_neuralhub(runtime):
        raise ValueError("Select a NeuralHub runtime before testing HIP.")
    ctx = neuralhub_steam.resolve(exe, proton=proton, appid=appid)
    with operation(cache_dir(), exe):
        require_idle(exe)
        return gpu_smoke(cache_dir(), ctx, host, runtime, model=model, approved=approved)


def launch_neuralhub_manager(exe: Path, approved: bool, runtime: str, host: str, *,
                             proton=None, appid=None, model=None, compiler=None) -> dict:
    import neuralhub_steam
    from neuralhub_provision import launch_manager
    from neuralhub_transition import operation, require_idle
    host, runtime = validate_pair(host, runtime)
    if not is_neuralhub(runtime):
        raise ValueError("Select a Daniel release above 0.6.0.")
    ctx = neuralhub_steam.resolve(exe, proton=proton, appid=appid)
    with operation(cache_dir(), exe):
        require_idle(exe)
        result = launch_manager(cache_dir(), ctx, host, runtime, model=model, compiler=compiler, approved=approved)
    return {**result, "host_version": host, "selected_runtime": runtime,
            "steam_modified": False, "rendering_verified": False}


def install(exe: Path, approved: bool, runtime: str = "lmxxf", *,
            replace_existing: bool = False, host: str = DEFAULT_HOST_VERSION,
            experimental_hip7: bool = False, proxy: str = "auto",
            proton=None, appid=None, model=None, compiler=None) -> dict:
    import neuralhub_game
    import neuralhub_steam
    from neuralhub_transition import operation, require_idle
    from bridge_migration import pending_snapshot

    host, runtime = validate_pair(host, runtime)
    if not approved:
        raise ValueError("Bridge installation requires explicit user approval.")
    _game_directory(exe)
    with operation(cache_dir(), exe):
        require_idle(exe)
        if neuralhub_game.active(exe):
            raise ValueError("Use Repair or Change Runtime for an existing managed NeuralHub installation.")
        if not is_neuralhub(runtime):
            return _install_legacy(exe, approved, runtime, replace_existing=replace_existing,
                                   host=host, experimental_hip7=experimental_hip7, proxy=proxy)
        if experimental_hip7 or proxy not in ("auto", neuralhub_game.PROXY):
            raise ValueError("NeuralHub requires its dedicated HIP7 bundle and version.dll proxy.")
        if pending_snapshot(exe):
            raise ValueError("Recover the unfinished migration before installing NeuralHub.")
        if status(exe).get("community_installed"):
            raise ValueError("Use Change Runtime to retire the active managed bridge and restore its prefix.")
        ctx = neuralhub_steam.resolve(exe, proton=proton, appid=appid)
        assets = neuralhub_game.prepare(cache_dir(), ctx, host, runtime, model=model,
                                        compiler=compiler, approved=approved)
        if status(exe).get("community_installed"):
            raise ValueError("An active managed bridge appeared during preparation; use Change Runtime.")
        return neuralhub_game.install(ctx, host, runtime, assets)


def switch_version(exe: Path, approved: bool, runtime: str, host: str = DEFAULT_HOST_VERSION, *,
                   proton=None, appid=None, model=None, compiler=None) -> dict:
    import neuralhub_game
    from neuralhub_transition import operation, require_idle, switch
    host, runtime = validate_pair(host, runtime)
    if not approved:
        raise ValueError("AMDNR version changes require explicit installation approval.")
    _game_directory(exe)
    with operation(cache_dir(), exe):
        require_idle(exe)
        if is_neuralhub(runtime) or neuralhub_game.active(exe):
            return switch(exe, host, runtime, proton=proton, appid=appid, model=model, compiler=compiler)
        return _switch_legacy(exe, approved, runtime, host)


def remove(exe: Path, approved: bool, *, restore_previous: bool = True, force: bool = False) -> dict:
    import neuralhub_game
    from neuralhub_transition import operation, require_idle
    if not approved:
        raise ValueError("Community bridge removal requires explicit consent.")
    _game_directory(exe)
    with operation(cache_dir(), exe):
        if force:
            if restore_previous:
                raise ValueError("Force removal cannot automatically restore a previous AMDNR installation.")
            return _force_remove_all(exe)
        require_idle(exe)
        if not neuralhub_game.active(exe):
            return _remove_legacy(exe, approved, restore_previous=restore_previous, force=force)
        result = neuralhub_game.restore(exe)
        from bridge_migration import latest_installed_snapshot, restore_snapshot, retain_after_full_uninstall
        if snapshot := latest_installed_snapshot(exe):
            result["migration_restoration"] = (restore_snapshot(snapshot) if restore_previous
                                               else retain_after_full_uninstall(snapshot))
            if result["migration_restoration"].get("blocked"):
                raise ValueError(f"NeuralHub removed; previous files still need recovery at {snapshot}.")
        return result


def _force_remove_all(exe: Path) -> dict:
    """Explicit full uninstall: abandon interrupted switches, never reinstall."""
    import neuralhub_game
    from neuralhub_transition import MARKER
    from bridge_migration import retain_all_for_force_remove
    from bridge_force_remove import quarantine_neuralhub
    from launcher_maintenance import _ensure_not_running
    from tools.neuralhub09_cabinet_transaction import sync_dir
    from amdnr_launcher import _component_records, remove_component
    import uuid

    exe = exe.resolve(strict=True)
    _ensure_not_running(exe)
    root = exe.parent
    issues, components, outcomes = [], [], []
    try:
        records = _component_records(exe)
        for asset in list(records):
            try:
                remove_component(exe, asset, backup_modified=True, force=True)
                components.append(asset)
            except (OSError, ValueError, RuntimeError, KeyError) as error:
                issues.append("Component " + asset + ": " + str(error))
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        issues.append("Component registry: " + str(error))
    prefix_review = False
    fallback = None
    try:
        if neuralhub_game.active(exe):
            record = neuralhub_game.state(exe)
            try:
                outcomes.append(neuralhub_game.restore(exe, force=True))
            except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
                fallback = quarantine_neuralhub(exe, record, str(error))
                prefix_review = True
                issues.extend(fallback["issues"])
                outcomes.append({"removed": not fallback["issues"], "fallback": fallback})
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
        issues.append("NeuralHub: " + str(error))
    if (root / OWN_RECORD).exists():
        try:
            legacy = _remove_legacy(exe, True, restore_previous=False, force=True)
            outcomes.append(legacy)
            prefix_review |= bool(legacy.get("prefix_recovery_required"))
            if legacy.get("fallback"):
                fallback = legacy["fallback"]
        except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
            issues.append("Legacy bridge: " + str(error))
    migration = retain_all_for_force_remove(exe)
    issues.extend(migration["issues"])
    # Preserve the abandoned switch instead of recovering it (which would
    # reinstall AMDNR). Even a malformed regular switch journal is retained.
    switch = root / MARKER
    saved_switch = None
    if switch.exists() or switch.is_symlink():
        try:
            base = root / ".amdnr-force-removals"
            if base.is_symlink():
                raise ValueError("Redirected recovery directory")
            base.mkdir(mode=0o700, exist_ok=True)
            target = base / uuid.uuid4().hex
            target.mkdir(mode=0o700)
            if not (switch.is_file() or switch.is_symlink()):
                raise ValueError("Switch journal is not a file")
            saved_switch = str(target / MARKER)
            switch.rename(saved_switch)
            sync_dir(root)
            sync_dir(target)
        except (OSError, ValueError) as error:
            issues.append("Switch journal: " + str(error))
    legacy_preserved = next((outcome["preserved_bridge"] for outcome in outcomes
                             if "preserved_bridge" in outcome), None)
    return {"removed": not issues, "forced": True, "partial": bool(issues),
            "preserved_bridge": legacy_preserved,
            "issues": issues, "components_removed": components,
            "outcomes": outcomes, "fallback": fallback,
            "prefix_recovery_required": prefix_review, "abandoned_switch": saved_switch,
            "migration_restoration": migration, "previous_install_restored": False,
            "steam_modified": False,
            "warning": "Remove the AMDNR wrapper from Steam launch options manually."}
