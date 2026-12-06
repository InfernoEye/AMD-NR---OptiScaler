"""Launcher adapter for a verified NeuralHub payload and the managed game lifecycle."""
from __future__ import annotations

from contextlib import contextmanager
import configparser
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

from tools import neuralhub09_cabinet_transaction as cabinet
from tools import neuralhub09_managed_lifecycle as lifecycle
from tools import neuralhub09_live_install as live
from tools import neuralhub09_r30_preflight as check
import neuralhub_steam

MARKER = ".amdnr-neuralhub-lifecycle"
PROXY = "version.dll"
SUBNAUTICA2_APPID = "1962700"
SUBNAUTICA2_SETTINGS = (
    "drive_c/users/steamuser/AppData/Local/Subnautica2/Saved/Config/Windows/GameUserSettings.ini"
)


def progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def state(exe: Path) -> dict | None:
    """Return the durable receipt even when the preparation cache is gone."""
    root = exe.resolve().parent
    control = root / MARKER
    if control.is_symlink():
        raise ValueError(f"Redirected lifecycle journal: {control}")
    path = control / "receipt.json"
    if not path.exists() and not path.is_symlink():
        return None
    record = lifecycle.read_receipt(path)
    meta = record.get("metadata")
    if (not isinstance(meta, dict) or meta.get("manager") != "avalonia-neuralhub"
            or meta.get("executable") != str(exe.resolve()) or record.get("game") != str(root)):
        raise ValueError(f"Not a launcher-managed NeuralHub install for this executable: {path}")
    return record


def active(exe: Path) -> bool:
    record = state(exe)
    return record is not None and record.get("phase") != "restored"


def _verified_component_overrides(root: Path, record: dict, manifest: dict) -> dict[str, str]:
    metadata = record.get("metadata")
    raw_executable = metadata.get("executable") if isinstance(metadata, dict) else None
    if not isinstance(raw_executable, str):
        return {}
    executable = Path(raw_executable)
    if executable.resolve(strict=True).parent != root.resolve(strict=True):
        raise ValueError("Managed executable differs from game root.")
    from amdnr_launcher import _component_records, installed_components
    records = _component_records(executable)
    if not records:
        return {}
    states = {item["asset"]: item for item in installed_components(executable)}
    overrides = {}
    for asset, component in records.items():
        state = states.get(asset)
        if state is None or state["modified"]:
            continue
        for name, info in component.get("replaced", {}).items():
            if manifest.get(name) != info.get("original_sha256"):
                continue
            if name in overrides:
                raise ValueError("Multiple managed components replace " + name)
            overrides[name] = info["sha256"]
    return overrides


def verify_live_payload(root: Path, record: dict, *, allow_config_edits=False) -> list:
    """Check all deployed bytes, including backup-verified component overlays."""
    from tools import neuralhub09_managed_game as game
    if record.get("game_identity") != game.identity(root):
        raise ValueError("Managed game directory identity changed.")
    manifest = game.manifest(record.get("hashes"))
    modified = []
    mismatches = {}
    for name, digest in manifest.items():
        path = check.checked(root, name, maximum=1024**3)
        actual = check.digest(path)
        if actual == digest:
            continue
        if allow_config_edits and name in game.PRESERVABLE_CONFIGS:
            modified.append(name)
        else:
            mismatches[name] = actual
    if mismatches:
        overrides = _verified_component_overrides(root, record, manifest)
        for name, actual in mismatches.items():
            if overrides.get(name) != actual:
                raise ValueError("Missing or modified managed payload: " + name)
    return modified


def configuration_warnings(root: Path) -> list:
    """Distinguish a valid installed runtime from a disabled in-game profile."""
    cfg = configparser.ConfigParser(interpolation=None, strict=False, inline_comment_prefixes=(";", "#"))
    try:
        with check.checked(root, "OptiScaler.ini", maximum=4*1024**2).open(encoding="utf-8-sig") as stream:
            cfg.read_file(stream)
    except (OSError, ValueError, configparser.Error) as error:
        return ["Cannot read neural configuration: " + str(error)]
    required = {"DLSS": {"NeuralHubEnabled": "true", "NeuralHubNrSelected": "true", "NeuralHubNrEnabled": "true"},
                "DlssNr": {"NrBackend": "daniel"}}
    disabled = cfg.get("DLSS", "NeuralHubNrEnabled", fallback="").strip().casefold() == "false"
    otherwise_enabled = all(
        cfg.get(section, key, fallback="").strip().casefold() == value
        for section, keys in required.items()
        for key, value in keys.items()
        if (section, key) != ("DLSS", "NeuralHubNrEnabled")
    )
    if disabled and otherwise_enabled:
        return ["NeuralHub NR is disabled at startup; Daniel remains selected in configuration. "
                "This inactive profile does not mean the Daniel payload is missing."]
    return [f"[{section}] {key}={cfg.get(section, key, fallback='missing')} (expected {value} for enabled NeuralHub NR)"
            for section, keys in required.items() for key, value in keys.items()
            if cfg.get(section, key, fallback="").strip().casefold() != value]

def runtime_warnings(runtime: str) -> list:
    if runtime == "0.9.0":
        return ["Daniel 0.9.0 latches Neural Rendering at startup; after turning it off in-game, "
                "restart the game to stop inference."]
    return []


def game_upscaler_warnings(prefix: Path | None, appid: str | None) -> list:
    """Report the Subnautica 2 TSR setting that prevents NeuralHub 0.9 frame input."""
    if prefix is None or str(appid) != SUBNAUTICA2_APPID:
        return []
    path = prefix / SUBNAUTICA2_SETTINGS
    for part in (path, *path.parents):
        if part.is_symlink():
            return ["Cannot safely inspect Subnautica 2 graphics settings: symlink at " + str(part)]
        if part == prefix:
            break
    if not path.exists():
        return []
    try:
        with check.checked(prefix, SUBNAUTICA2_SETTINGS, maximum=1024**2).open(
                encoding="utf-8-sig") as stream:
            cfg = configparser.ConfigParser(interpolation=None, strict=False)
            cfg.read_file(stream)
    except (OSError, ValueError, configparser.Error, UnicodeError) as error:
        return ["Cannot inspect Subnautica 2 graphics settings: " + str(error)]
    method = next((value.strip() for section in cfg.sections()
                   for key, value in cfg.items(section) if key.casefold() == "upscalingmethod"), "")
    if method.casefold() == "u_tsr":
        return ["Subnautica 2 is configured for TSR (U_TSR), which does not provide frames to NeuralHub 0.9. "
                "Choose DLSS in the game's graphics settings and restart the game; the launcher will not "
                "change game settings."]
    return []


def inventory(exe: Path) -> dict | None:
    record = state(exe)
    if not record or record.get("phase") == "restored":
        return None
    meta = record["metadata"]
    phase = record.get("phase")
    problems = []
    modified_configs = []
    config_warnings = []
    if phase == "staged":
        from tools.neuralhub09_installed_wrapper import verify_installed
        try:
            activation = verify_installed(exe.resolve().parent)
            if activation.get("executable") != str(exe.resolve()):
                raise ValueError("NeuralHub wrapper is bound to another executable.")
            modified_configs = verify_live_payload(exe.resolve().parent, record, allow_config_edits=True)
            config_warnings = configuration_warnings(exe.resolve().parent)
            config_warnings.extend(runtime_warnings(meta.get("runtime", "")))
            config_warnings.extend(game_upscaler_warnings(Path(record["prefix"]), meta.get("appid")))
        except (OSError, ValueError, RuntimeError) as error:
            problems.append(str(error))
    else:
        problems.append(f"Interrupted NeuralHub operation ({phase}). Recover before launching.")
    return {
        "installed": True, "status": "needs_attention" if problems else "community_managed",
        "record_kind": "neuralhub", "installed_runtime": meta["runtime"],
        "installed_host_version": meta["host"], "installed_proxy": PROXY,
        "recovery_pending": phase != "staged", "problems": problems,
        "modified_configs": modified_configs,
        "configuration_warnings": config_warnings,
        "files": len(record.get("hashes", {})), "rendering_verified": False,
        "removal": "Use --bridge-remove (or the launcher) to restore the game and scoped prefix files.",
    }


def workspace_for(cache: Path, host: str, runtime: str, runner: Path,
                  *, executable: Path | None = None, model: Path | None = None,
                  compiler: Path | None = None) -> Path:
    # Path identities choose a cache slot. verify_prepared also checks bytes and
    # runner identity. Explicit source overrides must not select a default slot.
    inputs = [host, runtime, str(runner), *(str(p.resolve()) if p else "" for p in (model, compiler))]
    if model is not None or compiler is not None:
        inputs.extend(check.digest(p) for p in (model, compiler) if p is not None)
    key = hashlib.sha256(json.dumps(inputs, ensure_ascii=False).encode()).hexdigest()[:24]
    return cache / "neuralhub-game" / key


def prepared(cache: Path, host: str, runtime: str, *, exe: Path | None,
             proton: Path | None = None, appid: str | None = None,
             model: Path | None = None, compiler: Path | None = None) -> bool:
    if exe is None:
        return False
    try:
        from neuralhub_prepare import verify_prepared
        ctx = neuralhub_steam.resolve(exe, proton=proton, appid=appid)
        from neuralhub_provision import workspace_for as provision_workspace, status as provision_status
        if provision_status(cache, ctx, host, runtime, model=model, compiler=compiler)["phase"] != "prepared":
            return False
        path = provision_workspace(cache, ctx, host, runtime, model=model, compiler=compiler)
        verify_prepared(path, host, runtime, proton=ctx.proton, model=model)
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def prepare(cache: Path, ctx: neuralhub_steam.SteamGame, host: str, runtime: str,
            *, compiler: Path | None = None, model: Path | None = None,
            approved: bool) -> dict:
    if not approved:
        raise ValueError("NeuralHub preparation requires approval for official vendor code in a private Proton prefix.")
    from neuralhub_provision import complete
    return complete(cache, ctx, host, runtime, compiler=compiler, model=model, approved=approved)


class GameLifecycle(lifecycle.Lifecycle):
    def __init__(self, ctx, reg, payload=None, hashes=None, sources=None, metadata=None):
        self.ctx = ctx
        super().__init__(ctx.executable.parent, reg, payload, hashes, sources,
                         {"wrapper": str(ctx.executable.parent / "amdnr-linux/run.sh")},
                         metadata=metadata)

    def guard(self):
        self.ctx.guard()
        super().guard()


@contextmanager
def _transaction(ctx, **inputs):
    with tempfile.TemporaryDirectory(prefix="amdnr-neuralhub-registry-") as temp:
        reg = live.ExistingRegistry(ctx.proton, Path(temp), ctx.executable, ctx.prefix, ctx.appid,
                                    ctx.guard, steam_client=ctx.client)
        yield GameLifecycle(ctx, reg, **inputs)


def _copy_payload(source: Path, target: Path, hashes: dict) -> None:
    for name, digest in hashes.items():
        src = check.checked(source, name, digest)
        dst = target / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        # The lifecycle builds an isolated staging copy before deployment; that
        # copy, not this short-lived assembly, shares no inodes with the cache.
        try:
            dst.hardlink_to(src)
        except OSError:
            shutil.copy2(src, dst)


def require_no_overlapping_addons(exe: Path, hashes: dict) -> set[str]:
    """Keep verified component overlays; reject overlaps without a matching base file."""
    if not isinstance(hashes, dict):
        raise ValueError("Invalid target payload manifest for add-on overlap checks.")
    from amdnr_launcher import _component_records, installed_components
    targets = {name.casefold(): (name, digest) for name, digest in hashes.items()
               if isinstance(name, str)}
    if len(targets) != len(hashes):
        raise ValueError("Invalid target payload manifest for add-on overlap checks.")
    records = _component_records(exe)
    if not records:
        return set()
    states = {item["asset"]: item for item in installed_components(exe)}
    preserved = {}
    conflicts = set()
    for asset, item in records.items():
        if not isinstance(item, dict):
            raise ValueError("Invalid managed add-on record: " + asset)
        state = states.get(asset)
        if not isinstance(state, dict) or not isinstance(state.get("modified"), list):
            raise ValueError("Invalid managed add-on state: " + asset)
        files = item.get("files", {})
        replaced = item.get("replaced", {})
        if not isinstance(files, dict) or not isinstance(replaced, dict):
            raise ValueError("Invalid managed add-on ownership: " + asset)
        for name in files:
            if not isinstance(name, str):
                raise ValueError("Invalid managed add-on path: " + asset)
            if name.casefold() in targets:
                conflicts.add(asset)
        for name, info in replaced.items():
            if not isinstance(name, str) or not isinstance(info, dict):
                raise ValueError("Invalid managed add-on replacement: " + asset)
            key = name.casefold()
            target = targets.get(key)
            if target is None:
                continue
            if state["modified"] or info.get("original_sha256") != target[1]:
                conflicts.add(asset)
                continue
            if key in preserved:
                conflicts.update((asset, preserved[key][1]))
            else:
                preserved[key] = (target[0], asset)
    if conflicts:
        raise ValueError("Remove conflicting optional add-ons using Apply Changes before switching runtime: "
                         + ", ".join(sorted(conflicts)))
    return set(preserved)


def backup_install_conflicts(exe: Path, hashes: dict) -> dict:
    """Preserve existing hooks/private host and differing deployment targets."""
    from bridge_migration import game_root, snapshot_existing
    from tools.neuralhub09_managed_game import manifest, relative
    from tools.neuralhub09_wrapper_runtime import PREFIX_CABINET
    manifest(hashes)
    root = exe.resolve().parent
    outer = game_root(exe)
    # The runtime rejects game-local Cabinet aliases because they can shadow
    # the verified prefix DLLs. Back them up before deployment even though
    # they are intentionally absent from the game payload manifest.
    protected = {"optiscaler.ini", check.PRIVATE.casefold(), *check.PROXIES, *PREFIX_CABINET}
    target_names = {name.casefold(): name for name in hashes if "/" not in name}
    conflicts = set()
    for entry in root.iterdir():
        name = entry.name.casefold()
        if name in protected or (name in target_names and entry.name != target_names[name]):
            conflicts.add(entry)
        elif name == "amdnr-linux" and (entry.is_symlink() or not entry.is_dir() or
                any(not child.name.startswith("launch.log") or not child.is_file()
                    or child.is_symlink() for child in entry.iterdir())):
            conflicts.add(entry)
    for name, digest in hashes.items():
        target = root / relative(name)
        if any(p in conflicts for p in (target, *target.parents)):
            continue
        if any(p.is_symlink() for p in (target, *target.parents)):
            raise ValueError("Redirected deployment target: " + name)
        if target.exists():
            if not target.is_file():
                raise ValueError("Non-file deployment target: " + name)
            if check.digest(target) != digest:
                conflicts.add(target)
    paths = [p.relative_to(outer).as_posix() for p in conflicts
             if not any(parent in conflicts for parent in p.parents)]
    if paths:
        progress(f"Backing up {len(paths)} conflicting game paths before replacement…")
    return snapshot_existing(exe, paths_override=paths)


def install(ctx, host: str, runtime: str, assets: dict) -> dict:
    from tools.neuralhub09_installed_wrapper import stage, verify_installed
    record = active(ctx.executable)
    if record:
        raise ValueError("Use Repair/Change Runtime, or recover the active NeuralHub transaction first.")
    bundle = Path(assets["linux_bundle"])
    from tools.neuralhub09_runtime_payload import verify as verify_payload
    src, hashes = verify_payload(Path(assets["payload"]))
    if hashes != assets["hashes"]:
        raise ValueError("NeuralHub payload changed after preparation.")
    preserved_overlays = require_no_overlapping_addons(ctx.executable, hashes)
    deployment_hashes = {name: digest for name, digest in hashes.items()
                         if name.casefold() not in preserved_overlays}
    sources = cabinet.sources_for(bundle)
    # AMDNR R30 discovers HIP through the Windows driver location. Deploy
    # the same locally built PE in System32 under the prefix transaction.
    sources["amdhip64_7.dll"] = bundle / "hip/x86_64-windows/amdhip64_7.dll"
    meta = {"manager": "avalonia-neuralhub", "host": host, "runtime": runtime,
            "appid": ctx.appid, "executable": str(ctx.executable), "proton": str(ctx.proton),
            "steam_client": str(ctx.client), "workspace": assets["workspace"]}
    with tempfile.TemporaryDirectory(prefix="amdnr-neuralhub-payload-") as temp:
        payload = Path(temp)
        _copy_payload(src, payload, deployment_hashes)
        wrapper_files = stage(payload, executable=ctx.executable, proton=ctx.proton,
                              prefix=ctx.prefix, bundle=bundle, proxy=PROXY, host_manifest=hashes)
        if hashes.keys() & wrapper_files.keys():
            raise ValueError("NeuralHub host payload overlaps the compatibility wrapper.")
        deployment_hashes.update(wrapper_files)
        ctx.guard()
        if require_no_overlapping_addons(ctx.executable, hashes) != preserved_overlays:
            raise ValueError("Managed add-on ownership changed during NeuralHub preparation.")
        replaced_addons = []
        from bridge_migration import mark_installed, restore_snapshot
        backup = backup_install_conflicts(ctx.executable, deployment_hashes)
        snapshot = backup.get("snapshot")
        if snapshot:
            meta["migration_snapshot"] = snapshot
        progress("Installing verified NeuralHub runtime, HIP7 pair and scoped Cabinet compatibility…")
        try:
            with _transaction(ctx, payload=payload, hashes=deployment_hashes, sources=sources, metadata=meta) as tx:
                try:
                    installed = tx.install(replace_orphan=True)
                    verify_installed(ctx.executable.parent)
                    verify_live_payload(ctx.executable.parent, installed)
                    if require_no_overlapping_addons(ctx.executable, hashes) != preserved_overlays:
                        raise ValueError("Managed add-on overlay changed during NeuralHub integration.")
                    if snapshot:
                        mark_installed(Path(snapshot))
                except Exception as error:
                    try:
                        if tx.status():
                            tx.restore()
                    except Exception as recovery_error:
                        raise ValueError(f"NeuralHub installation stopped: {error}. Automatic recovery stopped: "
                                         f"{recovery_error}. Keep the journals and run managed recovery.") from error
                    raise
        except Exception as error:
            if snapshot and not active(ctx.executable):
                restored = restore_snapshot(Path(snapshot))
                if restored["blocked"]:
                    raise ValueError(f"{error}. Original files retained at {snapshot}; recovery is pending.") from error
            raise
    wrapper = ctx.executable.parent / "amdnr-linux/run.sh"
    return {"installed": True, "selected_runtime": runtime, "host_version": host,
            "installed_proxy": PROXY, "exe": str(ctx.executable), "steam_modified": False,
            "replaced_addons": replaced_addons, "migration_snapshot": snapshot,
            "preserved_addon_overlays": sorted(name for name in hashes
                                               if name.casefold() in preserved_overlays),
            "launch_option_preview": f'"{wrapper}" %command%', "rendering_verified": False,
            "warning": "Compatibility files installed. Launch via Steam to verify model initialization and rendering."}


def installed_context(exe: Path, record: dict):
    meta = record["metadata"]
    ctx = neuralhub_steam.resolve(exe, appid=meta["appid"], proton=Path(meta["proton"]),
                                client=Path(meta["steam_client"]))
    if str(ctx.prefix) != record.get("prefix"):
        raise ValueError("The original NeuralHub Steam prefix no longer resolves. Keep the recovery journals.")
    return ctx


def restore(exe: Path, *, force: bool = False) -> dict:
    record = state(exe)
    if not record or record.get("phase") == "restored":
        raise ValueError("No managed NeuralHub install to restore.")
    ctx = installed_context(exe, record)
    progress("Restoring NeuralHub-managed game files and scoped Proton settings…")
    with _transaction(ctx) as tx:
        restored = tx.restore(preserve_replaced_configs=True, **({"force_owned": True} if force else {}))
    return {"removed": True, "steam_modified": False,
            "preserved_configs": restored.get("preserved_configs", {}),
            "warning": "Steam launch options were not changed."}
