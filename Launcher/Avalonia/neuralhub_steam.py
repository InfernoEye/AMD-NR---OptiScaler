"""Read-only binding of a NeuralHub install to the game's real Steam runner."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re

from tools import neuralhub09_managed_game as game

_TOKEN = re.compile(r'\s+|//[^\n]*|"((?:\\.|[^"\\])*)"|([{}])|([^\s{}"]+)')
_APPID = re.compile(r'appmanifest_([1-9][0-9]{0,9})\.acf\Z')


def _read(path: Path, limit: int = 8 * 1024**2) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f"Invalid Steam metadata: {path}")
    return path.read_text(encoding="utf-8-sig", errors="replace")


def _vdf(text: str) -> dict:
    root = {}
    stack = [root]
    key = None
    for match in _TOKEN.finditer(text):
        quoted, brace, bare = match.groups()
        if quoted is not None or bare is not None:
            token = bare if quoted is None else re.sub(r'\\([\\"])', r'\1', quoted)
            if key is None:
                key = token.casefold()
            else:
                if key in stack[-1]:
                    raise ValueError(f"Ambiguous Steam metadata key: {key}")
                stack[-1][key] = token
                key = None
        elif brace == "{" and key is not None and len(stack) < 64 and key not in stack[-1]:
            child = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif brace == "}" and key is None and len(stack) > 1:
            stack.pop()
        elif brace:
            raise ValueError("Invalid Steam metadata structure.")
    if len(stack) != 1 or key is not None:
        raise ValueError("Incomplete Steam metadata.")
    return root


def _branch(data, *keys):
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def appid_for(exe: Path) -> str:
    common = next((p for p in exe.parents if p.name == "common" and p.parent.name == "steamapps"), None)
    if common is None:
        raise ValueError("NeuralHub currently needs a game installed in a Steam library.")
    install = exe.relative_to(common).parts[0]
    matches = []
    for manifest in sorted(common.parent.glob("appmanifest_*.acf")):
        match = _APPID.fullmatch(manifest.name)
        if not match:
            continue
        try:
            raw = _read(manifest, 1024**2)
            ids = re.findall(r'"appid"\s+"([^"\n]+)"', raw, re.I)
            dirs = re.findall(r'"installdir"\s+"([^"\n]+)"', raw, re.I)
        except (OSError, ValueError):
            continue
        if ids == [match[1]] and dirs == [install]:
            matches.append(match[1])
    if len(matches) != 1:
        raise ValueError("Could not identify a unique Steam AppID for the selected executable.")
    return matches[0]


def _clients(roots: list[Path], library: Path) -> list[Path]:
    clients = []
    for root in roots:
        if root == library:
            clients.append(root)
            continue
        index = root / "steamapps/libraryfolders.vdf"
        if index.is_file():
            # Both old and new library indexes have quoted values; match only
            # exact paths to a selected library, never take paths from this file.
            values = re.findall(r'"(?:path|[1-9][0-9]*)"\s+"((?:\\.|[^"\\])*)"',
                                _read(index), re.I)
            if str(library) in [x.replace(r"\\", "\\") for x in values]:
                clients.append(root)
    return clients or roots


def _proton_script(path: Path) -> Path:
    path = path.expanduser()
    if path.is_dir():
        path = path / "proton"
    path = path.resolve(strict=True)
    if path.name != "proton" or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f"Expected an executable Proton launcher named 'proton': {path}")
    return path


def _mapped_proton(client: Path, appid: str, libraries: list[Path]) -> Path:
    config = _vdf(_read(client / "config/config.vdf"))
    mapping = _branch(config, "installconfigstore", "software", "valve", "steam", "compattoolmapping")
    entry = _branch(mapping, appid)
    if not _branch(entry, "name"):
        entry = _branch(mapping, "0")
    name = _branch(entry, "name")
    if not isinstance(name, str) or not name:
        raise ValueError("No explicit Steam Proton mapping found. Select a Proton version for the game "
                         "in Steam or specify --bridge-proton /path/to/proton.")
    # Internal Steam tool IDs can differ from their display names and folder names.
    candidates = set()
    bases = [client / "compatibilitytools.d", *(p / "steamapps/common" for p in libraries)]
    for base in dict.fromkeys(bases):
        for manifest in base.glob("*/compatibilitytool.vdf"):
            try:
                toolset = _branch(_vdf(_read(manifest, 1024**2)), "compatibilitytools", "compat_tools")
                entry = _branch(toolset, name.casefold())
                if not isinstance(entry, dict):
                    continue
                install = entry.get("install_path", ".")
                if not isinstance(install, str) or Path(install).is_absolute() or ".." in Path(install).parts:
                    continue
                candidates.add(_proton_script(manifest.parent / install))
            except (OSError, ValueError):
                continue
    if len(candidates) != 1:
        raise ValueError(f"Steam Proton tool {name!r} has no unique installed launcher. "
                         "Specify --bridge-proton /path/to/proton.")
    return candidates.pop()


@dataclass(frozen=True)
class SteamGame:
    executable: Path
    appid: str
    prefix: Path
    client: Path
    proton: Path
    roots: tuple[Path, ...]
    binding: tuple | None = None

    def guard(self):
        if game.guard(self.executable, self.appid, list(self.roots)) != (self.executable, self.prefix):
            raise ValueError("Game executable or Steam prefix changed during the operation.")
        if self.binding is not None and self.binding != _identity(self.executable, self.prefix):
            raise ValueError("Game executable, directory or prefix was replaced during the operation.")


def _identity(exe: Path, prefix: Path) -> tuple:
    return tuple(tuple(game.identity(path)) for path in (exe, exe.parent, prefix))


def resolve(exe: Path, *, appid: str | None = None, proton: Path | None = None,
            client: Path | None = None) -> SteamGame:
    from amdnr_launcher import steam_libraries, steam_roots
    if exe.is_symlink():
        raise ValueError("Select the real Windows game executable, not a symlink.")
    exe = exe.resolve(strict=True)
    appid = appid or appid_for(exe)
    roots = steam_roots()
    exe, pfx = game.guard(exe, appid, roots)
    common = next(p for p in exe.parents if p.name == "common" and p.parent.name == "steamapps")
    clients = _clients(roots, common.parent.parent)
    if client is not None:
        client = client.resolve(strict=True)
        if client not in clients:
            raise ValueError("Steam client previously used for this prefix is unavailable.")
    elif len(clients) == 1:
        client = clients[0]
    else:
        raise ValueError("Cannot select one Steam client for this game library.")
    tool = _proton_script(proton) if proton is not None else _mapped_proton(client, appid, steam_libraries())
    return SteamGame(exe, appid, pfx, client, tool, tuple(roots), _identity(exe, pfx))
