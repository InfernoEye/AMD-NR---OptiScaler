"""Private preparation fixtures: no game, Steam, vendor execution, or downloads."""
from contextlib import ExitStack
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import neuralhub_prepare as prepare


def digest(content):
    return hashlib.sha256(content).hexdigest()


class AssetsTests(unittest.TestCase):
    def test_exact_dynamic_asset_checks_url_digest_and_version(self):
        a = prepare.acquire
        tag = "v0.10.1"
        name = "NeuralHub_v0.10.1_setup.exe"
        url = f"https://github.com/{a.DANIEL_REPO}/releases/download/{tag}/{name}"
        asset = {"name": name, "browser_download_url": url, "size": 40, "digest": "sha256:" + "a" * 64}
        release = {"tag_name": tag, "assets": [{**asset, "name": "decoy.exe"}, asset]}
        with patch.object(a, "_metadata", return_value=release) as request:
            self.assertEqual(a.setup_asset("0.10.1"), (name, (url, "a" * 64, 40, 40)))
            request.assert_called_once_with(a.DANIEL_REPO, "/tags/v0.10.1", None)
            asset["browser_download_url"] = "https://github.com/elsewhere/download.exe"
            with self.assertRaisesRegex(ValueError, "exact URL"):
                a.setup_asset("0.10.1")
        with patch.object(a, "_metadata", return_value=[]) as request:
            self.assertEqual(prepare.discover_runtime_versions(), ("0.9.0", "0.8.0"))
            with self.assertRaisesRegex(ValueError, "newer Daniel"):
                a.setup_asset("0.6.0")
            request.assert_called_once()

    def test_r30_republished_archive_must_match_reviewed_identity(self):
        a = prepare.acquire
        tag = "Alpha0.3.5.8.30"
        name = a.R30
        url = f"https://github.com/{a.HOST_REPO}/releases/download/{tag}/{name}"
        release = {"tag_name": tag, "assets": [{
            "name": name, "browser_download_url": url, "size": 450988813,
            "digest": "sha256:187b7422de4acc18883693bb6900f0cf14e43d5dba2b1210e2bc7f69ea29f235"
        }]}
        with patch.object(a, "_metadata", return_value=release):
            with self.assertRaisesRegex(ValueError, "reviewed archive identity"):
                a.host_asset("0.3.5.8.30")

        sha, size = a.REVIEWED_HOST_SPECS["0.3.5.8.30"]
        release["assets"][0].update(size=size, digest="sha256:" + sha)
        with patch.object(a, "_metadata", return_value=release):
            self.assertEqual(a.host_asset("0.3.5.8.30"),
                             (name, (url, sha, size, size)))

    def test_corrupt_download_is_not_promoted_or_retained(self):
        url = "https://github.com/org/repo/releases/download/v1/item.zip"

        class Response(io.BytesIO):
            def geturl(self):
                return url

        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "item.zip"
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                prepare.acquire.acquire(target, (url, "a" * 64, 5, 5), opener=lambda *_a, **_kw: Response(b"wrong"))
            self.assertEqual(list(target.parent.iterdir()), [])

    def test_digest_addressed_asset_is_reused_and_tampering_blocks(self):
        data = b"verified asset"
        name = "AMDNR-v0.3.5.8.31.zip"
        spec = ("https://github.com/org/repo/releases/download/v1/" + name, digest(data), len(data), len(data))
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp)
            with patch.object(prepare.acquire, "acquire", side_effect=lambda path, _: path.write_bytes(data)) as download:
                path = prepare.acquire.ensure_cached(cache, name, spec)
                self.assertEqual(path.parent.name, digest(data))
                self.assertEqual(prepare.acquire.ensure_cached(cache, name, spec), path)
                download.assert_called_once()
                path.write_bytes(b"corrupt asset!")
                with self.assertRaisesRegex(ValueError, "Unexpected SHA256"):
                    prepare.acquire.ensure_cached(cache, name, spec)
                download.assert_called_once()

    def test_unsafe_zip_member_is_rejected_before_extraction(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "bad.zip"
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("../OptiScaler.dll", b"not allowed")
            with self.assertRaisesRegex(ValueError, "Unsafe ZIP entry"):
                prepare.acquire.extract_zip(source, root / "unpack", pins={})
            self.assertFalse((root / "unpack").exists())


class PreparationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = self.root / "fresh"
        self.host = "0.3.5.8.31"
        self.version = "0.9.0"
        self.proton = self.root / "proton"
        self.proton.write_bytes(b"not executed")
        self.proton.chmod(0o700)
        self.model = self.root / "nvngx_dlssnr.dll"
        self.model.write_bytes(b"MZ" + b"owned source" * 30)
        self.compiler = self.root / "d3dcompiler_47.dll"
        self.compiler.write_bytes(b"reviewed owned compiler fixture")
        # These are offline assembly fixtures; metadata contract is tested
        # independently in AssetsTests. Do not query GitHub during CI.
        for name, prefix, suffix in (("host_asset", "AMDNR-v", ".zip"),
                                     ("setup_asset", "NeuralHub_v", "_setup.exe")):
            def asset(version, prefix=prefix, suffix=suffix):
                return (prefix + version + suffix, ("https://github.com/fixture", "1" * 64, 10, 10))
            mock = patch.object(prepare.acquire, name, side_effect=asset)
            mock.start()
            self.addCleanup(mock.stop)

    def test_preview_has_no_files_or_executable_effects(self):
        with patch.object(prepare.acquire, "acquire") as download, patch.object(prepare.lab, "execute") as run:
            report = prepare.prepare(prepare.initial.BASELINE_HOST_VERSION, self.version, self.workspace,
                                     proton=self.proton)
        self.assertEqual(report["status"], "preview")
        self.assertFalse(self.workspace.exists())
        download.assert_not_called()
        run.assert_not_called()

    def test_exact_runtime_is_discovered_without_falling_back_and_shape_is_checked(self):
        with patch.object(prepare.acquire, "setup_asset", return_value=("selected.exe", ("x", "y", 1, 1))) as select:
            report = prepare.prepare(prepare.initial.BASELINE_HOST_VERSION, "0.8.0", self.workspace, proton=self.proton)
        select.assert_called_once_with("0.8.0")
        self.assertEqual(report["runtime_version"], "0.8.0")
        self.assertFalse(self.workspace.exists())
        wrong = self.root / "vendor/runtime/v0.9.0"
        wrong.mkdir(parents=True)
        (wrong / "neuralhub_host.dll").write_bytes(b"not selected")
        with self.assertRaisesRegex(ValueError, r"Daniel 0\.8\.0.*runtime shape.*v0\.8\.0"):
            prepare._host(self.root / "vendor", "0.8.0")

    def test_pipeline_retains_selected_pair_model_and_integrity_after_relocation(self):
        loader = self.root / "core-fixture"
        loader.mkdir()
        (loader / "OptiScaler.dll").write_bytes(b"reviewed loader fixture")
        config = "".join(f"[{section}]\n" + "".join(f"{key}=auto\n" for key in values)
                         for section, values in prepare.expand.SETTINGS.items())
        (loader / "OptiScaler.ini").write_text(config)
        for tree in prepare.expand.TREES:
            (loader / tree).mkdir()
            (loader / tree / "fixture.txt").write_text(tree)
        for name in prepare.expand.ROOT_FILES:
            (loader / name).write_text(name)
        vendor = self.root / "vendor"
        runtime = vendor / "runtime/v0.9.0"
        (runtime / "ffx").mkdir(parents=True)
        (runtime / "neuralhub_host.dll").write_bytes(b"pinned vendor host fixture")
        for name in prepare.initial.COMPANIONS:
            (runtime / name).write_text(name)
        compat = self.root / "compat"
        (compat / "linux/build").mkdir(parents=True)
        extra = {self.compiler.name: digest(self.compiler.read_bytes())}
        for name in ("d3d12.dll", "d3d12core.dll"):
            (compat / "linux/build" / name).write_text(name)
            extra[name] = digest(name.encode())

        def linux_prepare(_proton, _hip, output, **_kw):
            output.mkdir()
            (output / "linux-compatibility.json").write_text("{}")

        with ExitStack() as stack:
            mocks = [
                (prepare.os, "geteuid", lambda: 1000),
                (prepare.acquire, "host_asset", lambda version: (f"AMDNR-v{version}.zip", ("https://github.com/fixture", "1" * 64, 10, 10))),
                (prepare.acquire, "extract_zip", lambda *_args, **_kw: loader),
                (prepare, "_historical_vendor", lambda _spec, _version: vendor),
                (prepare.community, "safe_extract", lambda *_args: compat),
                (prepare.linux, "prepare", linux_prepare),
                (prepare.launch, "verify", lambda path, _proton: (path, 9)),
                (prepare.nr, "inspect_pe", lambda _: {"architecture": "x86_64", "file_version": "310.9.20.0"}),
                (prepare.initial, "inspect_pe", lambda _: {"architecture": "x86_64", "exports": ["GetFileVersionInfoA", "GetFileVersionInfoW", "GetFileVersionInfoSizeA", "GetFileVersionInfoSizeW", "VerQueryValueA", "VerQueryValueW"]}),
            ]
            for component, attr, function in mocks:
                stack.enter_context(patch.object(component, attr, side_effect=function))
            download = stack.enter_context(patch.object(prepare.acquire, "acquire"))
            run = stack.enter_context(patch.object(prepare.lab, "execute"))
            for component, attr, value in [
                (prepare.check, "R30", "0" * 64),
                (prepare.check, "HOST", digest((runtime / "neuralhub_host.dll").read_bytes())),
                (prepare.expand, "PINS", {"OptiScaler.dll": "0" * 64}),
                (prepare.composite, "EXTRA", extra),
            ]:
                stack.enter_context(patch.object(component, attr, value))
            report = prepare.prepare(self.host, self.version, self.workspace, proton=self.proton,
                                     model=self.model, compiler=self.compiler, native_hip=self.root / "fake-hip",
                                     approved=True)
            run.assert_not_called()
            self.assertEqual([call.args[0].name for call in download.call_args_list], [
                f"AMDNR-v{self.host}.zip", prepare.community.ARCHIVE])
            model_sha = digest(self.model.read_bytes())
            model_name = f"{prepare.check.PRIVATE}/data/nr-{model_sha}.dll"
            self.assertEqual(report["hashes"][model_name], model_sha)
            self.assertEqual(report["model"], {"sha256": model_sha, "file_version": "310.9.20.0"})
            self.assertFalse(report["vendor_model_import_verified"])
            self.assertFalse(report["rendering_verified"])
            moved = self.root / "promoted"
            self.workspace.rename(moved)
            verified = prepare.verify_prepared(moved, self.host, self.version, proton=self.proton, model=self.model)
            self.assertEqual(verified["payload"], str(moved / prepare.PAYLOAD))
            with self.assertRaisesRegex(ValueError, "does not match the selected"):
                prepare.verify_prepared(moved, "0.3.5.8.30", self.version, proton=self.proton)
            (Path(verified["payload"]) / "files" / model_name).write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "Unexpected SHA256"):
                prepare.verify_prepared(moved, self.host, self.version, proton=self.proton)


if __name__ == "__main__":
    unittest.main()
