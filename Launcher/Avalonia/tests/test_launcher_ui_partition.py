"""Regression guards for the split Linux runtime-family UI.

These source-contract checks complement the Avalonia build and backend safety
tests. They catch accidental reintroduction of newer versions in the legacy
selector or coupling optional add-on operations to bridge installation.
"""
import unittest
from pathlib import Path


WINDOW = Path(__file__).resolve().parents[1] / "MainWindow.cs"


class RuntimeFamilyUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ui = WINDOW.read_text(encoding="utf-8")

    def test_legacy_selector_does_not_append_neuralhub_versions(self):
        self.assertIn('new Version(0, 6, 0)', self.ui)
        self.assertIn('Version.TryParse(x, out var parsed)', self.ui)
        self.assertNotIn('newerRuntimeChoices', self.ui)
        self.assertIn('LEGACY DANIEL  /  0.6.0 AND OLDER', self.ui)
        self.assertIn('AMDNR / OPTISCALER  ·  SHARED GAME HOST', self.ui)
        self.assertIn('USE NATIVE AMDNR (lmxxf)', self.ui)
        self.assertIn('.Where(x => x != "lmxxf" && x != "latest")', self.ui)

    def test_neuralhub_has_independent_selector_and_controls(self):
        self.assertIn('new[] { "0.8.0", "0.9.0" }', self.ui)
        self.assertIn('neuralVersionPicker.SelectionChanged', self.ui)
        self.assertIn('neuralHubCard.IsVisible = is09;', self.ui)
        self.assertIn('neuralHubAdvancedExpander.IsVisible = is09;', self.ui)
        self.assertIn('In-game NeuralHub rendering: NOT VERIFIED', self.ui)

    def test_shared_steam_options_are_preloadable_and_not_legacy_only(self):
        self.assertIn('STEAM LAUNCH OPTIONS  /  SHARED GAME INTEGRATION', self.ui)
        self.assertIn('_ = PreviewSteam();', self.ui)
        self.assertIn('string steamReadStatus = "unavailable";', self.ui)
        self.assertIn('copy.IsEnabled = bridgeInstalled', self.ui)
        self.assertIn('composeStatus == "already_configured"', self.ui)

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
