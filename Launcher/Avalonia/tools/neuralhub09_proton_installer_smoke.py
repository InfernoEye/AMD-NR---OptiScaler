#!/usr/bin/env python3
"""Manually approved experiment: launch ORIGINAL NeuralHub 0.9 setup in a disposable Proton prefix.

This is NOT a security sandbox: Wine programs may access host files via
drive mappings. Never run this script with elevated privileges.
No game executable, live Steam prefix, or Proton installation is modified
by the launcher itself. This runs publisher code only after explicit consent.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

LOCAL_TEST_SHA256 = "a8923446226db558c1c4662e0308b37ec9bf17f0c89a6fd70703e0b67f4d8df4"
MAX_INSTALLER_BYTES = 2 * 1024 * 1024 * 1024


def file_sha256(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def validate(installer: Path, proton: Path) -> tuple[Path, Path, str]:
    if os.geteuid() == 0:
        raise ValueError("Refusing to run as root.")
    if (not installer.is_file() or installer.is_symlink() or
            not installer.name.lower().endswith(".exe") or
            not 64 <= installer.stat().st_size <= MAX_INSTALLER_BYTES):
        raise ValueError("Select an existing, regular installer .exe in the allowed size range.")
    with installer.open("rb") as source:
        if source.read(2) != b"MZ":
            raise ValueError("Installer is not a PE-format file.")
    digest = file_sha256(installer)
    if digest != LOCAL_TEST_SHA256:
        raise ValueError("Installer differs from the specific locally inventoried NeuralHub 0.9 setup; rerun preflight and review.")
    if (not proton.is_file() or proton.is_symlink() or
            proton.name != "proton" or not os.access(proton, os.X_OK)):
        raise ValueError("Select a regular executable Proton runner named proton.")
    return installer, proton, digest


def classify_installer_logs(stdout: str, stderr: str, returncode: int) -> dict:
    """A parent exit code is insufficient when Wine subprocesses abort."""
    log = stdout + "\n" + stderr
    missing_api = []
    for line in log.splitlines():
        if "unimplemented function" in line.casefold():
            clipped = line.strip()[:500]
            if clipped not in missing_api:
                missing_api.append(clipped)
    if missing_api:
        return {
            "status": "wine_unimplemented_api",
            "installer_completed": False,
            "missing_api_errors": missing_api[:20],
            "reason": "A Wine process aborted on an unimplemented API, even if the parent setup returned 0.",
        }
    if returncode != 0:
        return {
            "status": "installer_nonzero_exit",
            "installer_completed": False,
            "missing_api_errors": [],
            "reason": "The installer entry process returned a nonzero exit code.",
        }
    return {
        "status": "installer_exited",
        "installer_completed": "unverified",
        "missing_api_errors": [],
        "reason": "Parent setup exited 0; this is not proof installation completed or NeuralHub initialized.",
    }


def run_smoke(installer: Path, proton: Path, *, execute: bool = False,
              acknowledge_host_access: bool = False, timeout: int = 180) -> dict:
    installer, proton, digest = validate(installer.expanduser(), proton.expanduser())
    if not 30 <= timeout <= 600:
        raise ValueError("Timeout must be between 30 and 600 seconds.")
    if execute and not acknowledge_host_access:
        raise ValueError("--execute requires --acknowledge-host-access; Wine installers are not sandboxed.")
    preview = {
        "installer": str(installer.absolute()), "local_sha256": digest,
        "proton": str(proton.absolute()),
        "publisher_verified": False, "game_files_modified_by_script": False,
        "real_steam_prefix_modified_by_script": False,
        "proton_files_modified_by_script": False,
        "important": ("Installer runs unmodified under Proton; unlike a security sandbox, "
                      "Wine may access other user files through drive mappings. "
                      "The launcher does not redirect an installer away from host access."),
    }
    if not execute:
        return {**preview, "status": "dry_run", "installer_executed": False}
    with tempfile.TemporaryDirectory(prefix="neuralhub09-proton-") as work:
        scratch = Path(work)
        staged = scratch / installer.name
        shutil.copy2(installer, staged)
        if file_sha256(staged) != digest:
            raise ValueError("Copied installer checksum mismatch.")
        compat = scratch / "compatdata"
        compat.mkdir(mode=0o700)
        env = os.environ.copy()
        env.update({
            "HOME": str(scratch),
            "XDG_CACHE_HOME": str(scratch / "cache"),
            "XDG_CONFIG_HOME": str(scratch / "config"),
            "STEAM_COMPAT_DATA_PATH": str(compat),
            "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(Path.home() / ".steam/root"),
            "SteamAppId": "0", "SteamGameId": "0",
            "WINEPREFIX": str(compat / "pfx"), "WINEARCH": "win64",
            "WINEDEBUG": "-all,+loaddll",
        })
        command = [str(proton.absolute()), "run", str(staged)]
        try:
            completed = subprocess.run(
                command, cwd=scratch, env=env, capture_output=True,
                text=True, errors="replace", timeout=timeout, check=False)
            classification = classify_installer_logs(
                completed.stdout, completed.stderr, completed.returncode)
            result = {
                **classification,
                "returncode": completed.returncode,
                "stdout_tail": completed.stdout[-2500:],
                "stderr_tail": completed.stderr[-4500:],
            }
        except subprocess.TimeoutExpired as error:
            result = {
                "status": "timeout",
                "timeout_seconds": timeout,
                "warning": "Installer process exceeded timeout; inspect for orphaned children before re-running.",
                "stdout_tail": str(error.stdout or b"")[-1000:],
                "stderr_tail": str(error.stderr or b"")[-1000:],
            }
        # The temp prefix is deliberately deleted; we do not claim a persistent
        # product install or that NeuralHub actually initialized.
        return {**preview, **result, "installer_executed": True,
                "temporary_prefix": True, "persistent_install": False,
                "neuralhub_initialized": "not_tested"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installer", required=True, type=Path)
    parser.add_argument("--proton", required=True, type=Path)
    parser.add_argument("--execute", action="store_true",
                        help="Run the original executable in disposable Proton compatdata")
    parser.add_argument("--acknowledge-host-access", action="store_true",
                        help="Explicit consent: Wine programs can access host user files")
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    try:
        result = run_smoke(args.installer, args.proton, execute=args.execute,
                           acknowledge_host_access=args.acknowledge_host_access,
                           timeout=args.timeout)
    except (ValueError, OSError) as exc:
        print(json.dumps({"status": "preflight_error", "error": str(exc)}))
        return 1
    print(json.dumps(result, indent=2))
    return 0 if result["status"] in ("dry_run", "installer_exited") else 1


if __name__ == "__main__":
    sys.exit(main())
