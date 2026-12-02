#!/usr/bin/env python3
"""Test registry value ownership with our own disposable Proton prefix.

Never accepts a real prefix. Uses reg.exe, not direct user.reg editing.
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

    def run(self, *args):
        return subprocess.run([str(self.proton), "run", "reg.exe", *args],
                              env=self.env, cwd=self.scratch, capture_output=True,
                              text=True, errors="replace", timeout=180)

    def checked(self, *args):
        result = self.run(*args)
        if result.returncode:
            raise ValueError("Registry command failed: " + result.stdout[-500:] + result.stderr[-1000:])
        return result.stdout

    def get(self, name):
        # Query the whole known key; a failed query is never treated as absence.
        # Wine console output can disappear under Proton. Redirect inside
        # the Windows guest instead of relying on the host stdout pipe.
        output_file = self.scratch / "registry-query.txt"
        output_file.unlink(missing_ok=True)
        guest_path = "Z:" + str(output_file).replace("/", "\\")
        command = 'reg.exe query "' + KEY + '" > "' + guest_path + '"'
        self.checked("query", KEY)
        result = subprocess.run([str(self.proton), "run", "cmd.exe", "/d", "/c", command],
                                env=self.env, cwd=self.scratch, capture_output=True,
                                text=True, errors="replace", timeout=180)
        if result.returncode or not output_file.is_file():
            raise ValueError("Guest registry query failed: " + json.dumps({
                "returncode": result.returncode, "stdout": result.stdout[-2000:],
                "stderr": result.stderr[-2000:]}))
        raw = output_file.read_bytes()
        if not raw:
            raise ValueError("Guest registry query produced empty output.")
        output = raw.decode("utf-16" if raw.startswith(b"\xff\xfe") else
                            "utf-16-le" if b"\x00" in raw else "utf-8", errors="replace")
        self.last_query = output
        rows = []
        for line in output.splitlines():
            match = re.match(r"^\s+(\S+)\s+(REG_\S+)(?:\s+(.*))?$", line)
            if match and match[1].casefold() == name.casefold():
                rows.append((match[2], match[3] or ""))
        if len(rows) > 1:
            raise ValueError("Ambiguous registry query.")
        if not rows:
            return None
        if rows[0][0] != "REG_SZ" or not re.fullmatch(r"[a-zA-Z,]+", rows[0][1]):
            raise ValueError("Unsupported existing registry value; refusing modification.")
        return rows[0][1]

    def set(self, name, value):
        self.checked("add", KEY, "/v", name, "/t", "REG_SZ", "/d", value, "/f")
        actual = self.get(name)
        if actual != value:
            raise ValueError("Registry write verification failed: " + json.dumps({
                "name": name, "expected": value, "actual": actual,
                "query_stdout": self.last_query[-4000:],
            }))

    def delete(self, name):
        self.checked("delete", KEY, "/v", name, "/f")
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
