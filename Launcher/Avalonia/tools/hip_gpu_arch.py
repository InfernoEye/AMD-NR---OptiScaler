#!/usr/bin/env python3
"""GPU architecture selection for optional HIP smoke tests (not NR certification).

Accepts hardware agent identifiers reported by local ROCm, or a separately
selected target that is confirmed present by the same hardware enumeration.
Never guesses a HIP target from the GPU's marketing name or silently uses
gfx1030 when another AMD GPU is installed.
"""
from __future__ import annotations

import re
import subprocess

ARCH_RE = re.compile(r"gfx(?:9[0-9a-f]{2,3}|10[0-9a-f]{2}|11[0-9a-f]{2}|12[0-9a-f]{2})\Z")
AGENT_RE = re.compile(r"^\s*Name:\s*(gfx[0-9a-f]+)(?:\s|$)", re.I | re.M)


def validate_arch(value: str) -> str:
    """Reject shell options, feature strings and all unreviewed targets."""
    if not isinstance(value, str) or ARCH_RE.fullmatch(value.lower()) is None:
        raise ValueError("Invalid HIP GPU architecture; expected a hardware gfx9/10/11/12 target.")
    return value.lower()


def parse_rocminfo(output: str) -> tuple[str, ...]:
    if len(output) > 1024 * 1024:
        raise ValueError("ROCm hardware report exceeds bounded size.")
    found = []
    for match in AGENT_RE.finditer(output):
        try:
            target = validate_arch(match.group(1))
        except ValueError:
            continue
        if target not in found:
            found.append(target)
        if len(found) > 32:
            raise ValueError("Too many ROCm GPU architecture agents.")
    return tuple(found)


def discover(*, rocminfo: str = "rocminfo", timeout: int = 15) -> tuple[str, ...]:
    if not 1 <= timeout <= 30:
        raise ValueError("ROCm discovery timeout outside permitted range.")
    try:
        completed = subprocess.run(
            [rocminfo], capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Cannot query local ROCm GPUs; install a working rocminfo and AMD ROCm runtime.") from error
    if completed.returncode:
        raise ValueError("ROCm GPU query failed; cannot safely select a kernel target.")
    return parse_rocminfo(completed.stdout)


def choose(requested: str = "auto", *, available: tuple[str, ...] | None = None) -> str:
    """Select a *locally reported* GPU ISA. No cross-family emulation claims."""
    if available is None:
        available = discover()
    present = tuple(dict.fromkeys(validate_arch(arch) for arch in available))
    if not present:
        raise ValueError("No compatible HIP GPU agents were reported by ROCm.")
    if requested == "auto":
        if len(present) != 1:
            raise ValueError(
                "Multiple ROCm GPU architectures detected (" + ", ".join(present) +
                "); choose one explicitly in a launcher-managed GPU check.")
        return present[0]
    target = validate_arch(requested)
    if target not in present:
        raise ValueError("Requested HIP GPU target " + target + " was not reported by local ROCm.")
    return target
