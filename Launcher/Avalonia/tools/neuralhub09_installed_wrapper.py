"""Stage and inspect the standalone per-game NeuralHub launch wrapper."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from tools import neuralhub09_cabinet_transaction as files
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_wrapper_runtime as runtime

WRAPPER = runtime.WRAPPER
RUNTIME_SOURCE = Path(runtime.__file__).resolve()
RUN_SCRIPT = b'''#!/usr/bin/env bash
set -eu
root="${BASH_SOURCE[0]%/*}"
if [[ "$root" == "${BASH_SOURCE[0]}" ]]; then root=.; fi
exec python3 -I -B -- "$root/launch.py" "$@"
'''


def stage(root: Path, *, executable: Path, proton: Path, prefix: Path,
          bundle: Path, proxy: str, host_manifest: dict | None = None) -> dict[str, str]:
    """Append verified activation files to an isolated full game payload.

    The installer owns deployment and rollback. This function only writes the
    scratch payload and returns the game-relative inventory for its journal.
    """
    root = runtime.checked_path(root.expanduser().absolute(), directory=True)
    exe = runtime.checked_file(executable.expanduser().absolute())
    proton = runtime.checked_file(proton.expanduser().absolute(), limit=16 * 1024**2)
    prefix = runtime.checked_path(prefix.expanduser().absolute(), directory=True)
    runtime.loader_root(exe.parent)
    if (proxy not in runtime.PROXIES or not runtime.EXE_NAME.fullmatch(exe.name) or
            proton.name != "proton" or not os.access(proton, os.X_OK)):
        raise ValueError("Unsupported NeuralHub proxy, executable or Proton runner.")
    bundle, inventory = launch.verify_files(bundle, proton)
    for source in (exe.parent, proton.parent, prefix, bundle):
        if source.is_relative_to(root) or root.is_relative_to(source):
            raise ValueError("Activation scratch payload overlaps a live or prepared source.")
    game_files = {name: runtime.digest(runtime.checked_file(root / name))
                  for name in (proxy, "d3d12.dll", "d3d12core.dll")}
    cabinet = {name: inventory["cabinet/" + name] for name in runtime.PREFIX_CABINET}
    if cabinet["amdnr_lzms.dll"] != inventory["cabinet/x86_64-windows/amdnr_lzms.dll"]:
        raise ValueError("Cabinet prefix and game-local PE copies do not match.")
    local = {name: sha for name, sha in inventory.items() if runtime.local_name(name)}
    if not runtime.REQUIRED_LOCAL <= local.keys():
        raise ValueError("Missing paired HIP7 or Cabinet files.")
    system = runtime.checked_path(prefix / "drive_c/windows/system32", directory=True)
    hip_sha = local[runtime.HIP_PE]
    # The prefix transaction will preserve and replace any existing HIP DLL.
    game_files[runtime.HIP_DLL] = hip_sha
    record = {"schema": 2, "executable": str(exe), "prefix": str(prefix),
              "prefix_identity": runtime.identity(prefix), "proton": str(proton),
              "proton_sha256": runtime.digest(proton), "proxy": proxy,
              "game_files": game_files, "files": local, "prefix_cabinet": cabinet}
    if host_manifest is not None:
        if "d3dcompiler_47.dll" not in host_manifest:
            raise ValueError("Verified native d3dcompiler_47.dll is required for NeuralHub activation.")
        host_files = {name: sha for name, sha in host_manifest.items()
                      if name in {"OptiScaler.ini", "d3dcompiler_47.dll"}
                      or name.startswith(runtime.HOST_PRIVATE + "/")}
        runtime.verify_host_payload(root, host_files, allow_config_edits=False)
        record.update(schema=3, host_files=host_files)
    target = root / WRAPPER
    target.mkdir(mode=0o700)
    for name, sha in local.items():
        destination = target / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        files.copy_new(runtime.checked_file(bundle / name, sha), destination)
        runtime.checked_file(destination, sha)
    # The PE belongs beside the executable for normal Windows lookup; Wine
    # needs the matching PE/Unix copy under WINEDLLPATH for its unixcall gate.
    game_hip = root / runtime.HIP_DLL
    files.copy_new(target / runtime.HIP_PE, game_hip)
    runtime.checked_file(game_hip, hip_sha)
    with (target / "run.sh").open("xb") as script:
        script.write(RUN_SCRIPT)
    (target / "run.sh").chmod(0o755)
    files.copy_new(RUNTIME_SOURCE, target / "launch.py")
    local.update({name: runtime.digest(target / name) for name in runtime.SCRIPT_NAMES})
    # The receipt is deterministic for the bound game, source and prefix.
    with (target / runtime.RECEIPT).open("x", encoding="utf-8") as output:
        output.write(json.dumps(record, sort_keys=True, indent=2) + "\n")
    return {runtime.HIP_DLL: hip_sha, **{f"{WRAPPER}/{name}": sha for name, sha in
            {**local, runtime.RECEIPT: runtime.digest(target / runtime.RECEIPT)}.items()}}


def verify_installed(root: Path) -> dict:
    """Read-only inspection; no Steam process or live Wine registry call needed."""
    root = root.expanduser().absolute()
    wrapper = root / WRAPPER
    runtime.checked_file(wrapper / "run.sh", hashlib.sha256(RUN_SCRIPT).hexdigest(), limit=65536)
    runtime.checked_file(wrapper / "launch.py", runtime.digest(RUNTIME_SOURCE), limit=1024**2)
    return runtime.verify(root)
