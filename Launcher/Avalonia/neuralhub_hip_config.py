# SPDX-License-Identifier: GPL-3.0-or-later
"""Transactional NeuralHub HIP compute setting for an existing Wine/Proton prefix.

NeuralHub's [Compute] Backend=HIP is a *global* settings.ini preference in the
vendor's LocalAppData, not the game's neuralhub.ini. Call this only as a step
of a consented, supported NeuralHub install. It does NOT enable NR on Linux.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

MAX_INI_BYTES = 1024 * 1024
RECEIPT = "neuralhub-hip-settings.json"
ORIGINAL = "original.ini"
_HEADING = re.compile(r"^\s*\[\s*([^\]]+)\s*\](?:\s*[;#].*)?$")
_BACKEND = re.compile(r"^(\s*Backend\s*=\s*)([^;#\r\n]*)(.*)$", re.I)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def render_hip_setting(original: bytes) -> bytes:
    """Change only the relevant INI line; retain all other settings/comments."""
    if len(original) > MAX_INI_BYTES:
        raise ValueError("NeuralHub settings exceed supported size.")
    bom = original.startswith(bytes((239, 187, 191)))
    try:
        text = original[3:].decode("utf-8") if bom else original.decode("utf-8")
    except UnicodeError as error:
        raise ValueError("NeuralHub settings are not UTF-8; refusing lossy edits.") from error
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    sections = []
    for index, line in enumerate(lines):
        match = _HEADING.fullmatch(line.rstrip("\r\n"))
        if match and match.group(1).strip().lower() == "compute":
            sections.append(index)
    if len(sections) > 1:
        raise ValueError("Duplicate [Compute] sections; refusing ambiguous edit.")
    if not sections:
        if text and not text.endswith(("\n", "\r")):
            text += newline
        text += "[Compute]" + newline + "Backend=HIP" + newline
        return (bytes((239, 187, 191)) if bom else b"") + text.encode("utf-8")
    start = sections[0] + 1
    end = next((i for i in range(start, len(lines))
                if _HEADING.fullmatch(lines[i].rstrip("\r\n"))), len(lines))
    matches = []
    for index in range(start, end):
        body = lines[index].rstrip("\r\n")
        found = _BACKEND.fullmatch(body)
        if found:
            matches.append((index, found))
    if len(matches) > 1:
        raise ValueError("Duplicate NeuralHub [Compute] Backend keys.")
    if matches:
        index, found = matches[0]
        suffix = lines[index][len(lines[index].rstrip("\r\n")):]
        lines[index] = (found.group(1) + "HIP" +
                        found.group(2)[len(found.group(2).rstrip()):] +
                        found.group(3) + suffix)
    else:
        if end > 0 and not lines[end - 1].endswith(("\n", "\r")):
            lines[end - 1] += newline
        lines.insert(end, "Backend=HIP" + newline)
    result = "".join(lines).encode("utf-8")
    return (bytes((239, 187, 191)) if bom else b"") + result


def _safe_file(path: Path) -> bytes | None:
    if path.is_symlink():
        raise ValueError("Refusing symlinked NeuralHub configuration.")
    if not path.exists():
        return None
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_INI_BYTES:
        raise ValueError("NeuralHub configuration is not a supported regular file.")
    return path.read_bytes()


def _write_atomic(path: Path, data: bytes) -> None:
    pending = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".amdnr-neuralhub-", dir=path.parent,
                                         delete=False) as file:
            pending = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def settings_for_prefix(prefix: Path) -> Path:
    """Find the vendor-global LocalAppData config within a chosen Proton prefix.

    Never guess between Windows user profiles or follow symlinks. An absent
    vendor installation is a guided prerequisite, not a reason to create a
    fake NeuralHub runtime in a game's prefix.
    """
    prefix = Path(prefix).expanduser().absolute()
    drive = prefix / "drive_c"
    users = drive / "users"
    if (prefix.is_symlink() or drive.is_symlink() or users.is_symlink()
            or not users.is_dir()):
        raise ValueError("Selected Proton prefix has no safe drive_c/users directory.")
    profiles = list(users.iterdir())
    if len(profiles) > 64:
        raise ValueError("Too many Windows user profiles in the prefix.")
    matches = []
    for user in profiles:
        if user.name.casefold() in {"public", "default", "default user", "all users"}:
            continue
        if user.is_symlink() or not user.is_dir():
            continue
        appdata = user / "AppData"
        local = appdata / "Local"
        vendor_dir = local / "Danielblnc"
        vendor = vendor_dir / "NeuralHub"
        if (not appdata.is_symlink() and not local.is_symlink()
                and not vendor_dir.is_symlink() and not vendor.is_symlink()
                and vendor.is_dir()
                and vendor.resolve().is_relative_to(prefix.resolve())):
            matches.append(vendor / "settings.ini")
    if len(matches) != 1:
        raise ValueError(
            "Cannot unambiguously locate NeuralHub's global settings in the selected Proton prefix.")
    return matches[0]


def apply(settings: Path, journal: Path, *, approved: bool = False) -> dict:
    """Write HIP configuration only after explicit approval, journaling first."""
    if not approved:
        raise ValueError("NeuralHub settings change requires installer approval.")
    settings, journal = Path(settings).absolute(), Path(journal).absolute()
    if (settings.name != "settings.ini" or settings.parent.name.casefold() != "neuralhub"
            or settings.parent.parent.name.casefold() != "danielblnc"
            or settings.parent.parent.parent.name.casefold() != "local"):
        raise ValueError("Expected the vendor's NeuralHub settings.ini, not the game's neuralhub.ini.")
    if settings.parent.is_symlink() or not settings.parent.is_dir():
        raise ValueError("Vendor configuration folder must exist without symlinks.")
    old = _safe_file(settings)
    updated = render_hip_setting(old or b"")
    if journal.exists() or journal.is_symlink():
        marker = journal / RECEIPT
        if journal.is_symlink() or not journal.is_dir() or marker.is_symlink() or not marker.is_file() or marker.stat().st_size > MAX_INI_BYTES:
            raise ValueError("NeuralHub settings recovery journal is unsafe.")
        record = json.loads(marker.read_text(encoding="utf-8"))
        if (record.get("settings") != str(settings) or record.get("managed") is not True
                or record.get("runtime") != "0.9.0"):
            raise ValueError("NeuralHub settings recovery journal does not match target.")
        if record.get("existed") is True:
            original = _safe_file(journal / ORIGINAL)
            if original is None or _sha(original) != record.get("old_sha256"):
                raise ValueError("NeuralHub settings recovery copy is missing or corrupt.")
        elif record.get("existed") is not False or record.get("old_sha256") is not None:
            raise ValueError("Invalid NeuralHub settings recovery journal.")
        if old is not None and old == updated and _sha(old) == record.get("new_sha256"):
            return {"changed": False, "settings": str(settings), "journal": str(journal),
                    "recovery_required": True, "already_configured": True}
        raise ValueError("NeuralHub settings already have a recovery journal; restore or inspect it before changing settings.")
    if old == updated:
        return {"changed": False, "settings": str(settings), "recovery_required": False}
    if journal.parent.is_symlink():
        raise ValueError("Refusing symlinked journal parent.")
    journal.parent.mkdir(parents=True, exist_ok=True)
    pending = Path(tempfile.mkdtemp(prefix=".neuralhub-settings-", dir=journal.parent))
    try:
        if old is not None:
            (pending / ORIGINAL).write_bytes(old)
        record = {"settings": str(settings), "existed": old is not None,
                  "old_sha256": _sha(old) if old is not None else None,
                  "new_sha256": _sha(updated), "runtime": "0.9.0",
                  "managed": True, "rollback_available": True}
        (pending / RECEIPT).write_text(json.dumps(record, indent=2) + "\n",
                                       encoding="utf-8")
        pending.rename(journal)  # Recovery exists before the prefix is changed.
        _write_atomic(settings, updated)
    finally:
        if pending.exists():
            import shutil
            shutil.rmtree(pending)
    return {"changed": True, "settings": str(settings),
            "journal": str(journal), "recovery_required": True}


def restore(settings: Path, journal: Path) -> dict:
    """Restore only the exact managed setting; never override later user edits."""
    settings, journal = Path(settings).absolute(), Path(journal).absolute()
    marker = journal / RECEIPT
    if journal.is_symlink() or not journal.is_dir() or not marker.is_file() or marker.is_symlink():
        raise ValueError("NeuralHub settings recovery record is missing or unsafe.")
    record = json.loads(marker.read_text(encoding="utf-8"))
    if record.get("settings") != str(settings) or record.get("managed") is not True:
        raise ValueError("NeuralHub settings recovery record does not match target.")
    current = _safe_file(settings)
    sha = _sha(current) if current is not None else None
    if sha not in (record["new_sha256"], record["old_sha256"]):
        raise ValueError("NeuralHub settings were modified after installation; preserving user changes.")
    if record["existed"]:
        original = _safe_file(journal / ORIGINAL)
        if original is None or _sha(original) != record["old_sha256"]:
            raise ValueError("NeuralHub settings recovery copy is missing or corrupt.")
        _write_atomic(settings, original)
    elif current is not None:
        settings.unlink()
    # Do not silently erase the recovery record; keep it for managed uninstall.
    return {"restored": True, "settings": str(settings), "journal_preserved": True}
