# NeuralHub game integration on Linux

Use the Avalonia game setup page. Select a host and an exact Daniel release, then approve **Set up NeuralHub**. You can run **Prepare Only** first; this acquires the exact assets, verifies local inputs, and builds the compatibility files without changing the game or its Proton prefix. Close the game before setup, repair or uninstall. On a new Steam installation, run the unmodified game once to initialize its prefix.

Daniel versions through 0.6.0 use legacy pass DLLs. Releases above 0.6.0 use NeuralHub, even when the selected release has no compatible Host Link assets. The launcher reports that failure without selecting another runtime. `latest` selects the newest Daniel release in the refreshed catalog. lmxxf and the existing Mochizuki release/component workflows remain separate.

## Requirements and ownership

- Use a native Linux launcher or the AppImage with access to system ROCm and the local toolchain. Flatpak includes the preparation scripts, but the sandbox may not expose the host tools or ROCm. Use the native build if they are unavailable in Flatpak.
- Preparation uses the Steam game's configured Proton or a runner you select. It reads the selected Proton Cabinet's exports and ordinals, generates a local forwarding proxy, checks the D3D12 ABI, native ROCm HIP7, required x64 PE exports, and the paired Unix bridge. Cabinet hashes are derived from that Proton's original binary. You need a C compiler, x86-64 MinGW, Wine build tools and headers, `objdump`, `ldd`, and `patchelf` on the host. The launcher reports missing dependencies rather than installing system packages.
- The launcher searches installed games for a checksum-matching D3D compiler and a user-owned NVIDIA NR source with HT and CC support (310.9.16.0 or newer for the reviewed profile). It can reuse a verified Daniel import. For a compatible owned DLL it can prepare the reviewed Host Link data layout without representing that as a successful vendor import. You can select your own DLL. The repository carries no vendor DLL or imported model.
- Official Daniel setup can run in a separate Proton prefix. Wine provides compatibility, not a security sandbox. The setup may open the genuine manager to initialize runtime files. A prep receipt describes acquired and verified assets; it says nothing about frames.
- The launcher keeps the same `amdnr-linux/run.sh` path for the managed Linux runtimes. NeuralHub's wrapper verifies the game-local PE/Unix pair, native dependencies, selected Proton, and scoped Cabinet files before passing Steam's arguments through. It does not run the legacy wrapper or edit Steam settings. An existing override for a managed DLL that conflicts with the selected runtime produces an error; unrelated overrides and wrappers stay intact.

The runtime-switch journal and the NeuralHub lifecycle receipts record game/prefix ownership and recovery state. Keep them until the launcher finishes recovery. Repair or uninstall retains edited managed config in a recovery directory. The lifecycle borrows existing Cabinet files if all three match the selected compatibility bundle. Otherwise it backs up existing Cabinet DLLs and aliases, replaces them automatically, and restores the original file or symlink state on managed removal. It never uses an already-patched prefix proxy as the input for generating a new proxy. Use a clean prefix for final acceptance testing; preserve saves before recreating any Proton prefix. Don't delete ownership journals to work around a conflict.

## Subnautica 2 hardware test

1. Close Subnautica 2. In the launcher, remove the existing managed runtime. For the **clean-room** run, use a Steam-initialized prefix without the previous manual HIP/Cabinet changes. Move the old AMDNR caches out of discovery after preserving model source ownership and saves. Leave game-owned source DLLs in place. Do not copy DLLs from the old lab into the test prefix.
2. In the launcher, select the Shipping executable in `Subnautica2/Binaries/Win64`, AMDNR `0.3.5.8.30`, Daniel `0.9.0`, and your add-ons. Approve setup. Check that the installed runtime reports those versions and the `version.dll` game proxy. Record any reported dependency or asset failure, rather than launching a partial install.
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
