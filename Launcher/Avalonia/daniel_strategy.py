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
    "neuralhub-host", "0.6.1",
    "Requires verified host assets, imported data, and complete HIP7 compatibility.")



def version_key(version: str) -> tuple[int, ...]:
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,3}", version):
        raise ValueError(f"Invalid Daniel version: {version!r}")
    return tuple(int(part) for part in version.split("."))


def installation_strategy(version: str) -> Strategy:
    """Select the installation family independently of hardware validation."""
    if version == "lmxxf":
        return Strategy("lmxxf", "0", "Native AMDNR model")
    key = version_key(version)
    return NEURALHUB if (key + (0,) * (4 - len(key))) > (0, 6, 0, 0) else LEGACY


def resolve(requested: str, compatible: tuple[str, ...]) -> tuple[str, Strategy]:
    """Resolve a choice without conflating strategy and asset compatibility.

    The legacy branch requires a reviewed host/pass-DLL pair. An explicit
    NeuralHub version goes to acquisition, which validates its real assets.
    """
    if requested == "latest":
        versions = [v for v in compatible if v != "lmxxf"]
        if not versions:
            raise RuntimeUnavailable("No Daniel runtime is available for this AMDNR host.")
        requested = max(versions, key=version_key)
    strategy = installation_strategy(requested)
    if strategy != NEURALHUB and requested not in compatible:
        raise RuntimeUnavailable(
            f"Unsupported neural runtime {requested!r}: no verified legacy profile for this host.")
    return requested, strategy
