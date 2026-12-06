#!/usr/bin/env python3
"""Build a private Linux compatibility bundle for the tested R30 Host Link.

No game or prefix writes. The Cabinet proxy remains restricted to the reviewed
Proton Cabinet checksum. Only use trusted locally installed native libraries.
An explicit approval is required for compilation and dependency staging.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_hip7_bridge as hip7
from tools.neuralhub_lzms import build_cabinet_proxy as cabinet
from tools.neuralhub_pe_imports import inspect_pe

SOURCE = ROOT / "tools/neuralhub_lzms/lzms_unixcall.c"
TOOLS = ("gcc", "winegcc", "winebuild", "x86_64-w64-mingw32-gcc",
         "objdump", "ldd", "patchelf")
# Keep host/container ABI foundations supplied by the runtime. Never bundle
# glibc, the loader, graphics dispatch, or the C++ runtime.
CORE = re.compile(r"^(?:ld-linux|lib(?:c|m|pthread|dl|rt|resolv|util|gcc_s|stdc\+\+|drm(?:_amdgpu)?|GL.*|EGL.*|vulkan))\.so(?:\.|$)")


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            sha.update(chunk)
    return sha.hexdigest()


def run(args: list[str], *, env=None) -> str:
    proc = subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=180, env=env)
    return proc.stdout


def dependencies(binary: Path) -> dict[str, Path]:
    """Read ldd output for trusted installed libraries or our own build."""
    env = dict(os.environ)
    for name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT"):
        env.pop(name, None)
    output = run(["ldd", str(binary)], env=env)
    result = {}
    for line in output.splitlines():
        if "=> not found" in line:
            raise ValueError("Unresolved native dependency: " + line.strip())
        match = re.match(r"\s*(\S+)\s+=>\s+(/.*?)\s+\(0x[0-9a-fA-F]+\)", line)
        if not match:
            continue
        name, path = match.groups()
        if CORE.match(name):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.+-]+\.so(?:\.[A-Za-z0-9_.+-]+)?", name):
            raise ValueError("Unexpected dependency name: " + name)
        resolved = Path(path).resolve(strict=True)
        if not resolved.is_file():
            raise ValueError("Missing native dependency: " + str(resolved))
        with resolved.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                raise ValueError("Not an ELF dependency: " + str(resolved))
        result[name] = resolved
    return result


def stage_libs(binary: Path, folder: Path, *, include: str | None = None) -> dict:
    libs = dependencies(binary)
    if include:
        libs[include] = binary
    folder.mkdir()
    records = {}
    for name, source in sorted(libs.items()):
        target = folder / name
        shutil.copyfile(source, target)
        source_hash = digest(source)
        if digest(target) != source_hash:
            raise ValueError("Native dependency changed during copy: " + name)
        # Preserve source paths in the receipt; only patch private copies.
        run(["patchelf", "--force-rpath", "--set-rpath", "$ORIGIN", str(target)])
        records[name] = {"source": str(source), "source_sha256": source_hash,
                         "staged_sha256": digest(target)}
    return records


def probe_native_hip(library: Path) -> dict:
    """Query the real staged ROCm runtime in an isolated child process."""
    library = library.resolve(strict=True)
    env = dict(os.environ)
    for name in ("LD_PRELOAD", "LD_AUDIT"):
        env.pop(name, None)
    env["LD_LIBRARY_PATH"] = str(library.parent)
    program = r"""
import ctypes as c
import json
import sys
hip = c.CDLL(sys.argv[1])
def check(name, *args):
    fn = getattr(hip, name)
    fn.restype = c.c_int
    code = fn(*args)
    if code != 0:
        raise RuntimeError(f"{name} returned HIP error {code}")
runtime, driver, count = c.c_int(), c.c_int(), c.c_int()
check("hipRuntimeGetVersion", c.byref(runtime))
check("hipDriverGetVersion", c.byref(driver))
check("hipInit", c.c_uint(0))
check("hipGetDeviceCount", c.byref(count))
if runtime.value <= 0 or driver.value <= 0 or count.value <= 0:
    raise RuntimeError("No usable HIP runtime, driver or visible GPU")
devices = []
for index in range(count.value):
    name, pci = c.create_string_buffer(256), c.create_string_buffer(32)
    check("hipDeviceGetName", name, c.c_int(len(name)), c.c_int(index))
    check("hipDeviceGetPCIBusId", pci, c.c_int(len(pci)), c.c_int(index))
    devices.append({"name": name.value.decode(errors="replace"), "pci": pci.value.decode(errors="replace")})
print(json.dumps({"runtime_version_raw": runtime.value, "driver_version_raw": driver.value,
                  "device_count": count.value, "devices": devices}))
"""
    try:
        result = subprocess.run([sys.executable, "-I", "-B", "-c", program, str(library)],
                                env=env, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Native HIP runtime probe failed: " + str(error)) from error
    if result.returncode:
        raise ValueError("Native HIP runtime probe failed (exit " + str(result.returncode)
                         + "): " + (result.stderr or result.stdout)[-2000:])
    try:
        report = json.loads(result.stdout)
        if (not isinstance(report, dict) or type(report.get("runtime_version_raw")) is not int
                or type(report.get("driver_version_raw")) is not int
                or type(report.get("device_count")) is not int
                or min(report["runtime_version_raw"], report["driver_version_raw"], report["device_count"]) <= 0
                or not isinstance(report.get("devices"), list)
                or len(report["devices"]) != report["device_count"]):
            raise ValueError("Incomplete HIP runtime probe")
    except (ValueError, TypeError) as error:
        raise ValueError("Invalid native HIP runtime probe result: " + str(error)) from error
    return report


def discover_native_hip(library_dirs=None) -> Path:
    if library_dirs is None:
        library_dirs = (Path("/opt/rocm/lib"), Path("/opt/rocm/lib64"), Path("/usr/lib"),
                        Path("/usr/lib64"), Path("/usr/lib/x86_64-linux-gnu"))
    candidates = {entry.resolve() for directory in library_dirs
                  for entry in directory.glob("libamdhip64.so.7*") if entry.is_file()}
    if len(candidates) != 1:
        raise ValueError(f"Expected one installed native ROCm HIP7 library; found {len(candidates)}. "
                         "Select a trusted local libamdhip64.so.7 explicitly if necessary.")
    return next(iter(candidates))


def select_native_hip(supplied: Path | None = None) -> Path:
    if supplied is None:
        return discover_native_hip()
    path = supplied.expanduser().resolve(strict=True)
    if not path.is_file() or not path.name.startswith("libamdhip64.so.7"):
        raise ValueError("Select the installed native ROCm libamdhip64.so.7 library.")
    with path.open("rb") as stream:
        if stream.read(4) != b"\x7fELF":
            raise ValueError("Selected native HIP7 library is not ELF.")
    return path


def verify_native_source(bundle: Path, expected: Path | None = None) -> Path:
    """A retained private bundle must still match its installed native inputs."""
    from tools.neuralhub09_r30_preflight import checked
    receipt = json.loads(checked(bundle, "linux-compatibility.json", maximum=262144).read_text())
    try:
        native = Path(receipt["native_hip"])
        sources = receipt["hip_dependencies"]
        if not native.is_absolute() or (expected is not None and native != expected.resolve(strict=True)):
            raise ValueError("Selected native HIP library differs from the prepared bundle.")
        if sources["libamdhip64.so.7"]["source"] != str(native):
            raise ValueError("Native HIP source receipt mismatch.")
        for group in (sources, receipt["lzms_dependencies"]):
            if not isinstance(group, dict):
                raise ValueError("Invalid native dependency inventory.")
            for entry in group.values():
                source = Path(entry["source"])
                if (not source.is_absolute() or source.resolve(strict=True) != source
                        or not source.is_file() or digest(source) != entry["source_sha256"]):
                    raise ValueError("Native dependency changed: " + str(source))
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ValueError("Native compatibility inputs changed or are unavailable. Repeat step 1 to rebuild: "
                         + str(error)) from error
    return native


def prepare(proton: Path, native_hip: Path, output: Path, *, approved=False,
            wine_include: Path = Path("/usr/include/wine"), source_archive: Path | None = None) -> dict:
    proton = proton.expanduser().resolve(strict=True)
    native_hip = native_hip.expanduser().resolve(strict=True)
    output = output.expanduser().absolute()
    if any(p.is_symlink() for p in (output, *output.parents)) or output.exists():
        raise ValueError("Choose a new non-symlinked output directory.")
    original = proton.parent / "files/lib/wine/x86_64-windows/cabinet.dll"
    if not proton.is_file() or not original.is_file() or original.stat().st_size>64*1024**2:
        raise ValueError("Selected Proton has no usable Cabinet DLL.")
    original_bytes = original.read_bytes()
    cabinet.export_table(original_bytes)
    original_sha = hashlib.sha256(original_bytes).hexdigest()
    if not native_hip.name.startswith("libamdhip64.so.7") or not native_hip.is_file():
        raise ValueError("Select the installed native ROCm HIP7 library.")
    with native_hip.open("rb") as f:
        if f.read(4) != b"\x7fELF":
            raise ValueError("Native HIP7 is not ELF.")
    missing = [tool for tool in TOOLS if not shutil.which(tool)]
    if missing:
        raise ValueError("Missing build tools: " + ", ".join(missing))
    if not wine_include.is_dir():
        raise ValueError("Wine headers missing; select --wine-include.")
    report = {"status": "preview", "output": str(output), "proton": str(proton),
              "cabinet_sha256": original_sha, "native_hip": str(native_hip),
              "hip_dependencies": {k: str(v) for k, v in dependencies(native_hip).items()},
              "game_files_modified": False, "prefix_modified": False,
              "rendering_verified": False, "install_ready": False}
    if not approved:
        return report
    if os.geteuid() == 0:
        raise ValueError("Do not build as root.")
    build_cache = output.parent / "hip7-build" if source_archive is not None else None
    if build_cache is None:
        verified = hip7.build(approved=True)
    else:
        destination = hip7.destination(build_cache)
        if destination.exists() and not hip7.status(build_cache)["ready"]:
            if any(p.is_symlink() for p in (destination, *destination.parents)):
                raise ValueError("Redirected private HIP build output.")
            retired = Path(tempfile.mkdtemp(prefix="retired-hip7-", dir=build_cache))
            destination.rename(retired / destination.name)
        verified = hip7.build(approved=True, cache=build_cache, archive=source_archive)
    if not verified["ready"]:
        raise ValueError("Dedicated HIP7 bridge failed verification.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".nh-linux-", dir=output.parent) as temp:
        work = Path(temp)
        bundle = work / "bundle"
        bundle.mkdir(mode=0o700)
        hip = bundle / "hip"
        (hip / "x86_64-windows").mkdir(parents=True)
        (hip / "x86_64-unix").mkdir()
        for name in hip7.BINARIES:
            source = hip7.destination(build_cache) / name
            target = hip / ("x86_64-windows" if name.endswith(".dll") else "x86_64-unix") / name
            shutil.copyfile(source, target)
            if digest(target) != verified["binary_sha256"][name]:
                raise ValueError("HIP bridge changed during staging.")
        hip_libs = stage_libs(native_hip, hip / "native-libs", include="libamdhip64.so.7")
        run(["patchelf", "--force-rpath", "--set-rpath",
             "$ORIGIN/../native-libs", str(hip / "x86_64-unix/amdhip64_7.so")])
        lz = work / "lzms"
        (lz / "x86_64-windows").mkdir(parents=True)
        (lz / "x86_64-unix").mkdir()
        unix = lz / "x86_64-unix/amdnr_lzms.so"
        pe = lz / "x86_64-windows/amdnr_lzms.dll"
        spec = work / "cabinet.spec"
        spec.write_text("@ stdcall CreateDecompressor(long ptr ptr)\n"
                        "@ stdcall Decompress(ptr ptr long ptr long ptr)\n"
                        "@ stdcall CloseDecompressor(ptr)\n", encoding="utf-8")
        run(["gcc", "-shared", "-fPIC", "-std=gnu11", "-O2", "-Wall", "-Wextra",
             "-DLZMS_UNIX", str(SOURCE), "-lwim", "-o", str(unix)])
        run(["winegcc", "-b", "x86_64-w64-mingw32", "-m64", "-shared", "-std=gnu11",
             "-O2", "-Wall", "-Wextra", "-I" + str(wine_include), str(SOURCE),
             "-Wb,--export=" + str(spec), "-lntdll", "-o", str(pe)])
        run(["winebuild", "--builtin", str(pe)])
        exports = inspect_pe(pe)
        if exports["architecture"] != "x86_64" or not set(cabinet.NEW.values()) <= set(exports["exports"]):
            raise ValueError("LZMS PE export verification failed.")
        proxy = bundle / "cabinet"
        run([sys.executable, str(ROOT / "tools/neuralhub_lzms/build_cabinet_proxy.py"),
             "--original", str(original), "--bridge", str(lz), "--output", str(proxy)])
        if digest(proxy / "cabinet_original.dll") != original_sha:
            raise ValueError("Selected Proton Cabinet changed during preparation.")
        proxy_unix = proxy / "x86_64-unix/amdnr_lzms.so"
        lz_libs = stage_libs(proxy_unix, proxy / "native-libs")
        run(["patchelf", "--force-rpath", "--set-rpath",
             "$ORIGIN/../native-libs", str(proxy_unix)])
        receipt = {**report, "status": "compatibility_bundle_prepared",
                   "hip_dependencies": hip_libs, "lzms_dependencies": lz_libs,
                   "files": {p.relative_to(bundle).as_posix(): digest(p)
                             for p in sorted(bundle.rglob("*")) if p.is_file()},
                   "abi_exports_verified": True, "proton_smoke_verified": False}
        (bundle / "linux-compatibility.json").write_text(json.dumps(receipt, indent=2) + "\n")
        # Never replace an existing destination, including an empty directory.
        output.mkdir(mode=0o700)
        for path in bundle.iterdir():
            path.rename(output / path.name)
    return receipt


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--proton", type=Path, required=True)
    p.add_argument("--native-hip", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--wine-include", type=Path, default=Path("/usr/include/wine"))
    p.add_argument("--approve", action="store_true")
    args = p.parse_args()
    try:
        result = prepare(args.proton, args.native_hip, args.output, approved=args.approve,
                         wine_include=args.wine_include)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        result = {"status": "blocked", "error": str(error)}
        if isinstance(error, subprocess.CalledProcessError):
            result["stderr"] = error.stderr
    print(json.dumps(result, indent=2))
    return int(result["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
