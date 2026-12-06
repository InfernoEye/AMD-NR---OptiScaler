#!/usr/bin/env python3
"""Read-only Steam launch preview. Never writes Steam configuration."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
import shlex
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import neuralhub09_r30_preflight as check
from tools.neuralhub_lzms import build_cabinet_proxy as cabinet

OVERRIDES = "amdhip64_7=b,n;dxgi=n;version,d3d12,d3d12core=n,b;cabinet_original=n,b;amdnr_lzms=b,n"
REQUIRED = {
    "hip/x86_64-windows/amdhip64_7.dll",
    "hip/x86_64-unix/amdhip64_7.so",
    "hip/x86_64-unix/libamdnr_signal_guard.so",
    "hip/native-libs/libamdhip64.so.7",
    "cabinet/cabinet.dll", "cabinet/cabinet_original.dll",
    "cabinet/amdnr_lzms.dll", "cabinet/x86_64-windows/amdnr_lzms.dll",
    "cabinet/x86_64-unix/amdnr_lzms.so",
}
BLOCKED = {"WINEDLLOVERRIDES", "WINEDLLPATH", "LD_PRELOAD", "LD_LIBRARY_PATH",
           "LD_AUDIT", "WINEPREFIX", "STEAM_COMPAT_DATA_PATH", "WINEARCH"}
# Conservative allowlist: don't interpret shell programs or arbitrary wrappers.
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=[A-Za-z0-9_.,:+/-]*")
ARG = re.compile(r"[A-Za-z0-9_.,:+/=-]+")
WRAPPERS = {"gamemoderun", "mangohud"}


def parse_existing(raw):
    raw = raw.strip() or "%command%"
    if raw.count("%command%") != 1:
        raise ValueError("Expected exactly one %command% placeholder.")
    if any(c in raw for c in "\n\r;&|<>$" + chr(96) + "\\"):
        raise ValueError("Shell expressions or complex quoting require manual review.")
    words = shlex.split(raw)
    if "%command%" not in words:
        raise ValueError("Placeholder must be a separate argument.")
    pos = words.index("%command%")
    assignments, wrappers = [], []
    names = set()
    for word in words[:pos]:
        if ASSIGNMENT.fullmatch(word) and not wrappers:
            key = word.split("=", 1)[0]
            if key in BLOCKED or key.startswith(("AMDNR_", "PROTON_", "WINE")) or key in names:
                raise ValueError("Existing environment requires manual review: " + key)
            names.add(key)
            assignments.append(word)
        elif word in WRAPPERS and word not in wrappers:
            wrappers.append(word)
        else:
            raise ValueError("Unsupported existing wrapper or assignment: " + word)
    args = words[pos+1:]
    if any(not ARG.fullmatch(word) for word in args):
        raise ValueError("Complex game arguments require manual review.")
    return assignments, wrappers, args


def generate(bundle, existing):
    assignments, wrappers, args = parse_existing(existing)
    # Steam substitutes %command% even within a path; loader paths also
    # cannot contain colons or spaces in LD_PRELOAD.
    path = str(bundle)
    if any(c in path for c in "\r\n\t :%"):
        raise ValueError("Bundle path contains unsupported loader characters.")
    managed = {
        "LD_PRELOAD": str(bundle / "hip/x86_64-unix/libamdnr_signal_guard.so"),
        "AMDNR_HIP_LIBRARY": str(bundle / "hip/native-libs/libamdhip64.so.7"),
        "WINEDLLPATH": str(bundle / "hip") + ":" + str(bundle / "cabinet"),
        "WINEDLLOVERRIDES": OVERRIDES,
    }
    prefix = [key + "=" + shlex.quote(value) for key,value in managed.items()]
    return " ".join(assignments + prefix + wrappers + ["%command%"] + args)


def verify_files(bundle, proton):
    """Verify the complete prepared bundle and return its pinned file inventory."""
    bundle = bundle.expanduser().absolute()
    proton = proton.expanduser().resolve(strict=True)
    if any(p.is_symlink() for p in (bundle,*bundle.parents)):
        raise ValueError("Redirected bundle.")
    receipt = json.loads(check.checked(bundle, "linux-compatibility.json", maximum=262144).read_text())
    if receipt.get("status") != "compatibility_bundle_prepared" or receipt.get("proton") != str(proton):
        raise ValueError("Bundle does not match selected Proton.")
    hashes = receipt["files"]
    if not isinstance(hashes, dict) or not REQUIRED <= set(hashes):
        raise ValueError("Incomplete bundle.")
    for name,digest in hashes.items():
        path = Path(name)
        if path.is_absolute() or ".." in path.parts or path.as_posix() != name:
            raise ValueError("Unsafe bundle entry.")
        if not isinstance(digest,str) or not re.fullmatch(r"[a-f0-9]{64}",digest):
            raise ValueError("Invalid bundle digest.")
        check.checked(bundle,name,digest,maximum=1024*1024*1024)
    actual = set()
    for p in bundle.rglob("*"):
        if p.is_symlink() or not (p.is_dir() or p.is_file()):
            raise ValueError("Unexpected bundle entry.")
        if p.is_file():
            actual.add(p.relative_to(bundle).as_posix())
    if actual != set(hashes) | {"linux-compatibility.json"}:
        raise ValueError("Untracked bundle files.")
    original_sha = hashes["cabinet/cabinet_original.dll"]
    if receipt.get("cabinet_sha256", original_sha) != original_sha:
        raise ValueError("Cabinet original receipt mismatch.")
    check.checked(bundle,"cabinet/cabinet_original.dll",original_sha)
    check.checked(proton.parent,"files/lib/wine/x86_64-windows/cabinet.dll",original_sha)
    return bundle, hashes


def verify(bundle, proton):
    bundle, hashes = verify_files(bundle, proton)
    return bundle, len(hashes)


class Tests(unittest.TestCase):
    def test_empty(self):
        self.assertTrue(generate(Path("/tmp/bundle"),"").endswith("%command%"))
    def test_preserve(self):
        result = generate(Path("/tmp/bundle"),"VKD3D_DISABLE_EXTENSIONS=VK_EXT_mesh_shader,VK_NV_raw_access_chains gamemoderun %command% -dx12")
        self.assertTrue(result.startswith("VKD3D_DISABLE_EXTENSIONS="))
        self.assertTrue(result.endswith("gamemoderun %command% -dx12"))
    def test_no_global_cabinet(self):
        self.assertNotIn(";cabinet=",OVERRIDES)
        self.assertFalse(OVERRIDES.startswith("cabinet="))
    def test_conflicts(self):
        for raw in ('WINEDLLOVERRIDES="cabinet=n" %command%', 'LD_PRELOAD=x %command%',
                    'AMDNR_HIP_LIBRARY=x %command%', 'WINEPREFIX=x %command%',
                    '"/tmp/amdnr-linux/run.sh" %command%', '%command% %command%',
                    '%command% ; echo x', 'X=$HOME %command%', 'X=a X=b %command%'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                generate(Path("/tmp/bundle"),raw)
    def test_bad_path(self):
        for path in ("/tmp/a b","/tmp/a:b","/tmp/%command%"):
            with self.assertRaises(ValueError):
                generate(Path(path),"")
    def test_quoted_arg_rejected(self):
        with self.assertRaises(ValueError):
            generate(Path("/tmp/bundle"),'%command% "two words"')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--linux-bundle",type=Path)
    parser.add_argument("--proton",type=Path)
    parser.add_argument("--existing",default="")
    parser.add_argument("--self-test",action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return int(not unittest.TextTestRunner(verbosity=2).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful())
    if args.linux_bundle is None or args.proton is None:
        parser.error("--linux-bundle and --proton required")
    try:
        bundle,count = verify(args.linux_bundle,args.proton)
        report = {"status":"launch_preview_ready","launch_options":generate(bundle,args.existing),
                  "bundle_files_verified":count,"requires_scoped_cabinet_override":True,
                  "requires_managed_game_and_prefix":True,"steam_modified":False,
                  "game_files_modified":False,"prefix_modified":False,
                  "install_ready":False,"rendering_verified":False}
    except (OSError,ValueError,KeyError) as error:
        report = {"status":"blocked","error":str(error),"steam_modified":False}
    print(json.dumps(report,indent=2))
    return int(report["status"] == "blocked")


if __name__ == "__main__":
    sys.exit(main())
