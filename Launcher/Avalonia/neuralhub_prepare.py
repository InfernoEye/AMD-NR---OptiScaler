# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare private, locally verified NeuralHub Host Link inputs for deployment.

This module does not install a game, edit Steam, or assert GPU compatibility.
Only the reviewed Host Link ABI is accepted, regardless of release number.
"""
from __future__ import annotations

import configparser
import json
import os
from pathlib import Path
import sys
import zipfile

import bridge_discovery
import community_bridge as community
import neuralhub_nr_input as nr
from tools import neuralhub09_acquire as acquire
from tools import neuralhub09_expanded_transaction as expanded
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_linux_prepare as linux
from tools import neuralhub09_persistent_proton_lab as lab
from tools import neuralhub09_r30_expand as expand
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_r30_prepare as initial
from tools import neuralhub09_runtime_payload as composite
from tools.neuralhub09_cabinet_transaction import atomic_json, sync_dir

RECEIPT = "preparation.json"
PAYLOAD = "payload-v3"
LINUX_BUNDLE = "linux"
VENDOR_RELATIVE = Path("compatdata/pfx/drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub")
discover_runtime_versions = acquire.discover_runtime_versions


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(Path(path).expanduser()))


def _guard(path: Path) -> None:
    if any(item.is_symlink() for item in (path, *path.parents)):
        raise ValueError(f"Redirected NeuralHub preparation path: {path}.")


def _compiler(executable: Path | None, supplied: Path | None) -> Path:
    digest = composite.EXTRA["d3dcompiler_47.dll"]
    if supplied is not None:
        selected = _absolute(supplied)
        _guard(selected)
        return check.checked(selected.parent, selected.name, digest)
    if executable is not None:
        for item in bridge_discovery.find_compilers(executable):
            selected = _absolute(Path(item["path"]))
            try:
                _guard(selected)
                return check.checked(selected.parent, selected.name, digest)
            except (OSError, ValueError):
                continue
    raise ValueError("No checksum-matching d3dcompiler_47.dll found in the selected Steam library. "
                     "Select a locally owned copy of the reviewed compiler DLL.")


def _historical_vendor(setup_spec, runtime_version: str) -> Path | None:
    if runtime_version != initial.HOST_LINK_RUNTIME:
        return None  # The historical lab recognizes only the pinned original setup.
    root = lab.lab_location()
    if not root.exists():
        return None
    try:
        _guard(root)
        lab._safe_lab(root)
        marker = lab._read_marker(root)
        expected = root / "input" / acquire.SETUP
        if (marker.get("installer_sha256") != setup_spec[1]
                or marker.get("staged_installer") != str(expected)):
            return None
        check.checked(root, expected.relative_to(root).as_posix(), setup_spec[1], maximum=setup_spec[2])
        vendor = root / VENDOR_RELATIVE
        _guard(vendor)
        _host(vendor, runtime_version)
        return vendor
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _host(vendor: Path, runtime_version: str) -> Path:
    _guard(vendor)
    source = vendor / "runtime" / ("v" + runtime_version)
    try:
        _guard(source)
        host = check.checked(source, "neuralhub_host.dll", check.HOST)
        for name in initial.COMPANIONS:
            check.checked(source, name)
    except (ValueError, OSError) as error:
        raise ValueError(f"Unsupported or incomplete Daniel {runtime_version} runtime shape: expected the "
                         "reviewed Host Link DLL ABI and FidelityFX companions. " + str(error)) from error
    return host


def _model(supplied: Path | None, vendor: Path | None) -> tuple[dict, str]:
    if supplied is not None:
        return nr.verify_host_link_model(Path(supplied)), "explicit_user_owned_dll"
    if vendor is not None:
        try:
            data = vendor / "data"
            index = check.ini(check.checked(data, "index.ini", maximum=8192))
            section = index["nr"]
            digest, version = section["sha256"], section["fileversion"]
            models = [part.strip() for part in section["models"].split(",")]
            filename = section["file"]
            # Never resolve an arbitrary filename from a locally editable index.
            identity = {"sha256": digest, "file_version": version}
            initial.payload_model({"schema": 2, "amdnr": initial.BASELINE_HOST_VERSION,
                                   "runtime": initial.HOST_LINK_RUNTIME, "model": identity})
            if filename == f"nr-{digest}.dll" and set(models) == {"HT", "CC"} and len(models) == 2:
                return nr.verify_host_link_model(data / filename, expected=identity), "verified_vendor_import"
        except (OSError, ValueError, KeyError, configparser.Error):
            pass
    for candidate in nr.find_in_installed_steam_games():
        if candidate["cc_model_eligible"]:
            return nr.verify_host_link_model(Path(candidate["input"])), "discovered_user_owned_dll"
    raise ValueError("No compatible CC model found. Install a game you own with nvngx_dlssnr.dll "
                     "310.9.16.0 or newer, or select that DLL explicitly. No model is downloaded.")


def _bindings(workspace: Path, proton: Path) -> dict:
    return {"workspace": str(workspace), "payload": str(workspace / PAYLOAD),
            "linux_bundle": str(workspace / LINUX_BUNDLE), "proton": str(proton),
            "receipt": str(workspace / RECEIPT)}


def _receipt_digest(root: Path, name: str) -> str:
    return check.digest(check.checked(root, name, maximum=262144))


def verify_prepared(workspace: Path, host_version: str, runtime_version: str, *,
                    proton: Path, model: Path | None = None) -> dict:
    """Verify a finished preparation again; the workspace can have moved."""
    workspace = _absolute(workspace)
    _guard(workspace)
    proton = Path(proton).expanduser().resolve(strict=True)
    receipt_path = check.checked(workspace, RECEIPT, maximum=262144)
    record = json.loads(receipt_path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or (record.get("schema"), record.get("status"),
            record.get("host_version"), record.get("runtime_version"), record.get("proton")) != (
                2, "prepared", host_version, runtime_version, str(proton)):
        raise ValueError("Prepared workspace does not match the selected AMDNR host, Daniel release and Proton.")
    payload = workspace / PAYLOAD
    bundle = workspace / LINUX_BUNDLE
    if record.get("artifact_receipts") != _artifact_receipts(payload, bundle):
        raise ValueError("NeuralHub preparation artifact receipts changed.")
    _files, hashes = composite.verify(payload)
    _, bundle_count = launch.verify(bundle, proton)
    identity = _payload_identity(payload)
    if (identity.get("amdnr"), identity.get("runtime"), identity.get("model")) != (
            host_version, runtime_version, record.get("model")):
        raise ValueError("Prepared payload does not match the requested release and model.")
    if model is not None:
        nr.verify_host_link_model(Path(model), expected=identity["model"])
    if (record.get("payload_files_verified"), record.get("bundle_files_verified")) != (len(hashes), bundle_count):
        raise ValueError("Prepared workspace artifact inventory changed.")
    return {**record, **_bindings(workspace, proton), "hashes": hashes}


def _artifact_receipts(payload: Path, bundle: Path) -> dict:
    return {"composite": _receipt_digest(payload, composite.RECEIPT),
            "expanded": _receipt_digest(payload / "r30", expanded.RECEIPT),
            "linux": _receipt_digest(bundle, "linux-compatibility.json")}


def _payload_identity(payload: Path) -> dict:
    path = check.checked(payload / "r30", expanded.RECEIPT, maximum=262144)
    return json.loads(path.read_text(encoding="utf-8"))


def prepare(host_version: str, runtime_version: str, workspace: Path, *, proton: Path,
            executable: Path | None = None, model: Path | None = None,
            compiler: Path | None = None, native_hip: Path | None = None,
            archive_cache: Path | None = None, approved: bool = False) -> dict:
    """Acquire the exact selected pair and prepare version-bound private assets.

    Preview validates release metadata only. Approval permits downloads,
    compilation of pinned bridge sources, and the original publisher setup
    in a fresh private Proton prefix if no verified vendor runtime exists.
    Wine is not a security sandbox. No game or Steam prefix is changed.
    """
    workspace = _absolute(workspace)
    _guard(workspace)
    if workspace.exists() or not workspace.parent.is_dir():
        raise ValueError("Choose a new private NeuralHub workspace under an existing directory.")
    proton = Path(proton).expanduser().resolve(strict=True)
    if proton.name != "proton" or not proton.is_file() or not os.access(proton, os.X_OK):
        raise ValueError("Select the verified executable Proton runner for the Steam game.")
    setup_name, setup_spec = acquire.setup_asset(runtime_version)
    host_name, host_spec = acquire.host_asset(host_version)
    report = {"schema": 2, "status": "preview", "host_version": host_version,
              "runtime_version": runtime_version, "proton": str(proton),
              "assets": {kind: {"name": name, "url": spec[0], "sha256": spec[1], "size": spec[2]}
                         for kind, name, spec in (("host", host_name, host_spec),
                                                 ("setup", setup_name, setup_spec))},
              "game_modified": False, "prefix_modified": False, "steam_modified": False,
              "vendor_code_executed": False, "rendering_verified": False}
    if not approved:
        return {**report, **_bindings(workspace, proton)}
    if os.geteuid() == 0:
        raise ValueError("NeuralHub preparation must run as an unprivileged user.")
    asset_cache = _absolute(archive_cache) if archive_cache is not None else None
    if asset_cache is not None and (workspace.is_relative_to(asset_cache) or asset_cache.is_relative_to(workspace)):
        raise ValueError("Release asset cache and preparation workspace must be separate.")
    workspace.mkdir(mode=0o700)
    sync_dir(workspace.parent)

    def acquire_asset(name, spec):
        if asset_cache is not None:
            return acquire.ensure_cached(asset_cache, name, spec)
        path = workspace / name
        acquire.acquire(path, spec)
        return path

    def progress(step):
        report.update(status="preparing", step=step)
        atomic_json(workspace / RECEIPT, report)
        print(f"Preparing NeuralHub: {step}", file=sys.stderr, flush=True)

    try:
        progress("checking local sources")
        vendor = _historical_vendor(setup_spec, runtime_version)
        selected_model, model_origin = _model(model, vendor)
        compiler_path = _compiler(executable, compiler)
        hip_path = Path(native_hip) if native_hip is not None else linux.discover_native_hip()
        progress(f"acquiring AMDNR {host_version}")
        host_archive = acquire_asset(host_name, host_spec)
        try:
            runtime = acquire.extract_zip(host_archive, workspace / "host-source",
                                          pins=expand.source_pins(host_version))
        except (ValueError, OSError, zipfile.BadZipFile) as error:
            raise ValueError(f"Unsupported AMDNR {host_version} Host Link archive shape: {error}") from error
        progress("acquiring checksum-pinned compatibility source")
        archive = acquire_asset(community.ARCHIVE, acquire.SPECS[community.ARCHIVE])
        d3d12 = community.safe_extract(archive, workspace / "compatibility-source") / "linux/build"
        payload, bundle = workspace / PAYLOAD, workspace / LINUX_BUNDLE
        bundle_built = False
        if vendor is None:
            progress(f"running official Daniel {runtime_version} setup in an isolated Proton prefix")
            setup = acquire_asset(setup_name, setup_spec)
            setup_identity = (setup_name, setup_spec[1], setup_spec[2])
            report["vendor_code_executed"] = True  # conservative: execution is now possible
            result = lab.execute(setup, proton, 300, workspace=workspace, setup_identity=setup_identity)
            if result["status"] != "setup_test_completed":
                raise ValueError(f"Isolated official Daniel {runtime_version} setup did not complete: {result['status']}")
            vendor = workspace / lab.LAB_NAME / VENDOR_RELATIVE
            _guard(vendor)
            if not (vendor / "runtime" / f"v{runtime_version}" / "neuralhub_host.dll").exists():
                progress("building HIP7 and Cabinet bridges for the isolated manager")
                linux.prepare(proton, hip_path, bundle, approved=True, source_archive=archive)
                bundle_built = True
                progress(f"opening official Daniel {runtime_version} manager to initialize its runtime; "
                         "close the manager after initialization (do not select a game)")
                manager = lab.run_installed_manager(approved=True, acknowledge_host_access=True,
                                                    timeout=300, wine_bundle=bundle, workspace=workspace,
                                                    setup_identity=setup_identity)
                if manager["status"] != "vendor_manager_exited":
                    raise ValueError(f"Isolated Daniel {runtime_version} manager did not complete: "
                                     + manager["status"])
            _host(vendor, runtime_version)
        progress("building private Host Link payload")
        v1, v2 = workspace / "payload-v1", workspace / "payload-v2"
        initial.prepare(runtime, vendor, v1, approved=True, host_version=host_version,
                        runtime_version=runtime_version, model=selected_model)
        expand.expand(runtime, v1, v2, True)
        composite.prepare(v2, d3d12, compiler_path, payload, True)
        if not bundle_built:
            progress("building HIP7 and Cabinet bridges for selected Proton")
            linux.prepare(proton, hip_path, bundle, approved=True, source_archive=archive)
        _, hashes = composite.verify(payload)
        _, bundle_count = launch.verify(bundle, proton)
        report.update(status="prepared", step="complete", model=initial.model_identity(selected_model),
                      model_origin=model_origin, vendor_model_import_verified=model_origin == "verified_vendor_import",
                      payload_files_verified=len(hashes), bundle_files_verified=bundle_count,
                      artifact_receipts=_artifact_receipts(payload, bundle))
        atomic_json(workspace / RECEIPT, report)
        return {**report, **_bindings(workspace, proton), "hashes": hashes}
    except Exception as error:
        report.update(status="blocked", error=str(error))
        atomic_json(workspace / RECEIPT, report)
        raise
