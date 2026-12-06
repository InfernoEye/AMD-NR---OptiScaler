"""Provision Daniel through the official manager before integrating AMDNR.

The manager installs into a private copy of the selected game executable.
The live game and its managed ownership receipts are left alone until the
normal runtime-switch transaction. Wine is not a security sandbox.
"""
from __future__ import annotations

import configparser
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import neuralhub_prepare as prep
from tools import neuralhub09_game_loader as loader
from tools import neuralhub09_managed_lifecycle as lifecycle
from tools import neuralhub09_cabinet_transaction as files

STATE = "vendor-provision.json"
STAGE = "vendor-game"
IMPORT = "model-import"
IMPORT_WINDOWS = r"C:\AMDNR-Import\nvngx_dlssnr.dll"


def workspace_for(cache, ctx, host, runtime, *, model=None, compiler=None):
    binding = [str(ctx.executable), str(ctx.proton), host, runtime,
               *(str(p.resolve()) if p else "" for p in (model, compiler))]
    key = hashlib.sha256(json.dumps(binding).encode()).hexdigest()[:24]
    return cache / "neuralhub-game" / ("vendor-" + key)


def _binding(ctx, host, runtime):
    return {"schema": 1, "executable": str(ctx.executable), "appid": ctx.appid,
            "proton": str(ctx.proton), "host_version": host, "selected_runtime": runtime}


def _read(workspace, ctx, host, runtime):
    prep._guard(workspace)
    path = workspace / STATE
    if not path.exists():
        return None
    record = json.loads(prep.check.checked(workspace, STATE, maximum=262144).read_text())
    if (not isinstance(record, dict) or record.get("phase") not in
            ("preparing", "manager_ready", "manager_closed", "prepared")
            or any(record.get(k) != v for k,v in _binding(ctx, host, runtime).items())):
        raise ValueError("NeuralHub provisioning belongs to a different game or runtime.")
    return record


def _write(workspace, record, phase):
    record["phase"] = phase
    files.atomic_json(workspace / STATE, record)


def _target(workspace, ctx):
    return workspace / STAGE / ctx.executable.name


def _stage_matches(workspace, ctx):
    """A retained staging executable must match the current live game."""
    target = _target(workspace, ctx)
    try:
        prep.check.checked(target.parent, target.name, maximum=2 * 1024**3)
        prep.check.checked(ctx.executable.parent, ctx.executable.name, maximum=2 * 1024**3)
        return prep.check.digest(target) == prep.check.digest(ctx.executable)
    except (OSError, ValueError):
        return False


def _require_current_stage(workspace, ctx):
    if not _stage_matches(workspace, ctx):
        raise ValueError("Staging executable is missing or differs from the current game. Repeat step 1 to refresh it.")


def _refresh_stage(workspace, ctx):
    target = _target(workspace, ctx)
    if _stage_matches(workspace, ctx):
        return False
    prep._guard(target.parent)
    if target.parent.exists():
        retired = Path(tempfile.mkdtemp(prefix="retired-game-stage-", dir=workspace))
        target.parent.rename(retired / target.parent.name)
    target.parent.mkdir(mode=0o700)
    files.copy_new(ctx.executable, target)
    _require_current_stage(workspace, ctx)
    return True


def _import_source(cache, model=None):
    """Reuse verified owned source cache; otherwise discover installed games."""
    nr = prep.nr
    if model is not None:
        return nr.verify_host_link_model(Path(model))
    model_cache = cache / "neuralhub-nr-input"
    prep._guard(model_cache)
    candidates = []
    if model_cache.is_dir():
        for folder in sorted(model_cache.glob("nvidia-nr-*")):
            try:
                source = folder / nr.MODEL_NAME
                prep._guard(source)
                data = nr.inventory(source)
                if data["cc_model_eligible"] and nr._verified_cache(folder, data):
                    candidates.append(data)
            except (OSError, ValueError):
                continue
    if candidates:
        selected = max(candidates, key=lambda x: x["version_components"])
        return nr.verify_host_link_model(Path(selected["input"]))
    # Earlier launcher preparations may already contain the exact owned DLL
    # under its content-addressed Host Link filename. Reuse its verified bytes,
    # not a generated index or an arbitrary model file.
    game_cache = cache / "neuralhub-game"
    prep._guard(game_cache)
    previous = []
    if game_cache.is_dir():
        for workspace in sorted(game_cache.iterdir())[:256]:
            try:
                prep._guard(workspace)
                record = json.loads(prep.check.checked(workspace, prep.RECEIPT, maximum=262144).read_text())
                if record.get("schema") != 2 or record.get("status") != "prepared":
                    continue
                identity = prep.initial.payload_model({"schema": 2, "amdnr": record["host_version"],
                                                      "runtime": record["runtime_version"], "model": record["model"]})
                source = workspace / prep.PAYLOAD / "files" / prep.check.PRIVATE / "data" / ("nr-" + identity["sha256"] + ".dll")
                previous.append(nr.verify_host_link_model(source, expected=identity))
            except (OSError, ValueError, KeyError, TypeError):
                continue
    if previous:
        return max(previous, key=lambda x: tuple(map(int, x["file_version"].split("."))))
    try:
        discovered = nr.find_in_installed_steam_games()
    except (OSError, ValueError) as error:
        _progress("Automatic NR discovery did not complete: " + str(error))
        return None
    for candidate in discovered:
        if candidate["cc_model_eligible"]:
            prepared = nr.prepare(Path(candidate["input"]), model_cache)
            return nr.verify_host_link_model(Path(prepared["location"]) / nr.MODEL_NAME)
    return None


def prepare_import_drive(cache, workspace, model=None):
    """Expose one private, verified source DLL in the manager prefix only."""
    from uuid import uuid4
    folder = workspace / IMPORT
    prep._guard(folder)
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / prep.nr.MODEL_NAME
    identity = None
    if target.exists() and model is None:
        try:
            identity = prep.nr.verify_host_link_model(target)
        except (OSError, ValueError):
            pass
    if identity is None:
        source = _import_source(cache, model)
        if source is not None:
            if target.exists() or target.is_symlink():
                prep._guard(target)
                if not target.is_file():
                    raise ValueError("Invalid previous NR import file.")
                if prep.check.digest(target) != source["sha256"]:
                    target.rename(workspace / ("previous-model-" + uuid4().hex + ".dll"))
            if not target.exists():
                pending = folder / (".model-" + uuid4().hex)
                try:
                    files.copy_new(Path(source["input"]), pending)
                    if prep.check.digest(pending) != source["sha256"]:
                        raise ValueError("NR source changed while staging import.")
                    pending.rename(target)
                finally:
                    pending.unlink(missing_ok=True)
            identity = prep.nr.verify_host_link_model(target, expected={
                "sha256": source["sha256"], "file_version": source["file_version"]})
    # Never point the manager at an unverified stale DLL.
    if identity is None and (target.exists() or target.is_symlink()):
        prep._guard(target)
        target.rename(workspace / ("unverified-model-" + uuid4().hex + ".dll"))
    dos = workspace / prep.lab.LAB_NAME / "compatdata/pfx/dosdevices"
    prep._guard(dos)
    dos.mkdir(mode=0o700, exist_ok=True)
    drive = dos / "s:"
    if drive.is_symlink():
        if drive.resolve() != folder:
            drive.rename(dos / (".amdnr-previous-s-" + uuid4().hex))
    elif drive.exists():
        raise ValueError("S: in the manager prefix is not a drive mapping.")
    if not drive.is_symlink():
        drive.symlink_to(folder, target_is_directory=True)
    files.sync_dir(dos)
    # An ordinary C: path remains available even if a Proton fork ignores
    # its game-drive settings. Stage a separate verified copy inside the lab.
    fallback = dos.parent / "drive_c/AMDNR-Import"
    prep._guard(fallback)
    fallback.mkdir(mode=0o700, parents=True, exist_ok=True)
    fallback_model = fallback / prep.nr.MODEL_NAME
    prep._guard(fallback_model)
    if fallback_model.exists() and (identity is None or prep.check.digest(fallback_model) != identity["sha256"]):
        if not fallback_model.is_file():
            raise ValueError("Invalid previous C: model import file.")
        fallback_model.rename(workspace / ("previous-c-model-" + uuid4().hex + ".dll"))
    if identity is not None and not fallback_model.exists():
        pending = fallback / (".model-" + uuid4().hex)
        try:
            files.copy_new(target, pending)
            if prep.check.digest(pending) != identity["sha256"]:
                raise ValueError("NR fallback copy changed during staging.")
            pending.rename(fallback_model)
        finally:
            pending.unlink(missing_ok=True)
    return {"import_ready": identity is not None, "import_path": IMPORT_WINDOWS,
            "model_version": identity["file_version"] if identity else None}


def status(cache, ctx, host, runtime, *, model=None, compiler=None):
    workspace = workspace_for(cache, ctx, host, runtime, model=model, compiler=compiler)
    record = _read(workspace, ctx, host, runtime)
    phase = record["phase"] if record else "not_started"
    error = None
    if phase in ("manager_ready", "manager_closed", "prepared") and not _stage_matches(workspace, ctx):
        phase = "staging_stale"
        error = "The staged executable no longer matches the game. Repeat step 1; verified dependencies and imported models are retained."
    stage_verified = False
    if phase == "manager_closed":
        try:
            capture(workspace, ctx, runtime, model)
            stage_verified = True
        except (OSError, ValueError, RuntimeError, KeyError, configparser.Error) as exc:
            error = "Vendor deployment not verified: " + str(exc)
    return {"phase": phase, "error": error,
            "stage_verified": stage_verified,
            "native_hip_probe": record.get("native_hip_probe") if record else None,
            "native_hip_source": record.get("native_hip_source") if record else None,
            "native_hip_override": record.get("native_hip_override") if record else None,
            "gpu_smoke": record.get("gpu_smoke") if record else None,
            "workspace": str(workspace), "deployment_target": str(_target(workspace, ctx)),
            "deployment_windows": "C:\\AMDNR-Game\\" + ctx.executable.name,
            "model_source": str(model) if model else None,
            "import_ready": bool(record and record.get("import_ready")),
            "import_path": IMPORT_WINDOWS,
            "model_version": record.get("model_version") if record else None}


def _probe_bundle(workspace, ctx):
    bundle = workspace / prep.LINUX_BUNDLE
    prep.launch.verify(bundle, ctx.proton)
    prep.linux.verify_native_source(bundle)
    report = prep.linux.probe_native_hip(bundle / "hip/native-libs/libamdhip64.so.7")
    _progress("Native HIP runtime and driver verified; visible GPU count: " + str(report["device_count"])
              + "; raw runtime version: " + str(report["runtime_version_raw"]))
    return report


def _progress(message):
    print(message, file=sys.stderr, flush=True)


def provision(cache, ctx, host, runtime, *, model=None, compiler=None, native_hip=None, approved=False):
    if not approved:
        raise ValueError("Approve installation of the official NeuralHub manager and local compatibility dependencies.")
    ctx.guard()
    selected_native = prep.linux.select_native_hip(native_hip)
    workspace = workspace_for(cache, ctx, host, runtime, model=model, compiler=compiler)
    prep._guard(workspace)
    workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lifecycle.lock(workspace):
        record = _read(workspace, ctx, host, runtime)
        if record is None:
            setup_name, spec = prep.acquire.setup_asset(runtime)
            record = {**_binding(ctx, host, runtime), "setup": [setup_name, spec[1], spec[2]],
                      "setup_url": spec[0]}
            _write(workspace, record, "preparing")
        record["native_hip_source"] = str(selected_native)
        record["native_hip_override"] = str(native_hip) if native_hip is not None else None
        if record["phase"] in ("manager_ready", "manager_closed", "prepared"):
            try:
                prep.launch.verify(workspace / prep.LINUX_BUNDLE, ctx.proton)
                prep.linux.verify_native_source(workspace / prep.LINUX_BUNDLE, selected_native)
                prep.lab.installed_manager(workspace / prep.lab.LAB_NAME, workspace=workspace,
                                           setup_identity=tuple(record["setup"]))
                _require_current_stage(workspace, ctx)
            except (OSError, ValueError, RuntimeError) as error:
                _progress("Refreshing incomplete cached NeuralHub preparation: " + str(error))
                _write(workspace, record, "preparing")
            else:
                record["native_hip_probe"] = _probe_bundle(workspace, ctx)
                record.update(prepare_import_drive(cache, workspace, model))
                _write(workspace, record, record["phase"])
                return status(cache, ctx, host, runtime, model=model, compiler=compiler)
        name, digest, size = record["setup"]
        assets = workspace.parent.parent / "neuralhub-assets"
        archive = prep.acquire.ensure_cached(assets, prep.community.ARCHIVE,
                                             prep.acquire.SPECS[prep.community.ARCHIVE])
        bundle = workspace / prep.LINUX_BUNDLE
        if bundle.exists():
            try:
                prep.launch.verify(bundle, ctx.proton)
                prep.linux.verify_native_source(bundle, selected_native)
            except (OSError, ValueError, RuntimeError):
                retired = Path(tempfile.mkdtemp(prefix="retired-bundle-", dir=workspace))
                bundle.rename(retired / bundle.name)
                record.pop("gpu_smoke", None)
                record.pop("native_hip_probe", None)
        if not bundle.exists():
            record.pop("gpu_smoke", None)
            _progress("Building HIP7, native ROCm, signal guard and Cabinet compatibility before starting NeuralHub…")
            prep.linux.prepare(ctx.proton, selected_native, bundle,
                               approved=True, source_archive=archive)
        record["native_hip_probe"] = _probe_bundle(workspace, ctx)
        # Release acquisition expects (url, sha256, exact_size, byte_limit).
        # The lab identity intentionally has only three fields. Published
        # setup metadata uses the exact asset size as its download limit.
        setup = prep.acquire.ensure_cached(assets, name, (record["setup_url"], digest, size, size))
        root = workspace / prep.lab.LAB_NAME
        if root.exists():
            try:
                prep.lab.installed_manager(root, workspace=workspace, setup_identity=tuple(record["setup"]))
            except (OSError, ValueError, RuntimeError):
                retired = Path(tempfile.mkdtemp(prefix="retired-setup-", dir=workspace))
                root.rename(retired / root.name)
        if not root.exists():
            _progress(f"Installing official Daniel {runtime} manager into its private Proton prefix…")
            result = prep.lab.execute(setup, ctx.proton, 300, workspace=workspace,
                                      setup_identity=tuple(record["setup"]))
            if result["status"] != "setup_test_completed":
                raise ValueError("Official setup did not complete: " + result["status"])
        prep.lab.installed_manager(root, workspace=workspace, setup_identity=tuple(record["setup"]))
        target = _target(workspace, ctx)
        _refresh_stage(workspace, ctx)
        record.update(prepare_import_drive(cache, workspace, model))
        _write(workspace, record, "manager_ready")
        _progress("NeuralHub ready. In its manager select this staging game, not the live game: " + str(target))
        return status(cache, ctx, host, runtime, model=model, compiler=compiler)


def gpu_smoke(cache, ctx, host, runtime, *, model=None, compiler=None, approved=False):
    """Run the exact prepared bridge in a disposable prefix, never the game."""
    if not approved:
        raise ValueError("Approve the isolated HIP GPU execution test first.")
    from tools import neuralhub09_hip_kernel_smoke as smoke
    ctx.guard()
    workspace = workspace_for(cache, ctx, host, runtime, model=model, compiler=compiler)
    prep._guard(workspace)
    with lifecycle.lock(workspace):
        record = _read(workspace, ctx, host, runtime)
        if not record or record["phase"] not in ("manager_ready", "manager_closed", "prepared"):
            raise ValueError("Prepare NeuralHub dependencies before testing the bridge.")
        _require_current_stage(workspace, ctx)
        bundle = workspace / prep.LINUX_BUNDLE
        prep.launch.verify(bundle, ctx.proton)
        prep.linux.verify_native_source(bundle)
        _progress("Testing real HIP module execution and readback in a disposable Proton prefix…")
        try:
            report = smoke.probe(ctx.proton, None, linux_bundle=bundle, steam_client=ctx.client)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            report = {"passed": False, "error": str(exc)}
        record["gpu_smoke"] = report
        _write(workspace, record, record["phase"])
        return report


def launch_manager(cache, ctx, host, runtime, *, model=None, compiler=None, approved=False):
    if not approved:
        raise ValueError("Approve launching the official NeuralHub manager.")
    ctx.guard()
    workspace = workspace_for(cache, ctx, host, runtime, model=model, compiler=compiler)
    prep._guard(workspace)
    with lifecycle.lock(workspace):
        record = _read(workspace, ctx, host, runtime)
        if not record or record["phase"] not in ("manager_ready", "manager_closed", "prepared"):
            raise ValueError("Install NeuralHub and dependencies first.")
        target = _target(workspace, ctx)
        _require_current_stage(workspace, ctx)
        record.update(prepare_import_drive(cache, workspace, model))
        _write(workspace, record, "manager_ready")
        if record["import_ready"]:
            _progress(r"In NeuralHub click Import nvngx_dlssnr.dll, open This PC > C: > AMDNR-Import and select nvngx_dlssnr.dll.")
        else:
            _progress("No verified local NR source found. Import your own nvngx_dlssnr.dll manually.")
        result = prep.lab.run_installed_manager(approved=True, acknowledge_host_access=True,
                    timeout=3600, wine_bundle=workspace / prep.LINUX_BUNDLE,
                    workspace=workspace, setup_identity=tuple(record["setup"]), deployment_target=target,
                    import_folder=workspace / IMPORT)
        if result["status"] != "vendor_manager_exited":
            run = result.get("run", {})
            raise ValueError("NeuralHub manager did not exit successfully: " + result["status"] +
                             f"; exit={result.get('vendor_manager_exit_code')}; log={run.get('log', 'unavailable')}")
        # A reopened manager may have changed its model or deployment.
        # Assemble again from the genuine vendor output on completion.
        _write(workspace, record, "manager_closed")
        return status(cache, ctx, host, runtime, model=model, compiler=compiler)


def capture(workspace, ctx, runtime, model=None):
    """Require manager-created game hook and genuine vendor-imported model.

    The known Host Link format is verified rather than synthesizing an index.
    If the manager has changed its layout, retain the staging files for diagnosis.
    """
    target = _target(workspace, ctx)
    root = target.parent
    _require_current_stage(workspace, ctx)
    proxies = [p for p in root.iterdir() if p.name.casefold() in loader.PROXIES]
    if len(proxies) != 1:
        raise ValueError("NeuralHub has not deployed exactly one supported game hook. In its manager install to " + str(target))
    ini = root / "neuralhub.ini"
    deployed = loader.loader_files(proxies[0], ini if ini.exists() else None)
    vendor = workspace / prep.lab.LAB_NAME / prep.VENDOR_RELATIVE
    prep._host(vendor, runtime)
    # Prefer the game's deployed data when supplied; some manager builds
    # keep the imported model in their own application data directory.
    indices = [p for p in (root/"data/index.ini", root/"NeuralHub/data/index.ini",
                            root/prep.check.PRIVATE/"data/index.ini") if p.exists() or p.is_symlink()]
    if len(indices) > 1:
        raise ValueError("Ambiguous official game model deployment.")
    index = indices[0] if indices else vendor/"data/index.ini"
    cfg = prep.check.ini(prep.check.checked(index.parent, index.name, maximum=8192))
    section = cfg["nr"]
    identity = {"sha256": section["sha256"].strip().lower(), "file_version": section["fileversion"].strip()}
    prep.initial.payload_model({"schema": 2, "amdnr": prep.initial.BASELINE_HOST_VERSION,
                                "runtime": runtime, "model": identity})
    name = "nr-" + identity["sha256"] + ".dll"
    prep.initial.verify_model_index(index, identity)
    source = prep.check.checked(index.parent, name, identity["sha256"])
    selected = prep.nr.verify_host_link_model(source, expected=identity)
    if model is not None:
        prep.nr.verify_host_link_model(Path(model), expected=identity)
    evidence = {name: prep.check.digest(path) for name,path in deployed.items()}
    evidence["model_index"] = prep.check.digest(index)
    return vendor, selected, index, evidence


def complete(cache, ctx, host, runtime, *, model=None, compiler=None, approved=False):
    if not approved:
        raise ValueError("Approve completing AMDNR Host Link integration.")
    ctx.guard()
    workspace = workspace_for(cache, ctx, host, runtime, model=model, compiler=compiler)
    prep._guard(workspace)
    if not workspace.is_dir():
        raise ValueError("Install NeuralHub and dependencies, then launch its manager and install to the staging game first.")
    with lifecycle.lock(workspace):
        record = _read(workspace, ctx, host, runtime)
        if not record or record["phase"] not in ("manager_closed", "prepared"):
            raise ValueError("Launch the official manager, import the model, install to the staging game, and close it first.")
        _require_current_stage(workspace, ctx)
        record["native_hip_probe"] = _probe_bundle(workspace, ctx)
        _write(workspace, record, record["phase"])
        if record["phase"] == "prepared":
            try:
                return prep.verify_prepared(workspace, host, runtime, proton=ctx.proton, model=model)
            except (OSError, ValueError, RuntimeError) as error:
                _progress("Cached payload needs repair; rebuilding from verified vendor output: " + str(error))
                _write(workspace, record, "manager_closed")
        vendor, selected, index, evidence = capture(workspace, ctx, runtime, model)
        assets = workspace.parent.parent / "neuralhub-assets"
        bundle = workspace / prep.LINUX_BUNDLE
        prep.launch.verify(bundle, ctx.proton)
        host_name, host_spec = prep.acquire.host_asset(host)
        host_archive = prep.acquire.ensure_cached(assets, host_name, host_spec)
        archive = prep.acquire.ensure_cached(assets, prep.community.ARCHIVE,
                                             prep.acquire.SPECS[prep.community.ARCHIVE])
        compiler_path = prep._compiler(ctx.executable, compiler)
        _progress("Integrating the genuine deployed NeuralHub model with AMDNR Host Link…")
        # A failed assembly never invalidates the manager or the imported model.
        with tempfile.TemporaryDirectory(prefix="assemble-", dir=workspace) as work:
            scratch = Path(work)
            source = prep.acquire.extract_zip(host_archive, scratch / "host-source", pins={})
            d3d12 = prep.community.safe_extract(archive, scratch / "compatibility-source") / "linux/build"
            v1, v2 = scratch/"payload-v1", scratch/"payload-v2"
            payload = scratch/prep.PAYLOAD
            prep.initial.prepare(source, vendor, v1, approved=True, host_version=host,
                                 runtime_version=runtime, model=selected, vendor_index=index)
            prep.expand.expand(source, v1, v2, True)
            prep.composite.prepare(v2, d3d12, compiler_path, payload, True)
            _, hashes = prep.composite.verify(payload)
            _, count = prep.launch.verify(bundle, ctx.proton)
            final = workspace/prep.PAYLOAD
            if final.exists():
                retired = Path(tempfile.mkdtemp(prefix="retired-payload-", dir=workspace))
                final.rename(retired/final.name)
            payload.rename(final)
            files.sync_dir(workspace)
        receipt = {"schema": 2, "status": "prepared", "host_version": host,
                   "runtime_version": runtime, "proton": str(ctx.proton),
                   "model": prep.initial.model_identity(selected), "model_origin": "verified_vendor_import",
                   "vendor_model_import_verified": True, "vendor_game_deployment": evidence,
                   "payload_files_verified": len(hashes), "bundle_files_verified": count,
                   "artifact_receipts": prep._artifact_receipts(final, bundle),
                   "rendering_verified": False}
        files.atomic_json(workspace/prep.RECEIPT, receipt)
        result = prep.verify_prepared(workspace, host, runtime, proton=ctx.proton, model=model)
        _write(workspace, record, "prepared")
        return result
