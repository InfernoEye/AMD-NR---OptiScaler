#!/usr/bin/env python3
"""Test registry value ownership with our own disposable Proton prefix.

Never accepts a real prefix. Uses Win32 registry APIs, not direct user.reg editing.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import sys

KEY = r"HKCU\Software\Wine\AppDefaults\amdnr-registry-test.exe\DllOverrides"
VALUE = "cabinet"
DESIRED = "native,builtin"

GUEST = r"""
#include <windows.h>
#include <stdio.h>
#include <string.h>
#define KEY "Software\\Wine\\AppDefaults\\amdnr-registry-test.exe\\DllOverrides"
int main(int argc, char **argv) {
    HKEY key = NULL;
    LONG rc;
    DWORD type=0, size=256;
    char data[256]={0};
    const char *op, *name;
    FILE *out;
    if (argc < 3) return 90;
    op=argv[1]; name=argv[2];
    if (strcmp(name,"cabinet") && strcmp(name,"unrelated")) return 91;
    out=fopen("registry-result.txt","wb");
    if (!out) return 92;
    if (!strcmp(op,"set") && argc==4) {
        rc=RegCreateKeyExA(HKEY_CURRENT_USER,KEY,0,NULL,0,KEY_SET_VALUE,NULL,&key,NULL);
        if (!rc) rc=RegSetValueExA(key,name,0,REG_SZ,(const BYTE *)argv[3],(DWORD)strlen(argv[3])+1);
    } else if (!strcmp(op,"get") && argc==3) {
        rc=RegOpenKeyExA(HKEY_CURRENT_USER,KEY,0,KEY_QUERY_VALUE,&key);
        if (!rc) rc=RegQueryValueExA(key,name,NULL,&type,(BYTE *)data,&size);
        if (!rc && (type!=REG_SZ || size<1 || size>sizeof(data) || data[size-1]!=0 || strlen(data)+1!=size))
            rc=ERROR_INVALID_DATA;
    } else if (!strcmp(op,"delete") && argc==3) {
        rc=RegOpenKeyExA(HKEY_CURRENT_USER,KEY,0,KEY_SET_VALUE,&key);
        if (!rc) rc=RegDeleteValueA(key,name);
    } else rc=ERROR_INVALID_PARAMETER;
    if (key) {
        if (!rc && strcmp(op,"get")) rc=RegFlushKey(key);
        RegCloseKey(key);
    }
    fprintf(out,"%ld\n",rc);
    if (!rc && !strcmp(op,"get")) fprintf(out,"%s\n",data);
    return fclose(out) ? 93 : 0;
}
"""


class Registry:
    def __init__(self, proton, scratch):
        self.proton = proton
        self.scratch = scratch
        self.env = os.environ.copy()
        for key in ("WINEDLLOVERRIDES", "WINEDLLPATH", "LD_PRELOAD", "WINEPREFIX"):
            self.env.pop(key, None)
        compat = scratch / "compatdata"
        compat.mkdir()
        self.env.update({"HOME": str(scratch), "XDG_CACHE_HOME": str(scratch / "cache"),
                         "XDG_CONFIG_HOME": str(scratch / "config"),
                         "STEAM_COMPAT_DATA_PATH": str(compat),
                         "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(Path.home() / ".steam/root"),
                         "WINEPREFIX": str(compat / "pfx"), "WINEARCH": "win64",
                         "SteamAppId": "0", "SteamGameId": "0"})

        source = scratch / "registry-helper.c"
        self.exe = scratch / "registry-helper.exe"
        source.write_text(GUEST)
        subprocess.run(["x86_64-w64-mingw32-gcc", "-O2", str(source),
                        "-o", str(self.exe), "-ladvapi32"], check=True,
                       capture_output=True, text=True, timeout=90)

    def call(self, operation, name, *args):
        marker = self.scratch / "registry-result.txt"
        marker.unlink(missing_ok=True)
        result = subprocess.run([str(self.proton), "run", str(self.exe),
                                 operation, name, *args], env=self.env,
                                cwd=self.scratch, capture_output=True,
                                text=True, errors="replace", timeout=180)
        if result.returncode or not marker.is_file() or marker.stat().st_size > 1024:
            raise ValueError("Registry helper did not produce a valid result: " + json.dumps({
                "operation": operation, "returncode": result.returncode,
                "stderr": result.stderr[-2000:]}))
        lines = marker.read_text(encoding="ascii").splitlines()
        if not lines or not lines[0].isdecimal():
            raise ValueError("Invalid registry helper result.")
        code = int(lines[0])
        if operation == "get" and code == 2 and len(lines) == 1:
            return None
        if code:
            raise ValueError(f"Win32 registry {operation} failed: {code}")
        if operation == "get":
            if len(lines) != 2 or not re.fullmatch(r"[a-zA-Z,]+", lines[1]):
                raise ValueError("Unsupported registry string.")
            return lines[1]
        if len(lines) != 1:
            raise ValueError("Unexpected registry helper output.")

    def get(self, name):
        return self.call("get", name)

    def set(self, name, value):
        self.call("set", name, value)
        if self.get(name) != value:
            raise ValueError("Registry write verification failed: " + name)

    def delete(self, name):
        self.call("delete", name)
        if self.get(name) is not None:
            raise ValueError("Registry deletion verification failed.")


def journal(path, record):
    fd, filename = tempfile.mkstemp(prefix=".registry-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(filename, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        Path(filename).unlink(missing_ok=True)


def apply(reg, path):
    if path.exists():
        raise ValueError("Existing transaction.")
    before = reg.get(VALUE)
    record = {"schema": 1, "key": KEY, "value": VALUE,
              "before": before, "after": DESIRED, "phase": "prepared"}
    journal(path, record)
    if reg.get(VALUE) != before:
        raise ValueError("Registry changed before deployment.")
    reg.set(VALUE, DESIRED)
    record["phase"] = "installed"
    journal(path, record)


def restore(reg, path):
    record = json.loads(path.read_text())
    if (record.get("schema"), record.get("key"), record.get("value"), record.get("after")) != (
            1, KEY, VALUE, DESIRED):
        raise ValueError("Unexpected registry journal.")
    before = record["before"]
    current = reg.get(VALUE)
    if current != before:
        if current != DESIRED:
            raise ValueError("External registry modification; refusing rollback.")
        if before is None:
            reg.delete(VALUE)
        else:
            reg.set(VALUE, before)
    if reg.get(VALUE) != before:
        raise ValueError("Restoration verification failed.")
    record["phase"] = "restored"
    journal(path, record)


def exercise(proton):
    proton = proton.expanduser().resolve(strict=True)
    if proton.name != "proton" or not os.access(proton, os.X_OK):
        raise ValueError("Select executable Proton runner.")
    results = {}
    with tempfile.TemporaryDirectory(prefix="amdnr-registry-fixture-") as work:
        scratch = Path(work)
        reg = Registry(proton, scratch)
        reg.set("unrelated", "builtin")
        for label, before in (("absent_value_restored", None),
                              ("existing_value_restored", "builtin"),
                              ("identical_value_preserved", DESIRED)):
            if before is not None:
                reg.set(VALUE, before)
            elif reg.get(VALUE) is not None:
                reg.delete(VALUE)
            receipt = scratch / (label + ".json")
            apply(reg, receipt)
            reg.set("unrelated", "native")
            restore(reg, receipt)
            restore(reg, receipt)
            if reg.get(VALUE) != before or reg.get("unrelated") != "native":
                raise ValueError("Rollback failed: " + label)
            results[label] = True
        reg.set(VALUE, "builtin")
        receipt = scratch / "interrupted.json"
        journal(receipt, {"schema": 1, "key": KEY, "value": VALUE,
                          "before": "builtin", "after": DESIRED, "phase": "prepared"})
        reg.set(VALUE, DESIRED)
        restore(reg, receipt)
        results["prepared_journal_recovery"] = reg.get(VALUE) == "builtin"
        receipt = scratch / "conflict.json"
        apply(reg, receipt)
        reg.set(VALUE, "native")
        try:
            restore(reg, receipt)
        except ValueError:
            if reg.get(VALUE) != "native":
                raise ValueError("Conflicting value was overwritten.")
        else:
            raise ValueError("Conflict was not rejected.")
        results["external_change_preserved"] = True
        results["unrelated_value_preserved"] = reg.get("unrelated") == "native"
    return {"passed": all(results.values()), "tests": results,
            "temporary_prefix": True, "real_prefix_modified": False,
            "game_files_modified": False, "install_ready": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--proton", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = exercise(args.proton)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result = {"passed": False, "error": str(error)}
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
