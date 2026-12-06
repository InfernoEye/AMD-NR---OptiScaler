"""Safety checks for the separately fetched community bridge adapter (offline)."""
import io
import struct
import json
import subprocess
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import community_bridge as bridge
import bridge_discovery as discovery
import bridge_deps as deps
import bridge_migration as migration
import bridge_force_remove as force_removal
import hashlib


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        mock = patch.object(bridge, "cache_dir", return_value=self.root / "cache")
        mock.start()
        self.addCleanup(mock.stop)

    def exe(self, inner=True):
        base = self.root / "steamapps/common/TestGame"
        folder = base / "Game/Binaries/Win64" if inner else base
        folder.mkdir(parents=True, exist_ok=True)
        executable = folder / ("TestGame-Win64-Test.exe" if inner else "TestGame.exe")
        executable.write_bytes(b"fake")
        return executable

    def tar(self, entries):
        path = self.root / "source.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for name, payload in entries:
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
        return path

    def fake_compiler(self, folder, x64=True):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "d3dcompiler_47.dll"
        fake = bytearray(70000)
        fake[:2] = b"MZ"
        struct.pack_into("<I", fake, 0x3c, 128)
        fake[128:132] = b"PE" + bytes([0, 0])
        struct.pack_into("<H", fake, 132, 0x8664 if x64 else 0x14c)
        struct.pack_into("<H", fake, 148, 240)  # PE32+ optional header bytes
        struct.pack_into("<H", fake, 150, 0x2000)  # IMAGE_FILE_DLL
        struct.pack_into("<H", fake, 152, 0x20b if x64 else 0x10b)
        path.write_bytes(fake)
        return path

    def test_proton_preflight_reports_missing_capabilities_without_guessing(self):
        failed = discovery.proton_preflight(
            [], False, False, False, [], [])
        self.assertEqual(failed["status"], "blocked")
        self.assertEqual(len(failed["blockers"]), 4)
        self.assertFalse(failed["active_proton_verified"])
        self.assertFalse(failed["automatic_changes"])

        restricted = discovery.proton_preflight(
            [{"amd": True}], True, False, True, ["GE-Proton11-9"],
            [{"path": "/game/d3dcompiler_47.dll"}])
        self.assertEqual(restricted["status"], "blocked")
        self.assertIn("/dev/kfd is not readable", restricted["blockers"][0])

        possible = discovery.proton_preflight(
            [{"amd": True}], True, True, True, ["GE-Proton11-9"],
            [{"path": "/game/d3dcompiler_47.dll"}])
        self.assertEqual(possible["status"], "needs_runtime_test")
        self.assertEqual(possible["blockers"], [])
        self.assertFalse(possible["gpu_runtime_verified"])
        self.assertFalse(possible["game_rendering_verified"])
        self.assertTrue(any("active runner" in line for line in possible["warnings"]))

    def test_discovery_includes_preflight_without_file_changes(self):
        exe = self.exe()
        report = discovery.discover(exe, include_library=False)
        self.assertIn("proton_preflight", report)
        self.assertFalse(report["proton_preflight"]["automatic_changes"])
        self.assertFalse(report["proton_preflight"]["active_proton_verified"])
        self.assertFalse((self.root / "cache").exists())

    def test_compiler_discovery_prefers_selected_game_and_is_read_only(self):
        exe = self.exe()
        game = self.root / "steamapps/common/TestGame"
        compiler = self.fake_compiler(game / "Dependencies")
        result = discovery.discover(exe, include_library=False)
        self.assertEqual(len(result["compiler_candidates"]), 1)
        self.assertEqual(result["compiler_candidates"][0]["path"], str(compiler))
        self.assertEqual(result["compiler_candidates"][0]["source"], "selected_game")
        self.assertFalse(result["automatic_changes"])
        self.assertFalse((self.root / "cache").exists())

    def test_compiler_discovery_skips_proton_runtime_directories(self):
        exe = self.exe()
        common = self.root / "steamapps/common"
        self.fake_compiler(common / "Proton 9.0 (Beta)" / "files/lib64/wine/x86_64-windows")
        owned = self.fake_compiler(common / "OtherGame" / "bin")
        found = discovery.find_compilers(exe, include_library=True)
        self.assertIn(str(owned), [entry["path"] for entry in found])
        self.assertFalse(any("Proton 9.0" in entry["path"] for entry in found))

    def test_compiler_discovery_rejects_wine_builtin_placeholder(self):
        compiler = self.fake_compiler(self.root / "Game")
        content = bytearray(compiler.read_bytes())
        content[260:276] = b"Wine builtin DLL"
        compiler.write_bytes(content)
        self.assertFalse(discovery.compiler_is_candidate(compiler))

    def test_compiler_discovery_rejects_non_native_and_symlink(self):
        exe = self.exe()
        game = self.root / "steamapps/common/TestGame"
        invalid = self.fake_compiler(game / "Invalid", x64=False)
        good = self.fake_compiler(game / "Good")
        links = game / "Links"
        links.mkdir()
        (links / "d3dcompiler_47.dll").symlink_to(good)
        self.assertFalse(discovery.compiler_is_candidate(invalid))
        self.assertFalse(discovery.compiler_is_candidate(links / "d3dcompiler_47.dll"))
        found = discovery.find_compilers(exe, include_library=False)
        self.assertEqual([x["path"] for x in found], [str(good)])

    def test_compiler_discovery_refuses_missing_executable(self):
        with self.assertRaisesRegex(ValueError, "executable"):
            discovery.discover(self.root / "fake.exe")

    def test_discovery_cli_is_headless_and_json_only(self):
        exe = self.exe()
        entrypoint = Path(__file__).resolve().parents[1] / "amdnr_launcher.py"
        completed = subprocess.run(
            [sys.executable, str(entrypoint), "--bridge-discover-json",
             "--exe", str(exe)], capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["selected_executable"], str(exe))
        self.assertNotIn("Tkinter", completed.stderr)

    def test_ubuntu_pin_reuses_distro_package_cache_without_downloading(self):
        blob = b"example pinned distro archive for unit test"
        name = "libelf1_fake_amd64.deb"
        expected = hashlib.sha256(blob).hexdigest()
        pkg = self.root / "apt-cache" / name
        pkg.parent.mkdir(parents=True)
        pkg.write_bytes(blob)
        cached = self.root / "upstream-cache"
        with patch.object(deps, "UBUNTU_PACKAGES", ((name, expected, "e/elfutils"),)):
            result = deps.reuse_or_fetch_pinned_ubuntu_packages(
                cached, self.root / "apt-cache",
                opener=lambda *args, **kwargs: self.fail("unexpected download"))
        self.assertIn("Reused verified", result[0])
        self.assertEqual((cached / name).read_bytes(), blob)

    def test_archived_mirror_fallback_preserves_upstream_hash(self):
        blob = b"pinned prerequisite package"
        name = "libelf1_fake_amd64.deb"
        expected = hashlib.sha256(blob).hexdigest()
        requested = []
        not_found = []

        class Response(io.BytesIO):
            def geturl(self):
                return "https://mirrors.edge.kernel.org/ubuntu/pool/main/e/elfutils/" + name

        def opener(url, timeout):
            requested.append(url)
            if "mirrors.edge.kernel.org" not in url:
                error = __import__("urllib").error.HTTPError(
                    url, 404, "Not Found", None, None)
                not_found.append(error)
                raise error
            return Response(blob)

        with patch.object(deps, "UBUNTU_PACKAGES", ((name, expected, "e/elfutils"),)):
            result = deps.reuse_or_fetch_pinned_ubuntu_packages(
                self.root / "mirror-verified", self.root / "missing", opener=opener)
        self.assertIn("SHA-256 verified", result[0])
        self.assertTrue(any("mirrors.edge.kernel.org" in url for url in requested))
        self.assertEqual(len(not_found), 3)
        self.assertTrue(all(error.fp.closed for error in not_found))
        self.assertEqual((self.root / "mirror-verified" / name).read_bytes(), blob)

    def test_ubuntu_pin_mirror_recovery_checks_hash(self):
        blob = b"fake exact pinned Ubuntu package"
        name = "libelf1_fake_amd64.deb"
        expected = hashlib.sha256(blob).hexdigest()
        urls = []
        class Response(io.BytesIO):
            def geturl(self):
                return "https://security.ubuntu.com/ubuntu/pool/main/e/elfutils/" + name
        def opener(url, timeout):
            urls.append(url)
            return Response(blob)
        with patch.object(deps, "UBUNTU_PACKAGES", ((name, expected, "e/elfutils"),)):
            result = deps.reuse_or_fetch_pinned_ubuntu_packages(
                self.root / "verified", self.root / "missing", opener=opener)
        self.assertIn("SHA-256 verified", result[0])
        self.assertIn("security.ubuntu.com", urls[0])
        self.assertEqual((self.root / "verified" / name).read_bytes(), blob)

    def test_ubuntu_pin_refuses_bad_archive_even_when_name_matches(self):
        name = "libelf1_fake_amd64.deb"
        cache = self.root / "verified"
        cache.mkdir()
        (cache / name).write_bytes(b"modified")
        with patch.object(deps, "UBUNTU_PACKAGES",
                          ((name, hashlib.sha256(b"original").hexdigest(), "e/elfutils"),)):
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                deps.reuse_or_fetch_pinned_ubuntu_packages(cache)

    def test_distro_dependency_prompt_is_read_only(self):
        with (patch.object(deps, "distro_info",
                           return_value={"ID": "arch", "PRETTY_NAME": "Arch Linux"}),
              patch.object(deps.ctypes.util, "find_library", return_value=None)):
            report = deps.host_library_status()
        self.assertEqual(len(report["missing_system_libraries"]), 2)
        self.assertIn("sudo pacman", report["install_command_preview"])
        self.assertFalse(report["system_packages_will_be_installed"])
        self.assertTrue(report["private_rocm_required"])

    def test_release_check_marks_newer_versions_unreviewed(self):
        releases = [
            {"tag_name": "linux-v0.4.0", "draft": False, "prerelease": False,
             "published_at": "2026-12-01T00:00:00Z",
             "assets": [{"name": "AMDNR-Linux-v0.4.0.tar.gz"}]},
            {"tag_name": "linux-v0.3.7", "draft": False, "prerelease": False,
             "assets": [{"name": "AMDNR-Linux-v0.3.7.tar.gz"}]},
            {"tag_name": "linux-v9.9.9", "draft": True,
             "assets": [{"name": "AMDNR-Linux-v9.9.9.tar.gz"}]},
            {"tag_name": "linux-v0.4.1-preview",
             "assets": [{"name": "AMDNR-Linux-v0.4.1-preview.tar.gz"}]},
            {"tag_name": "linux-v0.4.2",
             "assets": [{"name": "unrelated.zip"}]},
        ]
        class Response(io.BytesIO):
            def geturl(self):
                return "https://api.github.com/repos/hassanm0301/AMDNR-Linux/releases"
        def opener(request, timeout):
            self.assertEqual(timeout, 15)
            self.assertIn("api.github.com", request.full_url)
            return Response(json.dumps(releases).encode())
        outcome = bridge.check_releases(opener=opener)
        self.assertEqual(outcome["latest_upstream_version"], "0.4.0")
        self.assertTrue(outcome["newer_upstream_available"])
        self.assertFalse(outcome["updated_automatically"])
        self.assertEqual([x["version"] for x in outcome["releases"]], ["0.4.0", "0.3.7"])
        self.assertFalse(outcome["releases"][0]["download_allowed"])
        self.assertEqual(outcome["releases"][0]["compatibility"], "requires_review")
        self.assertTrue(outcome["releases"][1]["download_allowed"])

    def test_release_check_fails_closed_on_oversized_or_insecure_response(self):
        class Response(io.BytesIO):
            def __init__(self, data, url):
                super().__init__(data)
                self.url = url
            def geturl(self):
                return self.url
        with self.assertRaisesRegex(ValueError, "insecure"):
            bridge.check_releases(opener=lambda *_a, **_kw: Response(b"[]", "http://example.test/"))
        with self.assertRaisesRegex(ValueError, "size limit"):
            bridge.check_releases(opener=lambda *_a, **_kw: Response(
                b"x" * (256 * 1024 + 1), "https://api.github.com/releases"))


    def test_dynamic_host_discovery_persistence_and_staging(self):
        def release(host, prerelease=False):
            return {"tag_name": "Alpha" + host, "prerelease": prerelease,
                    "assets": [
                        {"name": f"AMDNR-v{host}.zip", "size": 1234,
                         "digest": "sha256:" + "a" * 64},
                        {"name": "AMDNR-lmxxf-0.4.6.2.zip", "size": 5678,
                         "digest": "sha256:" + "b" * 64}]}
        releases = [release("0.3.5.8.31"), release("0.3.5.8.100"),
                    release("0.3.5.8.101", prerelease=True)]
        bad = release("0.3.5.8.102")
        bad["assets"][0].pop("digest")
        releases.append(bad)
        with patch.dict(bridge.HOST_SPECS, clear=False):
            with patch.object(bridge.urllib.request, "urlopen",
                              return_value=io.BytesIO(json.dumps(releases).encode())):
                discovered = bridge.refresh_host_specs()
            self.assertEqual(set(discovered), {"0.3.5.8.31", "0.3.5.8.100"})
            self.assertEqual(bridge.hosts_catalog()["default"], "0.3.5.8.100")
            self.assertEqual(bridge.compatible_runtimes("0.3.5.8.31"),
                             ("lmxxf", *bridge.DANIEL_VERSIONS, *bridge.NEURALHUB_RELEASES, "latest"))
            self.assertEqual(bridge.validate_pair("0.3.5.8.31", "latest"),
                             ("0.3.5.8.31", "0.9.0"))
            for version in bridge.DANIEL_VERSIONS:
                self.assertEqual(bridge.validate_pair("0.3.5.8.100", version),
                                 ("0.3.5.8.100", version))
            for host in discovered:
                del bridge.HOST_SPECS[host]
            cache = bridge.cache_dir() / "discovered-hosts.json"
            saved = json.loads(cache.read_text())
            saved["0.3.5.8.31"]["daniel"] = []
            cache.write_text(json.dumps(saved))
            bridge.load_discovered_hosts()
            self.assertEqual(bridge.compatible_runtimes("0.3.5.8.31"),
                             ("lmxxf", *bridge.DANIEL_VERSIONS, *bridge.NEURALHUB_RELEASES, "latest"))
            self.assertEqual(bridge.HOST_SPECS["0.3.5.8.31"]["lmxxf_size"], 5678)
            self.assertEqual(bridge.hosts_catalog()["default"], "0.3.5.8.100")
            src = self.root / "source"
            (src / "linux").mkdir(parents=True)
            manager = src / "linux/manage.py"
            manager.write_text(bridge.UPSTREAM_HOST_ENTRY + "\n" +
                               bridge.UPSTREAM_LMXXF_ENTRY + "\n}\n")
            setup = src / "linux/setup.py"
            setup.write_text(bridge.UPSTREAM_DEFAULT_HOST + "\n")
            self.assertTrue(bridge.apply_current_amdnr_pin(src, "0.3.5.8.31"))
            self.assertIn('"0.3.5.8.31": runtimes.Download(', manager.read_text())
            self.assertIn('"'+ "b" * 64 + '", 5678)', manager.read_text())
            self.assertIn('RELEASE_VERSION = "0.3.5.8.31"', setup.read_text())
            self.assertFalse(bridge.apply_current_amdnr_pin(src, "0.3.5.8.31"))

    def test_version_catalog_supports_reviewed_hosts_with_host_specific_runtimes(self):
        catalog = bridge.hosts_catalog()
        versions = {item["version"]: item for item in catalog["hosts"]}
        self.assertIn("0.3.5.8.29", versions)
        self.assertIn("0.3.5.8.28", versions)
        self.assertIn("0.3.5.8R2", versions)
        self.assertIn("0.3.4.2", versions)
        self.assertIn("0.6.0", versions["0.3.5.8R2"]["runtime_choices"])
        self.assertNotIn("0.6.0", versions["0.3.4.2"]["runtime_choices"])
        self.assertIn("0.5.0", versions["0.3.4.2"]["runtime_choices"])
        with self.assertRaisesRegex(ValueError, "reviewed"):
            bridge.validate_host("99.0.0")
        with self.assertRaisesRegex(ValueError, "Unsupported neural runtime"):
            bridge.validate_pair("0.3.4.2", "0.6.0")
        with self.assertRaisesRegex(ValueError, "Unsupported neural runtime"):
            bridge.prepared_path("lmxxf", "0.3.5.8")
        self.assertNotEqual(bridge.prepared_path("0.6.0", "0.3.5.8"),
                            bridge.prepared_path("lmxxf", "0.3.5.8R2"))

    def test_old_amd_nr_host_receipt_and_source_version_are_detected(self):
        host = "0.3.5.8R2"
        pkg = bridge.prepared_path("lmxxf", host)
        bundle = pkg / "amdnr-linux"
        bundle.mkdir(parents=True)
        (bundle / "run.sh").write_text("run")
        (pkg / "d3d12.dll").write_bytes(b"stub")
        spec = bridge.HOST_SPECS[host]
        (bundle / "SOURCE.txt").write_text(
            f"Host/runtime: AMDNR {host}, upstream\n"
            f"Archive SHA-256: {spec['sha256']}\n"
            f"lmxxf archive: upstream, SHA-256 {spec['lmxxf'][1]}\n")
        (bundle / "components.json").write_text(json.dumps({"neural_runtime": "lmxxf"}))
        self.assertTrue(bridge.package_is_ready(pkg, "lmxxf", host))
        self.assertFalse(bridge.package_is_ready(pkg, "lmxxf", "0.3.5.8"))
        exe = self.exe()
        game_bundle = exe.parent / "amdnr-linux"
        game_bundle.mkdir()
        (game_bundle / "run.sh").write_text("game wrapper")
        (game_bundle / "SOURCE.txt").write_bytes((bundle / "SOURCE.txt").read_bytes())
        (game_bundle / "components.json").write_text(json.dumps({"neural_runtime": "lmxxf"}))
        report = bridge.status(exe, host=host)
        self.assertEqual(report["installed_host_version"], host)
        self.assertEqual(report["installed_runtime"], "lmxxf")
        self.assertTrue(report["prepared"])

    def test_older_hosts_reuse_verified_upstream_setup_and_can_switch_pin(self):
        src = self.root / "source"
        manager = src / "linux/manage.py"
        setup = src / "linux/setup.py"
        manager.parent.mkdir(parents=True)
        host = "0.3.5.8"
        manager.write_text(
            "RELEASES = {\n" + bridge.UPSTREAM_HOST_ENTRY + "\n" +
            f'    "{bridge.HOST_SPECS[host]["sha256"]}": "{host}",' +
            "\n}\n" + bridge.UPSTREAM_LMXXF_ENTRY + "\n}\n")
        setup.write_text(bridge.UPSTREAM_DEFAULT_HOST + "\n")
        self.assertTrue(bridge.apply_current_amdnr_pin(src, host))
        self.assertIn(f'RELEASE_VERSION = "{host}"', setup.read_text())
        self.assertNotIn(bridge.UPDATED_HOST_ENTRY, manager.read_text())
        self.assertFalse(bridge.apply_current_amdnr_pin(src, host))
        self.assertTrue(bridge.apply_current_amdnr_pin(src))
        self.assertIn(bridge.UPDATED_HOST_ENTRY, manager.read_text())
        self.assertIn(bridge.UPDATED_DEFAULT_HOST, setup.read_text())
        self.assertTrue(bridge.apply_current_amdnr_pin(src, host))
        self.assertIn(f'RELEASE_VERSION = "{host}"', setup.read_text())

    def test_version_switch_requires_verified_original_rollback_package(self):
        exe = self.exe()
        game_bundle = exe.parent / "amdnr-linux"
        game_bundle.mkdir()
        (game_bundle / "run.sh").write_text("bridge")
        current = "0.3.5.8R2"
        spec = bridge.HOST_SPECS[current]
        (game_bundle / "SOURCE.txt").write_text(
            f"Host/runtime: AMDNR {current}, upstream\nArchive SHA-256: {spec['sha256']}\n")
        (game_bundle / "components.json").write_text(json.dumps({"neural_runtime": "lmxxf"}))
        (exe.parent / bridge.OWN_RECORD).write_text(json.dumps({
            "version": 1, "launcher": {"proxy_name": "winmm.dll"}, "files": [], "installed": []
        }))
        requested = bridge.prepared_path("lmxxf", bridge.DEFAULT_HOST_VERSION)
        bundle = requested / "amdnr-linux"
        bundle.mkdir(parents=True)
        (bundle / "run.sh").write_text("run")
        (requested / "d3d12.dll").write_bytes(b"stub")
        (bundle / "SOURCE.txt").write_text(
            f"Host/runtime: AMDNR {bridge.HOST_VERSION}, upstream\n"
            f"Archive SHA-256: {bridge.HOST_SHA256}\n"
            f"lmxxf archive: upstream, SHA-256 {bridge.LMXXF_SHA256}\n")
        (bundle / "components.json").write_text(json.dumps({"neural_runtime": "lmxxf"}))
        with self.assertRaisesRegex(ValueError, "original verified staging package"):
            bridge.switch_version(exe, True, "lmxxf", bridge.DEFAULT_HOST_VERSION)


    def test_version_switch_uses_manager_and_rolls_back_after_target_failure(self):
        exe = self.exe()
        game = exe.parent
        old_host, target_host = "0.3.5.8R2", bridge.DEFAULT_HOST_VERSION
        old_spec = bridge.HOST_SPECS[old_host]
        for host in (old_host, target_host):
            bundle = bridge.prepared_path("lmxxf", host) / "amdnr-linux"
            bundle.mkdir(parents=True)
            (bundle / "run.sh").write_text("run")
            (bundle.parent / "d3d12.dll").write_bytes(b"stub")
            spec = bridge.HOST_SPECS[host]
            lines = (f"Host/runtime: AMDNR {host}, upstream\n"
                     f"Archive SHA-256: {spec['sha256']}\n")
            if spec["lmxxf"] is not None:
                lines += f"lmxxf archive: source, SHA-256 {spec['lmxxf'][1]}\n"
            (bundle / "SOURCE.txt").write_text(lines)
            (bundle / "components.json").write_text(json.dumps({"neural_runtime": "lmxxf"}))
        installed = game / "amdnr-linux"
        installed.mkdir()
        (installed / "run.sh").write_text("current")
        (installed / "SOURCE.txt").write_text(
            (bridge.prepared_path("lmxxf", old_host) / "amdnr-linux/SOURCE.txt").read_text())
        (installed / "components.json").write_text(json.dumps({"neural_runtime": "lmxxf"}))
        (game / "version.dll").write_bytes(b"host proxy")
        (installed / "proxy.json").write_text(json.dumps({"proxy": "version.dll"}))
        (game / bridge.OWN_RECORD).write_text(json.dumps({
            "version": 1, "launcher": {"proxy_name": "version.dll"},
            "files": [{"path": "version.dll", "sha256": bridge.file_hash(game / "version.dll"), "existed": False}],
            "installed": ["version.dll"]
        }))
        manager = self.root / "source/linux/manage.py"
        manager.parent.mkdir(parents=True)
        manager.write_text("# fake")
        def outcome(code):
            return subprocess.CompletedProcess(args=["manage"], returncode=code, stdout="ok", stderr="oops")
        with (patch.object(bridge, "source_path", return_value=manager.parent.parent),
              patch("launcher_maintenance._ensure_not_running"),
              patch("bridge_force_remove.preserve_changed_bridge_files",
                    return_value={"snapshot": None}) as preserved,
              patch.object(bridge.subprocess, "run",
                           side_effect=[outcome(0), outcome(0)]) as runner):
            result = bridge.switch_version(exe, True, "lmxxf", target_host)
            self.assertTrue(result["updated"])
            self.assertEqual(result["old_host_version"], old_host)
            self.assertIn("--force", runner.call_args_list[0].args[0])
            self.assertIn(str(bridge.prepared_path("lmxxf", target_host)),
                          runner.call_args_list[1].args[0])
            self.assertEqual(runner.call_args_list[1].args[0][-2:], ["--proxy", "version.dll"])
            preserved.assert_called_once()
        with (patch.object(bridge, "source_path", return_value=manager.parent.parent),
              patch("launcher_maintenance._ensure_not_running"),
              patch("bridge_force_remove.preserve_changed_bridge_files",
                    return_value={"snapshot": None}),
              patch.object(bridge.subprocess, "run",
                           side_effect=[outcome(0), outcome(1), outcome(0)]) as runner):
            with self.assertRaisesRegex(ValueError, "restored automatically"):
                bridge.switch_version(exe, True, "lmxxf", target_host)
            self.assertEqual(runner.call_count, 3)
            self.assertIn(str(bridge.prepared_path("lmxxf", old_host)),
                          runner.call_args_list[2].args[0])
            self.assertEqual(runner.call_args_list[2].args[0][-2:], ["--proxy", "version.dll"])

    def test_installed_proxy_requires_matching_config_and_owned_path(self):
        exe = self.exe()
        game = exe.parent
        bundle = game / "amdnr-linux"
        bundle.mkdir()
        (game / "version.dll").write_bytes(b"proxy")
        (bundle / "proxy.json").write_text(json.dumps({"proxy": "version.dll"}))
        record = {"version": 1, "launcher": {"proxy_name": "version.dll"},
                  "installed": ["version.dll"]}
        (game / bridge.OWN_RECORD).write_text(json.dumps(record))
        self.assertEqual(bridge.installed_proxy(exe), "version.dll")
        (bundle / "proxy.json").write_text(json.dumps({"proxy": "winmm.dll"}))
        self.assertIsNone(bridge.installed_proxy(exe))
        (bundle / "proxy.json").write_text(json.dumps({"proxy": "version.dll"}))
        record["installed"] = []
        (game / bridge.OWN_RECORD).write_text(json.dumps(record))
        self.assertIsNone(bridge.installed_proxy(exe))


    def test_host_catalog_cli_exposes_reviewed_choices_without_download(self):
        entrypoint = Path(__file__).resolve().parents[1] / "amdnr_launcher.py"
        completed = subprocess.run(
            [sys.executable, str(entrypoint), "--bridge-hosts-json"],
            capture_output=True, text=True, timeout=15)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["default"], "0.3.5.8.30")
        self.assertIn("0.3.5.8.28", [x["version"] for x in payload["hosts"]])
        self.assertFalse((self.root / "cache").exists())

    def test_release_status_never_fetches_updates_implicitly(self):
        with patch.object(bridge.urllib.request, "urlopen",
                          side_effect=AssertionError("unexpected network")):
            result = bridge.status()
        self.assertEqual(result["release_approval"], "reviewed_sha256_pin")
        self.assertFalse(result["updates_checked_online"])

    def test_reviewed_libelf_patch_is_exact_and_idempotent(self):
        src = self.root / "source"
        script = src / "linux/fetch-rocm.py"
        script.parent.mkdir(parents=True)
        script.write_text(
            "PACKAGES = [(UBUNTU + \"" + bridge.UPSTREAM_LIBELF_PIN + ")]\\n"
        )
        self.assertTrue(bridge.apply_reviewed_libelf_pin(src))
        revised = script.read_text()
        self.assertIn(bridge.REVIEWED_LIBELF_PIN, revised)
        self.assertNotIn(bridge.UPSTREAM_LIBELF_PIN, revised)
        self.assertFalse(bridge.apply_reviewed_libelf_pin(src))
        self.assertEqual(script.read_text(), revised)

    def test_reviewed_libelf_patch_rejects_unknown_script(self):
        src = self.root / "source"
        script = src / "linux/fetch-rocm.py"
        script.parent.mkdir(parents=True)
        script.write_text("PACKAGES = []\\n")
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            bridge.apply_reviewed_libelf_pin(src)
        self.assertEqual(script.read_text(), "PACKAGES = []\\n")

    def test_reviewed_dependency_pin_matches_source_patch(self):
        from bridge_deps import UBUNTU_PACKAGES
        package_name, digest, suffix = UBUNTU_PACKAGES[0]
        self.assertIn(package_name, bridge.REVIEWED_LIBELF_PIN)
        self.assertIn(digest, bridge.REVIEWED_LIBELF_PIN)
        self.assertEqual(suffix, "e/elfutils")

    def test_current_amdnr_pin_updates_exact_private_upstream_source(self):
        src = self.root / "source"
        manager = src / "linux/manage.py"
        setup = src / "linux/setup.py"
        manager.parent.mkdir(parents=True)
        manager.write_text(
            "RELEASES = {\\n" + bridge.UPSTREAM_HOST_ENTRY +
            "\\n}\\n" + bridge.UPSTREAM_LMXXF_ENTRY + "\\n}\\n"
        )
        setup.write_text(bridge.UPSTREAM_DEFAULT_HOST + "\\n")
        self.assertTrue(bridge.apply_current_amdnr_pin(src))
        modified_manager = manager.read_text()
        modified_setup = setup.read_text()
        self.assertIn(bridge.UPSTREAM_HOST_ENTRY, modified_manager)
        self.assertIn(bridge.UPDATED_HOST_ENTRY, modified_manager)
        self.assertIn(bridge.UPDATED_LMXXF_ENTRY, modified_manager)
        self.assertIn(bridge.UPDATED_DEFAULT_HOST, modified_setup)
        self.assertNotIn(bridge.UPSTREAM_DEFAULT_HOST, modified_setup)
        self.assertFalse(bridge.apply_current_amdnr_pin(src))
        self.assertEqual(manager.read_text(), modified_manager)
        self.assertEqual(setup.read_text(), modified_setup)

    def test_current_amdnr_pin_rejects_unexpected_layout(self):
        src = self.root / "source"
        manager = src / "linux/manage.py"
        setup = src / "linux/setup.py"
        manager.parent.mkdir(parents=True)
        manager.write_text("RELEASES = {}\\n")
        setup.write_text(bridge.UPSTREAM_DEFAULT_HOST + "\\n")
        with self.assertRaisesRegex(ValueError, "Unexpected upstream"):
            bridge.apply_current_amdnr_pin(src)
        self.assertEqual(manager.read_text(), "RELEASES = {}\\n")
        self.assertEqual(setup.read_text(), bridge.UPSTREAM_DEFAULT_HOST + "\\n")

    def test_current_amdnr_prepared_package_must_match_source_receipt(self):
        package = bridge.prepared_path()
        (package / "amdnr-linux").mkdir(parents=True)
        (package / "amdnr-linux/run.sh").write_text("run")
        (package / "d3d12.dll").write_bytes(b"stub")
        marker = package / "amdnr-linux/SOURCE.txt"
        marker.write_text(
            f"Host/runtime: AMDNR {bridge.HOST_VERSION}, upstream\\n"
            f"Archive SHA-256: {bridge.HOST_SHA256}\\n"
            f"lmxxf archive: upstream, SHA-256 {bridge.LMXXF_SHA256}\\n"
        )
        components = package / "amdnr-linux/components.json"
        components.write_text(json.dumps({"neural_runtime": "lmxxf"}))
        self.assertTrue(bridge.package_is_ready(package))
        components.write_text(json.dumps({"neural_runtime": "daniel"}))
        self.assertFalse(bridge.package_is_ready(package))
        components.write_text(json.dumps({"neural_runtime": "lmxxf"}))
        marker.write_text("legacy build")
        self.assertFalse(bridge.package_is_ready(package))

    def test_experimental_hip7_cache_is_separate_from_standard_package(self):
        host = bridge.DEFAULT_HOST_VERSION
        standard = bridge.prepared_path("lmxxf", host)
        experimental = bridge.prepared_path("lmxxf", host, experimental_hip7=True)
        self.assertNotEqual(standard, experimental)
        self.assertEqual(experimental.name, standard.name + "-experimental-hip7")
        standard.mkdir(parents=True)
        (standard / "sentinel").write_text("keep")
        self.assertFalse(experimental.exists())
        self.assertEqual((standard / "sentinel").read_text(), "keep")
        normal = bridge.status(runtime="lmxxf", host=host)
        preview = bridge.status(runtime="lmxxf", host=host, experimental_hip7=True)
        self.assertEqual(normal["package_variant"], "reviewed")
        self.assertEqual(preview["package_variant"], "experimental_hip7")
        self.assertEqual(preview["prepared_package"], str(experimental))
        self.assertFalse(preview["prepared"])
        self.assertFalse(preview["experimental_hip7"])

    def test_experimental_receipt_rejects_modified_bridge_binary(self):
        host = bridge.DEFAULT_HOST_VERSION
        package = bridge.prepared_path("lmxxf", host)
        assets = package / "amdnr-linux"
        assets.mkdir(parents=True)
        checksums = {}
        for name in bridge._HIP_BRIDGE_BINARIES:
            path = assets / Path(name).relative_to("linux/build")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"verified-bridge")
            checksums[name] = bridge.file_hash(path)
        marker = assets / "EXPERIMENTAL-HIP7.json"
        marker.write_text(json.dumps({
            "schema": 1, "kind": "locally_compiled_hip7",
            "binary_sha256": checksums
        }))
        self.assertIsNotNone(bridge.experimental_hip7_receipt(package))
        path.write_bytes(b"modified-bridge")
        self.assertIsNone(bridge.experimental_hip7_receipt(package))

    def test_malformed_daniel_receipt_is_not_treated_as_prepared(self):
        host = bridge.DEFAULT_HOST_VERSION
        pkg = bridge.prepared_path("0.6.0", host)
        assets = pkg / "amdnr-linux"
        assets.mkdir(parents=True)
        (pkg / "d3d12.dll").write_bytes(b"test")
        (assets / "run.sh").write_text("#!/bin/sh\n")
        (assets / "SOURCE.txt").write_text(
            f"Host/runtime: AMDNR {host}, Daniel 0.6.0\n"
            f"Archive SHA-256: {bridge.HOST_SPECS[host]['sha256']}\n")
        (assets / "components.json").write_text(
            '{"neural_runtime":"daniel","daniel":null}')
        self.assertFalse(bridge.package_is_ready(pkg, "0.6.0", host))

    def _fake_verified_bridge_source(self):
        src = self.root / "verified-source"
        hashes = []
        for name in bridge._ALL_RELEASE_BINARIES:
            target = src / name
            target.parent.mkdir(parents=True, exist_ok=True)
            data = (b"MZ" if name.endswith(".dll") else b"\x7fELF") + name.encode()
            target.write_bytes(data)
            hashes.append(f"{bridge.file_hash(target)}  {name}")
        (src / "BINARY-SHA256SUMS").write_text("\n".join(hashes) + "\n")
        build = src / "linux/build.sh"
        build.write_text("#!/bin/sh\nexit 0\n")
        generator = src / "linux/bridge/generate.py"
        generator.parent.mkdir(parents=True, exist_ok=True)
        generator.write_text("API = [\n" + bridge._HIP_GENERATOR_ANCHOR + "\n]\n")
        return src

    def test_experimental_hip7_rebuild_stages_both_halves_and_retains_dx12(self):
        src = self._fake_verified_bridge_source()
        original_dx12 = [bridge.file_hash(src / name) for name in
                         bridge._ALL_RELEASE_BINARIES[:2]]
        def successful_build(_command, **kwargs):
            output = Path(kwargs["env"]["AMDNR_BUILD_DIR"])
            for name in bridge._HIP_BRIDGE_BINARIES:
                target = output / Path(name).relative_to("linux/build")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((b"MZ" if name.endswith(".dll")
                                    else b"\x7fELF") + b"compiled")
            return subprocess.CompletedProcess(_command, 0, stdout="built", stderr="")
        with (patch.object(bridge, "apply_neuralhub_hip_exports", return_value=True),
              patch.object(bridge.subprocess, "run", side_effect=successful_build),
              patch("tools.neuralhub_pe_imports.inspect_pe",
                    return_value={"architecture": "x86_64", "exports": [
                        name for name, _, _ in bridge.NEURALHUB_HIP_EXPORTS]})):
            result = bridge.rebuild_private_hip7_bridge(src)
        self.assertEqual(result["source"], "locally_compiled_experimental")
        self.assertEqual(set(result["exports"]),
                         {name for name, _, _ in bridge.NEURALHUB_HIP_EXPORTS})
        self.assertEqual([bridge.file_hash(src / name) for name in
                          bridge._ALL_RELEASE_BINARIES[:2]], original_dx12)
        manifest = (src / "BINARY-SHA256SUMS").read_text()
        for name in bridge._HIP_BRIDGE_BINARIES:
            self.assertIn(f"{bridge.file_hash(src / name)}  {name}", manifest)

    def test_failed_hip7_compilation_keeps_verified_release_binaries(self):
        src = self._fake_verified_bridge_source()
        expected = (src / "BINARY-SHA256SUMS").read_bytes()
        first = bridge.file_hash(src / bridge._HIP_BRIDGE_BINARIES[0])
        with (patch.object(bridge, "apply_neuralhub_hip_exports", return_value=True),
              patch.object(bridge.subprocess, "run",
                           return_value=subprocess.CompletedProcess(
                               ["bash"], 1, stdout="", stderr="missing winegcc"))):
            with self.assertRaisesRegex(ValueError, "build failed"):
                bridge.rebuild_private_hip7_bridge(src)
        self.assertEqual((src / "BINARY-SHA256SUMS").read_bytes(), expected)
        self.assertEqual(bridge.file_hash(src / bridge._HIP_BRIDGE_BINARIES[0]), first)

    def test_failed_hip7_build_restores_private_generator_source(self):
        src = self._fake_verified_bridge_source()
        generator = src / "linux/bridge/generate.py"
        original = generator.read_bytes()
        with patch.object(bridge.subprocess, "run",
                          return_value=subprocess.CompletedProcess(
                              ["bash"], 1, stdout="", stderr="no winegcc")):
            with self.assertRaisesRegex(ValueError, "build failed"):
                bridge.rebuild_private_hip7_bridge(src)
        self.assertEqual(generator.read_bytes(), original)
        self.assertNotIn(bridge._HIP_GENERATOR_SENTINEL, generator.read_text())

    def test_successful_hip7_build_restores_generator_source(self):
        src = self._fake_verified_bridge_source()
        generator = src / "linux/bridge/generate.py"
        original = generator.read_bytes()

        def build(_command, **kwargs):
            output = Path(kwargs["env"]["AMDNR_BUILD_DIR"])
            for name in bridge._HIP_BRIDGE_BINARIES:
                target = output / Path(name).relative_to("linux/build")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((b"MZ" if name.endswith(".dll")
                                    else b"\x7fELF") + b"compiled")
            self.assertIn(bridge._HIP_GENERATOR_SENTINEL, generator.read_text())
            return subprocess.CompletedProcess(_command, 0, stdout="ok", stderr="")

        with (patch.object(bridge.subprocess, "run", side_effect=build),
              patch("tools.neuralhub_pe_imports.inspect_pe",
                    return_value={"architecture": "x86_64", "exports": [
                        name for name, _, _ in bridge.NEURALHUB_HIP_EXPORTS]})):
            result = bridge.rebuild_private_hip7_bridge(src)
        self.assertEqual(result["source"], "locally_compiled_experimental")
        self.assertEqual(generator.read_bytes(), original)

    def test_hip7_build_refuses_missing_actual_windows_exports(self):
        src = self._fake_verified_bridge_source()
        expected_manifest = (src / "BINARY-SHA256SUMS").read_bytes()
        original_dll = (src / bridge._HIP_BRIDGE_BINARIES[0]).read_bytes()
        original_generator = (src / "linux/bridge/generate.py").read_bytes()

        def build(_command, **kwargs):
            output = Path(kwargs["env"]["AMDNR_BUILD_DIR"])
            for name in bridge._HIP_BRIDGE_BINARIES:
                target = output / Path(name).relative_to("linux/build")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((b"MZ" if name.endswith(".dll")
                                    else b"\x7fELF") + b"compiled")
            return subprocess.CompletedProcess(_command, 0, stdout="ok", stderr="")

        with (patch.object(bridge.subprocess, "run", side_effect=build),
              patch("tools.neuralhub_pe_imports.inspect_pe",
                    return_value={"architecture": "x86_64", "exports": [
                        "hipCreateTextureObject", "hipDestroyTextureObject"]})):
            with self.assertRaisesRegex(ValueError, "missing required exports"):
                bridge.rebuild_private_hip7_bridge(src)
        self.assertEqual((src / bridge._HIP_BRIDGE_BINARIES[0]).read_bytes(), original_dll)
        self.assertEqual((src / "BINARY-SHA256SUMS").read_bytes(), expected_manifest)
        self.assertEqual((src / "linux/bridge/generate.py").read_bytes(), original_generator)

    def test_hip7_build_refuses_wrong_windows_architecture(self):
        src = self._fake_verified_bridge_source()

        def build(_command, **kwargs):
            output = Path(kwargs["env"]["AMDNR_BUILD_DIR"])
            for name in bridge._HIP_BRIDGE_BINARIES:
                target = output / Path(name).relative_to("linux/build")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((b"MZ" if name.endswith(".dll")
                                    else b"\x7fELF") + b"compiled")
            return subprocess.CompletedProcess(_command, 0, stdout="ok", stderr="")

        with (patch.object(bridge.subprocess, "run", side_effect=build),
              patch("tools.neuralhub_pe_imports.inspect_pe",
                    return_value={"architecture": "x86", "exports": [
                        name for name, _, _ in bridge.NEURALHUB_HIP_EXPORTS]})):
            with self.assertRaisesRegex(ValueError, "not x64"):
                bridge.rebuild_private_hip7_bridge(src)

    def test_neuralhub_hip_generator_patch_is_idempotent_and_guarded(self):
        src = self.root / "source"
        script = src / "linux/bridge/generate.py"
        script.parent.mkdir(parents=True)
        script.write_text(
            "API = [\n" + bridge._HIP_GENERATOR_ANCHOR + "\n]\n",
            encoding="utf-8")
        self.assertTrue(bridge.apply_neuralhub_hip_exports(src))
        patched = script.read_text(encoding="utf-8")
        compile(patched, str(script), "exec")
        self.assertEqual(len(bridge.NEURALHUB_HIP_EXPORTS), 8)
        self.assertIn(('hipModuleOccupancyMaxActiveBlocksPerMultiprocessor',
                       'int *numBlocks, hipFunction_t f, int blockSize, size_t dynSharedMemPerBlk',
                       'ptr ptr long int64'), bridge.NEURALHUB_HIP_EXPORTS)
        # ROCm declares a struct tag, not a hipResourceViewDesc typedef.
        create = next(args for name, args, _ in bridge.NEURALHUB_HIP_EXPORTS
                      if name == "hipCreateTextureObject")
        self.assertIn("const struct hipResourceViewDesc *view", create)
        self.assertNotIn("const hipResourceViewDesc *view", create)
        self.assertIn("const struct hipResourceViewDesc *view", patched)
        for name, args, spec in bridge.NEURALHUB_HIP_EXPORTS:
            self.assertEqual(patched.count(f'("{name}", "{args}", "{spec}")'), 1)
        self.assertFalse(bridge.apply_neuralhub_hip_exports(src))
        with patch.object(bridge, "VERSION", "0.3.8"):
            with self.assertRaisesRegex(ValueError, "reviewed only"):
                bridge.apply_neuralhub_hip_exports(src)
        script.write_text("API = []\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Unexpected HIP generator layout"):
            bridge.apply_neuralhub_hip_exports(src)

    def test_neuralhub_hip_generator_rejects_tampered_patch(self):
        src = self.root / "source"
        script = src / "linux/bridge/generate.py"
        script.parent.mkdir(parents=True)
        script.write_text("API = [\n" + bridge._HIP_GENERATOR_ANCHOR + "\n]\n")
        bridge.apply_neuralhub_hip_exports(src)
        script.write_text(script.read_text().replace("hipMallocPitch", "hipMadeUpPitch"))
        with self.assertRaisesRegex(ValueError, "incomplete or modified"):
            bridge.apply_neuralhub_hip_exports(src)

    def test_newer_neuralhub_is_listed_with_strategy_not_rendering_claim(self):
        catalog = bridge.hosts_catalog()
        versions = {item["version"] for item in catalog["newer_runtime_options"]}
        self.assertEqual(versions, {"0.8.0", "0.9.0"})
        for entry in catalog["newer_runtime_options"]:
            self.assertTrue(entry["installable"])
            self.assertIn("requires a game test", entry["reason"])
            self.assertIn(entry["version"], bridge.compatible_runtimes(bridge.DEFAULT_HOST_VERSION))

    def test_legacy_hosts_do_not_offer_missing_lmxxf_runtime(self):
        for host in ("0.3.4.2", "0.3.5.5R4", "0.3.5.6", "0.3.5.8"):
            with self.subTest(host=host):
                self.assertNotIn("lmxxf", bridge.compatible_runtimes(host))
                with self.assertRaises(ValueError):
                    bridge.validate_pair(host, "lmxxf")
        catalog = {item["version"]: item for item in bridge.hosts_catalog()["hosts"]}
        self.assertEqual(catalog["0.3.4.2"]["default_runtime"], "0.5.0")
        self.assertEqual(catalog["0.3.5.8"]["default_runtime"], "0.6.0")
        self.assertEqual(catalog[bridge.DEFAULT_HOST_VERSION]["default_runtime"], "lmxxf")

    def test_current_amdnr_host_pin_is_separate_from_bridge_version(self):
        self.assertEqual(bridge.VERSION, "0.3.7")
        self.assertEqual(bridge.HOST_VERSION, "0.3.5.8.29")
        self.assertEqual(bridge.LMXXF_VERSION, "0.4.6.2")
        self.assertEqual(len(bridge.HOST_SHA256), 64)
        self.assertEqual(len(bridge.LMXXF_SHA256), 64)
        self.assertNotEqual(bridge.prepared_path(), bridge.cache_dir() / "package")

    def test_legacy_daniel_profiles_are_pinned_to_060_or_older(self):
        self.assertIn("0.6.0", bridge.DANIEL_VERSIONS)
        self.assertIn("0.4.0", bridge.DANIEL_VERSIONS)
        self.assertFalse(any(bridge.is_neuralhub(v) for v in bridge.DANIEL_VERSIONS))
        self.assertEqual(bridge.validate_runtime("0.8.0"), "0.8.0")

    def test_daniel_packages_have_separate_verified_receipts(self):
        original = bridge.prepared_path()
        daniel = bridge.prepared_path("0.6.0")
        self.assertNotEqual(original, daniel)
        (daniel / "amdnr-linux").mkdir(parents=True)
        (daniel / "amdnr-linux/run.sh").write_text("run")
        (daniel / "d3d12.dll").write_bytes(b"stub")
        (daniel / "amdnr-linux/SOURCE.txt").write_text(
            f"Host/runtime: AMDNR {bridge.HOST_VERSION}, upstream\n"
            f"Archive SHA-256: {bridge.HOST_SHA256}\n"
            f"lmxxf archive: upstream, SHA-256 {bridge.LMXXF_SHA256}\n"
        )
        receipt = daniel / "amdnr-linux/components.json"
        receipt.write_text(json.dumps({"neural_runtime": "daniel",
                                       "daniel": {"version": "0.6.0"}}))
        self.assertTrue(bridge.package_is_ready(daniel, "0.6.0"))
        self.assertFalse(bridge.package_is_ready(daniel, "lmxxf"))
        self.assertFalse(bridge.package_is_ready(daniel, "0.5.1"))
        self.assertFalse(bridge.package_is_ready(daniel, "0.8.0"))
        self.assertFalse(bridge.status(runtime="0.8.0")["prepared"])

    def test_bridge_migration_snapshots_root_and_nested_hooks(self):
        exe = self.exe()
        game = self.root / "steamapps/common/TestGame"
        (game / bridge.OWN_RECORD).write_text('{"format": 1}')
        backup = game / "AMDNR_backup"
        backup.mkdir()
        (backup / "original.bin").write_bytes(b"backup")
        (exe.parent / "dxgi.dll").write_bytes(b"old dxgi")
        (exe.parent / "ReShade.ini").write_text("old reshade")
        previous = game / bridge.OWN_RECORD
        result = migration.snapshot_existing(exe)
        snapshot = Path(result["snapshot"])
        self.assertEqual(result["status"], "backed_up")
        self.assertFalse(previous.exists())
        self.assertFalse((exe.parent / "dxgi.dll").exists())
        self.assertTrue((snapshot / "original/AMDNR_backup/original.bin").is_file())
        self.assertTrue((snapshot / "original" /
                         (exe.parent / "dxgi.dll").relative_to(game)).is_file())
        self.assertEqual(migration.restore_snapshot(snapshot)["blocked"], [])
        self.assertTrue(previous.is_file())
        self.assertEqual((exe.parent / "dxgi.dll").read_bytes(), b"old dxgi")
        self.assertEqual((backup / "original.bin").read_bytes(), b"backup")

    def test_bridge_migration_refuses_to_overwrite_replaced_hook(self):
        exe = self.exe()
        original = exe.parent / "dxgi.dll"
        original.write_bytes(b"old")
        snapshot = Path(migration.snapshot_existing(exe)["snapshot"])
        original.write_bytes(b"new")
        recovery = migration.restore_snapshot(snapshot)
        self.assertTrue(recovery["blocked"])
        self.assertEqual(original.read_bytes(), b"new")
        self.assertEqual((snapshot / "original" /
                          original.relative_to(migration.game_root(exe))).read_bytes(), b"old")

    def test_bridge_migration_blocks_interrupted_snapshot(self):
        exe = self.exe()
        hook = exe.parent / "dxgi.dll"
        hook.write_bytes(b"old")
        snapshot = Path(migration.snapshot_existing(exe)["snapshot"])
        hook.write_bytes(b"another")
        with self.assertRaisesRegex(ValueError, "Interrupted migration"):
            migration.snapshot_existing(exe)
        self.assertEqual((snapshot / "manifest.json").is_file(), True)

    def test_bridge_migration_rejects_symlink_hook(self):
        exe = self.exe()
        actual = self.root / "unmanaged.dll"
        actual.write_bytes(b"do not touch")
        (exe.parent / "dxgi.dll").symlink_to(actual)
        with self.assertRaisesRegex(ValueError, "Unsafe existing game path"):
            migration.snapshot_existing(exe)
        self.assertEqual(actual.read_bytes(), b"do not touch")

    def test_bridge_install_failure_restores_original_migrated_hook(self):
        exe = self.exe()
        hook = exe.parent / "dxgi.dll"
        hook.write_bytes(b"original reshade hook")
        src = self.root / "upstream-source"
        manager = src / "linux/manage.py"
        manager.parent.mkdir(parents=True)
        manager.write_text("test")
        failed = subprocess.CompletedProcess(args=["manage"], returncode=1,
                                             stdout="", stderr="expected test failure")
        with (patch.object(bridge, "status", return_value={
                  "prepared": True, "conflicts": ["existing DXGI"]}),
              patch.object(bridge, "source_path", return_value=src),
              patch.object(bridge, "game_conflicts", return_value=["existing DXGI"]),
              patch.object(bridge.subprocess, "run", return_value=failed)):
            with self.assertRaisesRegex(ValueError, "Community manager refused"):
                bridge.install(exe, True, replace_existing=True)
        self.assertEqual(hook.read_bytes(), b"original reshade hook")
        self.assertIsNone(migration.pending_snapshot(exe))

    def test_bridge_migration_explicit_recovery_requires_no_active_wrapper(self):
        exe = self.exe()
        old = exe.parent / "dxgi.dll"
        old.write_bytes(b"previous")
        snapshot = Path(migration.snapshot_existing(exe)["snapshot"])
        with self.assertRaisesRegex(ValueError, "approval"):
            bridge.recover_migration(exe, False)
        wrapper = exe.parent / "amdnr-linux/run.sh"
        wrapper.parent.mkdir()
        wrapper.write_text("active")
        with self.assertRaisesRegex(ValueError, "bridge installation"):
            bridge.recover_migration(exe, True)
        wrapper.unlink()
        wrapper.parent.rmdir()
        outcome = bridge.recover_migration(exe, True)
        self.assertEqual(outcome["blocked"], [])
        self.assertTrue(old.is_file())
        self.assertEqual(old.read_bytes(), b"previous")
        self.assertEqual(json.loads((snapshot / "manifest.json").read_text())["status"],
                         "restored")

    def test_steam_bridge_preview_uses_archived_managed_aliases(self):
        exe = self.exe()
        game = self.root / "steamapps/common/TestGame"
        record = exe.parent / ".amdnr-linux-install.json"
        record.write_text(json.dumps({
            "format": 1, "alias": "dxgi.dll", "files": [
                {"path": "dxgi.dll", "sha256": "0" * 64, "backed_up": False}
            ]
        }))
        snapshot = Path(migration.snapshot_existing(exe)["snapshot"])
        migration.mark_installed(snapshot)
        options = 'WINEDLLOVERRIDES="dxgi=n,b;version=n,b" gamemoderun %command% -novid'
        outcome = bridge.steam_launch_preview(exe, steam_report={
            "status": "found", "existing": options
        })
        self.assertIn("dxgi.dll", outcome["managed_aliases"])
        self.assertEqual(outcome["steam_status"], "found")
        self.assertIn("Bridge-controlled DXGI override: dxgi=n,b", outcome["removed"])
        self.assertIn('WINEDLLOVERRIDES="version=n,b"', outcome["preview"])
        self.assertIn('gamemoderun "', outcome["preview"])
        self.assertTrue(outcome["wrapper"].endswith("amdnr-linux/run.sh"))
        self.assertFalse(outcome["steam_modified"])

    def test_steam_bridge_preview_requests_manual_options_when_unavailable(self):
        exe = self.exe()
        unavailable = bridge.steam_launch_preview(exe, steam_report={
            "status": "multiple_profiles", "existing": None
        })
        self.assertIsNone(unavailable["preview"])
        self.assertEqual(unavailable["steam_status"], "multiple_profiles")
        entered = bridge.steam_launch_preview(
            exe, steam_report={"status": "multiple_profiles", "existing": None},
            manual_options='MANGOHUD=1 %command%')
        self.assertEqual(entered["steam_status"], "manual")
        self.assertIn('MANGOHUD=1 "', entered["preview"])

    def test_full_uninstall_retains_earlier_hooks_in_snapshot_only(self):
        exe = self.exe()
        game = self.root / "steamapps/common/TestGame"
        old = exe.parent / "dxgi.dll"
        old.write_bytes(b"old legacy AMDNR")
        before = game / ".amdnr-linux-install.json"
        before.write_text('{"format": 1}')
        snapshot = Path(migration.snapshot_existing(exe)["snapshot"])
        migration.mark_installed(snapshot)
        self.assertFalse(old.exists())
        outcome = migration.retain_after_full_uninstall(snapshot)
        self.assertFalse(outcome["restored_to_game"])
        self.assertEqual((snapshot / "original" /
                         old.relative_to(game)).read_bytes(), b"old legacy AMDNR")
        self.assertFalse(old.exists())
        self.assertFalse(before.exists())
        self.assertIsNone(migration.latest_installed_snapshot(exe))
        # A future install is permitted without reviving an earlier setup.
        replacement = exe.parent / "version.dll"
        replacement.write_bytes(b"other")
        next_snapshot = migration.snapshot_existing(exe)
        self.assertEqual(next_snapshot["status"], "backed_up")

    def test_force_bridge_snapshot_preserves_only_modified_managed_files(self):
        exe = self.exe()
        game = exe.parent
        bridge_file = game / "amdnr-linux/run.sh"
        bridge_file.parent.mkdir(parents=True)
        bridge_file.write_bytes(b"modified wrapper")
        unmodified = game / "safe.dll"
        unmodified.write_bytes(b"expected")
        record = {"version": 1, "launcher": {"proxy_name": "winmm.dll"},
                  "files": [
                      {"path": "amdnr-linux/run.sh", "sha256": hashlib.sha256(b"original").hexdigest()},
                      {"path": "safe.dll", "sha256": hashlib.sha256(b"expected").hexdigest()},
                  ], "installed": ["amdnr-linux/run.sh", "safe.dll"]}
        with patch.dict("os.environ", {"XDG_STATE_HOME": str(self.root / "state")}):
            outcome = force_removal.preserve_changed_bridge_files(game, record)
        self.assertEqual(outcome["preserved"], ["amdnr-linux/run.sh"])
        saved = Path(outcome["snapshot"]) / "amdnr-linux/run.sh"
        self.assertEqual(saved.read_bytes(), b"modified wrapper")
        self.assertEqual(bridge_file.read_bytes(), b"modified wrapper")
        self.assertEqual(unmodified.read_bytes(), b"expected")

    def test_force_bridge_snapshot_rejects_symlinked_paths(self):
        exe = self.exe()
        game = exe.parent
        target = self.root / "not-managed"
        target.write_bytes(b"data")
        (game / "untrusted.dll").symlink_to(target)
        record = {"version": 1, "launcher": {}, "files": [
            {"path": "untrusted.dll", "sha256": hashlib.sha256(b"data").hexdigest()},
        ], "installed": ["untrusted.dll"]}
        with self.assertRaisesRegex(ValueError, "symlink"):
            force_removal.preserve_changed_bridge_files(game, record)
        self.assertEqual(target.read_bytes(), b"data")

    def test_bridge_force_removal_invokes_upstream_force_after_snapshot(self):
        exe = self.exe()
        game = exe.parent
        bridge_file = game / "amdnr-linux/run.sh"
        bridge_file.parent.mkdir(parents=True)
        bridge_file.write_bytes(b"updated")
        (game / ".amdnr-linux-install.json").write_text(json.dumps({
            "version": 1, "launcher": {"proxy_name": "winmm.dll"},
            "files": [{"path": "amdnr-linux/run.sh",
                       "sha256": hashlib.sha256(b"old").hexdigest()}],
            "installed": ["amdnr-linux/run.sh"]
        }))
        src = self.root / "source"
        manager = src / "linux/manage.py"
        manager.parent.mkdir(parents=True)
        manager.write_text("# test")
        finished = subprocess.CompletedProcess(args=["manage"], returncode=0, stdout="Restored", stderr="")
        with (patch.dict("os.environ", {"XDG_STATE_HOME": str(self.root / "state")}),
              patch.object(bridge, "source_path", return_value=src),
              patch("launcher_maintenance._ensure_not_running"),
              patch.object(bridge.subprocess, "run", return_value=finished) as run):
            outcome = bridge.remove(exe, True, restore_previous=False, force=True)
        self.assertTrue(outcome["forced"])
        self.assertTrue(Path(outcome["preserved_bridge"]["snapshot"]).is_dir())
        self.assertIn("--force", run.call_args.args[0])
        self.assertFalse(outcome["previous_install_restored"])

    def test_force_bridge_fallback_quarantines_only_recorded_hooks(self):
        exe = self.exe()
        game = exe.parent
        existing = game / "dxgi.dll"
        existing.write_bytes(b"bridge hook")
        unrelated = game / "my-other-mod.dll"
        unrelated.write_bytes(b"keep me")
        runtime = game / "amdnr-linux/run.sh"
        runtime.parent.mkdir(parents=True)
        runtime.write_text("wrapper")
        backup = game / ".amdnr-linux-backup"
        backup.mkdir()
        (backup / "dxgi.dll").write_bytes(b"old dxgi")
        entries = [
            {"path": "dxgi.dll", "sha256": hashlib.sha256(b"bridge hook").hexdigest(),
             "existed": True},
            {"path": "amdnr-linux/run.sh", "sha256": hashlib.sha256(b"wrapper").hexdigest(),
             "existed": False},
        ]
        record = {"version": 1, "launcher": {"proxy_name": "dxgi.dll"},
                  "files": entries, "installed": [x["path"] for x in entries]}
        (game / bridge.OWN_RECORD).write_text(json.dumps(record))
        src = self.root / "source"
        manager = src / "linux/manage.py"
        manager.parent.mkdir(parents=True)
        manager.write_text("# fake")
        failed = subprocess.CompletedProcess(args=["manage"], returncode=1, stdout="",
                                             stderr="missing prefix backups")
        with (patch.dict("os.environ", {"XDG_STATE_HOME": str(self.root / "state")}),
              patch.object(bridge, "source_path", return_value=src),
              patch("launcher_maintenance._ensure_not_running"),
              patch.object(bridge.subprocess, "run", return_value=failed)):
            result = bridge.remove(exe, True, restore_previous=False, force=True)
        self.assertTrue(result["prefix_recovery_required"])
        self.assertFalse(runtime.exists())
        self.assertEqual(existing.read_bytes(), b"old dxgi")
        self.assertEqual(unrelated.read_bytes(), b"keep me")
        self.assertFalse((game / bridge.OWN_RECORD).exists())
        self.assertTrue(Path(result["fallback"]["forced_quarantine"]).is_dir())
        self.assertIn("dxgi.dll", result["fallback"]["restored_originals"])

    def test_bridge_force_rejects_restoring_old_install(self):
        exe = self.exe()
        with self.assertRaisesRegex(ValueError, "previous AMDNR"):
            bridge.remove(exe, True, restore_previous=True, force=True)

    def test_force_bridge_without_upstream_manager_uses_owned_file_quarantine(self):
        exe = self.exe()
        game = exe.parent
        wrapper = game / "amdnr-linux/run.sh"
        wrapper.parent.mkdir(parents=True)
        wrapper.write_bytes(b"owned wrapper")
        record = {"version": 1, "launcher": {"proxy_name": "winmm.dll"},
                  "files": [{"path": "amdnr-linux/run.sh",
                             "sha256": hashlib.sha256(b"owned wrapper").hexdigest(),
                             "existed": False}],
                  "installed": ["amdnr-linux/run.sh"]}
        (game / bridge.OWN_RECORD).write_text(json.dumps(record))
        with (patch.dict("os.environ", {"XDG_STATE_HOME": str(self.root / "state")}),
              patch.object(bridge, "source_path", return_value=self.root / "missing-source"),
              patch("launcher_maintenance._ensure_not_running")):
            outcome = bridge.remove(exe, True, restore_previous=False, force=True)
        self.assertTrue(outcome["prefix_recovery_required"])
        self.assertFalse(wrapper.exists())
        self.assertFalse((game / bridge.OWN_RECORD).exists())
        self.assertTrue(Path(outcome["fallback"]["forced_quarantine"]).is_dir())

    def test_release_pin(self):
        self.assertEqual(len(bridge.SHA256), 64)
        self.assertEqual(bridge.VERSION, "0.3.7")
        self.assertIn("hassanm0301", bridge.URL)

    def test_archive_rejects_traversal(self):
        tar = self.tar([
            (bridge.SOURCE_ROOT + "/RELEASE-MANIFEST.json", b"{}"),
            (bridge.SOURCE_ROOT + "/../escape", b"untrusted"),
        ])
        with self.assertRaises(ValueError):
            bridge.safe_extract(tar, self.root / "extract")
        self.assertFalse((self.root / "escape").exists())

    def test_archive_requires_manifest(self):
        tar = self.tar([(bridge.SOURCE_ROOT + "/linux/setup.py", b"hello")])
        with self.assertRaises(ValueError):
            bridge.safe_extract(tar, self.root / "extract")

    def test_safe_archive_extracts_without_escaping(self):
        tar = self.tar([
            (bridge.SOURCE_ROOT + "/RELEASE-MANIFEST.json",
             json.dumps({"release": "linux-v0.3.7"}).encode()),
            (bridge.SOURCE_ROOT + "/linux/setup.py", b"print('offline')\n"),
        ])
        root = bridge.safe_extract(tar, self.root / "extract")
        self.assertTrue((root / "linux/setup.py").is_file())
        with self.assertRaises(ValueError):
            bridge.safe_extract(tar, self.root / "extract")

    def test_nested_executable_detects_root_managed_install(self):
        exe = self.exe()
        root = self.root / "steamapps/common/TestGame"
        (root / bridge.OWN_RECORD).write_text("{}")
        errors = bridge.game_conflicts(exe)
        self.assertTrue(any("installation record" in x.lower() for x in errors))

    def test_nested_executable_detects_reshade_conflict(self):
        exe = self.exe()
        (exe.parent / "ReShade.ini").write_text("[GENERAL]")
        (exe.parent / "dxgi.dll").write_bytes(b"existing mod")
        errors = bridge.game_conflicts(exe)
        self.assertTrue(any("ReShade.ini" in x for x in errors))
        self.assertTrue(any("dxgi.dll" in x for x in errors))

    def test_status_is_read_only(self):
        exe = self.exe()
        result = bridge.status(exe)
        self.assertEqual(result["provider"], "hassanm0301/AMDNR-Linux")
        self.assertFalse(result["prepared"])
        self.assertFalse(result["can_install"])
        self.assertFalse((self.root / "cache").exists())

    def test_no_arguments_is_cli_only_and_never_opens_window(self):
        # The removed Tkinter GUI must not reappear via default CLI dispatch.
        entrypoint = Path(__file__).resolve().parents[1] / "amdnr_launcher.py"
        with patch.dict("os.environ", {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            completed = subprocess.run(
                [sys.executable, str(entrypoint)],
                capture_output=True, text=True, timeout=12, check=False,
            )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("Start the native Avalonia launcher", completed.stderr)
        self.assertNotIn("Tkinter", completed.stderr)
        self.assertEqual(completed.stdout, "")

    def test_bridge_status_cli_exits_without_opening_tkinter(self):
        # Regression: --bridge-status-json previously fell through into gui(),
        # opening a second white Python window and leaving Avalonia waiting.
        executable = Path(__file__).resolve().parents[1] / "amdnr_launcher.py"
        completed = subprocess.run(
            [sys.executable, str(executable), "--bridge-status-json"],
            capture_output=True, text=True, timeout=12, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout)["provider"],
                         "hassanm0301/AMDNR-Linux")
        self.assertNotIn("Tkinter", completed.stderr)

    def test_install_refuses_without_consent(self):
        exe = self.exe()
        with self.assertRaisesRegex(ValueError, "approval"):
            bridge.install(exe, False)

    def test_installer_refuses_conflicted_target_even_with_consent(self):
        exe = self.exe()
        (exe.parent / "ReShade.log").touch()
        with self.assertRaisesRegex(ValueError, "Prepare"):
            bridge.install(exe, True)


if __name__ == "__main__":
    unittest.main()
