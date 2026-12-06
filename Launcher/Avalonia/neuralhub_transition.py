"""Durable runtime switch coordinator for the legacy and NeuralHub installers.

Only mutate through each installer's own ownership records. The outer journal
selects a rollback package; it never grants ownership of game/prefix files.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import tempfile

from tools import neuralhub09_cabinet_transaction as files
from tools import neuralhub09_managed_lifecycle as lifecycle
from tools import neuralhub09_r30_preflight as check

MARKER = ".amdnr-runtime-switch.json"


@contextmanager
def operation(cache: Path, exe: Path):
    root = cache / "game-operation-locks"
    key = hashlib.sha256(str(exe.resolve().parent).encode()).hexdigest()
    slot = root / key
    slot.mkdir(parents=True, mode=0o700, exist_ok=True)
    if root.is_symlink():
        raise ValueError(f"Redirected operation lock: {root}")
    with lifecycle.lock(slot):
        yield


def pending_switch(exe: Path) -> dict | None:
    root = exe.resolve().parent
    path = root / MARKER
    if not (path.exists() or path.is_symlink()):
        return None
    data = json.loads(check.checked(root, MARKER, maximum=65_536).read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("schema") != 1
            or data.get("executable") != str(exe.resolve())
            or data.get("root_identity") != [root.stat().st_dev, root.stat().st_ino]
            or data.get("phase") not in ("prepared", "removing", "installing", "rolling_back", "target_installed")
            or not isinstance(data.get("old"), dict) or not isinstance(data.get("target"), dict)):
        raise ValueError(f"Invalid runtime switch journal: {path}")
    return data


def require_idle(exe: Path) -> None:
    if pending_switch(exe):
        raise ValueError("An interrupted runtime switch must be recovered before another installation operation.")


def _save(exe, journal, phase):
    journal["phase"] = phase
    files.atomic_json(exe.parent / MARKER, journal)


def _clear(exe):
    path = exe.parent / MARKER
    if path.resolve(strict=True) != exe.parent / MARKER:
        raise ValueError(f"Redirected runtime switch journal: {path}")
    path.unlink()
    files.sync_dir(exe.parent)


def _matching(report, selection):
    return (report.get("installed_host_version"), report.get("installed_runtime")) == (selection.get("host"), selection.get("runtime"))


def _prior(exe, report):
    import community_bridge as bridge
    import neuralhub_game as modern
    host, runtime = report.get("installed_host_version"), report.get("installed_runtime")
    proxy = report.get("installed_proxy")
    if not (host and runtime and proxy):
        raise ValueError("The installed runtime and its owner could not be verified; use managed recovery.")
    result = {"host": host, "runtime": runtime, "proxy": proxy}
    if bridge.is_neuralhub(runtime):
        record = modern.state(exe)
        result.update(workspace=record["metadata"]["workspace"], proton=record["metadata"]["proton"],
                      appid=record["metadata"]["appid"], steam_client=record["metadata"]["steam_client"])
    else:
        result["experimental_hip7"] = bridge.experimental_hip7_receipt(exe.parent) is not None
    return result


def _source(exe, choice):
    import community_bridge as bridge
    import neuralhub_steam
    host, runtime = bridge.validate_pair(choice["host"], choice["runtime"])
    if bridge.is_neuralhub(runtime):
        from neuralhub_prepare import verify_prepared
        ctx = neuralhub_steam.resolve(exe, appid=choice["appid"], proton=Path(choice["proton"]),
                                    client=Path(choice["steam_client"]))
        workspace = Path(choice["workspace"])
        if workspace.is_symlink() or workspace.resolve().parent != (bridge.cache_dir() / "neuralhub-game").resolve():
            raise ValueError("Unsafe NeuralHub recovery cache path.")
        try:
            assets = verify_prepared(workspace, host, runtime, proton=ctx.proton)
        except (OSError, ValueError, RuntimeError) as error:
            raise ValueError(f"Missing or damaged rollback preparation for {host} / {runtime}: {error}. "
                             "Restore the preparation cache before switching, or uninstall first.") from error
        return ctx, {**assets, "workspace": str(workspace)}
    package = bridge.prepared_path(runtime, host, experimental_hip7=bool(choice.get("experimental_hip7")))
    if not bridge.package_is_ready(package, runtime, host):
        raise ValueError(f"Prepare the verified rollback package for AMDNR {host} / {runtime} before switching.")
    if not (bridge.source_path() / "linux/manage.py").is_file():
        raise ValueError("The verified legacy manager is missing. Prepare the original runtime before switching.")
    return None


def _ensure_legacy_rollback(exe, choice, compiler=None):
    """Prepare a missing old-runtime package before any live game mutation."""
    import community_bridge as bridge
    if bridge.is_neuralhub(choice["runtime"]):
        return
    host, runtime = choice["host"], choice["runtime"]
    experimental = bool(choice.get("experimental_hip7"))
    package = bridge.prepared_path(runtime, host, experimental_hip7=experimental)
    if bridge.package_is_ready(package, runtime, host) and (bridge.source_path() / "linux/manage.py").is_file():
        return
    from neuralhub_prepare import _compiler
    selected = _compiler(exe, compiler)
    if package.exists() or package.is_symlink():
        if not package.is_dir() or any(p.is_symlink() for p in (package, *package.parents)):
            raise ValueError("Unsafe rollback package path: " + str(package))
        retired = Path(tempfile.mkdtemp(prefix="retired-rollback-", dir=package.parent))
        package.rename(retired / package.name)
    from neuralhub_game import progress
    progress(f"Preparing verified rollback package for AMDNR {host} / {runtime} before changing the game…")
    bridge.prepare(selected, runtime, host, experimental_hip7=experimental)


def _install(exe, choice, source):
    import community_bridge as bridge
    import neuralhub_game as modern
    if bridge.is_neuralhub(choice["runtime"]):
        ctx, assets = source
        return modern.install(ctx, choice["host"], choice["runtime"], assets)
    return bridge._install_legacy(exe, True, choice["runtime"], host=choice["host"], proxy=choice["proxy"],
                                  replace_existing=True,
                                  experimental_hip7=bool(choice.get("experimental_hip7")))


def _remove(exe, choice):
    import community_bridge as bridge
    import neuralhub_game as modern
    if bridge.is_neuralhub(choice["runtime"]):
        # An approved switch/recovery must preserve externally changed owned files.
        return modern.restore(exe, force=True)
    # The upstream manager restores legacy HIP/compiler state before we
    # activate NeuralHub. Quarantine-only fallback is not safe during a switch.
    return bridge._remove_legacy(exe, True, restore_previous=False, force=True,
                                 keep_migration=True, allow_fallback=False)


def recover(exe: Path, journal: dict) -> dict:
    import community_bridge as bridge
    exe = exe.resolve(strict=True)
    old, target = journal["old"], journal["target"]
    report = bridge.status(exe)
    if journal["phase"] == "target_installed" and _matching(report, target) and report.get("community_installed"):
        _clear(exe)
        return {"recovered": True, "completed_switch": True, "steam_modified": False}
    if journal["phase"] == "prepared" and _matching(report, old):
        _clear(exe)
        return {"recovered": True, "completed_switch": False, "steam_modified": False}
    # A previous recovery may have reinstalled the old runtime but stopped
    # before clearing the journal. Only classify exact owned installations.
    source = _source(exe, old)
    if report.get("community_installed"):
        if _matching(report, old):
            # A present wrapper does not prove that removal didn't start.
            _remove(exe, old)
        elif _matching(report, target):
            _remove(exe, target)
        else:
            raise ValueError("Unknown install occupies the game after the switch; no files were removed.")
    _save(exe, journal, "rolling_back")
    from bridge_migration import pending_snapshot, recover_pending
    if pending_snapshot(exe) is not None:
        restored = recover_pending(exe)
        if restored.get("blocked"):
            raise ValueError("Original conflicting files remain in the migration snapshot: " +
                             ", ".join(restored["blocked"][:8]))
    _install(exe, old, source)
    _clear(exe)
    return {"recovered": True, "completed_switch": False, "steam_modified": False}


def switch(exe: Path, host: str, runtime: str, *, proton=None, appid=None, model=None, compiler=None) -> dict:
    import community_bridge as bridge
    import neuralhub_game as modern
    import neuralhub_steam
    from launcher_maintenance import _ensure_not_running

    exe = exe.resolve(strict=True)
    require_idle(exe)
    _ensure_not_running(exe)
    report = bridge.status(exe)
    if not report.get("community_installed") or report.get("migration_pending") or report.get("recovery_pending"):
        raise ValueError("A managed installed runtime is required; recover any interrupted operation first.")
    old = _prior(exe, report)
    target = {"host": host, "runtime": runtime, "proxy": old["proxy"]}
    if bridge.is_neuralhub(runtime):
        ctx = neuralhub_steam.resolve(exe, proton=proton, appid=appid)
        assets = modern.prepare(bridge.cache_dir(), ctx, host, runtime, compiler=compiler, model=model, approved=True)
        target.update(proxy=modern.PROXY, workspace=assets["workspace"], appid=ctx.appid,
                      proton=str(ctx.proton), steam_client=str(ctx.client))
        target_source = (ctx, assets)
        # Reject overlaps before creating the switch journal or removing the old runtime.
        modern.require_no_overlapping_addons(exe, assets["hashes"])
    else:
        if bridge.is_neuralhub(old["runtime"]):
            target["proxy"] = "auto"
        target_source = _source(exe, target)
    _ensure_legacy_rollback(exe, old, compiler)
    _source(exe, old)
    st = exe.parent.stat()
    journal = {"schema": 1, "executable": str(exe), "root_identity": [st.st_dev, st.st_ino],
               "old": old, "target": target}
    _save(exe, journal, "prepared")
    try:
        _save(exe, journal, "removing")
        removed = _remove(exe, old)
        _save(exe, journal, "installing")
        result = _install(exe, target, target_source)
        _save(exe, journal, "target_installed")
        _clear(exe)
    except Exception as error:
        try:
            recover(exe, journal)
        except Exception as rollback_error:
            raise ValueError(f"Runtime switch stopped: {error}. Rollback requires attention: {rollback_error}. "
                             f"Keep the journal at {exe.parent / MARKER} and use managed recovery.") from error
        raise ValueError(f"Runtime switch failed; managed recovery completed: {error}") from error
    return {**result, "updated": True, "old_runtime": old["runtime"], "old_host_version": old["host"],
            "previous_runtime_recovery": removed, "rendering_verified": False}
