#!/usr/bin/env python3
"""Run the ORIGINAL NeuralHub 0.9 manager using an independent DComp-enabled Wine.

This is an isolated alternative to a Proton installation whose Microsoft
WebView2 window remains entirely white. A D2D1/DirectComposition-capable Wine
build is needed; stock Wine's missing DComp features are not fixed by flags.

The launcher copies the existing lab prefix BEFORE executing Wine. Source
Proton prefix, Steam prefixes and game files are never intentionally written.
WARNING: Wine is not a security sandbox and mapped Z: can expose host files.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

# Allow invocation both as "python tools/script.py" and package import.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import neuralhub09_persistent_proton_lab as lab

CLONE_NAME = "neuralhub09-dcomp-wow64-v2"
MARKER = ".neuralhub09-dcomp-clone.json"
MAX_SECONDS = 3600


def location() -> Path:
    return Path.home() / ".cache/amdnr-linux" / CLONE_NAME


def _digest(path: Path) -> str:
    return lab.checksum(path)


def _assert_dir(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"Missing, symlinked or invalid private lab: {path}")


def _check_cloned_manager(prefix: Path, relative: Path, expected_digest: str) -> Path:
    manager = prefix / relative
    # A symlink in any parent of manager could redirect vendor writes back
    # into the original Proton lab or a real Steam installation.
    if (manager.is_symlink() or not manager.is_file()
            or not manager.resolve().is_relative_to(prefix.resolve())
            or _digest(manager) != expected_digest):
        raise ValueError("Cloned manager is missing, redirected or modified.")
    return manager


def prepare_clone() -> dict:
    """Full independent prefix copy; refuse any ambiguous partial results."""
    source = lab.lab_location()
    lab._safe_lab(source)
    metadata = lab._read_marker(source)
    if metadata.get("installer_sha256") != lab.KNOWN_LOCAL_SHA256:
        raise ValueError("Source is not the original checksum-pinned 0.9 lab.")
    source_manager = lab.installed_manager(source)
    source_prefix = source / "compatdata/pfx"
    _assert_dir(source_prefix)
    relative = source_manager.relative_to(source_prefix)
    digest = _digest(source_manager)
    root = location()
    base = root.parent
    if base.is_symlink() or root.is_symlink():
        raise ValueError("Refusing symlinked DComp clone root.")
    if root.exists():
        _assert_dir(root)
        marker = root / MARKER
        if marker.is_symlink() or not marker.is_file():
            raise ValueError("Unmarked DComp lab exists; refusing reuse.")
        receipt = json.loads(marker.read_text(encoding="utf-8"))
        if (receipt.get("lab") != CLONE_NAME or
                receipt.get("source_installer_sha256") != lab.KNOWN_LOCAL_SHA256 or
                receipt.get("manager_relative_path") != str(relative) or
                receipt.get("manager_sha256") != digest):
            raise ValueError("DComp clone marker/source mismatch; refusing reuse.")
        prefix = root / "pfx"
        _assert_dir(prefix)
        manager = _check_cloned_manager(prefix, relative, digest)
        return {"status": "dcomp_clone_reused", "root": str(root),
                "prefix": str(prefix), "manager": str(manager),
                "source_prefix_unmodified_by_clone": True}
    base.mkdir(parents=True, exist_ok=True)
    root.mkdir(mode=0o700)
    # Copy, NEVER hardlink: Wine rewrites registry, caches, and sometimes
    # installed runtimes on first run. Symlinks such as c: and z: remain
    # symlinks (not traversed while copying).
    pending = Path(tempfile.mkdtemp(prefix=".pfx-copy-", dir=root))
    try:
        temporary = pending / "pfx"
        shutil.copytree(source_prefix, temporary, symlinks=True)
        manager = _check_cloned_manager(temporary, relative, digest)
        (root / "logs").mkdir(mode=0o700)
        # Atomic promotion, then receipt. Any crash before marker safely
        # fails closed instead of silently resuming a partial prefix.
        temporary.rename(root / "pfx")
        receipt = {
            "lab": CLONE_NAME,
            "source_installer_sha256": lab.KNOWN_LOCAL_SHA256,
            "manager_relative_path": str(relative),
            "manager_sha256": digest,
            "created_unix": int(time.time()),
            "source_prefix": str(source_prefix),
            "steam_prefix_modified_by_launcher": False,
        }
        (root / MARKER).write_text(
            json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    finally:
        if pending.exists():
            shutil.rmtree(pending)
    return {"status": "dcomp_clone_created", "root": str(root),
            "prefix": str(root / "pfx"), "manager": str(root / "pfx" / relative),
            "source_prefix_unmodified_by_clone": True}


def _webview_win8(prefix: Path) -> bool:
    """Check that the special WebView2 app override survived Wine prefix upgrade."""
    regfile = prefix / "user.reg"
    if regfile.is_symlink() or not regfile.is_file():
        return False
    section = False
    for line in regfile.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("["):
            section = "AppDefaults" in line and "msedgewebview2.exe" in line
        elif section and line.strip() == '"Version"="win8"':
            return True
    return False


def _wine_exe(wine: Path) -> Path:
    path = Path(wine).expanduser().absolute()
    if (path.is_symlink() or not path.is_file() or
            not os.access(path, os.X_OK) or path.name not in ("wine", "wine64")):
        raise ValueError("Choose a real executable wine/wine64 from a separate DComp-capable Wine build.")
    with path.open("rb") as f:
        header = f.read(4)
    if not (header == b"\x7fELF" or header.startswith(b"#!")):
        raise ValueError("Wine runner is not an ELF program or executable wrapper.")
    return path


def _cmd(command: list[str], env: dict, cwd: Path, log: Path,
         timeout: int) -> dict:
    with log.open("w", encoding="utf-8", errors="replace") as out:
        try:
            done = subprocess.run(command, env=env, cwd=cwd,
                                  stdout=out, stderr=subprocess.STDOUT,
                                  check=False, timeout=timeout)
            rc = done.returncode
            status = "exited"
        except subprocess.TimeoutExpired:
            rc = None
            status = "timed_out"
    with log.open("rb") as f:
        f.seek(max(0, log.stat().st_size - 10000))
        tail = f.read().decode("utf-8", errors="replace")
    # Wine may return 0 after a *failed* syswow64 bootstrap, or a child
    # process may stay running. The vendor manager must not launch after
    # this known fatal Windows loader condition.
    missing_wow64 = (
        "syswow64" in tail.casefold()
        and "ntdll.dll" in tail.casefold()
        and ("c0000135" in tail.casefold() or "failed to load" in tail.casefold())
    )
    return {"status": "missing_wow64_ntdll" if missing_wow64 else status,
            "exit_code": rc, "log": str(log),
            "missing_wow64_ntdll": missing_wow64,
            "output_tail": tail[-3500:]}


def inspect_clone() -> dict:
    """Read-only evidence from the isolated DComp clone; never launch Wine.

    Include the real publisher manager logs for every Windows user (a
    non-Proton Wine server can choose a different Windows username), not
    just the original steamuser path copied from Proton. Do not recurse
    through WebView2 caches or expose credential-bearing browser files.
    """
    root = location()
    _assert_dir(root)
    marker = root / MARKER
    if marker.is_symlink() or not marker.is_file():
        raise ValueError("Unmarked DComp lab; refusing to inspect unknown files.")
    receipt = json.loads(marker.read_text(encoding="utf-8"))
    if receipt.get("lab") != CLONE_NAME:
        raise ValueError("Unexpected DComp lab marker.")
    prefix = root / "pfx"
    _assert_dir(prefix)
    users = prefix / "drive_c/users"
    _assert_dir(users)
    original_manager = prefix / receipt["manager_relative_path"]
    if not original_manager.is_file() or original_manager.is_symlink():
        raise ValueError("DComp clone's original manager is missing.")
    managers = []
    for user in sorted(users.iterdir()):
        if user.is_symlink() or not user.is_dir():
            continue
        base = user / "AppData/Local/Danielblnc/NeuralHub"
        log = base / "logs/manager.log"
        record = {"windows_user": user.name,
                  "manager_exe_present": (base / "neuralhub.exe").is_file()}
        if log.is_file() and not log.is_symlink():
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 24000))
                data = stream.read().decode("utf-8", errors="replace")
            record.update({"vendor_manager_log": str(log),
                           "vendor_manager_log_bytes": log.stat().st_size,
                           "vendor_manager_log_mtime_ns": log.stat().st_mtime_ns,
                           "vendor_manager_log_tail": data[-6500:]})
        else:
            record["vendor_manager_log"] = None
        managers.append(record)
    crash_reports = []
    for user in sorted(users.iterdir()):
        if user.is_symlink() or not user.is_dir():
            continue
        local = user / "AppData/Local"
        if not local.is_dir() or local.is_symlink():
            continue
        for app in local.iterdir():
            if (app.is_symlink() or not app.is_dir() or
                    "neuralhub" not in app.name.casefold()):
                continue
            folder = app / "EBWebView/Crashpad/reports"
            if not folder.is_dir() or folder.is_symlink():
                continue
            reports = []
            for item in folder.iterdir():
                if item.is_file() and not item.is_symlink() and item.suffix == ".dmp":
                    reports.append((item.stat().st_mtime_ns, item.name))
            for timestamp, name in sorted(reports, reverse=True)[:5]:
                crash_reports.append({"windows_user": user.name,
                                      "file": name, "mtime_ns": timestamp})
    run_log = root / "logs/neuralhub-dcomp-manager.log"
    if run_log.is_file() and not run_log.is_symlink():
        with run_log.open("rb") as stream:
            stream.seek(max(0, run_log.stat().st_size - 12000))
            raw = stream.read().decode("utf-8", errors="replace")
        launcher_log = {"path": str(run_log), "bytes": run_log.stat().st_size,
                        "tail": raw[-4000:]}
    else:
        launcher_log = {"path": str(run_log), "exists": False}
    return {
        "status": "dcomp_clone_read_only_diagnostics",
        "prefix": str(prefix),
        "wine_window_verified": False,
        "vendor_logs_by_windows_user": managers,
        "webview_crash_reports": crash_reports[:12],
        "wine_launcher_log": launcher_log,
        "next_action": ("If original steamuser log has not changed and another "
                        "Windows user folder has appeared, investigate Wine "
                        "username mapping; otherwise inspect WebView2 failures."),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inspect", action="store_true",
                   help="Read-only diagnostics for prior isolated patched Wine run; no vendor execution")
    args = p.parse_args()
    if not args.inspect:
        p.error("Experimental DComp execution retired; use the integrated NeuralHub manager. --inspect remains available.")
    try:
        report = inspect_clone()
    except (ValueError, OSError, json.JSONDecodeError) as error:
        report={"status":"dcomp_wine_error","error":str(error)}
    print(json.dumps(report,ensure_ascii=False))
    return 0 if report.get("status") in (
        "dcomp_manager_exit_unverified",
        "dcomp_clone_read_only_diagnostics") else 1


if __name__ == "__main__":
    sys.exit(main())
