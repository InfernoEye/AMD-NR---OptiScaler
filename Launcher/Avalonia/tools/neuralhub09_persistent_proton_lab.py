#!/usr/bin/env python3
"""Persistent disposable *test* Proton environment for the original NeuralHub 0.9 setup.

Unlike the earlier smoke test this preserves an isolated test prefix,
process logs and installed-file inventory after setup exits.
Applies Wine's per-process Windows 8 workaround ONLY to
msedgewebview2.exe; never changes the general prefix Windows version.

WARNING: Wine is NOT a security sandbox. Vendor code can access host
user files through mapped drives. Do not select real Steam/game paths
in the setup GUI. Do not run with elevated privileges.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

KNOWN_LOCAL_SHA256 = "a8923446226db558c1c4662e0308b37ec9bf17f0c89a6fd70703e0b67f4d8df4"
KNOWN_LOCAL_SIZE = 30925039
LAB_NAME = "neuralhub09-webview-lab-v1"
MARKER_NAME = ".neuralhub09-lab.json"
WEBVIEW_REG_KEY = r"HKCU\Software\Wine\AppDefaults\msedgewebview2.exe"
INTERESTING = ("neuralhub", "danielblnc", "dlssnr", "dlss-nr")
WEBVIEW_FILES = ("msedgewebview2.exe", "webview2loader.dll")
MAX_INVENTORY = 150


def checksum(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def lab_location() -> Path:
    return Path.home() / ".cache" / "amdnr-linux" / LAB_NAME


def _safe_lab(root: Path, *, workspace: Path | None = None) -> None:
    base = workspace if workspace is not None else Path.home() / ".cache" / "amdnr-linux"
    if root != base / LAB_NAME:
        raise ValueError("Unexpected lab directory.")
    if workspace is not None and (not workspace.is_absolute() or not workspace.is_dir()
                                  or workspace.stat().st_uid != os.getuid()
                                  or workspace.stat().st_mode & 0o077):
        raise ValueError("Isolated vendor workspace must be owned and private.")
    for candidate in (base, *base.parents, root, root / "compatdata", root / "home",
                      root / "compatdata/pfx", root / "logs", root / "input"):
        if candidate.is_symlink():
            raise ValueError("Refusing symlinked lab path.")


def _environment(root: Path) -> dict:
    env = os.environ.copy()
    env.update({
        "HOME": str(root / "home"),
        "XDG_CACHE_HOME": str(root / "home" / ".cache"),
        "XDG_CONFIG_HOME": str(root / "home" / ".config"),
        "STEAM_COMPAT_DATA_PATH": str(root / "compatdata"),
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(Path.home() / ".steam" / "root"),
        "WINEPREFIX": str(root / "compatdata" / "pfx"),
        "WINEARCH": "win64",
        "SteamAppId": "0", "SteamGameId": "0",
        "WINEDEBUG": "-all,+err,+warn,+process",
        # WebView2 rendering diagnostics. Avoid adding Chromium switches
        # that could override publisher choices or mask the crash.
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS":
            "--enable-logging --v=0 --log-file=C:\\neuralhub09-webview.log",
    })
    return env


def _isolated_environment(root: Path) -> dict:
    env = _environment(root)
    immutable = ("STEAM_COMPAT_DATA_PATH", "STEAM_COMPAT_CLIENT_INSTALL_PATH",
                 "WINEPREFIX", "WINEARCH", "WINEDEBUG")
    return {k: v for k, v in env.items() if k in immutable or not k.startswith(
        ("WINE", "PROTON_", "STEAM_COMPAT_", "AMDNR_", "LD_"))}


def _read_marker(root: Path) -> dict:
    marker = root / MARKER_NAME
    if not marker.is_file() or marker.is_symlink():
        raise ValueError("Missing or unsafe lab marker; do not operate on unknown prefix.")
    data = json.loads(marker.read_text(encoding="utf-8"))
    if data.get("lab") != LAB_NAME:
        raise ValueError("Unexpected lab marker.")
    return data


def _verify_installer(installer: Path, identity: tuple[str, str, int]) -> None:
    name, expected, size = identity
    if (not re.fullmatch(r"NeuralHub_v[0-9]{1,6}(?:\.[0-9]{1,6}){2}_setup\.exe", name)
            or not re.fullmatch(r"[a-f0-9]{64}", expected) or not 0 < size <= 256 * 1024**2
            or any(path.is_symlink() for path in (installer, *installer.parents))
            or not installer.is_file() or installer.name != name or installer.stat().st_size != size):
        raise ValueError("Installer is not the expected existing regular setup file.")
    with installer.open("rb") as source:
        if source.read(2) != b"MZ":
            raise ValueError("Installer is not Windows PE-format.")
    if checksum(installer) != expected:
        raise ValueError("Installer differs from the specific previously inventoried file.")


def prepare(installer: Path, proton: Path, *, workspace: Path | None = None,
            setup_identity: tuple[str, str, int] | None = None) -> tuple[Path, dict]:
    if os.geteuid() == 0:
        raise ValueError("Refusing to run as root.")
    installer = installer.expanduser()
    proton = proton.expanduser()
    if setup_identity is not None and workspace is None:
        raise ValueError("A selected installer asset requires a new private workspace.")
    identity = setup_identity or ("NeuralHub_v0.9.0_setup.exe", KNOWN_LOCAL_SHA256, KNOWN_LOCAL_SIZE)
    _verify_installer(installer, identity)
    if (proton.is_symlink() or not proton.is_file() or
            proton.name != "proton" or not os.access(proton, os.X_OK)):
        raise ValueError("Select an existing, executable Proton runner named proton.")
    root = lab_location() if workspace is None else workspace / LAB_NAME
    if workspace is None:
        _safe_lab(root)
    else:
        _safe_lab(root, workspace=workspace)
        if root.exists():
            raise ValueError("Production vendor lab must be new.")
    if root.exists():
        metadata = _read_marker(root)
        if metadata.get("installer_sha256") != KNOWN_LOCAL_SHA256 or metadata.get("proton") != str(proton.resolve()):
            raise ValueError("Lab already belongs to a different setup/Proton; inspect it first.")
        # Markers are local user-writable JSON: a reused lab must never be
        # able to redirect a consented vendor execution to another .exe.
        expected = root / "input" / installer.name
        if (installer.name != "NeuralHub_v0.9.0_setup.exe" or
                metadata.get("staged_installer") != str(expected) or
                expected.is_symlink() or not expected.is_file() or
                expected.stat().st_size != KNOWN_LOCAL_SIZE or
                checksum(expected) != KNOWN_LOCAL_SHA256):
            raise ValueError("Existing isolated lab installer is missing, modified, or redirected.")
        return root, metadata
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    (root / "home").mkdir(mode=0o700)
    (root / "compatdata").mkdir(mode=0o700)
    (root / "logs").mkdir(mode=0o700)
    (root / "input").mkdir(mode=0o700)
    staged = root / "input" / installer.name
    shutil.copy2(installer, staged)
    _verify_installer(staged, identity)
    metadata = {
        "lab": LAB_NAME,
        "proton": str(proton.resolve()), "installer_sha256": identity[1],
        "staged_installer": str(staged),
        "created_unix": int(time.time()),
        "game_directory": None,
        "real_steam_prefix": None,
    }
    (root / MARKER_NAME).write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return root, metadata


def _run_logged(command: list[str], env: dict, root: Path,
                log_name: str, timeout: int) -> dict:
    log_file = root / "logs" / log_name
    # Bound output on disk only by available space; Wine may be very chatty.
    with log_file.open("w", encoding="utf-8", errors="replace") as log:
        try:
            finished = subprocess.run(
                command, cwd=root, env=env, stdout=log,
                stderr=subprocess.STDOUT, timeout=timeout, check=False)
            rc = finished.returncode
            status = "exited"
        except subprocess.TimeoutExpired:
            rc = None
            status = "timed_out"
    try:
        # Logs can contain paths and other environment detail; remain local.
        with log_file.open("rb") as log:
            log.seek(max(0, log_file.stat().st_size - 10000))
            tail = log.read().decode("utf-8", errors="replace")
    except OSError:
        tail = ""
    alerts = [line[:420] for line in tail.splitlines()
              if any(x in line.lower() for x in
                     ("unimplemented function", "err:", "failed", "error", "exception"))]
    # The installer can spawn children which fail and exit before the
    # last few kilobytes of the parent log. Scan *all* lines for
    # unimplemented-function aborts; keep only a bounded sample.
    missing_calls = []
    loader_errors = []
    # Keep the loader's first and last relevant diagnostic lines: the exact
    # missing DLL can occur well before the process-exit tail. Only return
    # bounded excerpts, not a massive Wine trace.
    loader_markers = (
        "err:module:", "err:loaddll:", "library ", " not found",
        "failed to load", "failed to import", "import_dll",
        "status_dll_not_found", "c0000135",
    )
    with log_file.open("r", encoding="utf-8", errors="replace") as log:
        for line in log:
            folded = line.casefold()
            if "unimplemented function" in folded and len(missing_calls) < 20:
                missing_calls.append(line.strip()[:420])
            if any(marker in folded for marker in loader_markers):
                if len(loader_errors) < 40:
                    loader_errors.append(line.strip()[:480])
                elif len(loader_errors) < 60:
                    loader_errors.append(line.strip()[:480])
                else:
                    # Preserve the final 20 matches without losing initial
                    # dependency failures that show the root cause.
                    loader_errors.pop(40)
                    loader_errors.append(line.strip()[:480])
    return {"status": status, "returncode": rc, "log": str(log_file),
            "log_size_bytes": log_file.stat().st_size,
            "wine_unimplemented_function_errors": missing_calls,
            "wine_loader_errors": loader_errors,
            "alerts_tail": alerts[-15:], "output_tail": tail[-2500:]}


def inventory(root: Path, *, workspace: Path | None = None) -> dict:
    if workspace is None:
        _safe_lab(root)
    else:
        _safe_lab(root, workspace=workspace)
    metadata = _read_marker(root)
    drive = root / "compatdata" / "pfx" / "drive_c"
    matches: list[str] = []
    if drive.is_dir() and not drive.is_symlink():
        # User/AppData and the vendor's app come first; WebView2 has
        # hundreds of runtime files and must not hide NeuralHub results.
        webview_hits = 0
        for base in ("users", "Program Files", "Program Files (x86)"):
            folder = drive / base
            if not folder.is_dir() or folder.is_symlink():
                continue
            for current, dirs, files in os.walk(folder, followlinks=False):
                # Prevent following symlinked directories and excessive scans.
                dirs[:] = [d for d in dirs if not (Path(current) / d).is_symlink()]
                for name in files:
                    p = Path(current) / name
                    if p.is_symlink():
                        continue
                    relative = p.relative_to(drive).as_posix()
                    lower = relative.lower()
                    if any(token in lower for token in INTERESTING):
                        matches.append(relative)
                    elif name.lower() in WEBVIEW_FILES and webview_hits < 8:
                        matches.append(relative)
                        webview_hits += 1
                    if len(matches) >= MAX_INVENTORY:
                        break
                if len(matches) >= MAX_INVENTORY:
                    break
            if len(matches) >= MAX_INVENTORY:
                break
    logs = sorted(str(x) for x in (root / "logs").glob("*.log")
                  if x.is_file() and not x.is_symlink())
    return {
        "status": "lab_inventory", "lab_path": str(root),
        "proton": metadata["proton"],
        "installed_candidate_paths": sorted(matches),
        "inventory_truncated": len(matches) >= MAX_INVENTORY,
        "log_paths": logs, "prefix_exists": drive.is_dir(),
        "game_files_modified_by_script": False,
        "steam_prefix_modified_by_script": False,
        "installer_or_neuralhub_success": "not_inferred",
        "warning": "Wine isn't sandboxed; the test's vendor code might have host access.",
    }


def installed_manager(root: Path, *, workspace: Path | None = None,
                      setup_identity: tuple[str, str, int] | None = None) -> Path:
    """Find exactly one real manager executable in the marked vendor lab."""
    if workspace is None:
        _safe_lab(root)
    else:
        _safe_lab(root, workspace=workspace)
    metadata = _read_marker(root)
    if workspace is None:
        if metadata.get("installer_sha256") != KNOWN_LOCAL_SHA256:
            raise ValueError("Lab does not belong to the pinned NeuralHub 0.9 setup.")
    else:
        if setup_identity is None:
            raise ValueError("Fresh vendor lab requires a validated installer identity.")
        expected = root / "input" / setup_identity[0]
        if (metadata.get("installer_sha256"), metadata.get("staged_installer")) != (
                setup_identity[1], str(expected)):
            raise ValueError("Fresh vendor lab does not match the selected installer identity.")
        _verify_installer(expected, setup_identity)
    drive = root / "compatdata/pfx/drive_c"
    if not drive.is_dir() or drive.is_symlink():
        raise ValueError("The isolated NeuralHub Proton prefix has not been installed.")
    matches = []
    visited = 0
    for dirname in ("Program Files", "Program Files (x86)", "users"):
        base = drive / dirname
        if not base.is_dir() or base.is_symlink():
            continue
        for current, dirs, filenames in os.walk(base, followlinks=False):
            visited += 1
            if visited > 6000:
                raise ValueError("NeuralHub manager lookup exceeded the traversal limit.")
            dirs[:] = [name for name in dirs if not (Path(current) / name).is_symlink()]
            for name in filenames:
                if name.casefold() != "neuralhub.exe":
                    continue
                candidate = Path(current) / name
                if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size > 256 * 1024 * 1024:
                    raise ValueError("NeuralHub manager executable is unsafe.")
                with candidate.open("rb") as stream:
                    if stream.read(2) != b"MZ":
                        raise ValueError("NeuralHub manager executable is not a PE file.")
                matches.append(candidate)
                if len(matches) > 1:
                    raise ValueError("Ambiguous NeuralHub manager executables in isolated lab.")
    if not matches:
        raise ValueError("No NeuralHub.exe installed in isolated lab; run original setup first.")
    return matches[0]


def refresh_webview_profile(root: Path) -> bool:
    """Remove only isolated NeuralHub WebView2 cache, never model/runtime files.

    Explicitly destructive: browser-local preferences/session data may be lost.
    The original publisher's imported NeuralHub/data store is elsewhere.
    """
    _safe_lab(root)
    _read_marker(root)
    prefix = root / "compatdata" / "pfx"
    profile = (prefix / "drive_c/users/steamuser/AppData/Local" /
               "com.danielblnc.neuralhub" / "EBWebView")
    # Reject redirected directory components, even if the final path is absent.
    relative = profile.relative_to(prefix)
    parent = prefix
    if prefix.is_symlink():
        raise ValueError("Refusing symlinked NeuralHub Proton prefix.")
    for component in relative.parts[:-1]:
        parent = parent / component
        if parent.is_symlink():
            raise ValueError("Refusing symlinked WebView profile parent.")
    if profile.is_symlink():
        raise ValueError("Refusing symlinked WebView profile.")
    # Do not remove browser state when NeuralHub or its WebView2 children are
    # running. Do not terminate vendor processes or alter unrelated prefixes.
    proc = Path("/proc")
    for entry in proc.iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().lower()
        except (OSError, PermissionError):
            continue
        if (b"neuralhub.exe" in cmd or
            (b"msedgewebview2.exe" in cmd and b"com.danielblnc.neuralhub" in cmd)):
            raise ValueError("NeuralHub/WebView2 is still running; close it "
                             "before clearing its browser profile.")
    if not profile.exists():
        return False
    if not profile.is_dir():
        raise ValueError("Unexpected NeuralHub browser profile type.")
    shutil.rmtree(profile)
    if profile.exists():
        raise ValueError("NeuralHub WebView2 profile still exists after cleanup.")
    return True


def prepare_manager_bundle(root: Path, proton: Path, *, library_dirs=None) -> Path:
    """Prepare or verify the local compatibility cache before manager execution."""
    from tools import neuralhub09_linux_prepare as linux
    from tools import neuralhub09_launch_options as launch
    if library_dirs is None:
        library_dirs = (Path("/opt/rocm/lib"), Path("/opt/rocm/lib64"),
                        Path("/usr/lib"), Path("/usr/lib64"),
                        Path("/usr/lib/x86_64-linux-gnu"))
    candidates = set()
    for directory in library_dirs:
        for candidate in directory.glob("libamdhip64.so.7*"):
            if candidate.is_file():
                candidates.add(candidate.resolve())
    if len(candidates) != 1:
        raise ValueError("Expected one installed native ROCm HIP7 library; found "
                         + str(len(candidates)) + ".")
    native_hip = next(iter(candidates))
    key = hashlib.sha256((str(proton.resolve()) + "\n" +
                          checksum(native_hip)).encode()).hexdigest()[:24]
    bundle = root.parent / "neuralhub09-linux-bundles" / key
    if any(p.is_symlink() for p in (bundle, *bundle.parents)):
        raise ValueError("Redirected manager compatibility cache.")
    if not bundle.exists():
        linux.prepare(proton, native_hip, bundle, approved=True)
    launch.verify(bundle, proton)
    return bundle


def configure_game_drive(root: Path, executable: Path) -> str:
    """Map G: to the selected game's private deployment directory."""
    from uuid import uuid4
    executable = executable.absolute()
    folder = executable.parent
    if (folder != root.parent / "vendor-game"
            or any(p.is_symlink() for p in (executable, *executable.parents))
            or not executable.is_file() or executable.suffix.casefold() != ".exe"):
        raise ValueError("Invalid private NeuralHub game deployment target.")
    dos = root / "compatdata/pfx/dosdevices"
    if any(p.is_symlink() for p in (dos, *dos.parents)) or not dos.is_dir():
        raise ValueError("Invalid manager dosdevices directory.")
    drive = dos / "g:"
    if drive.is_symlink() and drive.resolve() != folder:
        drive.rename(dos / (".amdnr-previous-g-" + uuid4().hex))
    if not drive.is_symlink():
        if drive.exists():
            raise ValueError("G: in the manager prefix is not a drive mapping.")
        drive.symlink_to(folder, target_is_directory=True)
    # C: is the fixed Wine system drive. Use the same private deployment
    # directory, not a second executable whose installed loader we cannot capture.
    c_root = dos.parent / "drive_c"
    if any(p.is_symlink() for p in (c_root, *c_root.parents)):
        raise ValueError("Invalid manager C: directory.")
    c_root.mkdir(exist_ok=True)
    fallback = c_root / "AMDNR-Game"
    if fallback.is_symlink() and fallback.resolve() != folder:
        fallback.rename(c_root / (".amdnr-previous-game-" + uuid4().hex))
    if not fallback.is_symlink():
        if fallback.exists():
            fallback.rename(c_root / (".amdnr-previous-game-" + uuid4().hex))
        fallback.symlink_to(folder, target_is_directory=True)
    return "G:\\" + executable.name


def verify_game_drive(proton: Path, env: dict, root: Path, executable: Path,
                      *, verb: str) -> dict:
    """Check both aliases with the actual manager launch mode."""
    paths = {
        "g": "G:\\" + executable.name,
        "c": "C:\\AMDNR-Game\\" + executable.name,
    }
    verified = {}
    for key, target in paths.items():
        try:
            result = _run_logged(
                [str(proton), verb, "cmd.exe", "/d", "/c", "dir", target],
                env, root, "neuralhub-game-drive-" + key + ".log", 30)
            alias = (root / "compatdata/pfx" /
                     ("dosdevices/g:" if key == "g" else "drive_c/AMDNR-Game"))
            verified[key] = (result["status"] == "exited" and result["returncode"] == 0
                             and executable.name.casefold() in result.get("output_tail", "").casefold()
                             and alias.is_symlink() and alias.resolve() == executable.parent.resolve())
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            verified[key] = False
            print("NeuralHub game drive probe: " + str(error), file=sys.stderr, flush=True)
        print("NeuralHub " + target + (" verified inside Wine." if verified[key]
              else " not verified; see neuralhub-game-drive-" + key + ".log."),
              file=sys.stderr, flush=True)
    return verified


def configure_import_drive(env: dict, root: Path, folder: Path) -> None:
    """Proton owns S: and removes manual aliases without gamedrive enabled.

    Bind its library/install-path discovery to the private model directory
    for this manager session only, after the isolated env has been built.
    """
    folder = folder.absolute()
    if (folder != root.parent / "model-import"
            or any(p.is_symlink() for p in (folder, *folder.parents))
            or not folder.is_dir() or ":" in str(folder)):
        raise ValueError("Invalid private NeuralHub model import directory.")
    env.update({
        "PROTON_SET_GAME_DRIVE": "1",
        "STEAM_COMPAT_CONFIG": "gamedrive",
        "STEAM_COMPAT_LIBRARY_PATHS": str(folder),
        "STEAM_COMPAT_INSTALL_PATH": str(folder),
    })


def verify_import_drive(proton: Path, env: dict, root: Path, folder: Path,
                        *, verb: str = "run") -> dict:
    """Check a Windows directory listing, without shell conditionals."""
    model = folder / "nvngx_dlssnr.dll"
    target = r"S:\nvngx_dlssnr.dll" if model.is_file() else "S:\\"
    result = _run_logged([str(proton), verb, "cmd.exe", "/d", "/c", "dir", target],
                         env, root, "neuralhub-import-drive-" + verb + ".log", 30)
    drive = root / "compatdata/pfx/dosdevices/s:"
    mapping = drive.is_symlink() and drive.resolve() == folder.resolve()
    visible = "nvngx_dlssnr.dll" in result.get("output_tail", "").lower() if model.is_file() else True
    result.update(mapping_verified=mapping, windows_listing_verified=visible)
    if result["status"] != "exited" or result["returncode"] != 0 or not visible or not mapping:
        raise ValueError(f"S: probe ({verb}) failed: exit={result['returncode']}, "
                         f"mapping={mapping}, listing={visible}. See {result['log']}")
    print("NeuralHub S: drive verified inside Wine: " + target, file=sys.stderr, flush=True)
    return result


def import_drive_launch_mode(proton: Path, env: dict, root: Path, folder: Path) -> tuple[str, dict | None]:
    """Prefer the usual manager launch; try direct prefix mode if S: is reset."""
    from uuid import uuid4
    try:
        return "run", verify_import_drive(proton, env, root, folder)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print("NeuralHub import drive: " + str(error), file=sys.stderr, flush=True)
    # Proton's runinprefix does not run its normal Steam game-drive setup.
    # Reinstate our private mapping before probing that same launch mode.
    try:
        dos = root / "compatdata/pfx/dosdevices"
        if any(p.is_symlink() for p in (dos, *dos.parents)) or not dos.is_dir():
            raise ValueError("Invalid manager dosdevices directory.")
        drive = dos / "s:"
        if drive.is_symlink() and drive.resolve() != folder:
            drive.rename(dos / (".amdnr-previous-s-" + uuid4().hex))
        if not drive.is_symlink():
            drive.symlink_to(folder, target_is_directory=True)
        return "runinprefix", verify_import_drive(proton, env, root, folder, verb="runinprefix")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print("NeuralHub import drive fallback: " + str(error), file=sys.stderr, flush=True)
    print("S: could not be verified; opening the manager normally. "
          "Use C:\\AMDNR-Import\\nvngx_dlssnr.dll or your own model source.",
          file=sys.stderr, flush=True)
    return "run", None


def run_installed_manager(*, approved: bool = False,
                          acknowledge_host_access: bool = False,
                          timeout: int = 1800,
                          wine_bundle: Path | None = None,
                          auto_wine_bundle: bool = False,
                          force_x11: bool = False,
                          fresh_webview_profile: bool = False,
                          software_webview: bool = False,
                          host_webview_software_switch: bool = False,
                          webview_debug_port: int | None = None,
                          webview_win7: bool = False,
                          workspace: Path | None = None,
                          setup_identity: tuple[str, str, int] | None = None,
                          deployment_target: Path | None = None,
                          import_folder: Path | None = None) -> dict:
    """Run the real >0.6 NeuralHub vendor manager in its isolated Proton lab.

    Use the locally generated Wine Cabinet/LZMS proxy for compatibility.
    """
    if not approved or not acknowledge_host_access:
        raise ValueError("Running the vendor NeuralHub manager requires explicit "
                         "approval and acknowledgement of Wine host-file access.")
    if not 30 <= timeout <= 3600:
        raise ValueError("NeuralHub manager timeout must be 30-3600 seconds.")
    if os.geteuid() == 0:
        raise ValueError("Refusing to run vendor manager as root.")
    root = lab_location() if workspace is None else workspace / LAB_NAME
    if workspace is None:
        manager = installed_manager(root)
    else:
        if auto_wine_bundle or fresh_webview_profile:
            raise ValueError("Fresh production lab requires a prepared compatibility bundle and fresh browser state.")
        manager = installed_manager(root, workspace=workspace, setup_identity=setup_identity)
    metadata = _read_marker(root)
    proton = Path(metadata.get("proton", ""))
    if (proton.name != "proton" or proton.is_symlink() or
            not proton.is_file() or not os.access(proton, os.X_OK)):
        raise ValueError("Original lab Proton runner is no longer available.")
    if workspace is None:
        _safe_lab(root)
    else:
        _safe_lab(root, workspace=workspace)
        if wine_bundle is None:
            raise ValueError("Fresh production lab requires a verified Cabinet compatibility bundle.")
    # The GUI opts into automatic preparation; explicit CLI bundles remain supported.
    if auto_wine_bundle:
        if wine_bundle is not None:
            raise ValueError("Automatic bundle preparation cannot be combined with explicit Cabinet inputs.")
        wine_bundle = prepare_manager_bundle(root, proton)
    env = _environment(root) if workspace is None else _isolated_environment(root)
    if import_folder is not None:
        if workspace is None:
            raise ValueError("Model import drive requires a private provisioning workspace.")
        configure_import_drive(env, root, import_folder)
    # The observed exit 53 / NTSTATUS 0xc0000135 indicates a missing DLL.
    # Trace the actual Wine loader for this original manager run only; the
    # installer and all real Steam prefixes keep their existing diagnostics.
    # Only errors/warnings: module traces obscure the real Chromium errors
    # and generated megabytes of irrelevant loader output in the user's log.
    env["WINEDEBUG"] = "-all,+err,+warn"
    if webview_debug_port is not None:
        if not (1024 <= webview_debug_port <= 65535):
            raise ValueError("WebView debugging port must be 1024-65535.")
        # DevTools remote debugging can inspect and control the vendor app,
        # including its private data. Never listen beyond loopback or enable
        # without an explicit user-requested CLI flag.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", webview_debug_port))
            except OSError as error:
                raise ValueError("WebView debugging port is already in use.") from error
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] += (
            f" --remote-debugging-address=127.0.0.1"
            f" --remote-debugging-port={webview_debug_port}"
        )
    if software_webview:
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] += (
            " --disable-gpu --disable-gpu-compositing --disable-gpu-rasterization"
            " --disable-accelerated-2d-canvas"
        )
    # WebView2 can remain blank when Wine uses native Wayland surfaces.
    # This is opt-in and affects only the isolated manager's child process.
    if force_x11:
        if not env.get("DISPLAY"):
            raise ValueError("X11 mode requires DISPLAY (Xorg or XWayland); none was available.")
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("WAYLAND_SOCKET", None)
        env["XDG_SESSION_TYPE"] = "x11"
    # The Avalonia GUI explicitly requests disposable browser-profile clearing.
    # This never touches NeuralHub/data, its imported DLL or runtime files.
    webview_cleared = False
    if fresh_webview_profile:
        webview_cleared = refresh_webview_profile(root)
        print("WebView2 browser profile: " +
              ("cleared without backup" if webview_cleared else
               "was already absent"), file=sys.stderr, flush=True)
    import_drive_probe = None
    version_changed = False
    proxy_links = []
    proxy_work = None
    try:
        if wine_bundle is not None:
            from tools import neuralhub09_launch_options as launch
            from tools import neuralhub09_cabinet_transaction as cabinet
            from tools import neuralhub09_managed_game as managed
            bundle, _ = launch.verify(wine_bundle, proton)
            sources = cabinet.sources_for(bundle)
            # The manager needs the same extended HIP PE/Unix pair as the game
            # when it imports models or initializes the selected runtime.
            sources["amdhip64_7.dll"] = bundle / "hip/x86_64-windows/amdhip64_7.dll"
            # Adjacent DLLs only; never replace the lab's system32 or Proton.
            # Native-first with builtin fallback keeps Proton bootstrap viable.
            for name in sources:
                if any(p.name.casefold() == name.casefold() for p in manager.parent.iterdir()):
                    raise ValueError("Existing manager Cabinet component: " + name)
            proxy_work = tempfile.TemporaryDirectory(prefix=".manager-cabinet-", dir=manager.parent)
            for name in (*cabinet.NAMES[1:], "amdhip64_7.dll", cabinet.NAMES[0]):
                source = sources[name]
                saved = Path(proxy_work.name)/name
                cabinet.copy_new(source,saved)
                if cabinet.digest(saved)!=cabinet.digest(source):
                    raise ValueError("Cabinet source changed during staging.")
                target = manager.parent/name
                os.link(saved,target)
                proxy_links.append((target,saved,managed.identity(saved),cabinet.digest(saved)))
            env["WINEDLLPATH"] = str(bundle/"hip") + ":" + str(bundle/"cabinet")
            env["WINEDLLOVERRIDES"] = "cabinet=n,b;cabinet_original=n,b;amdnr_lzms=b,n;amdhip64_7=b,n"
            env["AMDNR_HIP_LIBRARY"] = str(bundle/"hip/native-libs/libamdhip64.so.7")
            env["LD_LIBRARY_PATH"] = ":".join(str(bundle/name) for name in ("hip/native-libs", "hip/x86_64-unix", "cabinet/native-libs") if (bundle/name).is_dir())
            env["LD_PRELOAD"] = "libamdnr_signal_guard.so"
            print("Using locally generated Wine Cabinet proxy for manager session.",file=sys.stderr,flush=True)

        if webview_win7:
            # The setup established Win8 for msedgewebview2.exe only.
            # Require that exact baseline before an opt-in Win7 experiment.
            regfile = root / "compatdata/pfx/user.reg"
            if regfile.is_symlink() or not regfile.is_file():
                raise ValueError("Isolated WebView2 registry baseline is missing.")
            text = regfile.read_text(encoding="utf-8", errors="replace")
            in_webview = False
            baseline = False
            for line in text.splitlines():
                if line.startswith("["):
                    in_webview = "AppDefaults" in line and "msedgewebview2.exe" in line
                elif in_webview and line.strip() == '"Version"="win8"':
                    baseline = True
                    break
            if not baseline:
                raise ValueError("Isolated WebView2 Win8 baseline not verified; refusing registry change.")
            reg = _run_logged(
                [str(proton), "run", "reg.exe", "add", WEBVIEW_REG_KEY,
                 "/v", "Version", "/t", "REG_SZ", "/d", "win7", "/f"],
                env, root, "neuralhub-webview-win7-add.log", 120)
            if reg["returncode"] != 0:
                raise ValueError("Failed to set WebView2 app-only Win7 compatibility.")
            version_changed = True
        # The manager is a GUI application; the child process normally stays
        # running while the window is open. Do not silently block JSON pipes.
        print("NeuralHub 0.9 manager running in isolated Proton lab; "
              "the command exits when the GUI closes or the timeout is reached. "
              "Live log: " + str(root / "logs/neuralhub09-manager.log"),
              file=sys.stderr, flush=True)
        if webview_debug_port is not None:
            print("Sensitive local Chromium DevTools endpoint requested: "
                  f"http://127.0.0.1:{webview_debug_port}/json . "
                  "Use a local Chrome/Chromium chrome://inspect/#devices "
                  "and close the manager when finished; inspect access "
                  "can control the vendor process.", file=sys.stderr, flush=True)
        # Experimental WebView2 host-command-line route. This is passed to the
        # original NeuralHub executable, NOT to the Proton runner. Tauri may
        # ignore the switch; verify its presence on msedgewebview2.exe before
        # concluding anything about GPU composition.
        if deployment_target is not None:
            if workspace is None:
                raise ValueError("Game deployment drive requires a private provisioning workspace.")
            configure_game_drive(root, deployment_target)
            print("In NeuralHub, Add Game > This PC > C: > AMDNR-Game > " + deployment_target.name +
                  ". Install the NeuralHub loader there, then close the manager.",
                  file=sys.stderr, flush=True)
        manager_verb = "run"
        if import_folder is not None:
            manager_verb, import_drive_probe = import_drive_launch_mode(proton, env, root, import_folder)
        game_drive_probe = None
        if deployment_target is not None:
            # Refresh mappings after S: probing; verify in the selected Wine mode.
            configure_game_drive(root, deployment_target)
            game_drive_probe = verify_game_drive(proton, env, root, deployment_target, verb=manager_verb)
            if not game_drive_probe.get("c"):
                configure_game_drive(root, deployment_target)
                game_drive_probe = verify_game_drive(proton, env, root, deployment_target, verb=manager_verb)
                if not game_drive_probe.get("c"):
                    raise ValueError("NeuralHub C: staging path failed verification; see "
                                     + str(root / "neuralhub-game-drive-c.log"))
            print("In Add Game, paste C:\\AMDNR-Game\\" + deployment_target.name +
                  ". Do not browse the Linux root.",
                  file=sys.stderr, flush=True)
        manager_command = [str(proton), manager_verb, str(manager)]
        if host_webview_software_switch:
            manager_command.append("--edge-webview-switches=--disable-gpu")
        print("NeuralHub WebView2 host switch: " +
              ("enabled (experimental; verify in Chromium processes)" if
               host_webview_software_switch else "disabled"),
              file=sys.stderr, flush=True)
        run = _run_logged(
            manager_command, env, root,
            "neuralhub09-manager.log", timeout)
    finally:
        try:
            if version_changed:
                # Restore isolated lab's original per-EXE Win8 value even
                # on manager failure, timeout or keyboard interruption.
                restored = _run_logged(
                    [str(proton), "run", "reg.exe", "add", WEBVIEW_REG_KEY,
                     "/v", "Version", "/t", "REG_SZ", "/d", "win8", "/f"],
                    env, root, "neuralhub-webview-win8-restore.log", 120)
                if restored["returncode"] != 0:
                    print("WARNING: isolated WebView2 Win8 registry restore failed; "
                          "inspect logs before further use.", file=sys.stderr, flush=True)
        finally:
            if proxy_work is not None:
                try:
                    for target,saved,identity,digest in proxy_links:
                        if target.is_symlink() or not target.is_file() or managed.identity(target)!=identity or cabinet.digest(target)!=digest:
                            raise ValueError("Manager proxy externally changed; refusing removal: "+str(target))
                    for target,saved,identity,digest in reversed(proxy_links):
                        target.unlink()
                finally:
                    proxy_work.cleanup()
    passed = run["status"] == "exited" and run["returncode"] == 0
    return {
        "status": ("vendor_manager_exited" if passed else
                   "vendor_manager_failed" if run["status"] == "exited" else
                   "vendor_manager_timeout"),
        "vendor_manager_exit_code": run["returncode"],
        "manager": str(manager),
        "import_drive_verified": import_drive_probe is not None,
        "import_drive_probe": import_drive_probe,
        "game_drive_probe": game_drive_probe,
        "forced_x11": force_x11,
        "fresh_webview_profile": fresh_webview_profile,
        "webview_profile_cleared": webview_cleared,
        "software_webview": software_webview,
        "host_webview_software_switch": host_webview_software_switch,
        "webview_win7_attempted": webview_win7,
        "webview_debug_port": webview_debug_port,
        "webview_debugging_is_local_and_privileged": webview_debug_port is not None,
        "gui_window_verified": False,
        "run": run,
        "likely_missing_dll": (run.get("returncode") in (53, -1073741515)
                               and not run.get("wine_unimplemented_function_errors", [])),
        "inventory": (inventory(root) if workspace is None else inventory(root, workspace=workspace)),
        "wine_cabinet_proxy_used": wine_bundle is not None,
        "vendor_model_import_verified": False,
        "neuralhub_rendering_verified": False,
        "game_files_modified_by_launcher": False,
        "steam_prefix_modified_by_launcher": False,
        "notice": ("The publisher GUI can import an owned nvngx_dlssnr.dll "
                   "into this isolated prefix. A completed GUI session is not "
                   "proof of a usable model or actual rendering. Select only the provided "
                   "staging executable, not the live Steam game."),
    }


def execute(installer: Path, proton: Path, timeout: int, *, workspace: Path | None = None,
            setup_identity: tuple[str, str, int] | None = None) -> dict:
    if not 30 <= timeout <= 600:
        raise ValueError("Timeout must be between 30 and 600 seconds.")
    if workspace is None:
        root, metadata = prepare(installer, proton)
        inspect = lambda: inventory(root)
    else:
        root, metadata = prepare(installer, proton, workspace=workspace, setup_identity=setup_identity)
        inspect = lambda: inventory(root, workspace=workspace)
    env = _environment(root) if workspace is None else _isolated_environment(root)
    proton_exe = metadata["proton"]
    # Windows 8 override scoped to msedgewebview2.exe, not NeuralHub.
    registry = _run_logged(
        [proton_exe, "run", "reg.exe", "add", WEBVIEW_REG_KEY,
         "/v", "Version", "/t", "REG_SZ", "/d", "win8", "/f"],
        env, root, "webview-reg-add.log", 120)
    if registry["returncode"] != 0:
        return {"status": "webview_override_failed", "registry": registry,
                "inventory": inspect()}
    query = _run_logged(
        [proton_exe, "run", "reg.exe", "query", WEBVIEW_REG_KEY, "/v", "Version"],
        env, root, "webview-reg-query.log", 120)
    user_reg = root / "compatdata" / "pfx" / "user.reg"
    user_reg_text = (user_reg.read_text(encoding="utf-8", errors="replace")
                     if user_reg.is_file() and not user_reg.is_symlink() else "")
    # Proton sometimes suppresses the console stdout of reg.exe. Wine's
    # standard user.reg file remains a separate confirmation channel.
    override_in_registry = (
        "win8" in query["output_tail"].lower() or
        (
            'AppDefaults\\\\msedgewebview2.exe' in user_reg_text and
            '"Version"="win8"' in user_reg_text
        )
    )
    if query["returncode"] != 0 or not override_in_registry:
        return {"status": "webview_override_unverified", "registry": registry,
                "query": query, "inventory": inspect()}
    command = [proton_exe, "run", metadata["staged_installer"]]
    if workspace is not None:
        command.append("/S")  # NSIS silent mode; install only inside the private prefix.
    run = _run_logged(command, env, root, "neuralhub09-setup.log", timeout)
    return {
        "status": ("setup_test_timeout" if run["status"] != "exited" else
                   "setup_exited_nonzero" if run["returncode"] != 0 else
                   "setup_exited_with_wine_errors"
                   if run["wine_unimplemented_function_errors"] else
                   "setup_test_completed"),
        "webview_override": "msedgewebview2.exe only: win8",
        "registry": registry, "registry_query": query,
        "installer_result": run, "inventory": inspect(),
        "important": ("Installer exit 0 does not establish install completion. "
                      "Do not select game folders in the GUI."),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--phase", choices=("preview", "install", "inspect"),
                   default="preview")
    p.add_argument("--installer", type=Path)
    p.add_argument("--proton", type=Path)
    p.add_argument("--approve-vendor-execution", action="store_true")
    p.add_argument("--acknowledge-host-access", action="store_true")
    p.add_argument("--timeout", type=int, default=300)
    args = p.parse_args()
    try:
        if args.phase == "inspect":
            report = inventory(lab_location())
        else:
            if not args.installer or not args.proton:
                raise ValueError("--installer and --proton are required for preview/install.")
            if args.phase == "preview":
                if args.installer.is_symlink() or not args.installer.is_file():
                    raise ValueError("Installer missing or a symlink.")
                report = {
                    "status": "preview_only", "installer": str(args.installer),
                    "proton": str(args.proton),
                    "existing_lab": lab_location().exists(),
                    "would_run": "reg.exe add/query then original NeuralHub setup",
                    "registry_override": "msedgewebview2.exe only: win8",
                    "lab_path": str(lab_location()),
                    "vendor_code_executed": False,
                    "warning": "Wine is not a security sandbox.",
                }
            else:
                if not args.approve_vendor_execution or not args.acknowledge_host_access:
                    raise ValueError("Install requires --approve-vendor-execution and --acknowledge-host-access.")
                report = execute(args.installer, args.proton, args.timeout)
    except (ValueError, OSError, json.JSONDecodeError) as err:
        report = {"status": "error", "error": str(err)}
    print(json.dumps(report, indent=2))
    return 0 if report["status"] not in ("error", "webview_override_failed",
                                       "webview_override_unverified") else 1


if __name__ == "__main__":
    sys.exit(main())
