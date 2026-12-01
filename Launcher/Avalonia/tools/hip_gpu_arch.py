#!/usr/bin/env python3
"""GPU architecture selection for optional HIP smoke tests (not NR certification).

Accepts hardware agent identifiers reported by local ROCm, or a separately
selected target that is confirmed present by the same hardware enumeration.
Never guesses a HIP target from the GPU's marketing name or silently uses
gfx1030 when another AMD GPU is installed.
"""
from __future__ import annotations

import os
from pathlib import Path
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


# A physical PCI device is represented canonically; no marketing-name
# guesses or user-entered GPU family are needed for automatic selection.
_PCI = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]$", re.I)
_AGENT = re.compile(r"^\s*Agent\s+\d+\s*$", re.I | re.M)
_BDF = re.compile(r"^\s*BDFID:\s*(\d+)\s*$", re.I | re.M)
_VENDOR = re.compile(r"^\s*Device Type:\s*GPU\s*$", re.I | re.M)


def parse_gpu_agents(report: str) -> list[dict]:
    """Pair gfx ISA with its exact ROCm PCI BDF (within the GPU agent).

    BDFID encodes the low bus/device/function; the resolved sysfs PCI
    address supplies the domain. This is intentionally not an assumption
    about marketing model names or device ordering.
    """
    if len(report) > 1024 * 1024:
        raise ValueError("ROCm hardware report exceeds bounded size.")
    agents = []
    for section in _AGENT.split(report):
        if not _VENDOR.search(section):
            continue
        names = AGENT_RE.findall(section)
        if len(names) != 1:
            continue
        try:
            arch = validate_arch(names[0])
        except ValueError:
            continue
        bdf = _BDF.search(section)
        if bdf is None:
            continue
        encoded = int(bdf.group(1))
        if encoded < 0 or encoded > 0xffff:
            continue
        agents.append({
            "arch": arch,
            "bdf_short": "%02x:%02x.%d" % (
                (encoded >> 8) & 0xff, (encoded >> 3) & 0x1f, encoded & 7),
        })
        if len(agents) > 32:
            raise ValueError("Too many ROCm GPU agents.")
    return agents


def _amd_render_nodes(sysfs: Path) -> list[dict]:
    devices = []
    for node in sorted(sysfs.glob("renderD*")):
        try:
            pci = (node / "device").resolve(strict=True).name.lower()
            if not _PCI.fullmatch(pci):
                continue
            vendor = (node / "device/vendor").read_text().strip().lower()
            if vendor != "0x1002":
                continue
            boot = (node / "device/boot_vga")
            is_primary = boot.is_file() and boot.read_text().strip() == "1"
            device_file = node / "device/device"
            device_id = (device_file.read_text().strip().lower()
                         if device_file.is_file() else None)
            devices.append({"pci": pci, "bdf_short": pci[5:],
                            "boot_vga": is_primary,
                            "device_id": device_id,
                            "render_node": node.name})
        except (OSError, UnicodeError):
            continue
        if len(devices) > 32:
            raise ValueError("Too many AMD DRM render nodes.")
    return devices


def _vulkan_default_pci(devices: list[dict]) -> str | None:
    """Match Vulkan's first graphics device to a unique AMD DRM PCI device.

    vkEnumeratePhysicalDevices order is the GPU order presented by the
    Vulkan loader under the active Mesa/device-selection environment.
    Use numeric PCI *device IDs* only when they uniquely identify a DRM
    card. If Vulkan is unavailable or identical cards are installed, the
    existing explicit DRM/PRIME policy handles it instead.
    """
    try:
        completed = subprocess.run(
            ["vulkaninfo", "--summary"], capture_output=True,
            text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode or len(completed.stdout) > 1024 * 1024:
        return None
    first = re.search(
        r"(?ms)^\s*GPU0:\s*$([\s\S]*?)(?=^\s*GPU1:\s*$|\Z)",
        completed.stdout)
    if first is None:
        return None
    info = first.group(1)
    vendor = re.search(r"(?m)^\s*vendorID\s*=\s*(0x[0-9a-fA-F]+)", info)
    device = re.search(r"(?m)^\s*deviceID\s*=\s*(0x[0-9a-fA-F]+)", info)
    if vendor is None or device is None:
        return None
    if int(vendor.group(1), 16) != 0x1002:
        # Vulkan has explicitly selected a non-AMD GPU. Never replace
        # that decision with an unrelated AMD boot_vga fallback.
        raise ValueError("Vulkan's selected graphics GPU is not AMD.")
    selected_device = int(device.group(1), 16)
    matching = [
        item for item in devices
        if item.get("device_id") is not None
        and int(item["device_id"], 16) == selected_device
    ]
    if len(matching) != 1:
        # Identical AMD GPUs share the PCI device ID. Falling back to
        # boot_vga can silently choose a different card from Vulkan GPU0.
        raise ValueError(
            "Vulkan graphics GPU cannot be uniquely matched to an AMD PCI device.")
    return matching[0]["pci"]


def _selected_pci(devices: list[dict], *, env: dict[str, str]) -> str | None:
    if len(devices) == 1:
        return devices[0]["pci"]
    prime = env.get("DRI_PRIME", "").strip()
    if prime.startswith("pci-"):
        # Mesa's DRI_PRIME=pci-0000_03_00_0 has '_' as the function
        # separator; retain this format instead of guessing other strings.
        raw = prime[4:].split("_")
        if len(raw) == 4:
            pci = f"{raw[0]}:{raw[1]}:{raw[2]}.{raw[3]}".lower()
            if _PCI.fullmatch(pci) and any(x["pci"] == pci for x in devices):
                return pci
    # In a hybrid system DRI_PRIME=1 requests a non-primary GPU.
    if prime in ("1", "1!"):
        secondary = [x for x in devices if not x["boot_vga"]]
        if len(secondary) == 1:
            return secondary[0]["pci"]
    vulkan_pci = _vulkan_default_pci(devices)
    if vulkan_pci is not None:
        return vulkan_pci
    primary = [x for x in devices if x["boot_vga"]]
    if len(primary) == 1:
        return primary[0]["pci"]
    return None


def select_local_gpu(*, rocminfo: str = "rocminfo",
                     drm_root: Path = Path("/sys/class/drm"),
                     env: dict[str, str] | None = None) -> dict:
    """Auto match the graphics GPU to its ROCm ISA and physical PCI ID.

    The selected PCI is passed to the guest to select the same HIP device.
    If the PCI identity cannot be matched unambiguously, refuse unsafe
    cross-device GPU execution instead of asking the user to know a gfx code.
    """
    environment = os.environ if env is None else env
    try:
        completed = subprocess.run(
            [rocminfo], capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Cannot automatically detect AMD GPUs: rocminfo unavailable.") from error
    if completed.returncode:
        raise ValueError("ROCm GPU detection failed.")
    agents = parse_gpu_agents(completed.stdout)
    # Account for every gfx GPU agent, including agents missing BDFID.
    # Otherwise one PCI-addressed GPU can mask an additional unaddressed
    # device, and a guest test could silently use the wrong HIP device.
    gpu_sections = [
        section for section in _AGENT.split(completed.stdout)
        if _VENDOR.search(section)
        and len(AGENT_RE.findall(section)) == 1
    ]
    if agents and len(agents) != len(gpu_sections):
        raise ValueError("ROCm GPU PCI metadata is incomplete or ambiguous.")
    if not agents:
        # BDFID is missing on some ROCm builds. Counting *unique gfx names*
        # is unsafe: two identical cards report the same architecture.
        # Only a single actual GPU agent can use the PCI-less guest path.
        if len(gpu_sections) != 1:
            raise ValueError(
                "Cannot uniquely identify a ROCm GPU without PCI identifiers.")
        arch = validate_arch(AGENT_RE.findall(gpu_sections[0])[0])
        physical = _amd_render_nodes(drm_root)
        if len(physical) > 1:
            raise ValueError(
                "Cannot match a PCI-less ROCm GPU to multiple graphics devices.")
        if physical:
            _vulkan_default_pci(physical)
        return {"arch": arch, "pci": None, "selection": "sole_rocm_gpu"}
    physical = _amd_render_nodes(drm_root)
    if len(agents) == 1 and len(physical) <= 1:
        if physical and physical[0]["bdf_short"] != agents[0]["bdf_short"]:
            raise ValueError("The ROCm HIP GPU does not match the Linux graphics PCI device.")
        if physical:
            # Even one ROCm-visible AMD card may not be the Vulkan GPU
            # (for example an NVIDIA+AMD machine). Verify when Vulkan
            # reports a usable default device, otherwise retain the
            # unambiguous single-GPU ROCm fallback.
            _vulkan_default_pci(physical)
        return {"arch": agents[0]["arch"],
                "pci": physical[0]["pci"] if physical else None,
                "selection": "sole_rocm_gpu"}
    chosen_pci = _selected_pci(physical, env=environment)
    if chosen_pci is None:
        raise ValueError(
            "Cannot determine the graphics GPU automatically from Linux DRM/ROCm. "
            "No GPU test or game files were changed.")
    matching = [a for a in agents if a["bdf_short"] == chosen_pci[5:]]
    if len(matching) != 1:
        raise ValueError("The graphics GPU is not uniquely mapped to a ROCm HIP GPU.")
    return {"arch": matching[0]["arch"], "pci": chosen_pci,
            "selection": "linux_drm_rocm_pci_match"}
