# Avalonia launcher

## Open genuine NeuralHub 0.9 manager and imported model store on Linux

The Linux Avalonia Install page exposes **OPEN NEURALHUB 0.9 (ISOLATED PROTON)**
and **OPEN NEURALHUB 0.9 MODEL STORE**, independently of the selected
AMDNR runtime. The former uses the original manager installed in the
`neuralhub09-webview-lab-v1` Proton prefix, with X11/XWayland presentation
and a user-owned x64 Windows `cabinet.dll` — the combination that
successfully displayed the genuine Tauri 2.11.6/WebView2 manager on Linux.
The manager action requires explicit vendor-execution and Wine host-access
consent. It auto-detects the previously used `~/Pobrane/cabinet.dll` when
present, otherwise asks for the DLL; the existing backend verifies its
PE architecture and required decompression exports. No Wine rebuild or
system-wide overrides are involved. The process stays active until the user
closes NeuralHub; the UI remains responsive.

**Repeated white-window recovery:** The Avalonia **OPEN NEURALHUB 0.9**
action passes `--neuralhub-fresh-webview-profile` before each manager
launch. At the user's request the helper now **deletes only** the isolated
`com.danielblnc.neuralhub/EBWebView` browser profile instead of backing
it up. This also discards browser-local preferences and sessions.
The helper validates the lab marker, rejects symlink redirection, and
refuses cleanup while a NeuralHub/WebView2 process is running.
It does not delete the vendor's distinct
`Danielblnc/NeuralHub/data` model store, host DLL, or any game files.
The standalone CLI remains opt-in: add
`--neuralhub-fresh-webview-profile` to an existing manager command.

**WebView2 graphics flag diagnostic (opt-in):** add
`--neuralhub-host-webview-disable-gpu` to a terminal manager launch to
append `--edge-webview-switches=--disable-gpu` *after* the real
`neuralhub.exe` argument to Proton's `run` command. This tests a
WebView2 host-command-line mechanism rather than the environment-variable
mechanism that did not produce visible Chromium flags in the reported lab.
Confirm with `/proc/<pid>/cmdline` that `msedgewebview2.exe` actually
contains `--disable-gpu`: the vendor app or WebView2 may ignore this
option, and passing it is not proof of software rendering. No vendor
binary, Wine runner, model files or game prefix are changed.

On 2026-12-01, the terminal manager launch with both a fresh browser
profile and `--neuralhub-host-webview-disable-gpu` rendered the authentic
NeuralHub 0.9 UI. Running WebView2 processes showed `--disable-gpu`
and `--disable-gpu-compositing`, confirming the host-switch path was
applied. The Avalonia **OPEN NEURALHUB 0.9** button now includes this
switch along with the fresh-profile cleanup (no backup). The exact
independent cause of the earlier white windows remains unproven;
confirm the Avalonia path by testing it after updating the branch.
This changes the WebView2 GUI graphics path only, not the AMD HIP7
compute bridge or in-game neural rendering status.

The model-store shortcut opens only the existing
`~/.cache/amdnr-linux/neuralhub09-webview-lab-v1/compatdata/pfx/drive_c/users/steamuser/AppData/Local/Danielblnc/NeuralHub/data`
directory; it does not fabricate a model index, change model contents,
or automatically copy them to any game.

On 2026-12-01 a user confirmed the official 0.9 manager had imported
user-owned `nvngx_dlssnr.dll` version `310.9.16.0`, created the
publisher's `data/index.ini` with `Models=HT, CC`, and copied the
source into the vendor store under its SHA-256 filename. The copied DLL
and original file both hashed
`2bc19bc09a7b89dd44f73e2ac0108fcc586e2154bdd0830f242f4f040e28789f`.
**Shared AMDNR host + separate compute runtimes (2026-12-01):**
The game setup page now separates the real dependencies instead of
mistaking the AMDNR host for legacy Daniel:

- **AMDNR / OptiScaler, shared host (full-width top):** the reviewed
  AMDNR host version, installed-version status, Linux bridge preparation,
  update/rollback/removal, and native **lmxxf** selection. The bridge
  controls continue to operate on an explicit compatible host/runtime
  pair; moving a control does not magically validate NeuralHub
  integration with the existing bridge.
- **Legacy Daniel (left):** only versioned Daniel pass-DLL runtimes through
  0.6.0; `lmxxf` is *not* labeled as legacy Daniel or NeuralHub. The
  separate **latest reviewed legacy** shortcut retains the original
  host-compatible resolution policy.
- **NeuralHub (right):** 0.8.0 and 0.9.0. Version 0.9.0 keeps consented
  original manager execution, model verification, reversible isolated
  HIP settings, and Advanced diagnostics. It remains **non-installable
  into games**, pending verified GPU/model/texture interoperation.
- **Shared Steam launch options:** a read-only current/proposed view is
  loaded when opening the game page, even before installation.
  An *exact* matching AMDNR wrapper already in Steam options is
  recognized as already configured and never removed/repeated. Unknown
  wrappers and unsupported launch-flag syntax still require manual
  review. The proposed copy option is disabled until the reviewed
  bridge is installed. No speculative NeuralHub Steam command is
  generated by the legacy wrapper composer.
- **Shared add-ons:** verified per-game optional components remain
  available independently of native lmxxf, legacy Daniel, and
  NeuralHub. Their managed-file ownership, backup and conflict checks
  remain unchanged. Core `*-Runtime.zip` archives are classified as
  runtime assets, *not* optional add-ons. The independent add-on action
  never installs the legacy bridge or claims NeuralHub GPU rendering
  has been validated.

**Controlled model/config automation:** The Linux readiness report now
checks the *original vendor-generated* `data/index.ini` and verifies
the entire imported `nr-<sha256>.dll` against its declared SHA-256,
file name, models and file version. This is read-only and skips unnecessary
model downloads or imports when the vendor's existing data is valid.
The NeuralHub 0.9 **VERIFY MODEL + CONFIGURE HIP** action
requires a separate explicit configuration approval. It first verifies
the vendor index and imported DLL, then uses the existing journaled,
reversible `[Compute] Backend=HIP` editor in the isolated Proton
prefix's `Danielblnc/NeuralHub/settings.ini`. It never rewrites the
vendor's model index or invents a model path. It leaves game-local
`neuralhub.ini`, installed games, Steam prefixes and Daniel 0.6
unchanged; no proprietary NVIDIA model is silently downloaded.
A previously created HIP recovery journal is preserved, rather than
overwritten. The official manager remains responsible for importing
user-owned NR DLLs, and real model weights are extracted on first
in-game use.

**The publisher states neural weights are extracted on first game start**:
this verified import is not a GPU execution or neural-rendered-frame test.
Working Daniel 0.6 installations and game folders are not changed by
either of these launcher controls.

> **Community ROCm bridge (experimental):** The optional **Experimental Linux ROCm Bridge**
> screen can now download and verify AMDNR-Linux v0.3.7 by hassanm0301 and
> invoke its original GPL setup/installation scripts after separate approvals.
> Neither its source nor binaries are copied into our repository or bundled in
> this AppImage. The bridge remains separately managed and unverified by us in
> Subnautica 2. See [third-party acknowledgements](THIRD_PARTY_ACKNOWLEDGEMENTS.md)
> for its license, exact release and authorship.
>
> **Scope:** This is the Linux/Proton edition of the AMDNR launcher,
> not a general gaming utility. Follow the official Windows launcher's
> install/repair/extension workflows wherever possible. See
> [Scope and Windows parity](SCOPE_AND_PARITY.md) for what is implemented,
> blocked, and still needs in-game validation. The Windows launcher is untouched.
>
> **New user workflow:** Choose your game and its Windows executable, then
> open **Install → Quick Install Latest Verified AMDNR**. The Linux launcher
> selects an eligible official upstream ZIP and verifies its SHA-256 before
> installation. For existing installs, use **Repair / Update / Recovery**;
> originals are backed up and updates record recovery journals. For
> broken proxy loading, use **Try Next Proxy** and copy the returned Steam
> `WINEDLLOVERRIDES` preview if necessary. Neither Steam config nor
> Proton compatibility selection is modified automatically.
>
> **Linux distribution builds:** self-contained AppImage and portable tarball
> CI are defined in
> [linux-distributions.yml](../../.github/workflows/linux-distributions.yml),
> with an experimental Flatpak manifest under `packaging/flatpak`.
> These use the independent Linux source and Python backend, not the
> original Windows installer. Developers can still use `dotnet run`.
>
> **Linux-only troubleshooting:** the Compatibility page detects GPU/Proton
> information and potential anti-cheat warnings without claiming the
> Windows DLL will run. Doctor can create a locally stored, redacted
> AMDNR support bundle; it is not a separate benchmarking tool.

## Local distro dependencies and pinned runtime recovery

The experimental bridge now checks the host's **libelf.so.1** and
**libnuma.so.1** without loading them or changing packages. When missing,
Avalonia displays the detected distro and a **copy-only**, user-reviewed
package-manager command (Debian/Ubuntu, Arch, Fedora or openSUSE). The
launcher never runs `sudo`, `apt`, `pacman`, `dnf` or `zypper`.

**Important limitation:** The community AMDNR-Linux v0.3.7 bridge prepares a
**private, pinned ROCm 7.2.4 runtime**. The host's installed libelf/libnuma
files cannot safely replace its exact private runtime just because they have
the same library name. Installing distro libraries alone will **not** solve
a missing pinned upstream `.deb` archive.

To handle upstream Ubuntu archive URLs that now return HTTP 404, bridge
preparation first reuses a byte-for-byte, SHA-256-matching `.deb` from
`/var/cache/apt/archives` where available, then retries official Ubuntu
mirrors and verifies the same upstream SHA-256 before letting the original,
unmodified community preparation script consume it. A bad/corrupt existing
cache entry blocks preparation; unknown files, host libraries, and arbitrary
new package versions are not substituted. No game files or Steam/Proton
settings are changed during this step.

The pinned prerequisite archive names and checksums originate from
`hassanm0301/AMDNR-Linux/linux/fetch-rocm.py` in the separately verified
`linux-v0.3.7` release. The reviewed libelf compatibility pin changes only the private extracted source, not
license obligations. If all mirrors fail, the launcher stops with an
actionable explanation instead of hiding an HTTP 404.

## Guided ROCm bridge preparation (launcher-only)

The optional ROCm bridge page now starts with an automatic, **read-only**
inspection of the selected Windows executable's Steam library, available AMD
GPU device nodes (`/sys/class/drm`, `/dev/kfd`, and `/dev/dri/renderD*`),
installed Proton tool directories, and a bounded search for
`d3dcompiler_47.dll`. The search avoids symlinks, caps traversal count and
duration, prefers the selected game folder, and verifies a native **x64 PE**
header before proposing a compiler. PE structure is **not proof** of Microsoft
origin, permission to copy, or runtime compatibility. A user must verify
provenance and may instead browse to their own compiler manually.

The UI walks through three separate stages:
**(1) Detect & Check** (no writes);
**(2) Prepare Dependencies** (requires explicit approval for external
GPL-licensed scripts and separately pinned downloads); and
**(3) Review Changes & Install** (a separate approval, with fresh conflict
checks and managed backups). A collapsed Restore section remains available.
Steam launch options are always shown as **copy-only** text; nothing
automatically changes Steam or the Proton prefix. Using the external wrapper
later can modify the game's **existing** Proton prefix, as disclosed in UI.

Detected Proton installations do **not** prove which Proton version the game
actually uses. No GPU/Proton compatibility or in-game rendering result is
inferred from a successful hardware scan. Existing AMDNR backup/installation
markers and ReShade/proxy files continue to block bridge installation rather
than being automatically removed.

For manual read-only preflight:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --bridge-discover-json --exe "/path/to/game-Win64-Test.exe"
```

All changes for this wizard are limited to `Launcher/Avalonia/`, including
`bridge_discovery.py` and regression tests in `tests/test_community_bridge.py`.

## Steam launch options after bridge installation

The bridge wizard now reads the game's existing Steam launch options from the
app's `appmanifest_*.acf` and active account's `userdata/*/config/localconfig.vdf`
(read-only). It displays the current options, the bridge wrapper combined into
the existing `%command%` position, and three explicit groups:

- **Remove:** only `WINEDLLOVERRIDES` entries for DLL aliases proven to belong
  to earlier AMDNR v1 records preserved in the migration snapshot
- **Keep:** unrelated Steam environment variables, launch wrappers such as
  `gamemoderun` and `mangohud`, and game arguments
- **Review:** other DLL overrides, legacy D3D12-disabling Proton flags,
  ambiguous shell syntax or pre-existing bridge wrappers

The preview is **copy-only**. The launcher never writes Steam settings, and
unknown overrides are not silently removed. When several Steam userdata
profiles disagree or the options cannot be read, the wizard allows pasting
the active account's options and reviewing a new preview. If a safe merge
cannot be made, the copy action is disabled. A successful installation
does not establish that the specific Proton-Wineland version can run the
selected neural rendering runtime.

## Force remove a damaged AMDNR installation

The per-game page now includes **Advanced: force remove AMDNR** with a separate
explicit approval checkbox. This is for damaged installations that regular
uninstall cannot restore because files differ from recorded hashes or backups
are missing. It is not the default uninstall path.

Force removal first archives modified component bytes in a private, per-game
state snapshot; removes recorded component files with `--backup-modified-component`
and `--force-remove-component`; then preserves modified bridge-managed files
before invoking AMDNR-Linux's reviewed `manage.py uninstall --force` mode.
Original game files are restored from verified backups when available.

If the upstream manager still fails, the adapter quarantines only files named
in the trusted v1 community-bridge installation record, its bridge runtime
directory and its own backup/record files. The quarantine journal lives under
`<game executable folder>/.amdnr-force-removals/<id>/`. Existing original
game files are restored from available installer backups. Missing original
backups are reported, not invented; unrelated game files are not moved.

**Important:** a failed upstream forced uninstall may leave previously
modified Proton-prefix files unrecovered. In that case the UI explicitly
reports the remaining prefix-recovery requirement instead of claiming a clean
uninstall. Steam launch options and all user save files are untouched; remove
the obsolete bridge wrapper from Steam's Launch Options manually.

Modified bridge files additionally have a preserved snapshot under
`$XDG_STATE_HOME/amdnr/bridge-force-recovery/` (or
`~/.local/state/amdnr/bridge-force-recovery/`). Neither force removal
nor regular removal deletes recovery snapshots automatically.

## Mochi add-on conflict checks

For official `AMDNR-Mochi-0.0.9-component.zip`, the game's Apply Changes
flow now previews individual destinations rather than treating every existing
file as a fatal conflict. Unmanaged ordinary files that can be replaced
safely are listed by name and require explicit **back up and replace**
approval. Their original bytes are preserved in the per-component managed
backup. Files tracked by another installed component or the Linux bridge
are never blindly overwritten. To switch between conflicting add-ons,
uncheck the old one and check Mochi, then Apply Changes: the installer
removes the old managed component and rechecks the new archive before any
write. If another conflict remains, it reports its actual filename.

The optional component list shows the latest published Mochi package by
default; previously installed older versions remain visible for removal.
The Mochi ZIP alone does not prepare all model weights. A separate verified
source/model preparation step may still be necessary before runtime use.

The Steam preview also discards stale `WINEDLLOVERRIDES=dxgi=n,b` when an
AMDNR-Linux wrapper is selected, because the wrapper itself enforces its
required DXGI override. Other Proton flags and launch wrappers remain
unchanged and Steam properties are never edited automatically.

## Apply checked add-ons and full AMDNR uninstall

The per-game add-on checkboxes reflect **actual installed component records**:
checked means installed, unchecked means absent. Uncheck an installed
component and select **Apply Add-on Changes** to remove it with the managed
component remover; check an absent official component to preview, verify,
and install it. This works even if the release catalog is temporarily offline:
already-installed components remain available for removal.

Modified/missing component files are not silently discarded. If the component
registry reports modifications, the game page shows a separate approval to
preserve recoverable copies under
`$XDG_STATE_HOME/amdnr/managed-components/removed-modified/` (or
`~/.local/state/amdnr/managed-components/removed-modified/`).
The removal refuses symlinked files and missing/corrupt original backups.
It preserves each changed file's contents and SHA-256 manifest before
removing recorded paths. These recovery snapshots are intentionally kept.

**Uninstall AMDNR** removes recorded managed components (including managed
lmxxf), then runs the upstream bridge uninstall. The game-page full
uninstall **does not restore the older AMDNR installation** from the bridge
migration snapshot, which would otherwise recreate AMDNR. Earlier AMDNR and
ReShade files are retained privately in
`<Steam game root>/.amdnr-bridge-migrations/` for explicit recovery and
are not placed back into the game. Advanced bridge restore retains the
previous restore behavior. Uninstall never blindly removes unrelated game
files, third-party hooks or saves, and does not change Steam launch options:
the user must remove the old wrapper text in Steam Properties.

The selected bridge's native lmxxf runtime is part of the core installation
and is removed on full uninstall, not independently toggled on/off. Switching
the core bridge runtime (native lmxxf versus Daniel 0.6) still requires a
managed bridge reinstall rather than in-place overwrite.

## Simplified per-game Linux installation

Open **Library → Game**. The game page now contains the primary AMDNR
installation panel, not the standalone legacy Windows DLL workflow.
The default **Install AMDNR** installs the pinned AMDNR host with the verified
Linux ROCm/HIP bridge and native lmxxf runtime. If dependencies are not
prepared yet, the same Install action prepares them first, after the user
confirms the compiler's provenance. If conflicting old AMDNR/ReShade files
are detected, the installer requests an additional backup-and-replace
checkbox and preserves its migration snapshot before writing.

Optional add-ons can be chosen with checkboxes before installation:
Daniel 0.6 replaces default lmxxf (it is not installed alongside lmxxf).
The game page also lists up to five distinct verified official component
archives (excluding duplicate neural runtimes). Selected component ZIPs are
SHA-256 verified and previewed for conflicts/extraction limits *after* the
core bridge installs. An unsafe or conflicting component is skipped and
reported explicitly; a successful base install is not misrepresented as
failure. Optional component compatibility with Proton is not guaranteed.

The same panel provides **Uninstall AMDNR**, which first requests managed
removal of tracked components and then uses the bridge's managed removal
and migration recovery. Modified add-on files can block removal rather
than being overwritten. The existing Steam launch-option comparison
and copy-only final command are shown directly beneath the install actions
once the bridge is installed. No Steam settings, GPU drivers, or Proton
prefix files are silently changed during installation.

Executable selection, legacy Windows-DLL install/repair, bridge diagnostics,
and advanced component management remain available under collapsed
**Advanced** sections. Daniel 0.8 / NeuralHub remains excluded.

## Primary Linux/Proton installation and existing-file migration

On Linux, the game page's main **Install Linux Bridge** action opens the
experimental ROCm/HIP bridge wizard, not the legacy Windows-DLL-only installer.
That installer remains accessible under **Advanced: Legacy DLL Install /
Repair**. The bridge's preparation step fetches, verifies and stages the
selected AMDNR native lmxxf or Daniel (through 0.6.0) package. If a valid
package is already prepared, no second preparation is required.

The **Install Prepared Linux Bridge** action detects conflicting existing
AMDNR/ReShade hooks and installation records. With a *separate* explicit
backup-and-replace checkbox, it moves named DLL/configuration entries and
installation records/backups from the selected executable's folder and its
Steam game ancestors into a private
`.amdnr-bridge-migrations/<id>/original` snapshot **on the same drive**
before invoking AMDNR-Linux's managed installer. It refuses symbolic links,
unknown paths, and an unresolved earlier migration. The old snapshots are not
deleted. Normal installations without conflicts still use the strict path.

On failure, the launcher attempts to put original files back, never
overwriting partially installed bridge files. Any collision remains in the
snapshot and is shown as a recovery error. The **Advanced** panel includes
explicit interrupted-migration recovery, which refuses to run while the
bridge is installed. Managed bridge uninstall restores the previous snapshot
after upstream uninstall succeeds. The existing Proton prefix and Steam
launch options are not edited during migration; the wrapper is still copied
manually into Steam. Do not remove hidden snapshot folders by hand.

This is a user-approved replacement of game hooks, not an assurance of
runtime compatibility or a bypass for anti-cheat restrictions. Close games
before installation and keep a separate copy of saves/mod configurations.

## AMDNR host selection, compatibility profiles and managed version updates

The game page offers a version selector backed by a **reviewed host registry**
rather than one hard-coded AMDNR version. The bridge remains the same verified
AMDNR-Linux v0.3.7 source; its private setup script selects the requested
SHA-256-pinned AMDNR host. Existing staging profiles from upstream
AMDNR-Linux support `0.3.4.2`, `0.3.5.5R4`, `0.3.5.6`, `0.3.5.8` and
`0.3.5.8R2`; the Linux launcher adds verified release-asset pins for
`0.3.5.8.28` and `0.3.5.8.29` (current default, published November 28,
2026). Future releases require an explicit compatibility profile rather
than an unchecked version-string substitution. This is intentionally not
a guarantee that *every* AMDNR host can run under Proton.

Select a host and an available runtime directly on the game page. Each host
has a distinct `package-amdnr-<host>-<runtime>` cache so old tested builds
are never overwritten. All preparations require the native x64 Microsoft
shader compiler and verified bridge dependencies. Newer hosts use the official
separately published SHA-256-pinned lmxxf `0.4.6.2` runtime; older profiles
follow the upstream archive's bundled/separate runtime packaging.
Optional Daniel runtimes are restricted to pinned versions up to `0.6.0`.
Host/runtime pairing is checked against the selected host's *actual embedded
pass-DLL digests* during upstream staging. Daniel 0.8/0.9 and NeuralHub are
not offered.

The game page shows the installed AMDNR host and runtime and highlights when
a newer reviewed version is available. **Update / Change Version** works for
upgrades, downgrades and supported runtime changes. Before any game file
changes, it stages and checks both the selected package **and** the current
installed host/runtime as a rollback target (preparing the latter from its
pinned source if necessary). It refuses unknown installed receipts, unsafe
manager records, symlinks, active game processes, or collisions with tracked
optional add-on files.

Once the preflight passes, the upstream managed uninstaller restores its
recorded game/Proton changes and installs the newly staged package. Modified
bridge-owned files are saved in a recovery snapshot first. If installing
the selected build fails after uninstalling the old one, the launcher attempts
to reinstall the verified previous package and reports whether rollback
succeeded. A failure to restore the previous package is a **manual recovery**
condition, not reported as a successful update. Migration snapshots and
unrelated Steam launch options remain untouched.

**Compatibility limitation:** passing archive, staging and managed file
checks is not proof of working neural rendering in Subnautica 2 or under
Proton-Wineland. Testing is still required per AMDNR host / runtime / game /
GPU / Proton combination. The launcher can identify unsupported pairings
without silently forcing them.

## Updating the community bridge safely

The **CHECK UPSTREAM BRIDGE UPDATES** action in the Experimental Linux ROCm Bridge
screen only reads GitHub release metadata. It shows the newest stable release and
whether a newer release exists; checking never downloads, executes, replaces or
installs it. The same read-only report is available through
`python3 Launcher/Avalonia/amdnr_launcher.py --bridge-check-updates-json`.

Bridge versions are *not* automatically compatible simply because their
version number is higher. The adapter's `SUPPORTED_RELEASES` registry in
`community_bridge.py` contains the specifically reviewed version and SHA-256
of the upstream source archive. When upstream publishes an update, a maintainer
must examine changes to `linux/setup.py`, `linux/manage.py`, the release
manifest, private ROCm dependencies, and install/uninstall behavior; verify the
source archive's checksum; and extend the registry with a matching test. The
highest reviewed version becomes the launcher's default in a **new launcher
release**. Existing prepared installations are not overwritten or migrated.

**Dependency pins are separate:** AMDNR-Linux v0.3.7's `linux/fetch-rocm.py`
originally pinned `libelf1_0.186-1ubuntu0.1_amd64.deb`, which returns 404
on some Ubuntu archives. This launcher now pins Jammy Backports
`libelf1_0.188-1~bpo22.04.1_amd64.deb` with the published SHA-256
`280b71b2f310fa637e325a4923db4c634964994de1a75f5e5770ef6247179c55`.
On the user's explicit Prepare approval, the adapter updates exactly that
package URL and hash in the **privately extracted and verified v0.3.7 upstream
source**, before invoking its setup script. It does not modify the downloaded
release archive or any system files, bypass verification or alter other ROCm
packages. An unexpected upstream script fails closed instead of being patched.
This versioned adapter must be re-reviewed for any later upstream bridge version.
End-to-end GPU/Proton compatibility is still unverified.

## Proton bridge preflight and safe test procedure

The **Advanced Bridge Diagnostics** page and
`python3 Launcher/Avalonia/amdnr_launcher.py --bridge-discover-json --exe "/path/to/game.exe"`
now include `proton_preflight`:

- `blocked`: a local prerequisite is missing (AMD DRM GPU, accessible
  `/dev/kfd`, GPU render node, or a candidate native x64 `d3dcompiler_47.dll`).
  Fix these issues **before** preparing/installing the experimental bridge.
- `needs_runtime_test`: local prerequisites were detected, but this is **not**
  a pass. Confirm the game's actual Wine 11-based Proton runner, then test
  runtime initialization, image output and rollback on your own hardware.
- The check is read-only. Proton installations are enumerated, but the
  actual per-game Proton selection cannot be inferred from these names.
- A Steam `WINEDLLOVERRIDES` entry for `dxgi` with no verified managed
  AMDNR record is **not silently removed**. The preview requires manual
  review because that override may belong to another mod.

To run offline regression tests before making changes to a game:

```bash
python3 -m unittest discover -s Launcher/Avalonia/tests -p 'test_*.py'
dotnet build Launcher/Avalonia/Amdnr.Avalonia.csproj -c Release
```

For hardware testing, start with a disposable/offline single-player game
directory and copy the reviewed Steam launch-option preview only after
checking each override. Preserve game backups and the Proton prefix. Confirm
that uninstall restores all managed files and that the game still launches
without the wrapper. Do not treat successful staging, an accessible ROCm
device, or a positive `proton_preflight` as proof of neural rendering.

**NeuralHub 0.8/0.9 is not enabled by these changes.** The current reviewed
v0.3.7 community bridge lacks required HIP APIs and Windows AMD D3D12
extension behavior, so neither installing its Windows files nor changing
a Proton flag makes it usable. Use a reviewed legacy Daniel build or lmxxf
on a host that actually provides that runtime; those still require
per-game GPU/Proton verification.

### NeuralHub 0.9 Subnautica 2 experimental readiness (read-only)

NeuralHub 0.9 is **not** the Daniel 0.6 three-DLL runtime: its
publisher distributes an independent Windows setup executable and
currently documents Windows 11, with Linux support planned. Its
license also restricts redistribution and modification. Even though
our AMDNR HIP7 bridge + patched vkd3d-proton have passed bidirectional
D3D12/HIP **buffer** tests on RX 6900 XT under Proton-Wineland,
those tests do **not** establish that NeuralHub 0.9 itself works.

The safe first step on an already-modded game is the **read-only**
0.9 preflight, which inventories the exact existing managed AMDNR
installation, hooks, and separately prepared lmxxf HIP7 package.
It never downloads, executes, unpacks, modifies, or installs a NeuralHub
binary. No official installer is required for this step:

```bash
python3 Launcher/Avalonia/tools/neuralhub09_game_preflight.py \\
  --exe "/mnt/Games/SteamLibrary/steamapps/common/Subnautica2/Subnautica2/Binaries/Win64/Subnautica2-Win64-Test.exe"
```

If the user independently obtains the publisher's official 0.9 installer,
`--installer PATH` optionally reports its local SHA-256 and PE header.
This is **not** a trusted signature or pinned publisher hash, and is
never an authorization to run it in a real Steam prefix.
The status remains `blocked_for_automatic_install` until a reviewed
and legally permitted Proton integration and game-specific recovery path
are implemented. Preserve modified `OptiScaler.ini` before any
eventual managed removal. **Never** treat the prepared experimental
lmxxf bridge package as if it were NeuralHub 0.9.

### Proton cabinet.dll CreateDecompressor isolation

The original 0.9 installer started and its parent returned zero in the
disposable Proton-Wineland test, but its log reported
`unimplemented function cabinet.dll.CreateDecompressor, aborting`.
That is an **installer compatibility failure**, not success. The
installer smoke now explicitly detects unimplemented Wine APIs even
when a parent process exits successfully.

Without rerunning the setup, isolate the Windows Compression API using
a small locally compiled MinGW guest test. First check whether the
`cabinet.dll` export is present **without invoking it**:

```bash
python3 Launcher/Avalonia/tools/proton_cabinet_compression_probe.py \\
  --proton "$HOME/.steam/root/compatibilitytools.d/Proton-Wineland Latest/proton"
```

If export probing succeeds, **optionally** add `--call-api` to call
`CreateDecompressor` with the MSZIP compression algorithm and immediately
close the handle if created. An unimplemented Wine stub may abort the
guest process; the script captures this failure as a JSON diagnostic.
Both modes compile into a temporary directory, use independent disposable
Proton compatdata, and do not load NeuralHub or write to the real game
or installed Proton. No native replacement DLL is copied.

An exported symbol is not enough: only a successful `--call-api` test
shows that this isolated entry point can create a decompressor. It does
not prove the full NeuralHub installer or GPU code can run.

### Compare Proton runners for genuine Windows Compression API behavior

A Wine build that exports `CreateDecompressor` may still only
provide an incomplete stub: recent Wine source includes placeholder
compression handlers. To avoid false positives, the optional
`--roundtrip` stage uses the Windows Compression API in buffer mode
to compress a repeated 4096-byte pattern with MSZIP (algorithm 2),
requires the output to be **smaller** than input, then invokes
`Decompress` and verifies the original bytes. This detects stub
implementations that merely copy inputs. The guest produces a
temporary marker file because Proton may not forward guest stdout.

Use separately for any installed runner:

```bash
python3 Launcher/Avalonia/tools/proton_cabinet_compression_probe.py \\
  --proton "$HOME/.local/share/Steam/compatibilitytools.d/GE-Proton11-13/proton" \\
  --roundtrip
```

The test uses temporary compatdata and never starts NeuralHub or
modifies installed Proton/game files. A successful roundtrip proves
only this Compression API behavior, not installer or neural rendering
compatibility.

### NeuralHub 0.9 retained-prefix WebView2 experiment

The first original NeuralHub 0.9 setup smoke exited zero but emitted an
unimplemented `cabinet.dll.CreateDecompressor` failure from a Wine
process. Separate x64 PE probes confirmed this export is missing in
Wineland and GE-Proton11-13 (as well as CachyOS 11 and Valve Proton 11).
This is a genuine missing API, but the setup's WebView2 child processes
might be affected while the main installation completed independently.

Wine bug #58921 reports a WebView2 rendering workaround: set Windows
version to **win8 only for `msedgewebview2.exe`**, leaving the hosting
application's Windows version alone. This is separate from changing the
whole prefix to Windows 8 and does not repair the missing compression
API. Sources: https://bugs.winehq.org/show_bug.cgi?id=58921 and
https://github.com/MicrosoftEdge/WebView2Feedback/discussions/5756

The **persistent** opt-in lab below keeps the original unmodified
installer, independent Proton prefix, logs and installed-file inventory
under `~/.cache/amdnr-linux/neuralhub09-webview-lab-v1/`. It does not
change any real game files, installed Proton runners or Steam prefixes.
The installer is hash-checked against the user's separately inventoried
local file, **not** authenticated to the publisher.

Preview first (does not launch vendor code):

```bash
python3 Launcher/Avalonia/tools/neuralhub09_persistent_proton_lab.py \\
  --phase preview \\
  --installer "/home/forgottensin/Pobrane/NeuralHub_v0.9.0_setup.exe" \\
  --proton "$HOME/.steam/root/compatibilitytools.d/Proton-Wineland Latest/proton"
```

With explicit user consent, add `--phase install
--approve-vendor-execution --acknowledge-host-access`.
This first invokes `reg.exe` in the *lab prefix* to set Wine's
`HKCU\Software\Wine\AppDefaults\msedgewebview2.exe` Version to
`win8`, verifies it, then runs the **original** installer and preserves
the prefix for inspection. The test's process output is retained only
inside its lab; it may contain local paths. Never choose your actual
game folder in the installer UI.

After setup exits:

```bash
python3 Launcher/Avalonia/tools/neuralhub09_persistent_proton_lab.py \\
  --phase inspect
```

Look at reported installation files and the log before concluding
whether NeuralHub was installed or WebView2 initialized. An installer
parent exit code of zero is not proof of success. The code **does not**
automatically write global NeuralHub `[Compute] Backend=HIP`,
run the manager against an existing game, or enable unsupported GPUs.

**Security limitation:** Wine is not a security sandbox and may access
host files through Z: or other mappings, despite the separate prefix.
Run only with trusted vendor binaries and user consent; never as root.
Persistent lab files are left in the named cache directory for user
inspection and deliberate cleanup; no background tasks are scheduled.

### NeuralHub 0.9 original Windows installer: isolated Proton smoke test

After the read-only NeuralHub 0.9 preflight, a separate experimental
tool can **preview** or, only with two explicit flags, run the **original
unmodified** installer under Proton with an independent, temporary
compatdata prefix. It never uses the real game's prefix or installs
anything in the Subnautica 2 game folder. The initial local SHA-256
`a8923446226db558c1c4662e0308b37ec9bf17f0c89a6fd70703e0b67f4d8df4`
is an exact-match check against the user's preflighted installer,
**not an authenticated publisher checksum**. Different downloads are
refused pending separate review.

**Important:** Wine is not a security sandbox. The installer may access
other host user files via Wine's mapped drives even when HOME and the
prefix are temporary. Running vendor code has broader risks than a
read-only inspection. Save work before experiments, do not run as root,
do not connect it to live Steam game files, and do not enter credentials
or select a real game location inside its GUI.

Preview without running anything:

```bash
python3 Launcher/Avalonia/tools/neuralhub09_proton_installer_smoke.py \\
  --installer "/home/forgottensin/Pobrane/NeuralHub_v0.9.0_setup.exe" \\
  --proton "$HOME/.steam/root/compatibilitytools.d/Proton-Wineland Latest/proton"
```

With informed user consent, append `--execute --acknowledge-host-access`
to launch the original setup GUI in the disposable prefix. The process
has a 180-second default timeout (`--timeout` accepts 30–600 seconds),
and no installed files or prefix are kept afterward. The result only
proves whether the *installer* launches and exits in Proton: a successful
exit does NOT establish any NeuralHub GPU/kernel/texture compatibility.
This is not the final automatic game installation integration.

### Simplified Linux runtime selection

The game screen now lists newer Daniel NeuralHub 0.8.0 and 0.9.0
releases for visibility. They are **not installable**: the launcher
shows a short compatibility message and keeps installation controls
disabled rather than copying Windows-only files and reporting success.
Normal users can choose a supported Daniel 0.4–0.6 or lmxxf runtime;
the launcher automatically prepares its reviewed Linux bridge, installs
it with existing approval/backup rules, and provides Steam launch-option
instructions. It does not expose experimental HIP/ROCm toggles in the
normal install flow.

Newer runtime versions can become installable only when a reviewed
Linux backend, exact release checksums, staging recipe, and required
runtime integrations are added to the host/runtime registry. Detecting
newer downloads alone must **never** grant compatibility or permit
unverified Windows DLL injection. The optional HIP7 native build
remains in Advanced for developers, not part of standard installation.

### Launcher-managed experimental HIP 7 compatibility build

The Linux launcher exposes a separate, **off by default** experimental HIP 7
checkbox on the Advanced Bridge preparation page. The normal game install
flow keeps the reviewed runtime setup automatic. With
normal Prepare approval, the launcher itself applies the reviewed seven-function
HIP generator extension, builds both Wine PE and native Unix halves using the
upstream `linux/build.sh`, verifies PE/ELF headers, and updates only the **isolated
prepared-source copy's** local binary checksum manifest. It then invokes the
already-reviewed upstream staging manager. The original verified release cache,
upstream GitHub repository, system ROCm libraries, Steam settings, and Windows
launcher sources are not changed by the feature.

Reviewed packages and experimental packages use separate cache directories:
`package-amdnr-<host>-<runtime>` for reviewed builds and
`package-amdnr-<host>-<runtime>-experimental-hip7` for local HIP7 builds.
Preparing one does **not** delete or overwrite the other. The Advanced page
uses the selected variant for its status and explicitly approved install.

Inspect a locally compiled experimental package without installing anything:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --bridge-status-json \
  --bridge-runtime lmxxf --bridge-host-version 0.3.5.8.29 \
  --bridge-experimental-hip7
```

This advanced build requires a locally configured ROCm SDK (matching upstream
HIP 7 headers), Wine 11 build headers/tools (`winegcc` and `winebuild`),
MinGW, Vulkan headers, a C compiler and Python 3.12+ with the upstream
preparation dependencies. A missing tool fails preparation without installing
game files. The reviewed 0.3.7 bridge binaries are preserved when compilation
fails. The experimental build is installed only through the usual separate
game-install approval.

The same opt-in flow is available as:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --bridge-prepare "/path/to/d3dcompiler_47.dll" \
  --bridge-host-version 0.3.5.8.29 --bridge-runtime lmxxf --bridge-experimental-hip7
```

**Important:** this adds *HIP entrypoint forwarding*, not NeuralHub's missing
Windows AMD D3D12 driver extension. It does not install Daniel 0.8/0.9,
validate dynamic symbol resolution on a specific ROCm version, or demonstrate
neural inference. Treat it as experimental bridge groundwork, not a fully
compatible NeuralHub release.

## Experimental AMDNR-Linux ROCm bridge

The **Experimental Linux ROCm Bridge** action on the selected game's details page
(or the Compatibility page) is an opt-in adapter for the *separately maintained*
[hassanm0301/AMDNR-Linux](https://github.com/hassanm0301/AMDNR-Linux)
project. It is not equivalent to the original AMDNR ZIP installer, and the
rendering bridge is not authored or shipped by this repository.

The adapter uses the pinned **linux-v0.3.7** archive with SHA-256
`7e4ddb01a352a824bbf6009cfd8a1c0728267679e4a170d33fc8e01f91b84423`.
It verifies the archive, extracts safe entries to a user-local cache, calls the
unmodified release's `linux/setup.py prepare`, and uses the same release's
`linux/manage.py` for explicitly approved installation and removal. The
staged package and original source remain under
`${XDG_CACHE_HOME:-~/.cache}/amdnr-linux/community-bridge/0.3.7/`.

**Requirements:** Python 3.12+ with `zstandard` installed (or Python 3.14+
with built-in zstd), a native x64 Microsoft `d3dcompiler_47.dll` obtained
from the user's own game, AMD Vulkan and ROCm-capable GPU permissions, a
Wine 11-based Proton such as GE-Proton11-9, multiple GB of disk space, and the
separately downloaded dependencies. AMDNR-Linux's reported game testing used
RX 9070 XT and does not establish support for RX 6000, Steam Deck or Subnautica 2.
The community release's exact requirements and license notices control the
preparation; neither the optional adapter nor our CI proves the GPU bridge works.

**Safety:** The adapter does not modify Steam options, change Proton choice,
or change game files as part of read-only status or package preparation. An
explicit install action can write the selected game folder using the community
installer's own journal and backups. It refuses recorded AMDNR installs, ReShade
configuration and occupied proxy/D3D12 DLL slots. Close the game first and use
the original manager to restore an existing installation rather than deleting
DLLs by hand. The resulting wrapper option is a **copy-only preview**. On the
next game launch, that wrapper can change files inside the current Proton
prefix, with the community installer keeping its own recovery journal.
Inspect the instructions before copying it into Steam yourself.

The Subnautica 2 experimental branch shown in user screenshots contains a
`Subnautica2-Win64-Test.exe` under `Subnautica2/Binaries/Win64/`, and
existing ReShade and `dxgi.dll` files. Its top-level `Subnautica2.exe`
is not necessarily the rendering process. Confirm the inner executable,
preserve existing mods and backups, and resolve conflicts through the
appropriate uninstaller before attempting this separate bridge. The
adapter deliberately does not auto-clean conflicts or override hooks.

For advanced **read-only** status, run:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --bridge-status-json --exe "/path/to/Game-Win64-Test.exe"
```

All community files are downloaded separately after consent; users distributing
a prepared combined installation must comply with the original GPL/LGPL,
upstream AMDNR, Microsoft compiler and ROCm asset terms.

## Windows-inspired Linux UI (in progress)

The independent Avalonia interface now supports artwork-forward **Grid** and
compact **List** library views. Grid uses left-hand workspace navigation;
List moves navigation to a horizontal top bar, as in the visual reference
provided for the official Windows launcher. On narrow windows, top navigation
is used automatically without changing the saved Grid/List preference.

The selected preference persists under the user's XDG configuration directory.
Both views use the same library data, filters, detected executables and
installation records; switching views never changes game files or Steam options.
The UI is a Linux-only implementation; no Windows launcher code was copied.

The second UI pass adds artwork-backed game details, visible focus outlines
for keyboard/controller button navigation, and responsive Settings cards for
general preferences, upstream research credits, and verified launcher updates.
A five-step skippable Linux-specific introduction appears on first run; it can
be replayed from Settings. Introduction and view preferences are user-local
under the XDG configuration directory, separate from game files.

## Reference UI corrections (November 2026)

Based on screenshots of the official Windows launcher, this pass corrects
two important problems found in the initial Avalonia redesign:

- **The introduction is an anchored walkthrough, not isolated windows.**
  Its steps navigate to actual Library, Installed, Install, Doctor, Settings and
  Help screens. Actual navigation and search controls are highlighted; Back,
  Next and Skip work without performing installs or modifying game files.
  The new walkthrough uses the user-local `onboarding-v2.txt` marker so
  users who saw the old disconnected version see the fixed tour once.
  Settings and Help can replay the tour. In List mode/narrow layouts,
  callouts anchor below the horizontal navigation.
- **The shell follows the official launcher hierarchy.** A compact AMD/NR
  identity and Grid/List controls share the fixed top toolbar. Grid uses an
  icon-labelled left sidebar; List puts navigation in the same top toolbar
  with horizontal overflow scrolling. The fixed footer holds status.
  On the Library page, games and search are prioritized, quick filter tabs
  are visible and advanced readiness auditing is folded away by default.
  Artwork cards have more prominent images and less intrusive actions.

These changes are written exclusively under `Launcher/Avalonia/`.
They are **not a claim of pixel-perfect Windows parity** and still require
a real Avalonia desktop screenshot review and Steam Deck/controller
interaction testing. No Windows launcher code or external project was changed.

## Current UI functionality and verification

- **English/Polish:** Language selector in Settings, saved under XDG configuration.
  Core navigation, library and common actions, onboarding and Help/FAQ have
  curated Polish translations. Remaining advanced diagnostic and installation
  descriptions still use English; localization is not yet complete end-to-end.
- **Library styling:** Grid/List with persisted selection, adaptive sidebar/top
  navigation, game artwork backdrop on the details screen, and hover/focus
  outlines. No game files or Steam launch settings change when switching views.
- **Controller:** Optional Linux joydev input handles directional focus,
  held-stick repeat, selection and back. The focused control scrolls into view.
  Device mappings, Steam Input configurations and real Steam Deck behavior
  still need hardware testing.
- **Neural configuration:** A guided preview shows only existing known keys
  in `[DlssNr]` and permits only their supported values. Unsupported or duplicate
  keys are never added. The original raw editor and explicit SHA-guarded Save
  with backup remain the only way to write changes. Nothing is auto-applied.
- **Help:** In-app English/Polish FAQ, Linux/Proton diagnostic guidance,
  explicit runtime limitations, and credits for external community research.
- **UI logic checks:** From the repository root, execute:
  `dotnet run --project Launcher/Avalonia/Amdnr.Avalonia.csproj -- --selftest-ui`.
  This checks INI preview preservation, duplicate/invalid setting rejection,
  and localization fallback without starting the GUI or touching game files.

**Not yet independently verified:** Linux desktop screenshots, screenshot
parity with the Windows launcher, live joystick/controller behavior,
Steam Deck 1280×800 layout, broad distro compatibility, or complete Polish
translation of every advanced page. Successful CI compilation does not
establish those results. Windows-only Anywhere/Desktop NR features remain
unsupported unless separately validated.

**Platform: Linux.** This is the independent Linux desktop launcher. The original Windows launcher remains under `Launcher/OpenSource/`.

**Preferred native GUI:** Avalonia / .NET 10. From the repository root:

```bash
dotnet run --project Launcher/Avalonia/Amdnr.Avalonia.csproj
```

Install the **.NET 10 SDK** and **Python 3.10+** first. Check with `dotnet --list-sdks`. The project targets `net10.0`, so an older SDK cannot compile it; a newer SDK may work if it supports targeting .NET 10. Run `dotnet --list-runtimes` to verify that `Microsoft.NETCore.App 10.x` is installed for framework-dependent launching. `dotnet run` automatically selects an appropriate installed SDK; no `global.json` pins a specific patch. The Avalonia UI uses the Linux Python installer as its backend. Run from the repository root, or set `AMDNR_AVALONIA_BACKEND` to an absolute path pointing to `amdnr_launcher.py`.

The Avalonia desktop provides a searchable Steam game library with cached artwork, selected-game details, executable selection, installation-record status, installation/uninstallation with backup restore, Wine DLL override guidance, Doctor preflight checks, and settings.

**Steam cover artwork:** the refresh scan checks Steam's custom `userdata/*/config/grid` covers, standard, nested and content-hash Steam caches, then official Steam CDN/store image metadata when needed. Downloaded images are kept under `${XDG_CACHE_HOME:-~/.cache}/amdnr/steam-artwork`. Set `AMDNR_NO_ARTWORK_DOWNLOAD=1` to disable network artwork fetches. Missing art can be assigned per game using **Change Cover Art** on the game's detail screen; these JPEG/PNG overrides are stored under `${XDG_DATA_HOME:-~/.local/share}/amdnr/artwork` without touching Steam files. Refresh always returns to the game library. Not every Steam title has an official cover. When none is found, the UI generates a readable title-based placeholder rather than a blank or single-letter tile; the artwork report continues to count these as missing real images. The install status is specific to the executable selected and the Linux launcher's own install records, not all third-party AMDNR installs. The Python backend remains available for **explicit command-line operations only**; its old Tkinter desktop interface has been removed. The Avalonia application is the only graphical launcher.

**Parity status:** This is the foundation of an independent native implementation, **not yet a 1:1 visual or functional match** for the Windows WPF launcher. Missing pieces include pixel-perfect styling and branded assets, full Windows-equivalent build variants and model/runtime configuration, equivalent diagnostic reporting, full store integrations and persistence, and Windows-only features. The original source-available WPF launcher has restrictive reuse terms; this implementation is written independently.

---
# Python installer backend (CLI only)

The former Python/Tkinter graphical launcher has been retired. **Use Avalonia for
all desktop UI features**:

```bash
dotnet run --project Launcher/Avalonia/Amdnr.Avalonia.csproj
```

The Python backend is still necessary for game discovery, downloads,
installation, recovery, diagnostics and the optional third-party bridge.
Invoke it only with an explicit CLI flag, such as:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --list
python3 Launcher/Avalonia/amdnr_launcher.py --doctor-json
python3 Launcher/Avalonia/amdnr_launcher.py --bridge-status-json
```

Running the Python module **without an action** prints usage and exits with
status 2; it never creates a window or installs anything. No `python3-tk`
dependency is required. The normal backend needs Python 3.10+; experimental
community bridge preparation has additional version and runtime requirements
listed above.

The CLI supports the same explicit installation and recovery operations, but
does **not** silently configure Proton or install components. The project still
does not guarantee Windows neural rendering compatibility under Proton.


## Browse and download upstream builds

The **Install** page now has a **Load Builds** button that lists versioned, complete AMDNR ZIP release assets from the upstream GitHub repository (`3zwr1/AMD-NR---OptiScaler`). Select the version and choose **Download Selected ZIP**. Downloading is explicitly user initiated and does not install DLLs into any game.

The release downloader checks the upstream `SHA256SUMS.txt` manifest, verifies the ZIP checksum and file size, and caches validated packages under `${XDG_CACHE_HOME:-~/.cache}/amdnr/releases/<tag>/`. Downloads with missing checksums, invalid archives, or unexpected names are refused. The existing **Browse** option remains available for releases acquired separately.

CLI equivalents:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --releases-json
python3 Launcher/Avalonia/amdnr_launcher.py --download-release TAG --release-asset AMDNR-vVERSION.zip
```

The version and asset name come from the release catalog; they are not game-name-specific. Only complete upstream AMDNR release ZIPs are supported by this workflow. Optional model packs and Windows executables are not offered as installable packages. **Downloading and installing the Windows DLL files does not establish Proton or neural-runtime compatibility.**

## Selecting a game executable

Select a Steam game from the library. Avalonia scans its Windows executables and **automatically selects a high-confidence candidate**, including when there is only one non-suspicious EXE. If multiple executables look equally plausible, it asks you to choose instead. Developer tools, editors, setup programs, and anti-cheat binaries receive lower rankings. Use **Change Executable**, **Browse EXE**, or **Rescan** to override a selection. Manual choices are remembered across launches in `${XDG_CONFIG_HOME:-~/.config}/amdnr/game-executables/`, keyed by game installation directory rather than game title. Missing/stale saved paths are ignored. **An automatic selection is a heuristic, not proof of the correct game binary:** review the destination before installation; installing DLLs still requires a separate click.

The CLI supports the same scan:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --exes-json "/path/to/steamapps/common/Game"
```

With a selected executable, the game screen shows a compact Linux installation record summary with the DLL alias and tracked-file count. **Show Tracked Files** expands an independently scrollable list. **Check File Integrity** opens Doctor. The window size stays under the user's control: expanding a list, switching pages, or opening game details never resizes it. All sections share a scrolling viewport with a generous 140-pixel trailing content spacer so the last controls can scroll clear of the bottom edge, even in a short window. Operation status appears in the header rather than a fixed bottom bar. The former duplicate installation action panel has been removed.

## Installation records and version provenance

The **Install** page now includes **Verify Installed Files**, a read-only inventory of the selected game's installation. It reports tracked file count, modified/missing files, missing original-file backups, proxy DLL alias and source ZIP filename. A new installation stores the source archive filename and SHA-256 digest in the existing v1 installation record. Older records remain compatible and display **Unknown (older install record)** for the source archive; no release version is inferred without evidence.

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --installation-json --exe "/path/to/game.exe"
```

This checks disk files but does not establish whether the game can initialize the Windows runtime under Proton. Missing original backups are reported rather than silently repaired or overwritten.

## Persistent custom game installations

Choose **Library → Add manually** to add a game installed outside Steam. Select its installation folder, enter an optional display name, and optionally browse to the Windows `.exe` to remember the executable immediately. Custom entries appear alongside Steam installations with a **CUSTOM GAME** label and use the same artwork, executable discovery, Doctor and installation workflow.

Custom games are saved under `${XDG_CONFIG_HOME:-~/.config}/amdnr/custom-games.json` and survive closing/restarting the launcher, Steam refreshes, and temporarily disconnected game drives. The custom list does not depend on Steam manifests. Select a custom game's **Edit / Remove Custom Game** action to change its name or forget it with a second explicit confirmation. Removing the library entry **never deletes game files or uninstalls AMDNR**. Game folder paths are chosen during addition; remove and re-add an entry to move it to another folder.

Equivalent command-line operations:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --custom-games-json
python3 Launcher/Avalonia/amdnr_launcher.py --add-custom-game "/path/to/game" --custom-name "My Game"
python3 Launcher/Avalonia/amdnr_launcher.py --rename-custom-game "/path/to/game" --custom-name "New Name"
python3 Launcher/Avalonia/amdnr_launcher.py --remove-custom-game "/path/to/game"
```

The registry only stores the game's display name and local installation folder. Game installation files are never modified when adding, editing, or forgetting the entry.

## Configuration editor, extensions, health and release management

**Game details → Configure AMDNR** opens the actual UTF-8 `OptiScaler.ini`
beside the selected Windows EXE. The editor displays discovered INI sections and
supports raw edits without guessing unsupported setting names. On explicit Save
it creates a timestamped backup under
`${XDG_STATE_HOME:-~/.local/state}/amdnr/config-backups/` and refuses changes
when the file has been edited since opening. Unknown INI keys and comments
remain in the editor. Edits to launcher-installed INI files intentionally show
as **modified** in a subsequent integrity check; they are not silently
overwritten during uninstall.

**Game details → Manage Extensions** reads `plugins/*.asi` and `plugins/*.dll`
from the selected executable's folder. The supported loader is OptiScaler's
`[Plugins] LoadAsiPlugins=true`. Enable/Disable is an explicit, backed-up INI
change. **Import Local .ASI** copies a user-chosen plugin into the game
`plugins` directory without replacing existing files. The launcher tracks a
SHA-256 digest of each imported plugin in
`${XDG_STATE_HOME:-~/.local/state}/amdnr/managed-extensions/`. It only
offers removal for its own unmodified imports; third-party and changed
plugins are left untouched. Plugin loading is not verified at runtime.
Only import plugins from trusted sources, especially for multiplayer or
anti-cheat-protected games.

**Installed → Verify All Installed Files** runs the existing hash-based
installation check on demand for each indexed AMDNR installation and reports
healthy/needs-attention states, missing or modified files and missing
backups. The normal Installed view remains fast and metadata-only.

**Installed → Check Available Versions** fetches upstream release metadata and
shows published packages alongside installed archive names. A chosen ZIP can
be downloaded and SHA-256 verified for a **manual** update. The installer does
not replace an existing installation automatically: review the current
installation, preserve backups, and uninstall/restore before installing a
different package. There is no automated rollback yet, and old installer
records may not identify a release tag exactly.

**Settings** saves the default proxy DLL, absolute release download directory,
and whether to display prerelease versions in the release picker at
`${XDG_CONFIG_HOME:-~/.config}/amdnr/launcher-settings.json`. These settings
are read on startup. They do not trigger library rescans.

CLI equivalents:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --settings-json
python3 Launcher/Avalonia/amdnr_launcher.py --ini-json --exe "/path/to/game.exe"
python3 Launcher/Avalonia/amdnr_launcher.py --extensions-json --exe "/path/to/game.exe"
python3 Launcher/Avalonia/amdnr_launcher.py --installed-games-json
```

## Installed Games dashboard

Select **Installed** in the sidebar for a compact inventory of AMDNR
installation records associated with saved game executables. The dashboard
reads the existing differential library index and only checks each selected
executable's adjacent `.amdnr-linux-install.json` record. It shows the
recorded proxy DLL, tracked file count, original archive name (when known),
and flags unreadable or malformed records. Use **Open Game** to manage the
selected installation or **Open Folder** to inspect its location.

This page **does not** perform Steam discovery, recursively scan games, hash
DLLs, change game files, or prove that the installation works under Proton.
For a real integrity check, use Doctor or **Verify Installed Files**.

Terminal equivalent:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --installed-games-json
```

Games without a remembered Windows EXE are not included until selected or
analyzed; offline custom games remain in the Library but cannot have their
installed files checked while their drives are unavailable.

## Per-game quick setup

The selected-game page includes a **GAME SETUP / QUICK ACTIONS** panel:
it displays readiness without rescanning, offers **Copy EXE Path** and **Open
Game Folder**, and reads the game's existing Steam Launch Options from the
local user configuration (`Steam/userdata/<profile>/config/localconfig.vdf`)
without modifying it. The launcher shows both the **existing options** and
a **final copyable preview**, inserting the AMDNR DLL override while preserving
other environment variables, wrappers, and game arguments. If the original
contains `WINEDLLOVERRIDES`, the target DLL is merged without discarding other
DLL settings. Missing or conflicting Steam profiles and complex override
expressions produce a warning instead of an unsafe automatic merge.

For an existing recorded AMDNR installation, the override uses the recorded
proxy DLL rather than an unrelated default selection. ASI plugins are
explicitly shown as requiring a compatible loader, not a DLL override.
No game files or Steam settings are changed while reading or copying options.
The Steam options reader is a small per-game lookup, **not** a library rescan.

Read the same preview from a terminal:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --steam-user-options-json \
  "/path/to/steamapps/common/Game" --alias dxgi.dll
```

The **Install** page now updates its launch-options preview immediately when
the proxy DLL choice changes. Copying options only copies text; the launcher
does not edit Steam settings automatically. Anti-cheat and Proton/runtime
compatibility are not guaranteed.

## Differential library updates and remembered executables

Normal startup and **Refresh** now use a persistent game index stored at
`${XDG_STATE_HOME:-~/.local/state}/amdnr/library-index.json`.
Instead of crawling every game for executables, the launcher reads installed
Steam `appmanifest_*.acf` records and the saved custom-game registry, then
reconciles this index:

- Keep unchanged installed entries and their last known Windows `.exe`.
- Check that remembered `.exe` and cover-art files still exist; drop stale
  executable references without changing game files.
- Add newly installed Steam games and custom entries, and remove Steam entries
  whose installations/manifests have disappeared.
- Retain custom entries on temporarily disconnected drives. Explicit user
  executable preferences remain separate from this index.
- Opening a game with a valid indexed `.exe` reuses it immediately; the game's
  **Rescan** action can rebuild its candidates. The Library's
  **Rescan Library** performs the deeper all-games executable scan and updates
  both the audit snapshot and executable index.

The index is saved atomically with owner-only permissions. Normal Refresh does
**not** perform a full executable scan or replace the saved audit with newly
computed readiness results. Previously saved readiness can be out of date until
you explicitly rescan.

```bash
# Fast manifest reconciliation; also persists the index
python3 Launcher/Avalonia/amdnr_launcher.py --library-differential-json

# Full executable audit, only when requested
python3 Launcher/Avalonia/amdnr_launcher.py --library-audit-json
```

## Library readiness audit

On the **Library** page, select **Analyze Library** to perform an on-demand
executable audit of every detected Steam game and remembered custom
installation. It reads game files but does not modify them. The finished
results are saved atomically to
`${XDG_STATE_HOME:-~/.local/state}/amdnr/library-audit.json` and restored when
Avalonia starts again. Normal **Refresh**, restarting the launcher, and
switching screens **do not** rebuild or delete the saved results. Only clicking
**Analyze Library** initially or **Rescan Library** later triggers another
full audit. Newly discovered games may have no readiness label until the next
requested rescan, and saved results can become stale after game updates.

Each library row gains a readiness label. The filter can show **Windows ready**,
**Native Linux**, **Needs attention**, and **AMDNR recorded** entries. An
unavailable custom-game mount is marked as a missing folder without removing
the saved game. A game with multiple possible Windows executables is marked
**Choose Windows executable** rather than silently guessing. A saved manual
EXE takes precedence over Steam metadata, followed by a unique Steam launch
target, then scanner heuristics.

An **AMDNR recorded** label means that an installation record exists alongside
the selected executable. It is not a file integrity or runtime compatibility
check; use **Install → Verify Installed Files** or Doctor for an integrity check.

Read the JSON directly without starting the GUI:

```bash
# Explicit full scan: also saves its result
python3 Launcher/Avalonia/amdnr_launcher.py --library-audit-json

# Instant last-saved result: never scans game executables
python3 Launcher/Avalonia/amdnr_launcher.py --library-audit-cache-json
```

## Steam launch metadata (automatic Windows EXE selection)

For **Steam-managed** installations, the launcher first matches the game directory to an installed `steamapps/appmanifest_<AppID>.acf`. It then reads the matching AppID from Steam's **local, read-only** `appcache/appinfo.vdf` (v40/v41) or modern `appcache/appinfo/appinfo_XX.vdf` shards (v42). This requires no Steam credentials, no network requests, no additional Python packages, and no Steam console commands.

Steam's `config/launch` data can declare Windows and Linux launch targets, or platform-neutral **All OSes** launch options with no `oslist` field. An unlabeled launch entry is considered a Windows candidate only if it points to an existing `.exe`; an explicit Linux entry is never treated as Windows. The launcher prefers **one existing, ordinary Windows target** over filename-based guessing. If Steam describes its only installed Windows target using a named or typed launch option, that unique target is also accepted when it has no beta, DLC, or non-default-realm restriction. Multiple optional targets remain manual choices. It does not automatically select missing Windows files, beta-only entries, DLC/workshop tools, Steam runtime/tool entries, or ambiguous primary targets. **Saved manual executable choices always take precedence**, including those for custom non-Steam installations. If Steam's cache is absent, unrecognized or incomplete, existing filesystem scanning and manual selection still work.

To inspect a particular Steam installation:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --steam-launch-json "/path/to/steamapps/common/Game"
python3 Launcher/Avalonia/amdnr_launcher.py --exe-scan-json "/path/to/steamapps/common/Game"
```

The first command reports cached launch metadata and whether Steam has a **present Windows executable** for the installation; the second shows how the combined Steam-plus-filesystem scanner would select an EXE. The Steam report also lists `metadata_sections`, `launch_entries`, `windows_declared`, `windows_missing`, `windows_invalid`, and `linux_declared` so you can distinguish a missing launch section from Windows paths that are declared but not installed. For example, Steam may declare a Windows `game/bin/win64/cs2.exe` and Linux `game/cs2.sh`, but a Linux-native installation may only contain the latter. In that case the Windows executable is **not** installed and cannot be selected as an AMDNR DLL target. Filesystem scans and cached launch definitions cannot prove runtime compatibility or bypass anti-cheat restrictions.

## Windows executable discovery

A detected Steam library entry is not necessarily a Windows/Proton game. Native Linux releases may contain ELF executables or shell launchers but no `.exe`. The game screen now reports those cases explicitly and **does not** offer the native binary as an AMDNR DLL installation target.

Windows EXE discovery scans deeper directory layouts, skips symlinks, and continues past unreadable directories. The scan is bounded to avoid unresponsive browsing. If no Windows EXE is found, the UI explains whether native Linux launchers were found or the scan was incomplete. You can still browse to a Windows EXE manually if the game's Steam launch configuration uses a separate Windows build.

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --exe-scan-json "/path/to/steamapps/common/Game"
```

The JSON result contains `candidates`, `native`, `reason`, and `partial`. Suggestions use path structure, not hardcoded game names, and never verify actual Proton compatibility.

## Investigate games whose Windows executable was not detected

The separate, **read-only** diagnostic script `tools/analyze_executables.py` inspects installed game structures without modifying files, using the network, or hardcoding game names. It reports relative file paths, file-extension distributions, executable depth, PE/ELF/script signatures, suspicious extension mismatches, and what the launcher actually detected.

From the repository root, examine all games without an automatically selected or remembered executable:

```bash
python3 Launcher/Avalonia/tools/analyze_executables.py --missing-only > /tmp/amdnr-exe-layouts.json
```

Or examine a particular game, plus a working comparison if useful:

```bash
python3 Launcher/Avalonia/tools/analyze_executables.py \
  --game "/mnt/Games/SteamLibrary/steamapps/common/ProblemGame" \
  --game "/mnt/Games/SteamLibrary/steamapps/common/WorkingGame" \
  > /tmp/amdnr-exe-comparison.json
```

The script also accepts `--all` for all detected Steam installations, `--examples 40` for more candidates, and `--max-files 60000` for unusually large games. It never follows symlinks, reads only the first bytes of potential executable files, and caps traversal. **Nothing is uploaded**: the JSON is written locally. It deliberately omits absolute install paths, but game names and game-relative filenames can still be identifying; review the report before sharing. PE signatures found in files with unexpected extensions are **evidence to investigate**, not proof they are safe installation targets.

## Linux Doctor

On **Doctor**, choose **Run Installation Diagnostics** to perform read-only checks of Steam libraries, the selected game EXE, the selected release ZIP and the Linux launcher's installation record. If recorded files exist, their SHA-256 hashes are compared against the installation record to identify missing or modified files.

The same report is available at the command line:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --doctor-json --exe "/path/to/game.exe" --archive "/path/to/AMDNR.zip"
```

These checks do **not** establish GPU compatibility, Proton execution success, or anti-cheat compatibility.

## Diagnose missing game artwork

The game library now shows a **Missing Art** filter and a count of unresolved covers. For an exact list of games that remain unresolved after searching Steam caches and official artwork sources, run:

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --artwork-report --download-artwork
```

This produces JSON with totals and game names (no local installation paths). Some older/unlisted/removed Steam titles have no available official cover. Use **Change Cover Art** on the game's details to assign a JPG or PNG directly; the selected artwork is stored outside the game and Steam directories.

## Command-line operation

```bash
python3 Launcher/Avalonia/amdnr_launcher.py --list
python3 Launcher/Avalonia/amdnr_launcher.py --install /path/to/AMDNR.zip --exe "/path/to/Game/Binaries/Win64/Game-Win64-Shipping.exe"
python3 Launcher/Avalonia/amdnr_launcher.py --uninstall --exe "/path/to/Game/Binaries/Win64/Game-Win64-Shipping.exe"
```

For a different proxy name add `--alias version.dll` (see `--help`). The installer prints a Steam launch option such as:

```text
WINEDLLOVERRIDES="dxgi=n,b" %command%
```

Enter that in the game's Steam **Properties > General > Launch Options**. Keep your existing launch options as needed. For a manually configured Wine prefix, set the same DLL override in your Wine configuration instead. The override must correspond to the actual installed DLL name.

**Select the real game EXE, not a launcher or anti-cheat executable.** For Unreal Engine games it is commonly under `Binaries/Win64`. The launcher installs alongside the chosen EXE. It copies supported payload files from the ZIP adjacent to `OptiScaler.dll` and beneath its directory, renaming that DLL to the selected proxy name. Other ZIP contents (executables, scripts, installers) are deliberately not installed.

## Safety and limitations

- Existing files are moved to `AMDNR_backup/linux-launcher`; the install record is `.amdnr-linux-install.json` beside the selected EXE. Keep both until after uninstall.
- Reinstalling into a directory with a recorded installation is refused until you uninstall. Existing backup folders are never silently overwritten.
- Uninstall keeps modified installed files rather than deleting user changes; it reports any conflicts and leaves a partial record.
- Archives with traversal paths or symlinks are rejected; there is a 2 GiB uncompressed payload limit. Only install releases you trust.
- The GUI does **not** provide upstream's Gallery, chat, auto-updater, full runtime selection, OptiPatcher, AMDNR Anywhere, or full Windows game-store discovery.
- Upstream's WPF launcher cannot run natively on Linux. This launcher is a separate implementation and does not use or modify its source code.
- **Installing a Windows DLL is not proof of rendering compatibility.** The GPU runtime, HIP/ROCm integration, DXVK/vkd3d-proton, Wine prefix, driver, and the particular AMD GPU all matter. AMDNR Anywhere uses a Windows capture host and is not supported by this native manager.
- Steam games with anti-cheat may disallow injected DLLs. Avoid modifying protected online games.

Run smoke tests with `python3 -m unittest discover -s Launcher/Avalonia/tests -v`. No GPU or game is required for these tests.


### Official AMDNR release components (Mochi / lmxxf / WrongGPU)

Open a selected Windows game's **Manage Extensions** screen. Under **Official AMDNR Components**, choose **Load Official Components**, select an archive, then **Download & Preview**. The Linux backend obtains component ZIPs exclusively from the official `3zwr1/AMD-NR---OptiScaler` release assets and verifies each against the release's `SHA256SUMS.txt`. Review the exact archive paths and conflicts before using **Install Previewed Component**. Byte-identical existing files are preserved. Differing regular files can only be replaced through a separately labeled **Back Up & Replace Conflicts** action; ordinary installation never overwrites existing files. Originals are backed up outside the game and restored on component removal only if the installed replacement is still unchanged. Symlinks and unsafe conflicts always block installation. Base AMDNR installation health checks may report replaced files as modified until the component is removed and originals are restored.

Launcher-managed release components are tracked separately from imported `.asi` plugins under XDG state. Removing a component first checks every recorded file digest and refuses to delete modified or missing files. Existing user/third-party components are never claimed as launcher-managed. Component archives are installed with the directory layout inside the ZIP, so preview the file paths and confirm they suit the selected game. This feature manages files only; Proton compatibility or model activation is not guaranteed. Catalog lookup is on-demand and never triggers a Steam library rescan.


### Guided Daniel neural runtime setup

The **Get Daniel 0.6.0** button in **Game → Manage Extensions** resolves
`v0.6.0-Runtime.zip` from the official upstream release
`Alpha0.3.5.5R4` (not the Linux launcher fork). It downloads and checks
the ZIP against that release's SHA-256 manifest, then previews installation.
Only the three `dlssnr_amd_pass*.dll` files, the
`dlssnr_on_amd_weights.bin` model, and optional attribution file are allowed.
These are installed **beside the selected game executable/OptiScaler.dll**;
the ZIP's own proxy, setup, or unrelated files are not installed.
Installation remains an explicit second click, and existing differing files
require the separate opt-in backup-and-replace flow. This is a separate
runtime choice from Mochi: Daniel does not fix a Mochi detection failure.

The runtime diagnostic screen distinguishes files copied successfully from
a runtime detected by AMDNR. `MochizukiNrRuntime.dll` being present does not
prove that the current OptiScaler binary recognizes or initializes Mochi;
in-game detection and Proton compatibility require independent testing.

### Preparing Mochi's local neural model under Linux

Official Mochi component archives include the runtime, shaders and ACO records
but **not** NVIDIA's neural model. In **Game → Manage Extensions**, use
**Prepare Mochi Model (Local NVIDIA DLL)** and select your own
`nvngx_dlssnr.dll` version **310.9.16** or **310.8.0**, or a ZIP containing
that DLL. The bundled MIT-licensed `model-tools` scripts originate from
`Overclockers/DLSSNR-AMD` (see `model-tools/LICENSE`).

Model preparation reads the DLL locally without loading it, checks the
source SHA-256 against the supported versions, verifies every extracted model
weight against the tool's known checksum lists, and then installs
`dlssnr-amd/dlssnr.bin` (and `dlssnr-small.bin` for 310.9.16).
The launcher does **not** distribute NVIDIA DLLs or extracted model weights.
Existing model files are never replaced automatically. Extraction needs
`bash`, `python3` and adequate scratch disk space. Restart your game after
preparing the model. In-game Mochi availability still depends on GPU,
graphics API, the installed AMDNR build and Proton behavior.


### Opt-in community download for Mochi model preparation

The Linux launcher offers **Use Unofficial Mirror & Prepare Mochi** as an
optional alternative to choosing a local NVIDIA DLL. It currently resolves
the separate `dlssnr-310.9.16-nvidia` GitHub release from `RankFTW/rhi-repo`, explicitly identified by its publisher as the **original NVIDIA-signed** binary. The unqualified `dlssnr-310.9.16` release contains a modified DLL that does not match the extractor’s supported source hash.
**This is an unofficial third-party mirror.** Neither NVIDIA nor AMDNR
operates it, and redistribution authorization has not been independently
established. The UI makes this distinction explicit; the user must choose
the community-source action to start a download. This does not ship an
NVIDIA binary within the Linux launcher or the project repository.

Before the model extractor runs, the launcher pins and verifies the archive
SHA-256 (`5277355f0578d36f2a25413d8c7ff4c6f9966cea5bad714305f23b20173e09f6`)
and the internal DLL SHA-256
(`2bc19bc09a7b89dd44f73e2ac0108fcc586e2154bdd0830f242f4f040e28789f`).
It also checks the fixed release asset's GitHub digest, expected byte length,
archive format and extracted member count/size. The source DLL is not loaded
or executed, only inspected by the bundled locally verified model extractor.
Both downloaded ZIP and DLL are deleted on completion or failure. A source
change or hash mismatch **fails closed**; users can still choose their own
supported local DLL/ZIP without using the community mirror. No direct
real-world model extraction and in-game initialization has been confirmed
by the Linux launcher CI tests.

### Browse and switch official Daniel runtime versions

In **Game → Manage Extensions → Browse Daniel Versions**, the Linux launcher
lists distinct versioned `vX.Y.Z-Runtime.zip` assets found in the complete
official `3zwr1/AMD-NR---OptiScaler` GitHub release history, newest first.
For example, the upstream releases contain Daniel **0.8.0**, **0.6.0**,
**0.5.1**, **0.5.0**, **0.4.x**, and **0.3.x** runtime archives.
The application does not invent a Daniel 0.9.0 release if no official ZIP
exists. Select a version and choose **Download & Preview**; installed
version selection is always explicit. SHA-256 verification uses the upstream
release manifest where available and a GitHub-published SHA-256 asset digest
where the historical release has no checksum manifest.

The launcher **does not stack multiple Daniel versions** in one game.
Use the existing **Remove Component** action to restore original files and
remove the current managed Daniel runtime *before* installing another version.
Removal rejects third-party modifications and missing backups; a failed
switch cannot silently overwrite a previously managed runtime. Installed
legacy versions may not be compatible with the newest AMDNR in-game binary.
Unversioned `Runtime.zip` and `Daniel-*-Manual-*.zip` are not treated as
dedicated runtime packages, since their version/layout semantics differ.

### Dedicated Daniel Neural Runtimes panel

**Game → Manage Extensions** now shows a separate **Daniel Neural Runtimes**
panel below the official Mochi/lmxxf/WrongGPU component manager. Daniel has
its own version picker, upstream release discovery, checked ZIP preview,
explicit install/backed-up replacement controls, and a dedicated installed
runtime list with managed removal.

**Daniel 0.8.0 is a NeuralHub host, not a 0.6.0-style pass-DLL runtime.**
Its official v0.8.0 ZIP does not contain the four required legacy filenames;
the older installer therefore reported a misleading "Empty component
archive". The interface now explains that 0.8.0 requires a separate
NeuralHub-specific installer and does not permit the legacy installation
path to overwrite game files. Earlier supported pass-DLL versions remain
available under the Daniel section; compatibility under Proton is not
guaranteed. The general component selector excludes Daniel packages.

### Version-driven Daniel setup (Linux)

The **Daniel Neural Runtimes** version list now loads automatically on opening
Extensions. **Set Up Selected Daniel** determines the installation procedure
from the chosen official package rather than having a hard-coded 0.6.0 button.
For supported pass-DLL archives it downloads, verifies the published SHA-256,
previews file differences and installs immediately when destinations are safe.
If a user-owned file differs, it offers the existing explicit backup-and-replace
step; it never silently overwrites or removes a different installed runtime.
The separate "Install Daniel" and "Auto Set Up Daniel 0.6.0" buttons are removed.

The 0.8.0 NeuralHub path is *not* falsely reported as installed: it requires
Windows AMD GPU services not currently provided by Proton's bridge. Its
upstream package is not compatible with the legacy pass-DLL installer.
Complete end-to-end 0.8.0 support therefore requires a genuinely working
Linux HIP/D3D12 bridge and real GPU validation, not just copying ZIP files.
The launcher reports this blocker for the selected version without changing
the game's files. Runtime availability is distinct from file installation.


### Standalone Wine HIP smoke test (no game installation)

After successful launcher-managed `--bridge-experimental-hip7` preparation,
use the optional test below to verify **Windows PE -> Wine Unix-call -> Linux
HIP -> GPU**. It compiles a tiny Windows executable with `winegcc` and runs it
in a new disposable Wine prefix; it never edits games, Steam settings or an
existing Proton prefix. Use a Wine 11 host when available, since the bridge's
Unix-call interface has not been validated with older Wine. Wine/ROCm failures
are reported instead of declaring the compatibility work complete.

```bash
python3 Launcher/Avalonia/tools/hip7_wine_smoke.py \
  --package "$HOME/.cache/amdnr-linux/community-bridge/0.3.7/package-amdnr-0.3.5.8.29-lmxxf-experimental-hip7"
```

To test the **actual Proton-Wineland runner** without touching existing Steam
compatdata, pass its script path:

```bash
python3 Launcher/Avalonia/tools/hip7_wine_smoke.py \\
  --package "$HOME/.cache/amdnr-linux/community-bridge/0.3.7/package-amdnr-0.3.5.8.29-lmxxf-experimental-hip7" \\
  --proton "$HOME/.steam/root/compatibilitytools.d/Proton-Wineland Latest/proton"
```

The Proton mode invokes `proton run` with private
`STEAM_COMPAT_DATA_PATH`, `WINEPREFIX`, home and cache directories, and
`SteamAppId=0`. It keeps the HIP DLL beside the test PE and appends the
private ROCm library directory. Because Proton can suppress guest stdout,
the test executable writes `hip7-smoke-pass.txt` beside itself **only after**
successful GPU memory round-trip verification. The Python harness requires
this marker plus exit code zero to report `passed: true`, so a zero exit
code or PE/ROCm library load alone cannot produce a false pass. The specific Proton runner may need Steam
runtime facilities unavailable outside Steam; failure does not invalidate
the already passed system Wine 11 test. Do not select an existing game prefix.

To isolate the **D3D12 shared-buffer export** stage under Proton-Wineland,
run the new opt-in diagnostic in a disposable prefix:

```bash
python3 Launcher/Avalonia/tools/proton_d3d12_hip_probe.py \\
  --proton "$HOME/.steam/root/compatibilitytools.d/Proton-Wineland Latest/proton"
```

This first mode compiles a minimal Windows D3D12 PE, creates a 64 KiB
committed shared buffer and calls `ID3D12Device::CreateSharedHandle`.
The final JSON `stage` identifies where it fails even if the Proton
runner redirects Windows stdout. When sharing the committed resource
returns no usable handle, the test independently tries a shared D3D12
heap (no HIP import) and returns its HRESULT and handle alongside the
resource result in `shared_handle_details`. This distinguishes an
all-sharing failure from a committed-resource-specific limitation. A
usable heap handle does **not** make the resource test pass or enable
the optional resource import path automatically. The C probe requires Wine's D3D12
headers (`d3d12.h`) for `winegcc` and can fail to compile on hosts
without those headers. That is a tooling failure, not proof of a GPU
interop failure.

**Diagnostic comparison with the already prepared AMDNR v0.3.7 private
vkd3d-proton pair:** if Proton-Wineland's system D3D12
`CreateSharedHandle` returns a null handle or `E_NOTIMPL`, first try
the *same* command with `--package` pointing to the verified
experimental-HIP7 package. This temporarily copies that package's
`d3d12.dll` and `d3d12core.dll` **beside the disposable test PE** and
selects native DLL loading through `WINEDLLOVERRIDES`. It does not
replace Proton's DLLs or write to any real game directory.
The JSON `private_vkd3d_requested` and `private_vkd3d_load_log`
fields identify the selected path and report Wine's actual DLL
loading. A passing test requires a non-null shared-resource handle;
a shared-heap handle alone does not count. This is a comparison of
two vkd3d builds, *not* an actual HIP import, and it does not
authorize installing the private pair into a real game.

**Experimental follow-up only after shared-handle success:** append
`--package <verified-experimental-HIP7-package> --import-hip` to check
`hipImportExternalMemory`, `hipExternalMemoryGetMappedBuffer` and a
HIP GPU-to-host readback on the imported buffer.

After that stage succeeds on hardware, append **`--d3d12-readback`**
*in addition to* `--import-hip`. This extra opt-in stage performs a
D3D12 COPY-queue transfer from the HIP-written shared GPU buffer to a
separate D3D12 readback allocation, waits on a D3D12 fence (10-second
in-guest bound), maps the readback and checks the same 16 bytes.
It reports `d3d12_readback_requested` and
`D3D12 readback of HIP imported memory passed: 0` on success.
After the HIP→D3D12 readback succeeds, an additional opt-in
`--bidirectional` stage (requires **both** `--import-hip` and
`--d3d12-readback`) writes a distinct 16-byte `0xa5` pattern into
a D3D12 UPLOAD resource, copies it into the same shared GPU buffer
on a D3D12 COPY queue, waits for completion on a D3D12 fence, then
reads the imported GPU buffer through HIP and checks all 16 bytes.
The final marker is `Bidirectional D3D12 HIP shared buffer passed: 0`.
This establishes a sequential D3D12→HIP **buffer** data path, not
general concurrent access/ownership rules, timeline external semaphores
or NeuralHub texture/kernel rendering. The reverse-direction mode is
off by default and creates no permanent Proton/game changes.

The older `--import-hip`-only test remains unchanged. This test
does **not** establish correct cross-API ownership transfer, external
GPU semaphore synchronization, textured resources or NeuralHub
rendering. An explicit `--d3d12-readback` without `--import-hip` is
refused before compilation. This uses the private
ROCm library and paired Wine Unix-call bridge, but **does not** verify
a D3D12 readback of data written by HIP, nor NeuralHub rendering. GPU
imports are higher risk than a read-only extension probe, so the import
stage is never run by default. Both modes use disposable Proton prefixes
and do not modify any existing game files or Steam settings. These
preflight diagnostics do **not** automatically install a vkd3d patch.

To diagnose whether the **selected Proton runner exposes Vulkan's
external-memory-FD device extension to Windows applications**, run the
independent, disposable guest-Vulkan probe:

```bash
python3 Launcher/Avalonia/tools/proton_vulkan_fd_probe.py \\
  --proton "$HOME/.steam/root/compatibilitytools.d/Proton-Wineland Latest/proton"
```

It compiles a minimal Windows Vulkan 1.0 PE, enumerates Vulkan physical
devices **through Proton**, and checks for `VK_KHR_external_memory_fd`.
Unlike inspecting Linux `vulkaninfo` or string-matching Proton DLLs,
this checks what the actual Windows guest is allowed to see. The JSON
field `vulkan_fd_exposed_to_guest` reports true/false. A reported
`hidden:` status is a valid negative result, not a harness failure.
This makes no changes to Proton, games, or existing prefixes.

**Scope:** Extension visibility is necessary for one known D3D12→HIP
interop design, but it does not demonstrate a working D3D12 shared
resource, a Linux file descriptor, or NeuralHub rendering. An absent
extension may require a version-pinned Wine/winevulkan patch; the
launcher must not modify the installed Proton binary without verifying
the exact version and maintaining rollback. A third-party research
implementation has experimental opt-in patches for Wine and
vkd3d-proton, but they have not been verified against Proton-Wineland
Latest or an RX 6900 XT; no such patches are installed by this probe.

For the **additional HIP7 export test**, append `--extended` to the same
Proton-Wineland smoke command. This opt-in path checks
`hipMemset2DAsync`, `hipMemsetD16Async` (with synchronized CPU readback),
and creates/destroys a pitched 2D texture object through
`hipCreateTextureObject` and `hipDestroyTextureObject`. It also exercises
the already-tested `hipMallocPitch`, `hipMemcpy2D` and `hipMemset2D`.
HIP descriptor layouts are fixed x86-64 ABI definitions based on AMD's
ROCm HIP 7 headers; structural compile checks catch mismatched sizes.
The JSON `extended_status` field identifies the last extended GPU stage
(e.g. `hipCreateTextureObject: 98`). A GPU verification marker is written
only after every extended stage succeeds. Existing basic mode remains
unchanged. This is a texture **object lifecycle** test, not a texture fetch
kernel or AMD D3D12 interop test. A failed stage means further investigation
is required, not permission to install NeuralHub 0.8/0.9.

The test confirms the C ABI for `hipInit`, `hipGetDeviceCount`,
`hipSetDevice`, `hipMallocPitch`, `hipMemset2D`, `hipMemcpy2D`
and `hipFree`, including a 32-byte GPU-to-host round-trip.
The tool copies the verified Windows HIP DLL beside its disposable test
executable so Windows DLL search can find it, and points `WINEDLLPATH` to
the paired Unix library by setting `WINEDLLPATH` to its **parent directory**
(`amdnr-linux`), since Wine adds `x86_64-unix` during resolution.
Because the PE has Wine's builtin marker,
the test requests builtin-first loading for the Unix-call interface.
If Wine cannot load the DLL, it reports the Windows loader error and
filtered `+module,+loaddll` diagnostics as `relevant_wine_log` so
the first failure is not lost among prefix setup messages. If it fails,
send the printed JSON output for diagnosis. Passing does not establish texture descriptor ABI,
NeuralHub 0.8/0.9 runtime loading, AMD-specific D3D12 interop, or in-game
neural rendering. Do not inject experimental DLLs into online multiplayer
or anti-cheat games.
