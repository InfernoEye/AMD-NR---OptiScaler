#!/usr/bin/env python3
"""Game-local NeuralHub activation. Verify inputs, then replace this process.

This file is installed as amdnr-linux/launch.py. Keep it stdlib-only: Steam
runs it independently of the launcher, without access to the build cache.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

WRAPPER = "amdnr-linux"
RECEIPT = "activation.json"
HIP = "hip/native-libs/libamdhip64.so.7"
HIP_DLL = "amdhip64_7.dll"
HIP_PE = "hip/x86_64-windows/" + HIP_DLL
GUARD = "hip/x86_64-unix/libamdnr_signal_guard.so"
REQUIRED_LOCAL = frozenset({
    HIP, GUARD, HIP_PE, "hip/x86_64-unix/amdhip64_7.so",
    "cabinet/x86_64-windows/amdnr_lzms.dll", "cabinet/x86_64-unix/amdnr_lzms.so",
})
PREFIX_CABINET = ("cabinet.dll", "cabinet_original.dll", "amdnr_lzms.dll")
PROXIES = frozenset({"version.dll"})
SCRIPT_NAMES = ("run.sh", "launch.py")
HOST_PRIVATE = "AMDNR-NeuralHub-090"
HOST_CONFIGS = {"OptiScaler.ini", HOST_PRIVATE + "/settings.ini", HOST_PRIVATE + "/neuralhub.ini"}
_SHA = re.compile(r"[a-f0-9]{64}")
EXE_NAME = re.compile(r"[A-Za-z0-9_. -]{1,180}\.exe", re.I)


def valid_digest(value: object) -> bool:
    return isinstance(value, str) and _SHA.fullmatch(value) is not None


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def checked_path(path: Path, *, directory: bool = False) -> Path:
    if (not path.is_absolute() or path.resolve(strict=True) != path or
            not (path.is_dir() if directory else path.is_file())):
        raise ValueError(f"Missing or redirected activation path: {path}")
    return path


def checked_file(path: Path, expected: str | None = None, *, limit: int = 1024**3) -> Path:
    checked_path(path)
    if not 0 < path.stat().st_size <= limit:
        raise ValueError(f"Invalid activation file size: {path}")
    if expected is not None and (not valid_digest(expected) or digest(path) != expected):
        raise ValueError(f"Changed activation file: {path}")
    return path


def identity(path: Path) -> list[int]:
    stat = path.stat(follow_symlinks=False)
    return [stat.st_dev, stat.st_ino]


def local_name(name: str) -> bool:
    # Constrain every receipt entry to an expected loader directory. The
    # wrappers and all mandatory PE/Unix pairs are accounted for separately.
    return bool(isinstance(name, str) and re.fullmatch(
        r"(?:hip|cabinet)/(?:x86_64-unix|x86_64-windows|native-libs)/[A-Za-z0-9_+.-]+", name)
        and Path(name).name not in {".", ".."})


def loader_root(path: Path) -> None:
    # LD_LIBRARY_PATH and WINEDLLPATH use colon separators, but support
    # spaces in game paths. The preload below uses a filename, not a path.
    if any(ch in str(path) for ch in ":;\r\n\x00") or "%command%" in str(path):
        raise ValueError("Game path contains unsupported loader characters.")


def cabinet_scope(prefix: Path, exe: str) -> None:
    """Inspect persisted Wine state without starting Wine or updating the prefix."""
    wanted = f"software\\wine\\appdefaults\\{exe.casefold()}\\dlloverrides"
    global_key = "software\\wine\\dlloverrides"
    current = ""
    seen: set[str] = set()
    values: list[str] = []
    raw = checked_file(prefix / "user.reg", limit=64 * 1024**2).read_text(encoding="utf-8-sig")
    for line in raw.splitlines():
        if line.startswith("["):
            match = re.match(r"^\[([^\]]+)\]", line)
            current = match[1].replace("\\\\", "\\").casefold() if match else ""
            if current in (wanted, global_key):
                if current in seen:
                    raise ValueError("Duplicate Cabinet registry section.")
                seen.add(current)
            continue
        match = re.match(r'^\s*"([^"\r\n]+)"\s*=\s*(.*)$', line)
        if match and current in (wanted, global_key) and dll_name(match[1]) == "cabinet":
            if current == global_key:
                raise ValueError("Global Cabinet registry override is not supported.")
            values.append(match[2])
    if len(values) != 1 or values[0].strip().casefold() != '"native,builtin"':
        raise ValueError(f"The executable-scoped Cabinet registry override is missing or changed: {exe}")


def check_prefix_hip(system: Path, expected: str, *, required: bool = False) -> None:
    # New installations own a System32 copy for AMDNR driver discovery.
    # Historical activation receipts still allow an absent prefix copy.
    if required:
        checked_file(system / HIP_DLL, expected)
    for path in system.iterdir():
        if path.name.casefold() == HIP_DLL:
            checked_file(path, expected)


def verify_host_payload(root: Path, manifest: dict, *, allow_config_edits=True) -> None:
    """Verify managed NeuralHub host/compiler files; allow edited preferences."""
    required = HOST_CONFIGS | {HOST_PRIVATE + "/neuralhub_host.dll", HOST_PRIVATE + "/data/index.ini"}
    if (not isinstance(manifest, dict) or not required <= manifest.keys()
            or not any(re.fullmatch(re.escape(HOST_PRIVATE) + r"/data/nr-[a-f0-9]{64}\.dll", name)
                       for name in manifest if isinstance(name, str))):
        raise ValueError("Incomplete NeuralHub host/model activation manifest.")
    for name, sha in manifest.items():
        if (not isinstance(name, str) or not valid_digest(sha) or "\\" in name
                or (name not in {"OptiScaler.ini", "d3dcompiler_47.dll"}
                    and not name.startswith(HOST_PRIVATE + "/"))
                or ".." in Path(name).parts or Path(name).as_posix() != name):
            raise ValueError("Unsafe NeuralHub host activation entry.")
        checked_file(root / name, None if allow_config_edits and name in HOST_CONFIGS else sha)


def normalize_managed_host_paths(root: Path) -> bool:
    """Replace only transient S: aliases to this game's managed NeuralHub files."""
    config = checked_file(root / "OptiScaler.ini", limit=4 * 1024**2)
    raw = config.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\0" in raw:
        return False

    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    text = raw[len(bom):].decode("utf-8", errors="surrogateescape")
    suffixes = {
        "nvngxpath": "neuralhub_host.dll",
        "nvngxfeaturepath": "data",
        "nvngxdlsspath": "data",
    }
    lines = text.splitlines(keepends=True)
    section = ""
    changed = False
    changed_keys: set[str] = set()
    for index, line in enumerate(lines):
        content = line.rstrip("\r\n")
        newline = line[len(content):]
        header = re.fullmatch(r"\s*\[([^\]]+)\]\s*", content)
        if header:
            section = header[1].casefold()
            continue
        if section != "libraries":
            continue
        match = re.match(
            r"^(?P<prefix>[ \t]*(?P<key>NvngxPath|NvngxFeaturePath|NvngxDlssPath)[ \t]*=[ \t]*)"
            r"(?P<value>.*?)(?P<trailing>[ \t]*)$",
            content,
            re.IGNORECASE,
        )
        if not match:
            continue
        key = match["key"].casefold()
        suffix = f"{HOST_PRIVATE}\\{suffixes[key]}"
        value = match["value"].strip()
        quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'"
        path = value[1:-1] if quoted else value
        path = path.replace("/", "\\").rstrip("\\").casefold()
        if not path.startswith("s:\\") or not path.endswith("\\" + suffix.casefold()):
            continue

        stable_root = "Z:" + str(root).replace("/", "\\")
        if not stable_root.endswith("\\"):
            stable_root += "\\"
        replacement = stable_root + suffix
        rendered = f'"{replacement}"' if quoted else replacement
        lines[index] = match["prefix"] + rendered + match["trailing"] + newline
        changed = True
        changed_keys.add(key)

    if not changed:
        return False
    host_root = root / HOST_PRIVATE
    if "nvngxpath" in changed_keys:
        checked_file(host_root / "neuralhub_host.dll")
    if changed_keys & {"nvngxfeaturepath", "nvngxdlsspath"}:
        checked_path(host_root / "data", directory=True)

    import stat

    fd, temporary = tempfile.mkstemp(prefix=".OptiScaler.ini.", dir=root)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), stat.S_IMODE(config.stat().st_mode))
            stream.write(bom + "".join(lines).encode("utf-8", errors="surrogateescape"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, config)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return True


def verify(root: Path) -> dict:
    root = checked_path(root, directory=True)
    loader_root(root)
    bundle = checked_path(root / WRAPPER, directory=True)
    record = json.loads(checked_file(bundle / RECEIPT, limit=1024**2).read_text(encoding="utf-8"))
    required_keys = {"schema", "executable", "prefix", "prefix_identity", "proton", "proton_sha256",
                     "proxy", "game_files", "files", "prefix_cabinet"}
    if isinstance(record, dict) and record.get("schema") == 3:
        required_keys.add("host_files")
    if (not isinstance(record, dict) or set(record) != required_keys or
            type(record["schema"]) is not int or record["schema"] not in (1, 2, 3) or
            any(not isinstance(record[name], str) for name in ("executable", "proton", "prefix")) or
            not valid_digest(record["proton_sha256"])):
        raise ValueError("Invalid NeuralHub activation receipt.")
    exe, proton, prefix = (Path(record[name]) for name in ("executable", "proton", "prefix"))
    if exe.parent != root or not EXE_NAME.fullmatch(exe.name):
        raise ValueError("Activation belongs to a different game executable.")
    checked_file(exe)
    checked_file(proton, record["proton_sha256"], limit=16 * 1024**2)
    if proton.name != "proton" or not os.access(proton, os.X_OK):
        raise ValueError("The selected Proton runner is not executable.")
    if identity(checked_path(prefix, directory=True)) != record["prefix_identity"]:
        raise ValueError("The selected Proton prefix has changed.")

    proxy = record["proxy"]
    game_files, files, cabinet = (record[name] for name in ("game_files", "files", "prefix_cabinet"))
    if (not isinstance(proxy, str) or proxy not in PROXIES or
            any(not isinstance(group, dict) or not all(map(valid_digest, group.values()))
                for group in (game_files, files, cabinet)) or
            set(game_files) != {proxy, "d3d12.dll", "d3d12core.dll", HIP_DLL} or
            not (REQUIRED_LOCAL | set(SCRIPT_NAMES)) <= files.keys() or
            any(not local_name(name) and name not in SCRIPT_NAMES for name in files) or
            set(cabinet) != set(PREFIX_CABINET) or
            game_files[HIP_DLL] != files[HIP_PE] or
            cabinet["amdnr_lzms.dll"] != files["cabinet/x86_64-windows/amdnr_lzms.dll"]):
        raise ValueError("Invalid NeuralHub activation inventory.")
    wanted_names = set(game_files) | set(PREFIX_CABINET)
    for path in root.iterdir():
        name = path.name.casefold()
        if name in wanted_names and (path.name != name or name in PREFIX_CABINET):
            raise ValueError(f"Conflicting game-local loader file: {path}")
    for name, sha in game_files.items():
        checked_file(root / name, sha)
    for name, sha in files.items():
        checked_file(bundle / name, sha)
    actual = set()
    for path in bundle.rglob("*"):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"Unexpected activation entry: {path}")
        if path.is_file():
            name = path.relative_to(bundle).as_posix()
            if not re.fullmatch(r"launch\.log(?:\.[0-9]+)?", name):
                actual.add(name)
    if actual != set(files) | {RECEIPT} or not os.access(bundle / "run.sh", os.X_OK):
        raise ValueError("Missing or untracked game-local activation files.")
    system = checked_path(prefix / "drive_c/windows/system32", directory=True)
    check_prefix_hip(system, game_files[HIP_DLL], required=record["schema"] >= 2)
    for path in system.iterdir():
        if path.name.casefold() in cabinet and path.name not in cabinet:
            raise ValueError(f"Conflicting prefix Cabinet file: {path}")
    for name, sha in cabinet.items():
        checked_file(system / name, sha)
    checked_file(proton.parent / "files/lib/wine/x86_64-windows/cabinet.dll",
                 cabinet["cabinet_original.dll"])
    cabinet_scope(prefix, exe.name)
    if record["schema"] == 3:
        verify_host_payload(root, record["host_files"])
    return record


def dll_name(name: str) -> str:
    return name.strip().replace("\\", "/").rsplit("/", 1)[-1].lstrip("*").casefold().removesuffix(".dll")


def mode_name(mode: str) -> tuple[str, ...]:
    abbreviations = {"native": "n", "builtin": "b", "disabled": ""}
    return tuple(abbreviations.get(part.strip().casefold(), part.strip().casefold()) for part in mode.split(","))


def merge_overrides(existing: str, proxy: str, *, native_compiler: bool = False) -> str:
    wanted = {"amdhip64_7": "b,n", "dxgi": "n", proxy.removesuffix(".dll"): "n,b",
              "d3d12": "n,b", "d3d12core": "n,b", "cabinet_original": "n,b", "amdnr_lzms": "b,n"}
    if native_compiler:
        wanted["d3dcompiler_47"] = "n,b"
    present: set[str] = set()
    for entry in existing.split(";"):
        names, separator, mode = entry.partition("=")
        for name in names.split(","):
            key = dll_name(name)
            if key == "cabinet":
                raise ValueError("Remove the global Cabinet environment override; it must stay executable-scoped.")
            if key not in wanted:
                continue
            if (not separator or key in present or re.fullmatch(r"\*?[A-Za-z0-9_.]+", name.strip()) is None or
                    mode_name(mode) != mode_name(wanted[key])):
                raise ValueError(f"Conflicting DLL override: {key}. Existing settings were not changed.")
            present.add(key)
    additions = [f"{name}={mode}" for name, mode in wanted.items() if name not in present]
    return ";".join(([existing] if existing else []) + additions)


def merge_paths(managed: tuple[str, ...], current: str, split: str = ":") -> str:
    # Preserve the order, contents and empty entries of unknown user settings.
    values = current.split(split) if current else []
    return split.join([*managed, *(value for value in values if value not in managed)])


def launch_environment(root: Path, original: dict[str, str], proxy: str, *,
                       native_compiler_sha: str | None = None) -> dict[str, str]:
    bundle = root / WRAPPER
    hip = str(bundle / HIP)
    if original.get("AMDNR_HIP_LIBRARY") not in (None, "", hip):
        raise ValueError("AMDNR_HIP_LIBRARY selects a different runtime; review the Steam options.")
    if native_compiler_sha is not None:
        checked_file(root / "d3dcompiler_47.dll", native_compiler_sha)
    guard = bundle / GUARD
    preload = original.get("LD_PRELOAD", "")
    for entry in re.split(r"[: \t]+", preload):
        if entry != guard.name and Path(entry).name == guard.name:
            raise ValueError("LD_PRELOAD selects a different AMDNR signal guard; review the Steam options.")
    result = original.copy()
    result.update({
        "AMDNR_HIP_LIBRARY": hip,
        "LD_LIBRARY_PATH": merge_paths((str((bundle / HIP).parent), str(guard.parent),
                                        str(bundle / "cabinet/native-libs"))
                                       if (bundle / "cabinet/native-libs").is_dir() else
                                       (str((bundle / HIP).parent), str(guard.parent)),
                                       original.get("LD_LIBRARY_PATH", "")),
        "LD_PRELOAD": (preload if guard.name in re.split(r"[: \t]+", preload) else
                       guard.name + (":" + preload if preload else "")),
        "WINEDLLPATH": merge_paths((str(bundle / "hip"), str(bundle / "cabinet")),
                                  original.get("WINEDLLPATH", "")),
        "WINEDLLOVERRIDES": merge_overrides(original.get("WINEDLLOVERRIDES", ""), proxy,
                                            native_compiler=native_compiler_sha is not None),
    })
    return result


def steam_install_root(exe: Path) -> Path | None:
    """Identify one Steam installation, not the entire common directory."""
    for parent in exe.parents:
        if parent.parent.name == "common" and parent.parent.parent.name == "steamapps":
            return parent
    return None


def check_command(argv: list[str], env: dict[str, str], record: dict) -> None:
    # Steam may put its Linux Runtime/reaper in front of Proton. Match the
    # installed runner and its next two command tokens without rebuilding argv.
    if not argv or not env.get("STEAM_COMPAT_DATA_PATH"):
        raise ValueError("Use this wrapper in Steam with the selected Proton and %command%.")
    prefix = Path(record["prefix"])
    if ((Path(env["STEAM_COMPAT_DATA_PATH"]) / "pfx").resolve(strict=True) != prefix or
            (env.get("WINEPREFIX") and Path(env["WINEPREFIX"]).resolve(strict=True) != prefix)):
        raise ValueError("Steam supplied a different Proton prefix.")
    proton, exe = Path(record["proton"]), Path(record["executable"])
    # The first absolute Proton command determines the selected runner. Do
    # not inspect any game arguments after it, even ones that mention Proton.
    candidates = ((index, Path(value)) for index, value in enumerate(argv)
                  if value.startswith("/") and Path(value).name == proton.name)
    match = next(candidates, None)
    if match is None or match[1].resolve() != proton:
        raise ValueError("Steam command does not select the verified Proton runner.")
    index = match[0]
    if index + 2 >= len(argv) or argv[index + 1] not in {"run", "waitforexitandrun"}:
        raise ValueError("Unsupported Proton invocation; use Steam's unmodified %command%.")
    target = Path(argv[index + 2]).resolve(strict=True)
    if target != exe:
        # Unreal and other games may launch a root bootstrap executable which
        # spawns the actual Win64 executable. Do not rewrite Steam's argv or
        # broaden the executable-scoped Cabinet registry override.
        install = steam_install_root(exe)
        if (install is None or not target.is_file() or target.suffix.casefold() != ".exe"
                or not target.is_relative_to(install)):
            raise ValueError(f"Steam command selects a different game executable: {target}; expected {exe} or an executable in its Steam installation.")
        log_launch(exe.parent, f"Steam bootstrap executable: {target.name}; Cabinet remains scoped to {exe.name}.")


def log_launch(root: Path, message: str) -> None:
    # Diagnostic only. Do not follow redirects or disclose environment values.
    import datetime
    import stat
    try:
        wrapper = checked_path(root / WRAPPER, directory=True)
        fd = os.open(wrapper / "launch.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND |
                     os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size < 4 * 1024**2:
                stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
                os.write(fd, f"{stamp} [pid {os.getpid()}] {message}\n".encode())
        finally:
            os.close(fd)
    except OSError:
        pass


def main(argv: list[str]) -> None:
    root = Path(__file__).absolute().parent.parent
    switch_journal = root / ".amdnr-runtime-switch.json"
    if switch_journal.exists() or switch_journal.is_symlink():
        raise ValueError("An interrupted AMDNR runtime switch needs launcher recovery.")
    record = verify(root)
    env = dict(os.environ)
    check_command(argv, env, record)
    normalized_host_paths = record["schema"] == 3 and normalize_managed_host_paths(root)
    compiler_sha = record.get("host_files", {}).get("d3dcompiler_47.dll")
    activated = launch_environment(root, env, record["proxy"], native_compiler_sha=compiler_sha)
    if normalized_host_paths:
        log_launch(root, "Normalized stale S: NeuralHub library paths to stable Z: game paths.")
    log_launch(root, "Starting Proton with verified NeuralHub HIP7 pair and scoped Cabinet compatibility; rendering unverified.")
    os.execvpe(argv[0], argv, activated)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, TypeError, KeyError) as error:
        message = f"AMDNR NeuralHub launch blocked: {error}"
        log_launch(Path(__file__).absolute().parent.parent, message)
        sys.exit(message)
