# Automatic Daniel runtime selection (Linux launcher)

This is the source-of-truth contract for the reviewed bridge version selector in
`Launcher/Avalonia/community_bridge.py`.

## User workflow

The user chooses **Latest compatible** or a specific Daniel version. The
launcher resolves the requested version against the reviewed host-version
catalogue before downloads or game changes. The user never chooses a patch
method. For prerequisites requiring user action the installer should present a
guided prompt with the reason and recovery action.

`latest` deliberately means **newest verified compatible**, not the newest
published Daniel release. On the existing 0.3.5.8.29 Linux host profile this
currently resolves to Daniel 0.6.0. No automatic fallback occurs for an
explicitly requested unsupported version.

## Strategy contracts

- `legacy-pass-dll` (0.3–0.6, per-host approved subset): use existing
  checksum-verified three-pass DLL extraction and transactional installation.
- `neuralhub-host` (0.8+): distinct ABI, runtime directory and imported data
  index. Must not be installed via the legacy extraction path. Requires a
  verified official asset acquisition/preparation path, compatible AMDNR host,
  HIP API coverage including texture/2D functions, and in-game validation.
  0.8 and 0.9 are **not currently supported** by this Linux bridge. PR #2 already includes experimental, source-generated HIP7 forwarding and diagnostic tools, but those do not establish host compatibility or correct game rendering.
- `lmxxf`: preserve the existing AMDNR native backend.

A strategy becomes selectable only when its assets, host API, graphics/HIP
path and transactional installer are tested. A new upstream release alone
cannot enable a strategy.

## Evidence-based NeuralHub host import inspection

The optional read-only PE inspector under
`Launcher/Avalonia/tools/neuralhub_pe_imports.py` parses the official user's
`neuralhub_host.dll` import table without loading the Windows library:

```sh
python3 Launcher/Avalonia/tools/neuralhub09_game_preflight.py \\
  --exe /path/to/Game-Win64-Shipping.exe \\
  --host-dll /path/to/neuralhub_host.dll
```

The `neuralhub_host_imports` field includes DLL names, imported symbols,
static HIP functions, named PE exports, SHA-256, and whether `amdxc64.dll` appears among
static imports. A missing static import does **not** establish that the API is
unused: delayed or dynamically resolved functions are not enumerated, and
none of this validates provenance, GPU interop, or runtime compatibility.

## Launcher-managed NeuralHub 0.9 source preparation

The native **Install → Daniel 0.9.0** selection now exposes **Select my
NeuralHub 0.9 host** when the user has an original installation. The existing
file picker lets them select their own `neuralhub_host.dll`. The launcher
invokes `amdnr_launcher.py --neuralhub-host-prepare`, not a shell command
the user must run. The backend verifies the 64-bit PE host, bounded `ffx/*.dll`
companions, and SHA-256 digests, then stages the files atomically in the
private community cache under a content-addressed folder. No vendor DLL
is committed, distributed, or installed into the game.

Source preparation is **not** a working NR 0.9 install. It deliberately
leaves `installable=false`, never modifies Steam, the game, or the user's
Proton prefix, and never enables the unsupported NeuralHub Linux backend.
The launcher remains responsible for the future install/repair/rollback
transaction once the D3D12/HIP host path passes real GPU tests.

The independent AppImage's build now bundles the Python `tools/` modules
required by the source preparer; source-only unit tests are not sufficient
to prove packaged AppImage functionality.

## RDNA2 HIP configuration and rollback

On RX 6000 / gfx1030, the NeuralHub Windows D3D12 code-object probe must
not be assumed usable under Proton. The publisher's community reports identify
the correct compute setting as `[Compute] Backend=HIP` in the vendor's
**global LocalAppData** `Danielblnc/NeuralHub/settings.ini`, **not** the
game-local `neuralhub.ini` (see
[issue #279](https://github.com/danielblnc/DLSS-NR-on-AMD/issues/279)).
Another RDNA2 report documents an unresolved HIP job hang even after
selecting this backend
([issue #257](https://github.com/danielblnc/DLSS-NR-on-AMD/issues/257)).
The setting is necessary for the intended HIP route but is *not proof of
working GPU execution*.

The source-only `neuralhub_hip_config.py` implements a minimal reversible
INI edit. It preserves unrelated settings, section order, BOM, line endings,
and inline comments, journals the exact prior bytes **before** modifying the
prefix, and restores them only if the new file is unchanged. The transaction
requires explicit installer approval. It is not yet invoked by the launcher
because NeuralHub 0.9's HIP/D3D12 path is still unvalidated; eventual Apply,
Repair and Uninstall must reuse this same managed transaction.

Current ROCm external-memory interop exposes buffer mapping, but
`hipExternalMemoryGetMappedMipmappedArray` is documented as unsupported
on Linux; texture interop therefore must not be inferred from successful
buffer round-trips. See the [HIP 7.2 external resource documentation](https://rocm.docs.amd.com/projects/HIP/en/docs-7.2.3/doxygen/html/group___external.html).

## Engineering follow-up for NeuralHub 0.9

1. Complete hardware validation of the seven existing experimental HIP API forwards in PR #2, including Wine/Unixlib ABI, texture data, pitched allocations and copies. Do not install a competing HIP DLL.
2. Establish the official 0.9 host's acquisition and data preparation contract.
   The 0.9 NSIS release is an application installer, not a separately published host DLL archive.
The opt-in extended HIP7 smoke test now checks three distinct classes of memory
behavior: asynchronous 2D and 16-bit fills, two-row pitched host/device copies
with differing strides and untouched host padding, and creation/destruction of
a real texture object. Those are GPU conformance checks, **not** evidence that
NeuralHub's shader output is correct. The local experimental HIP generator is
restored after every build attempt, whether successful or failed; the compiled
PE/Unix bridge and checksum receipt are the only retained build products.

3. Add a verified NeuralHub host transaction including save/restore of files
   and imported data, then enable 0.9 in the runtime compatibility catalogue.
4. Verify on gfx1030/RX 6900 XT under Proton, including rendering correctness
   and failure/rollback scenarios. Only then change the support status. Keep all changes on PR #2's branch, without modifying installed games in unit tests.

Run tests with:
`python3 -m unittest discover -s Launcher/Avalonia/tests -p test_daniel_strategy.py -v`

No proprietary binaries or weights are included in this repository.
