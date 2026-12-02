# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic Daniel runtime policy for the Linux launcher.

Only verified, host-compatible runtime versions may be installed. New NeuralHub
releases cannot be assumed compatible with the legacy three-pass DLL format.
This module is deliberately side-effect free: no downloads or game mutations.
"""
from dataclasses import dataclass
import re


class RuntimeUnavailable(ValueError):
    """The requested runtime has no verified Linux installation strategy."""


@dataclass(frozen=True)
class Strategy:
    kind: str
    minimum_version: str
    notes: str


LEGACY = Strategy(
    "legacy-pass-dll", "0.3.1",
    "Verified legacy DLLs must be hash-pinned to the selected AMDNR host.")
NEURALHUB = Strategy(
    "neuralhub-host", "0.8.0",
    "Requires verified host assets, imported data, and complete HIP7 compatibility.")

# Known formats, not a claim of working Linux support.
KNOWN_FORMATS = {"0.8.0": NEURALHUB, "0.9.0": NEURALHUB}


def version_key(version: str) -> tuple[int, ...]:
    if not isinstance(version, str) or not re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
        raise ValueError(f"Invalid Daniel version: {version!r}")
    return tuple(int(part) for part in version.split("."))


def installation_strategy(version: str) -> Strategy:
    """Select the installation family independently of hardware validation."""
    if version == "lmxxf":
        return Strategy("lmxxf", "0", "Native AMDNR model")
    key = version_key(version)
    return NEURALHUB if (key + (0,) * (4 - len(key))) > (0, 6, 0, 0) else LEGACY


def resolve(requested: str, compatible: tuple[str, ...]) -> tuple[str, Strategy]:
    """Resolve a user's version to an actually supported installation method.

    'latest' is the newest *verified compatible* version, never a speculative
    upstream version. Unknown or newer versions fail before any file operation.
    """
    supported = tuple(v for v in compatible if v != "lmxxf" and installation_strategy(v) == LEGACY)
    # The legacy installation API must never advertise unimplemented hosts.
    if requested == "lmxxf":
        return requested, Strategy("lmxxf", "0", "Native AMDNR model")
    if requested == "latest":
        if not supported:
            raise RuntimeUnavailable("No verified Daniel runtime for this AMDNR host.")
        requested = max(supported, key=version_key)
    if re.fullmatch(r"\d+(?:\.\d+){1,3}", requested) and installation_strategy(requested) == NEURALHUB:
        raise RuntimeUnavailable(
            f"Daniel {requested} NeuralHub cannot be installed on this Linux "
            "HIP bridge yet. The launcher will not install "
            "it using the legacy pass-DLL method or silently downgrade.")
    if requested not in supported:
        raise RuntimeUnavailable(
            f"Unsupported neural runtime {requested!r}: no verified profile for this host.")
    if installation_strategy(requested) == NEURALHUB:
        raise RuntimeUnavailable(
            f"Daniel {requested} requires a verified NeuralHub host strategy.")
    return requested, LEGACY
