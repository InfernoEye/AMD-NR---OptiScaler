# NeuralHub game integration on Linux

Use the Avalonia game setup page with the ordinary AMDNR installation in place. Select a host and an exact Daniel release, then follow the three actions in order. Close the game before each step. On a new Steam installation, run the unmodified game once to initialize its prefix.

1. **Install NeuralHub & Dependencies** installs the official selected manager in a stable private Proton workspace and prepares the complete compatibility bundle. The actual game and its prefix are not changed.
2. **Launch NeuralHub Manager** starts the genuine manager with the local HIP7 and Cabinet/LZMS compatibility environment. The launcher prepares a private import folder and maps it as S: in the manager prefix, reusing verified local NR source cache or previous prepared payload bytes, then searching installed games if necessary. Click Import nvngx_dlssnr.dll, open This PC > C: > AMDNR-Import, and select `nvngx_dlssnr.dll` (`C:\AMDNR-Import\nvngx_dlssnr.dll`). If no verified local source is available, import your own DLL manually. No proprietary model is downloaded or distributed by this step. Add the provided staging executable as a game and install its mod loader there. Open This PC > C: > AMDNR-Game and select the displayed executable; do not select the live game or browse the Linux root. The optional S: and G: aliases remain available. The staging executable is a copy of the selected real executable, not a symlink.
3. **Complete AMDNR Integration** verifies the manager-generated game proxy and official model index before assembling the selected AMDNR Host Link payload. It uses the managed switch/install transaction to deploy AMDNR, the imported model, HIP7, Cabinet and remaining dependencies into the real game. The manager remains available if you close it without finishing. Reopen it and finish the deployment rather than rebuilding the compatibility bundle.

Dependency preparation and live integration now query the actual staged native HIP runtime and driver, initialize HIP, and enumerate visible GPUs in a separate process. The raw version values are reported without spoofing. This is not a Windows bridge or rendering test. A closed manager session must have a verified staging loader and genuine model index before the integration button is enabled.

The optional **Test HIP Bridge & GPU** action uses the exact verified compatibility bundle with the selected Proton in a disposable prefix. It queries Windows HIP versions and dispatches a real GPU kernel, checking readback; it requires hipcc and winegcc and does not prove game rendering. The launcher reports the last test separately from native HIP preparation and live installation. The setup panel exposes the backend identity and rejects an incompatible backend protocol. Each bridge mutation writes a private, timestamped operation log under the bridge cache's operation-logs directory; the path is shown in feedback and logs survive game/prefix replacement.

The optional native HIP7 library selector applies in step 1. The source path and hashes of native ROCm/LZMS inputs are checked before reuse; if they change, step 1 retires the old private compatibility bundle and rebuilds it. Runtime switches can prepare a missing legacy rollback package before removing anything from the game.

Production activation receipts include the private host/model manifest so Steam launch verifies its immutable files too; user configuration edits remain allowed and disabled NR settings are reported separately.
`launch.py` rewrites only `OptiScaler.ini` `[Libraries]` entries that point through `S:` to this game's managed NeuralHub host or data to the equivalent `Z:` paths before Steam starts the game. It leaves other settings and custom paths alone.

The staging executable is revalidated against the live executable before manager launch and integration. If the game changes, repeat step 1 to refresh staging while retaining the manager and verified dependencies. A corrupt assembled payload can be rebuilt from the verified vendor deployment. During NeuralHub installation and runtime switches, intact managed add-on replacements are retained when their recorded original hash matches the target payload; unsafe or modified overlaps remain blocked and can be removed with Apply Changes. A completed installation verifies the full live payload; changed user configuration is reported separately from missing or damaged runtime files.

The staging layout and vendor manager acceptance must be validated with a genuine manager session. If the manager refuses the staging target or uses an unexpected payload layout, keep the workspace and report the exact error; do not install over a managed live game to bypass it. A manager exit alone is not proof of a model import or game deployment.

Daniel versions through 0.6.0 use legacy pass DLLs. Releases above 0.6.0 use NeuralHub, even when the selected release has no compatible Host Link assets. The launcher reports that failure without selecting another runtime. `latest` selects the newest Daniel release in the refreshed catalog. lmxxf and the existing Mochizuki release/component workflows remain separate.

## Requirements and ownership

- Use a native Linux launcher or the AppImage with access to system ROCm and the local toolchain. Flatpak includes the preparation scripts, but the sandbox may not expose the host tools or ROCm. Use the native build if they are unavailable in Flatpak.
- Preparation uses the Steam game's configured Proton or a runner you select. It reads the selected Proton Cabinet's exports and ordinals, generates a local forwarding proxy, checks the D3D12 ABI, native ROCm HIP7, required x64 PE exports, and the paired Unix bridge. Cabinet hashes are derived from that Proton's original binary. You need a C compiler, x86-64 MinGW, Wine build tools and headers, `objdump`, `ldd`, and `patchelf` on the host. The launcher reports missing dependencies rather than installing system packages.
- The launcher searches installed games for a checksum-matching D3D compiler. Import a user-owned NVIDIA NR source with HT and CC support (310.9.16.0 or newer for the reviewed profile) in the genuine manager. The integration copies and verifies the actual official NR model index rather than generating one. The repository carries no vendor DLL or imported model.
- Official Daniel setup runs in a separate Proton prefix. Wine provides compatibility, not a security sandbox. A provisioning receipt is persistent and game-specific. The complete payload receipt records the vendor-deployed hook and verified model; it says nothing about frames.
- The launcher keeps the same `amdnr-linux/run.sh` path for the managed Linux runtimes. NeuralHub's wrapper verifies the game-local PE/Unix pair, native dependencies, selected Proton, and scoped Cabinet files before passing Steam's arguments through. It does not run the legacy wrapper or edit Steam settings. An existing override for a managed DLL that conflicts with the selected runtime produces an error; unrelated overrides and wrappers stay intact.

The runtime-switch journal and the NeuralHub lifecycle receipts record game/prefix ownership and recovery state. Keep them until the launcher finishes recovery. Repair or uninstall retains edited managed config in a recovery directory. The lifecycle borrows existing Cabinet files if all three match the selected compatibility bundle. Otherwise it backs up existing Cabinet DLLs and aliases, replaces them automatically, and restores the original file or symlink state on managed removal. It never uses an already-patched prefix proxy as the input for generating a new proxy. Use a clean prefix for final acceptance testing; preserve saves before recreating any Proton prefix. Don't delete ownership journals to work around a conflict.
During an explicitly approved runtime switch or interrupted-switch recovery,
externally replaced managed game files are retained in transaction recovery
storage before managed payload files are restored or removed. Unrelated game
files remain untouched.


## Subnautica 2 hardware test

1. Close Subnautica 2. In the launcher, remove the existing managed runtime. For the **clean-room** run, use a Steam-initialized prefix without the previous manual HIP/Cabinet changes. Move the old AMDNR caches out of discovery after preserving model source ownership and saves. Leave game-owned source DLLs in place. Do not copy DLLs from the old lab into the test prefix.
2. In the launcher, select the Shipping executable in `Subnautica2/Binaries/Win64`, AMDNR `0.3.5.8.30`, Daniel `0.9.0`, and your add-ons. Follow all three NeuralHub provisioning actions above. Check that the installed runtime reports those versions and the `version.dll` game proxy. Record any reported dependency or asset failure, rather than launching a partial install.
3. Keep the Steam launch command for AppID `1962700` unchanged:

   ```bash
   VKD3D_DISABLE_EXTENSIONS=VK_EXT_mesh_shader,VK_NV_raw_access_chains gamemoderun "/mnt/Games/SteamLibrary/steamapps/common/Subnautica2/Subnautica2/Binaries/Win64/amdnr-linux/run.sh" %command%
   ```

4. Launch from Steam. The latest `amdnr-linux/launch.log` startup line should show a verified NeuralHub HIP7 pair and scoped Cabinet activation. Locate the new game process and check only the relevant values from `/proc/<game-pid>/environ` and `/proc/<game-pid>/maps`; the environment can include secrets. Expect the dedicated `amdnr-linux/hip` and `amdnr-linux/cabinet` paths, the game-local HIP PE and Unix bridge, and the selected native `libamdhip64.so.7`. The old `amdnr-linux/x86_64-*` bridge must not appear. Check that the Cabinet/LZMS DLLs load, not just that the files exist.
5. Inspect the extended PE exports if the host reports HIP unavailable. For example, from `Win64`:

   ```bash
   objdump -p amdhip64_7.dll | awk '/hipModuleOccupancyMaxActiveBlocksPerMultiprocessor|hipMemset2DAsync|hipMemsetD16Async|hipCreateTextureObject|hipDestroyTextureObject/'
   ```

   Expect all five names. Check the `OptiScaler.log` and `AMDNR-NeuralHub-090/dlssnr_on_amd.log` lines **after this process's startup marker**. Confirm Daniel 0.9.0, model initialization, NR state transitions, nonzero recorded frames, and increasing HIP GPU completion counters. A host-start or hook message, the `NHUB080` label, and counters from an earlier process do not establish success. Record watchdog aborts with the GPU progress counts.
6. Exit through the game, confirm the process shuts down, relaunch with the same Steam command, and check a second set of nonzero frame and HIP progress counters.

Historical evidence from the manual RX 6900 XT session was 7,968 recorded and completed frames with four watchdog aborts. The next acceptance run must establish its own GPU progress; installation and automated wrapper tests are not rendering tests.
