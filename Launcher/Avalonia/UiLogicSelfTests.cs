using System;
using System.Linq;

namespace Amdnr.Linux.Desktop;

/// <summary>
/// Dependency-free behavioral smoke checks for guided INI changes.
/// Run: dotnet run --project Launcher/Avalonia/Amdnr.Avalonia.csproj -- --selftest-ui
/// Does not start the UI, modify a game, or read/write launcher preferences.
/// </summary>
internal static class UiLogicSelfTests
{
    internal static int Run()
    {
        try
        {
            CheckIniPreservation();
            CheckInvalidChangeRefused();
            CheckDuplicateKeysIgnored();
            CheckLanguageFallback();
            CheckRuntimeCatalog();
            CheckManagedRuntimeState();
            CheckPreservedAddonOverlayFeedback();
            CheckBackendProgress();
            Console.WriteLine("UI logic self-tests passed.");
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine("UI logic self-test FAILED: " + error);
            return 1;
        }
    }

    private static void Assert(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    private static void CheckIniPreservation()
    {
        var original = "; existing comment\r\n[DlssNr]\r\n" +
            "AmdLmxxfFastMode=true ; existing note\r\n" +
            "OtherKey=leave this exactly intact\r\n\r\n[Other]\r\n" +
            "AmdLmxxfFastMode=true\r\n";
        var setting = GuidedIniEditor.Read(original).Single();
        Assert(setting.Key == "AmdLmxxfFastMode", "Known key not discovered");
        var changed = GuidedIniEditor.PreviewChange(original, setting, "false");
        Assert(changed.Contains("AmdLmxxfFastMode=false ; existing note", StringComparison.Ordinal),
            "Setting was not changed or its inline comment was lost");
        Assert(changed.Contains("OtherKey=leave this exactly intact\r\n\r\n[Other]", StringComparison.Ordinal),
            "Unrelated keys or line endings changed");
        Assert(changed.EndsWith("[Other]\r\nAmdLmxxfFastMode=true\r\n", StringComparison.Ordinal),
            "Identical key in another section changed");
    }

    private static void CheckInvalidChangeRefused()
    {
        var input = "[DlssNr]\nAmdPlacement=pre\n";
        var setting = GuidedIniEditor.Read(input).Single();
        try
        {
            _ = GuidedIniEditor.PreviewChange(input, setting, "unsupported");
            throw new InvalidOperationException("Unsupported value accepted");
        }
        catch (ArgumentException) { }
        try
        {
            _ = GuidedIniEditor.PreviewChange("[DlssNr]\nAmdPlacement=post\n", setting, "post");
            throw new InvalidOperationException("Stale INI preview accepted");
        }
        catch (InvalidOperationException ex) when (ex.Message.Contains("changed", StringComparison.Ordinal)) { }
    }

    private static void CheckDuplicateKeysIgnored()
    {
        var input = "[DlssNr]\nAmdFaceDetail=true\nAmdFaceDetail=false\n";
        Assert(GuidedIniEditor.Read(input).Count == 0,
            "Ambiguous duplicate key was not excluded from guided editing");
    }

    private static void CheckRuntimeCatalog()
    {
        var catalog = BridgeRuntimeCatalog.Parse("""
            {"default":"new-host","hosts":[{"version":"new-host","runtime_choices":["lmxxf","0.7.1","latest"],
             "default_runtime":"lmxxf"}],"newer_runtime_options":[
             {"version":"2.12.3","name":"Future NeuralHub","installable":true,"reason":"Readiness checked at setup"},
             {"version":"2.13.5","name":"Missing bundle","installable":false,"reason":"No reviewed asset"},
             {"version":"2.16.0","name":"No approval flag"}]}
            """);
        Assert(catalog.DefaultHost == "new-host" && catalog.Hosts.Single().Runtimes.Contains("0.7.1"),
            "The UI filtered a catalog-approved legacy runtime or hardcoded the host");
        Assert(catalog.NeuralHub.Length == 3 && catalog.NeuralHub[0].Installable &&
            catalog.NeuralHub[0].Version == "2.12.3" && !catalog.NeuralHub[1].Installable &&
            !catalog.NeuralHub[2].Installable, "Future NeuralHub availability did not follow the backend catalog");
    }

    private static void CheckManagedRuntimeState()
    {
        using var doc = System.Text.Json.JsonDocument.Parse("""
            {"record_kind":"neuralhub","installed_runtime":"2.10.0","installed_host_version":"existing",
             "community_installed":true,"status":"needs_attention","recovery_pending":true,
             "prepared":true,"selected_runtime":"2.12.3","host_version":"new-host","rendering_verified":false}
            """);
        var state = doc.RootElement;
        Assert(BridgeRuntimeCatalog.MatchesPair(state, "existing", "2.10.0"), "Actual managed pair was lost");
        Assert(!BridgeRuntimeCatalog.MatchesPair(state, "new-host", "2.12.3"), "Preparation was conflated with installation");
        Assert(BridgeRuntimeCatalog.IsPrepared(state, "new-host", "2.12.3") &&
            !BridgeRuntimeCatalog.IsPrepared(state, "existing", "2.10.0"), "Prepared report was accepted for the wrong pair");
        Assert(BridgeRuntimeCatalog.RequiresRecovery(state), "Recovery state was lost");
    }

    private static void CheckPreservedAddonOverlayFeedback()
    {
        using var report = System.Text.Json.JsonDocument.Parse("""
            {"preserved_addon_overlays":["LICENSE","tools/wronggpu.dll",null,4,"license"]}
            """);
        var files = BridgeRuntimeCatalog.ReadStringArray(report.RootElement, "preserved_addon_overlays");
        Assert(files.SequenceEqual(new[] { "LICENSE", "tools/wronggpu.dll" }),
            "Verified add-on overlay results were not decoded for operation feedback");
        using var olderReport = System.Text.Json.JsonDocument.Parse("""{"installed":true}""");
        Assert(BridgeRuntimeCatalog.ReadStringArray(olderReport.RootElement, "preserved_addon_overlays").Length == 0,
            "Older backend results without overlay details were not accepted");
    }

    private sealed class InlineProgress(Action<string> update) : IProgress<string>
    {
        public void Report(string value) => update(value);
    }

    private static void CheckBackendProgress()
    {
        var directory = System.IO.Directory.CreateTempSubdirectory("amdnr-ui-selftest-");
        var script = System.IO.Path.Combine(directory.FullName, "backend-fixture.py");
        var ack = System.IO.Path.Combine(directory.FullName, "progress-received");
        System.IO.File.WriteAllText(script, """
            import json, sys, time
            from pathlib import Path
            if len(sys.argv) > 1 and sys.argv[1] == "--backend-info-json":
                print(json.dumps({"protocol": 2, "backend": "fixture",
                                  "python": "python3", "version": "test",
                                  "backend_sha256": "0" * 64}))
                sys.exit(0)
            print('Verifying fixture', file=sys.stderr, flush=True)
            ack = Path(sys.argv[1])
            for i in range(120):
                if ack.exists():
                    break
                time.sleep(0.05)
            print(json.dumps({'progress_seen': ack.exists(), 'argument': sys.argv[2]}))
            """);
        var saved = Environment.GetEnvironmentVariable("AMDNR_AVALONIA_BACKEND");
        try
        {
            Environment.SetEnvironmentVariable("AMDNR_AVALONIA_BACKEND", script);
            var backend = new Backend();
            var argument = "literal argument with spaces; not shell syntax";
            var progress = new InlineProgress(message =>
            {
                if (message == "Verifying fixture") System.IO.File.WriteAllText(ack, "received");
            });
            var result = backend.RunWithProgressAsync(new[] { ack, argument }, progress).GetAwaiter().GetResult();
            using var doc = System.Text.Json.JsonDocument.Parse(result.Output);
            Assert(result.ExitCode == 0 && result.Diagnostics == "Verifying fixture" &&
                doc.RootElement.GetProperty("progress_seen").GetBoolean() &&
                doc.RootElement.GetProperty("argument").GetString() == argument,
                "Backend progress was buffered, contaminated JSON, or changed the argument");
        }
        finally
        {
            Environment.SetEnvironmentVariable("AMDNR_AVALONIA_BACKEND", saved);
            System.IO.File.Delete(script);
            System.IO.File.Delete(ack);
            directory.Delete();
        }
    }

    private static void CheckLanguageFallback()
    {
        const string unknown = "an_untranslated_future_key";
        Assert(UiLanguage.Translate(unknown) == unknown, "Unknown localization key was changed");
    }
}
