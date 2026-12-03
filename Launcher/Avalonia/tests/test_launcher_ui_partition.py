"""Regression guards for the split Linux runtime-family UI.

These source-contract checks complement the Avalonia build and UI self-tests.
They cover catalog and lifecycle wiring, the shared Steam preview, and the
separation of optional add-on operations from bridge installation.
"""
import unittest
from pathlib import Path


WINDOW = Path(__file__).resolve().parents[1] / "MainWindow.cs"


class RuntimeFamilyUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ui = WINDOW.read_text(encoding="utf-8")
        cls.setup = cls.ui.split("private void AddGameInstallPanel", 1)[1].split(
            "private void ShowLegacyInstall", 1)[0]

    def test_legacy_selector_excludes_modern_catalog_entries_without_a_version_cutoff(self):
        catalog = self.setup.split("async Task LoadHosts()", 1)[1].split(
            "async Task LoadOptionalAddons()", 1)[0]
        legacy = self.setup.split("string[] LegacyRuntimes(string host)", 1)[1].split(
            "bool IsSelectedLegacy()", 1)[0]
        self.assertIn('BridgeRuntimeCatalog.Parse(result.Output)', catalog)
        self.assertIn('runtimeByHost[host.Version] = host.Runtimes', catalog)
        self.assertIn('DisplayRuntimes(host)', legacy)
        self.assertIn('x is not ("lmxxf" or "latest")', legacy)
        self.assertIn('!((hostCatalog?.NeuralHub.Any(option => option.Version == x))', legacy)
        self.assertNotIn("Version.TryParse", legacy)
        self.assertIn('legacyPicker.ItemsSource = LegacyRuntimes(host)', self.setup)

    def test_neuralhub_has_catalog_driven_selector_and_guarded_lifecycle(self):
        controls = self.setup.split("var neural = SelectedNeural();", 1)[1].split(
            "string steamReadStatus", 1)[0]
        lifecycle = self.setup.split("async Task ManageNeuralHub(string action)", 1)[1].split(
            "async Task RunInstall", 1)[0]
        self.assertIn('neuralVersionPicker.ItemsSource = hostCatalog.NeuralHub', self.setup)
        self.assertNotIn('new[] { "0.8.0", "0.9.0" }', self.setup)
        self.assertIn('neuralPreparationKnown && neural?.Installable == true', controls)
        self.assertIn('neuralSetup.IsEnabled = neuralWritable &&', controls)
        self.assertIn('neuralProvisionPhase == "manager_closed" && neuralStageVerified', controls)
        self.assertIn('neuralPrepare.IsEnabled = neuralWritable && neuralApproval.IsChecked == true;', controls)
        self.assertIn('neuralManager.IsEnabled = neuralWritable && managerReady && !neuralHipDirty && neuralApproval.IsChecked == true;', controls)
        self.assertIn('actualInstalledHost == Host() && actualInstalledRuntime == neural?.Version', controls)
        self.assertIn('neuralSetup.Content = sameNeuralPair && neuralPrepared ? "3. REPAIR NEURALHUB"', controls)
        self.assertIn('bridgeStatusKnown && migrationPending', controls)
        self.assertIn('neuralRemoveApproval.IsChecked == true', controls)
        for action, button in (("prepare", "Prepare"), ("manager", "Manager"), ("setup", "Setup"),
                               ("remove", "Remove"), ("recover", "Recover")):
            self.assertIn(f'neural{button}.Click += async (_, _) => await ManageNeuralHub("{action}")',
                          self.setup)
        self.assertIn('RunWithProgressAsync(args, progress)', lifecycle)
        self.assertIn('phase is not ("manager_ready" or "manager_closed" or "prepared")', lifecycle)
        self.assertIn('"--bridge-launch-neuralhub-manager"', lifecycle)
        self.assertIn('"--bridge-neuralhub-smoke"', lifecycle)
        self.assertIn('neuralSmoke.Click += async (_, _) => await ManageNeuralHub("smoke")', self.setup)
        self.assertIn('actualInstalledRuntime != version || actualInstalledHost != host', lifecycle)
        self.assertIn('rendering is not verified', lifecycle)

    def test_neuralhub_approval_survives_intermediate_steps(self):
        lifecycle = self.setup.split("async Task ManageNeuralHub(string action)", 1)[1].split(
            "async Task RunInstall", 1)[0]
        self.assertIn("var provisioning = preparing || launchingManager;", lifecycle)
        self.assertIn("if (!provisioning) neuralApproval.IsChecked = false;", lifecycle)
        self.assertNotIn("\n                neuralApproval.IsChecked = false;", lifecycle)
        self.assertIn("neuralProton.TextChanged += (_, _) => neuralApproval.IsChecked = false;", self.setup)
        self.assertIn("neuralModel.TextChanged += (_, _) => neuralApproval.IsChecked = false;", self.setup)

    def test_shared_steam_preview_loads_after_managed_status_for_both_families(self):
        preview = self.setup.split("async Task PreviewSteam", 1)[1].split(
            "async Task Check()", 1)[0]
        status = self.setup.split("async Task Check()", 1)[1].split(
            "async Task CheckNeuralPreparation()", 1)[0]
        self.assertIn('await Check();', self.setup.split("async Task LoadHosts()", 1)[1].split(
            "async Task LoadOptionalAddons()", 1)[0])
        self.assertLess(status.index('bridgeStatusKnown = true'), status.index('PreviewSteam()'))
        self.assertIn('"--bridge-steam-preview-json", "--exe", gameExe', preview)
        self.assertNotIn('"--bridge-runtime"', preview)
        self.assertIn('copy.IsEnabled = bridgeInstalled && !string.IsNullOrWhiteSpace(finalText)', preview)
        self.assertIn('composeStatus == "already_configured"', preview)

    def test_shared_addons_do_not_implicitly_install_legacy_bridge(self):
        self.assertIn('SHARED GAME ADD-ONS  /  LEGACY + NEURALHUB', self.ui)
        self.assertIn('RunInstall(addonsOnly: true)', self.ui)
        self.assertIn('if (!addonsOnly && !bridgeInstalled)', self.ui)
        self.assertIn('if (!addonsOnly && !RuntimeAvailable())', self.ui)
        self.assertIn('PreviewComponentAsync(', self.ui)
        self.assertIn('InstallComponentAsync(', self.ui)
        self.assertIn('RemoveComponentAsync(', self.ui)
        self.assertIn('backupModifiedApproval.IsChecked', self.ui)

    def test_addon_apply_is_single_stable_action(self):
        page = self.ui.split("private void AddGameInstallPanel", 1)[1]
        page = page.split("private void ShowLegacyInstall", 1)[0]
        self.assertEqual(page.count('Button("APPLY CHANGES", true)'), 1)
        self.assertNotIn("replaceAddonNow", page)
        self.assertNotIn("ReviewPendingAddons", page)
        self.assertIn("toggle.IsCheckedChanged += (_, _) => Buttons();", page)
        self.assertIn("backupModified: previous.Modified.Count > 0", page)
        self.assertIn("replaceConflicts: replacement", page)

    def test_shared_catalog_is_still_the_existing_component_catalog(self):
        self.assertIn('await _backend.ComponentsAsync()', self.ui)
        self.assertIn('await _backend.InstalledComponentsAsync(gameExe)', self.ui)
        self.assertIn('preview.ManagedConflicts.Count > 0', self.ui)
        self.assertIn('replaceConflicts: replacement', self.ui)
        self.assertIn('ShowExtensions()', self.ui)


if __name__ == "__main__":
    unittest.main()
