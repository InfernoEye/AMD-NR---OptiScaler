# Automatic Daniel runtime selection (Linux launcher)

This is the source-of-truth contract for the reviewed bridge version selector in
`Launcher/Avalonia/community_bridge.py`.

## Daniel >0.6: real original NeuralHub manager and model import

**Scope is strictly newer-than-0.6 Daniel/NeuralHub.** The existing
working Daniel 0.6 install, the 0.6 pass DLLs, the game's Steam prefix
and game files must never be touched by this work.

The original 0.9 manager, not a fabricated weights importer, is the
authoritative mechanism for importing a legitimately owned
`nvngx_dlssnr.dll`. The launcher can now execute the **installed**
`NeuralHub.exe` inside the separately approved official Proton lab.
Unlike merely staging the DLL in a cache, this runs the publisher's
actual model import GUI and leaves the vendor's imported data/index
in its own lab prefix.

Workflow: choose **Daniel 0.9.0** in the native Install page; run
**Run official setup in isolated Proton** with consent, then choose
**Open official NeuralHub 0.9 to import model** and use its own Import
action to select an owned DLSS5 NR DLL. The lab executable must be the
single normal x64 Windows manager inside its marked vendor prefix;
missing/ambiguous/symlinked executables are rejected. This action runs
no game and writes nothing to the working Daniel 0.6 installation.

A CLI equivalent after the publisher setup has finished is:

```sh
python3 Launcher/Avalonia/amdnr_launcher.py --neuralhub-lab-manager \\
  --neuralhub-approve-vendor-execution \\
  --neuralhub-acknowledge-host-access
```

The manager process can access user files through Wine; explicit
approvals are required. The actual vendor GUI should be used for
the model import, never an invented model-index format.

### NeuralHub manager: exact Wine decompression failure

On Proton-Wineland Latest, the publisher's installed manager fails with
`wine: ... cabinet.dll.CreateDecompressor, aborting` (process exit 1).
Wine's upstream `dlls/cabinet/compressapi.c` currently implements a
placeholder copy rather than real compressed-data handling, so merely
having an exported symbol is not enough.

For users with a legitimately owned Windows 10/11 x64 `cabinet.dll`:
```sh
python3 Launcher/Avalonia/amdnr_launcher.py --neuralhub-lab-manager \\
  --neuralhub-native-cabinet "/path/to/your/windows/System32/cabinet.dll" \\
  --neuralhub-approve-vendor-execution \\
  --neuralhub-acknowledge-host-access
```
The launcher validates the PE x64 architecture, required compression API
exports and SHA-256, copies the native DLL only next to the executable
in the separately marked NeuralHub lab, selects native-first/builtin-fallback
(`cabinet=n,b`) only for the Proton invocation, then unlinks the staged copy
in a finally block. Native-only (`cabinet=n`) was observed to break
Proton's `steam.exe` bootstrap via its `msi.dll` import of cabinet.dll
with NTSTATUS `c0000135`, before NeuralHub was even launched. Builtin
fallback is needed for that bootstrapping phase; it does not prove that
the Windows cabinet is used by NeuralHub's own process. Any pre-existing
`cabinet.dll` at that location is never overwritten. The owned source
is never modified. The user's Steam prefix, games and working Daniel 0.6
installation are never touched. This is a **compatibility attempt**, not
a promise that the native DLL's additional imports will work under Wine;
results require actual testing.

The manager now returns an unsuccessful CLI exit status when it exits
nonzero. No imported model or rendering success is inferred from exit 0.

### NeuralHub manager stays running with an empty/absent WebView2 window

When the original NeuralHub manager remains running but the embedded
WebView2 screen is blank, the Python launcher will also remain waiting
for the graphical process to exit; this is normal GUI lifetime handling,
not proof that NeuralHub rendered its interface. Avoid piping the
command into a JSON reader that cannot show output until the GUI closes.
The launcher now prints the live log path to stderr immediately.

MicrosoftEdge/WebView2Feedback#5720 reports that Wine's native Wayland
backend can paint a blank WebView2 frame when X11's window-driver
presentation works. For an existing XWayland/Xorg DISPLAY, try the
**opt-in** manager-only X11 environment (no global desktop changes):

```sh
python3 Launcher/Avalonia/amdnr_launcher.py --neuralhub-lab-manager \\
  --neuralhub-native-cabinet "$HOME/Pobrane/cabinet.dll" \\
  --neuralhub-manager-x11 \\
  --neuralhub-approve-vendor-execution \\
  --neuralhub-acknowledge-host-access
```

The X11 mode removes WAYLAND_DISPLAY/WAYLAND_SOCKET and advertises
XDG_SESSION_TYPE=x11 **only in the isolated manager child environment**.
Without DISPLAY it refuses to launch; the system session stays untouched.
This workaround is unverified on the user's GPU, and cannot guarantee a
visible GUI, successful model import or neural rendering.

A later real screenshot shows the X11 NeuralHub window **present but
entirely white**, while the WebView2 runtime is loading D3D11/dcomp.
The previous `+module,+loaddll` Wine logging created huge irrelevant
DLL-loading traces and is now reduced to `+err,+warn`.
To test WebView2/Chromium with GPU compositing disabled **only inside
the vendor manager process**, enable the additional software fallback:

```sh
python3 Launcher/Avalonia/amdnr_launcher.py --neuralhub-lab-manager \\
  --neuralhub-native-cabinet "$HOME/Pobrane/cabinet.dll" \\
  --neuralhub-manager-x11 --neuralhub-webview-software \\
  --neuralhub-approve-vendor-execution \\
  --neuralhub-acknowledge-host-access
```

This changes `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` to append
`--disable-gpu --disable-gpu-compositing --disable-gpu-rasterization
--disable-accelerated-2d-canvas`. It affects only the manager's Chromium
UI, **not** the Daniel HIP neural-rendering compute backend. A white
window may persist if Wine's WebView2 DirectComposition/API support is
incomplete; no successful UI rendering or model import is claimed.

### Functional Linux view for the real manager page despite blank Wine window

The official WebView2 host continues to show an entirely white window
even after X11 and software-rendering flags. Wine bug 59370 documents
that the WebView2 renderer may produce a **nonblank Chrome DevTools
Protocol screenshot** while its DirectComposition/SharedImage handoff
to the Wine window presents only white. Rather than fabricating a
replacement UI or model-import protocol, the launcher now has an
**opt-in local CDP browser mirror**. This sends mouse and keyboard
events back to the *actual publisher WebView2 renderer*, retaining its
own native Tauri/backend handlers.

Terminal 1, start original manager with local-only browser inspection:

```sh
python3 Launcher/Avalonia/amdnr_launcher.py --neuralhub-lab-manager \\
  --neuralhub-native-cabinet "$HOME/Pobrane/cabinet.dll" \\
  --neuralhub-manager-x11 --neuralhub-webview-debug-port 19327 \\
  --neuralhub-approve-vendor-execution \\
  --neuralhub-acknowledge-host-access
```

Terminal 2, while it runs, start the **local** real-page mirror:

```sh
python3 Launcher/Avalonia/tools/neuralhub09_webview_mirror.py --cdp-port 19327
```

The mirror prints and opens a localhost URL with a random URL token.
It requests real CDP `Page.captureScreenshot` frames, maps browser
clicks, wheel and keyboard input to CDP `Input.*` on the real page.
It has no replacement fake model buttons or injected privileged JS.
It uses only Python stdlib and binds both endpoints to 127.0.0.1.
The DevTools port is **privileged and unauthenticated** for other local
processes: only enable on a trusted local machine for this experiment,
close the app and mirror afterward, never expose either port outside
loopback. This is a practical path around the broken Wine compositor
**if** the original Chromium renderer is healthy; a blank CDP image,
missing CDP target, and model import are still unverified on this AMD
system. A real rendering frame from Daniel 0.9 is not yet demonstrated.

## Dedicated NeuralHub 0.9 HIP7 bridge (no legacy packages)

The publisher's NeuralHub 0.9 model import and actual HIP neural frames
are separate from the already-working Daniel 0.6 runtime. Seven HIP
entrypoints required by the 0.8 host were **already** present as typed
forwards in `community_bridge.NEURALHUB_HIP_EXPORTS`. Re-adding them
would not help. The obstacle was that the existing build route tied
compilation to a legacy AMDNR host package, not the original 0.9 ABI.

`tools/neuralhub09_hip7_bridge.py` now builds **only the three
experimental HIP7 PE/Unix bridge components** from the checksum-pinned
GPL-3.0+ AMDNR-Linux v0.3.7 source in a disposable extraction. The
existing audited generator creates the seven forwards; the native
ROCm/Wine bridge build runs only with explicit user approval. The
output goes to a new dedicated cache folder named
`neuralhub09-hip7-bridge-v1`, with SHA-256 receipts and inspection
of the **actual compiled PE export table**. It does not stage a
0.6 runtime, prepare older lmxxf runtime files, install game hooks or
touch Steam prefixes. The separate source archive and original working
runtime are not changed.

```sh
python3 Launcher/Avalonia/tools/neuralhub09_hip7_bridge.py --build --approve-build
python3 Launcher/Avalonia/tools/neuralhub09_hip7_bridge.py --status
```

This step requires the host's Linux HIP7/ROCm development and Wine
cross-compilation toolchain used by `linux/build.sh`. Missing
dependencies produce a build failure and do not leave partial bridge
artifacts installed. The resulting **function exports** do not
establish that the original 0.9 host can find an `gfx1030` code
object, allocate compatible textures, access an imported proprietary
model or render frames. Those remain explicit blockers.

## NeuralHub 0.9 rendering: independent DirectComposition-implemented Wine

**Cause rather than flags:** Under normal Proton the original 0.9 manager
registers ABI 1, installs 80.6 MB, discovers games and creates an actual
WebView2 window; that window remains solid white even with X11, software
rendering and app-specific win7/win8. WebView2 158's Chromium CDP port
19327 refused connection. These failures have nothing to do with the
user-owned NR 310.9.16.0 source, now staged successfully.

Wine 11.0+ still has incomplete DirectComposition (DComp)/D2D1/SharedImage
paths for embedded WebView2:
- https://list.winehq.org/hyperkitty/list/wine-bugs@list.winehq.org/thread/UDZKZTMP5WYISOAUDGEOMFOSU7X73JND/
- https://list.winehq.org/hyperkitty/list/wine-bugs@list.winehq.org/message/K73TRNKRYUKVM2ZZCCN7AL3ECBSJVHAG/

The actively maintained D2D1/DComp Wine fork
https://github.com/giang17/wine/tree/d2d1-dcomp-11.23
has implemented actual DirectComposition desktop devices, D2D1 surfaces,
composition swapchains and winex11 foreign-process child-window clipping.
Its own PATCHES.md reports working Ableton Live 12 WebView2, and a Wine
bug reporter using this patch family reports working WebView2 in
NinjaTrader with Windows 10/DComp. Those are evidence of an actual
compositor implementation, **not verification** for this NeuralHub build.

The repository now has
\`tools/neuralhub09_dcomp_wine_runner.py\`. It never upgrades or replaces
the user's Proton installation: it creates a complete **independent,
non-hardlinked prefix clone** named
\`~/.cache/amdnr-linux/neuralhub09-dcomp-wow64-v2/pfx\`, validates the
manager executable, uses the selected separately built Wine 11.23 DComp
implementation, chooses Win11 for the manager while preserving the original
per-executable Win8 for msedgewebview2.exe, and ensures the fork's
**builtin d3d11,dxgi,d3d10core** is used (DXVK/native dxgi would bypass
its DComp composition swapchain). It stages the original owned x64
cabinet.dll next to the *cloned* manager and removes it after exit. The
original pinned installer lab, working Daniel 0.6, games and Steam
compatdata are not touched by the launcher. Wine itself is **not a
security sandbox**; vendor code can access Linux host files.

Example **user opt-in build without root/system install** (requires Wine
development dependencies already available on the host):

\`\`\`sh
# The previous wine source was already configured for single-arch
# --enable-win64. A fresh clone avoids reusing that source's build objects.
git clone --depth 1 --branch d2d1-dcomp-11.23 \
  https://github.com/giang17/wine.git \
  "$HOME/neuralhub-wine-dcomp-wow64-src"
# The fork REQUIRES both PE architectures; --enable-win64 alone is
# insufficient and produced syswow64/ntdll.dll c0000135 on the real host.
# Use a clean, out-of-tree build and a separate installation location.
mkdir -p "$HOME/neuralhub-wine-dcomp-wow64-build"
cd "$HOME/neuralhub-wine-dcomp-wow64-build"
"$HOME/neuralhub-wine-dcomp-wow64-src/configure" \\
  --prefix="$HOME/.local/opt/wine-neuralhub-dcomp-wow64" \\
  --enable-archs=i386,x86_64
make -j4
make install
\`\`\`

From the AMD-NR repository, run *only when explicitly approving the
publisher code and host-file access*:

\`\`\`sh
python3 Launcher/Avalonia/tools/neuralhub09_dcomp_wine_runner.py \
  --wine "$HOME/.local/opt/wine-neuralhub-dcomp-wow64/bin/wine" \
  --cabinet "$HOME/Pobrane/cabinet.dll" \
  --manager-windows win11 \
  --approve-vendor-execution \
  --acknowledge-host-access
\`\`\`

A normally exited Wine command is **not proof** that the GUI opened.
On the user's complete WoW64/DComp build the vendor manager command
returned code 0 with an entirely empty wine log and no verified window.
The launcher now returns `dcomp_manager_exit_unverified` instead of a
misleading successful-manager status. Before rebuilding/rerunning, use
the read-only inspector to compare the actual publisher manager log
across Windows user directories and discover WebView2 Crashpad reports:

```sh
python3 Launcher/Avalonia/tools/neuralhub09_dcomp_wine_runner.py --inspect
```

This does not execute Wine, initialize the original Proton lab, or read
browser cookies; it scans known vendor logs and crash-report filenames
in the separately cloned prefix. If new-user logs appear outside the
original `users/steamuser` tree, that may indicate a genuine
Proton-to-standalone-Wine user-profile mapping problem. A manager with
no fresh vendor log likely exited before its normal startup. Neither
hypothesis is yet verified for this user's latest silent run.

Close the NeuralHub GUI to return status JSON. The original single-architecture build was attempted by the
user. The `windows-version.log` printed two instances of
`wine: failed to load C:\\windows\\syswow64\\ntdll.dll error c0000135`
yet `winecfg -v win11` could still leave its subprocess appearing alive.
The separate clone now uses a **new v2 path** so the previous incompatible
Wine prefix is never reused. The runner recognizes this exact fatal loader
signature and returns `dcomp_wine_missing_wow64` instead of proceeding
to claim it has reached the original NeuralHub manager. Rebuild from
**clean source/out-of-tree** with `--enable-archs=i386,x86_64` before
trying the v2 clone.

The fork's Wine build may
not be compatible with an existing Proton-built prefix clone, and a
modern WebView2 158 build might still fail. If the clone is modified
by the vendor, the launcher refuses an unverified reused executable.
**A tested visible manager UI, proprietary model import and actual
gfx1030 NR frames are still required before describing 0.9 as working.**

### Alternative WebView2 compatibility mode (actual UI white; CDP port refused)

The user's WebView2 runtime version 158.0.4370.45 creates the real
NeuralHub manager window but displays an entirely white surface under
Wine. Turning off Chromium GPU flags and using X11 did not fix the
image. An opt-in local CDP mirror also failed because **nothing
listened** on port 19327; contemporary WebView2 150+ versions have a
reported remote-debugging port regression. Do not equate opening an
empty manager window or process exit 0 with working import.

The isolated lab setup already pins `msedgewebview2.exe` to **Windows
8** (which is one supported Wine workaround), so it is worth testing
the other documented older target, **Windows 7**, without altering the
global Wine version or Steam prefixes. The opt-in launcher flag below
requires that Win8 baseline in the isolated lab, applies Win7 to the
WebView2.exe **app-specific** registry key, runs the original NeuralHub
manager, then restores Win8 on exit:

```sh
python3 Launcher/Avalonia/amdnr_launcher.py --neuralhub-lab-manager \\
  --neuralhub-native-cabinet "$HOME/Pobrane/cabinet.dll" \\
  --neuralhub-manager-x11 --neuralhub-webview-win7 \\
  --neuralhub-approve-vendor-execution \\
  --neuralhub-acknowledge-host-access
```

This is unverified on the user's machine. Windows 7 changes browser
compatibility behavior, not the AMD HIP neural inference backend; it
does not guarantee a visible interface. The live original host and
a compatible 310.9.16.0 CC-eligible NR DLL are **staged**, but no
proprietary model import or neural-rendered frame is yet confirmed.

NeuralHub's Steam game scan previously aborted at 100,000 directory
entries in large asset trees before it could find an owned NR DLL.
The read-only scanner now avoids common asset/cache trees, allows up
to 1,000,000 entries and explicitly distinguishes an incomplete scan
from a completed scan with no compatible DLSS 5 NR DLL. It does not
create model data or substitute for proprietary vendor import.




**Crucial limit:** A completed GUI session is not an independently
verified successful model import, nor evidence that NeuralHub can
execute its proprietary kernels / D3D12 texture path under Proton.
The managed in-game install remains blocked until that is proven
on AMD hardware. Do not treat this as a working 0.9 release.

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

## Static multi-generation AMD GPU code-object evidence (not a GPU pass)

The NeuralHub 0.9 readiness action now also inventories the original
user-owned `neuralhub_host.dll`'s PE `.hip_fat` section. The bounded
reader `tools/neuralhub_hip_bundle_inventory.py` traverses clang HIP
offload-bundle headers, validates every nonempty payload starts with ELF,
checks exact target identifiers and records only sizes and SHA-256 digests.
It never extracts a vendor kernel into the repository, disassembles or
executes proprietary code, invokes ROCm, or modifies a Steam prefix.

The launcher shows **Host AMD GPU code objects** with every actual
supported ISA target in the staged PE, for example `gfx1030`, `gfx1100`,
or `gfx1201`; these are never assumed to be the user's physical GPU.
Unknown, missing, or malformed bundles fail closed. Presence of an embedded
code object does *not* prove it can execute under Proton on any GPU:
`real_gpu_execution_verified` and `neuralhub_09_rendering_verified`
remain false. The separate opt-in
GPU gate still requires actual user-hardware validation.

## Offline host extraction from publisher-pinned setup

The primary launcher **Prepare NeuralHub 0.9 Sources** action now attempts
to obtain the actual in-game `neuralhub_host.dll` **without launching the
publisher's manager**. After verifying the release's original v0.9.0 setup
SHA-256, it uses system `7z` / `7zz` to stream *only*
`neuralhub.exe` from the official NSIS archive into a bounded buffer,
then scans for embedded x64 PE images. Only a PE whose **real export
table** includes `NeuralHub_HostStart` can be staged using the
private source receipt/checksum transaction. The tool neither executes
the setup/manager nor modifies the user's Steam game or Proton prefix.
Its parser bounds the manager data, number of candidates, PE headers,
and extracted host image size.

This route is based on the documented Windows **v0.8** manager
packaging; **the v0.9 packaging is not confirmed identical**.
If `neuralhub.exe` or the expected embedded host export cannot be
found, or 7z is unavailable, the launcher continues source preparation
and explains that the separately approved isolated Proton method remains
a fallback. No DLL is guessed from names or printable strings, and
`runtime_version_verified` and `installable` stay false for the
extracted host. Companion binaries and the real model-data index still
require proper preparation and validation.

## Launcher-managed NeuralHub 0.9 source preparation

The native **Install → Daniel 0.9.0** selection first offers
**Prepare official NeuralHub 0.9**, which asks the Python launcher backend
to download the publisher's *unmodified* original
`NeuralHub_v0.9.0_setup.exe` from its v0.9.0 GitHub release. The asset
is pinned to **30,925,039 bytes** and SHA-256
`a8923446226db558c1c4662e0308b37ec9bf17f0c89a6fd70703e0b67f4d8df4`,
as published in GitHub's release asset metadata. Downloading is an explicit
launcher action; the setup is neither executed nor silently treated as a
`neuralhub_host.dll`. Incomplete/mismatched downloads are discarded.
Verified cached downloads are reused without network access, and a tampered
cache is refused rather than overwritten.

The secondary **Use local setup / host instead** button uses the launcher's
file picker for an existing copy of that exact original setup or a
`neuralhub_host.dll` from an installation the user owns. Local setup copies
must match **the same official size and SHA-256**. Existing x64 host DLLs, bounded `ffx/*.dll` companions and the exact
`ffx/LICENSE_AMD_FSR_SDK.txt` notice are locally hashed, but their publisher
provenance and version are *not* independently verified. Both forms of
source are staged atomically in the private community cache with receipts,
never into the game. No proprietary binaries or weights are shipped with
the launcher.

A reused isolated lab is untrusted local state: the current implementation
rechecks that the marker's setup path is exactly the pinned
`input/NeuralHub_v0.9.0_setup.exe` inside that lab, not a redirected
executable, and re-hashes the staged original asset before re-execution.
A nonzero publisher installer exit is reported as
`setup_exited_nonzero`, never `setup_test_completed`. These checks prevent
false successful-host reports based on corrupt/replaced lab inputs while
preserving the game and existing Steam compatdata.

For the separately approved vendor-install step, the launcher now offers
**Run official setup in isolated Proton**. It first requires the user's
explicit opt-in acknowledgement that **Wine/Proton is not a security sandbox**
and that publisher code can see host files through mapped drives. The user
selects a Proton runner script; the launcher then uses its existing dedicated
persistent lab (separate HOME and compatdata, not the Steam game prefix) to
launch only the exact pinned original setup. If setup exits without known
Wine errors and one host is found in that lab, its host source is staged
automatically. Setup exit or host staging is never treated as proof of
working NR, valid model inputs, or usable gfx1030 rendering.

If the original publisher setup was already run in the **separate, opt-in,
isolated Proton lab**, the **Import host from isolated Proton install** option
can now find a single locally installed `neuralhub_host.dll` there and stage
it without requiring manual Wine filesystem navigation. Only the marker for
the publisher-pinned setup is accepted; ambiguous/missing hosts fail closed.
This import **does not execute** the setup, modify a Steam compatdata prefix,
or authorize in-game installation. The existing lab remains an experiment
and Wine itself is not a security sandbox.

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

After an explicitly consented original NeuralHub setup creates and stages one
host, the native launcher now automatically configures `Backend=HIP` inside
**that isolated lab's vendor LocalAppData only**, using
`--neuralhub-lab-hip-config`. The user can restore that exact configuration
from the same launcher using **Restore isolated HIP settings**; the recovery
journal is retained and refuses to overwrite subsequent manual edits. This is
a validated transaction boundary, **not** a GPU success flag: no live game's
Steam compatdata or NeuralHub game-local INI is edited.

The source-only `neuralhub_hip_config.py` implements a minimal reversible
INI edit. It preserves unrelated settings, section order, BOM, line endings,
and inline comments, journals the exact prior bytes **before** modifying the
prefix, and restores them only if the new file is unchanged. The transaction
requires explicit installer approval. It is now invoked exclusively inside the separately consented isolated
publisher lab, never on a live Steam game prefix. Eventual game Apply,
Repair and Uninstall must reuse a separately approved, managed transaction
only after HIP/D3D12 compatibility is established.

Current ROCm external-memory interop exposes buffer mapping, but
`hipExternalMemoryGetMappedMipmappedArray` is documented as unsupported
on Linux; texture interop therefore must not be inferred from successful
buffer round-trips. See the [HIP 7.2 external resource documentation](https://rocm.docs.amd.com/projects/HIP/en/docs-7.2.3/doxygen/html/group___external.html).

## Unified launcher readiness (no false Install states)

When Daniel 0.9.0 is selected, the native Install page calls
`amdnr_launcher.py --neuralhub-readiness-json` as a read-only status check.
The report verifies actual private-cache bytes, not just receipt filenames:

- The publisher-pinned original setup by SHA-256 and size.
- A locally hashed existing x64 NeuralHub host plus bounded companions.
- The user-owned `nvngx_dlssnr.dll` by its private receipt, source SHA-256,
  real x64 PE VERSION resource and HT/CC source eligibility.
- The reviewed experimental HIP7 package and its checksum receipt.

It labels the vendor **model import/index** and real **Subnautica 2 GPU
rendering** as outstanding regardless of the cache state. In particular,
having a model DLL in a private cache is **not** equivalent to importing its
weights into NeuralHub, and passing an experimental GPU test is **not**
evidence that NeuralHub itself can render the game. The report never runs a
vendor process, scans new games, downloads an installer, writes a game file,
or sets `installable=true`. The current 0.6/legacy install remains
independent.

Receipts are untrusted local JSON: the reader strictly checks file names
and companion paths before resolving anything into the cached directory,
avoids symlinks, and bounds the number of entries inspected. No input
asset is redistributed.

## User-owned NVIDIA DLSS 5 NR input (required)

NeuralHub 0.9's model weights must be imported from the user's **own**
`nvngx_dlssnr.dll` shipped by a DLSS 5 game. Daniel's v0.9.0 release
requires source version **310.9.16 or later** for its newer **CC** model;
older **310.8.0.0+** sources can supply **HT**. The official
`NeuralHub_v0.9.0_setup.exe` does **not** substitute for this input.
No NVIDIA DLL or model weights are distributed or downloaded by this
launcher; it does not fetch unauthorized copies or derive user assets
without a local source.

The native Daniel 0.9.0 page now offers **Find owned DLSS 5 NR model**:
the Python backend scans the launcher's installed Steam game list, bounded
to 256 games / 100,000 directory entries, does not traverse symlinked
directories, reads only candidate files named `nvngx_dlssnr.dll`, and
selects the highest compatible PE version. It reads the Windows VERSION
resource (RT_VERSION / VS_FIXEDFILEINFO), not arbitrary printable strings,
and rejects x86 inputs or versions older than 310.8.0.0. The fallback
**Select owned DLSS NR DLL** uses the native file picker for another
owned source.

Both paths stage a local copy with a private SHA-256 receipt, verified
reuse, tamper refusal and rollback of partial copies; neither changes
a game. A version resource is **not** a publisher signature, and the
staged DLL is **not** yet imported into NeuralHub's proprietary model
index. Both `model_imported_to_neuralhub` and `installable` stay false.
The actual manager import/index transaction remains necessary before
a full NeuralHub 0.9 in-game install can be approved.

## Automatic AMD GPU identification across generations

The native launcher **does not ask users to choose gfx IDs**. Before
any approved experimental GPU check, it reads `rocminfo` GPU agents,
matches a graphics GPU to Linux DRM render-node PCI IDs (respecting
`DRI_PRIME` and, where unambiguous, the first Vulkan graphics device),
and compiles the original HIP acceptance kernel for **the matched actual
GPU architecture**, not a hardcoded RX 6900 XT. The Windows guest checks
`hipDeviceGetPCIBusId` for the same PCI address before calling
`hipSetDevice` and launching a kernel, preventing accidental execution
on device zero of a different physical card. A one-GPU system without
PCI mapping can use the sole HIP device; ambiguous or unmapped multi-GPU
machines fail closed rather than requiring users to guess hardware IDs.

This supports testing ROCm-reported gfx9, gfx10, gfx11, and gfx12
architectures **when that ROCm/toolchain actually supports the device**.
Matching a device and running a simple kernel is not an assertion that
NeuralHub's original shader/model architecture or proprietary code objects
work on it. Graphics settings applied only inside a Steam game launch
environment may differ from the launcher's environment; production
installation still needs the in-game backend validation gate.

## Experimental D3D12↔HIP buffer gate, via launcher

The native Daniel 0.9.0 page now includes an **experimental GPU bridge**
acceptance action, distinct from installation. It requires a separate
checkbox because real GPU commands may hang a driver. The launcher backend
requires the checksum-verified, locally built `experimental_hip7` package
receipt before executing the already-reviewed disposable Proton
`proton_d3d12_hip_probe`: D3D12 creates a shared buffer, HIP imports and
writes it, D3D12 reads the GPU-written bytes, then HIP reads a D3D12-write.
No installed game or Steam compatdata is modified; the test uses its own
temporary prefix. Missing/invalid HIP7 packages fail before launching Proton.

The acceptance path now also creates/destroys a HIP pitch-2D texture
object backed by **the same D3D12-imported buffer**, using actual Windows
`hipCreateTextureObject` and `hipDestroyTextureObject` exports. It then
compiles an original 64-element HIP kernel via system `hipcc --genco`
for the graphics GPU automatically matched by Linux DRM PCI identity,
Vulkan GPU order and ROCm's actual agent ISA. It loads the code object
through the bridge's exported `hipModuleLoadData`, obtains its
function and launches it through `hipModuleLaunchKernel` in disposable
Proton. It synchronizes and compares all 64 computed words through a
Windows HIP `hipMemcpy` readback. A passing buffer-only result is NOT
enough: the separate module/launch/readback step must succeed too.
The implementation is in
`tools/neuralhub09_hip_kernel_smoke.py`. A missing `hipcc`, an ambiguous GPU identity, or unsupported native
HIP code-object compilation fails this gate explicitly.

These checks are a genuine exercise of HIP7 Windows→Unix ABI forwarding,
GPU code-object execution, and simple imported-buffer texture object
creation, **not** shader sampling, D3D12 texture sharing, real frame
synchronization, proprietary NeuralHub kernels/model weights or validated
in-game rendering. The `neuralhub_09_rendering_verified` flag remains
false and the install action remains disabled even on full acceptance
success.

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
4. Verify on representative gfx9/gfx10/gfx11/gfx12 AMD GPU hardware under Proton, including rendering correctness
   and failure/rollback scenarios. Only then change the support status. Keep all changes on PR #2's branch, without modifying installed games in unit tests.

Run tests with:
`python3 -m unittest discover -s Launcher/Avalonia/tests -p test_daniel_strategy.py -v`

No proprietary binaries or weights are included in this repository.
