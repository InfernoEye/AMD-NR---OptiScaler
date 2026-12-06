using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace Amdnr.Linux.Desktop;

internal sealed record BackendCommandResult(int ExitCode, string Output, string Diagnostics)
{
    internal string FailureMessage()
    {
        if (!string.IsNullOrWhiteSpace(Output))
        {
            try
            {
                using var document = JsonDocument.Parse(Output);
                var root = document.RootElement;
                return root.ValueKind == JsonValueKind.Object
                    ? BridgeRuntimeCatalog.ReadString(root, "error") ?? Output : Output;
            }
            catch (JsonException) { return Output; }
        }
        return string.IsNullOrWhiteSpace(Diagnostics) ? "Backend exited with code " + ExitCode : Diagnostics;
    }
}

/// <summary>Adapter to the independent, tested Linux installation manager.</summary>
public sealed class Backend
{
    private const int BackendProtocol = 2;
    private readonly string _script;
    private readonly Lazy<Task<string>> _identity;

    public Backend()
    {
        var overridePath = Environment.GetEnvironmentVariable("AMDNR_AVALONIA_BACKEND")
            ?? Environment.GetEnvironmentVariable("AMDNR_LINUX_BACKEND");
        var candidates = new[]
        {
            overridePath,
            Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "amdnr_launcher.py")),
            Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "../../../amdnr_launcher.py")),
            Path.GetFullPath(Path.Combine(Environment.CurrentDirectory, "Launcher/Avalonia/amdnr_launcher.py")),
            Path.GetFullPath(Path.Combine(Environment.CurrentDirectory, "amdnr_launcher.py")),
        };
        _script = candidates.FirstOrDefault(p => !string.IsNullOrEmpty(p) && File.Exists(p))
            ?? throw new FileNotFoundException(
                "Linux installer backend not found. Run from repository root or set AMDNR_AVALONIA_BACKEND.");
        _identity = new Lazy<Task<string>>(InspectBackendAsync);
    }

    private async Task<string> InspectBackendAsync()
    {
        var result = await RunCommandAsync(_script, new[] { "--backend-info-json" }, CancellationToken.None);
        if (result.ExitCode != 0)
            throw new InvalidOperationException("Incompatible launcher backend at " + _script + ": " + result.FailureMessage());
        using var doc = JsonDocument.Parse(result.Output);
        var root = doc.RootElement;
        if (!root.TryGetProperty("protocol", out var protocol) || !protocol.TryGetInt32(out var number) || number != BackendProtocol)
            throw new InvalidOperationException("Launcher/backend protocol mismatch. Use a matching package: " + _script);
        return "Backend protocol " + number + " · " + BridgeRuntimeCatalog.ReadString(root, "version") +
            Environment.NewLine + "Backend: " + BridgeRuntimeCatalog.ReadString(root, "backend") +
            Environment.NewLine + "Python: " + BridgeRuntimeCatalog.ReadString(root, "python") +
            Environment.NewLine + "Backend SHA-256: " + BridgeRuntimeCatalog.ReadString(root, "backend_sha256");
    }

    public Task<string> IdentityAsync(CancellationToken token = default) => _identity.Value.WaitAsync(token);

    public async Task<(int ExitCode, string Output)> RunAsync(
        IEnumerable<string> arguments, CancellationToken token = default)
    {
        await IdentityAsync(token);
        return await RunScriptAsync(_script, arguments, token);
    }

    // Structured commands return JSON on stdout and stage progress on stderr.
    internal async Task<BackendCommandResult> RunWithProgressAsync(IEnumerable<string> arguments,
        IProgress<string>? progress = null, CancellationToken token = default)
    {
        await IdentityAsync(token);
        return await RunCommandAsync(_script, arguments, token, progress);
    }

    // Only the reviewed read-only NeuralHub preview is exposed here.
    public Task<(int ExitCode, string Output)> PreviewNeuralHubAsync(
        string executable, string appId, string workspace, string proton, string existing,
        CancellationToken token = default)
    {
        var script = Path.Combine(Path.GetDirectoryName(_script)!, "tools", "neuralhub09_live_install.py");
        if (!File.Exists(script))
            throw new FileNotFoundException("NeuralHub preview backend is missing.", script);
        return RunScriptAsync(script, new[] {
            "--game", executable, "--appid", appId,
            "--payload", Path.Combine(workspace, "payload-v3"),
            "--linux-bundle", Path.Combine(workspace, "linux"),
            "--proton", proton, "--existing=" + existing, "--action", "preview"
        }, token);
    }

    private static async Task<(int ExitCode, string Output)> RunScriptAsync(
        string script, IEnumerable<string> arguments, CancellationToken token)
    {
        var result = await RunCommandAsync(script, arguments, token);
        // Never append stderr to successful JSON replies.
        return (result.ExitCode, result.ExitCode == 0 && !string.IsNullOrWhiteSpace(result.Output)
            ? result.Output : (result.Output + Environment.NewLine + result.Diagnostics).Trim());
    }

    private static async Task<BackendCommandResult> RunCommandAsync(string script,
        IEnumerable<string> arguments, CancellationToken token, IProgress<string>? progress = null)
    {
        using var process = new Process();
        process.StartInfo = new ProcessStartInfo
        {
            FileName = "python3",
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
        };
        process.StartInfo.ArgumentList.Add(script);
        foreach (var argument in arguments)
            process.StartInfo.ArgumentList.Add(argument);
        if (progress is not null)
            process.StartInfo.Environment["PYTHONUNBUFFERED"] = "1";
        process.Start();
        var output = process.StandardOutput.ReadToEndAsync(token);
        var errors = progress is null ? process.StandardError.ReadToEndAsync(token)
            : ReadProgressAsync(process.StandardError, progress, token);
        await process.WaitForExitAsync(token);
        return new BackendCommandResult(process.ExitCode, (await output).Trim(), (await errors).Trim());
    }

    private static async Task<string> ReadProgressAsync(StreamReader stream, IProgress<string> progress,
        CancellationToken token)
    {
        var recent = new Queue<string>();
        while (await stream.ReadLineAsync(token).ConfigureAwait(false) is { } line)
        {
            if (string.IsNullOrWhiteSpace(line)) continue;
            var message = line.Trim();
            if (message.Length > 1000) message = message[..1000];
            if (recent.Count == 20) recent.Dequeue();
            recent.Enqueue(message);
            progress.Report(message);
        }
        return string.Join(Environment.NewLine, recent);
    }

    public async Task<IReadOnlyList<IndexedGameEntry>> DifferentialGamesAsync(
        CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] { "--library-differential-json" }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var games = new List<IndexedGameEntry>();
        foreach (var item in document.RootElement.EnumerateArray())
        {
            var name = item.GetProperty("name").GetString();
            var folder = item.GetProperty("folder").GetString();
            if (string.IsNullOrWhiteSpace(name) || string.IsNullOrWhiteSpace(folder))
                continue;
            var artwork = item.TryGetProperty("artwork", out var art) &&
                art.ValueKind == JsonValueKind.String ? art.GetString() : null;
            var executable = item.TryGetProperty("executable", out var exe) &&
                exe.ValueKind == JsonValueKind.String ? exe.GetString() : null;
            games.Add(new IndexedGameEntry(
                new GameEntry(name, folder,
                    artwork is not null && File.Exists(artwork) ? artwork : null,
                    item.GetProperty("custom").GetBoolean()),
                executable is not null && File.Exists(executable) ? executable : null));
        }
        return games;
    }

    public async Task IndexLibraryExecutableAsync(string folder, string executable,
        CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(
            new[] { "--library-index-exe", folder, "--exe", executable }, token);
        if (exit != 0) throw new InvalidOperationException(output);
    }

    public async Task<IReadOnlyList<GameEntry>> GamesAsync(CancellationToken token = default)
    {
        var result = await RunAsync(new[] { "--list-json", "--download-artwork" }, token);
        if (result.ExitCode != 0)
            throw new InvalidOperationException(result.Output);
        using var document = JsonDocument.Parse(result.Output);
        var games = new List<GameEntry>();
        foreach (var item in document.RootElement.EnumerateArray())
        {
            var name = item.GetProperty("name").GetString();
            var folder = item.GetProperty("folder").GetString();
            if (string.IsNullOrWhiteSpace(name) || string.IsNullOrWhiteSpace(folder)
                || !Directory.Exists(folder))
                continue;
            var artwork = item.GetProperty("artwork").GetString();
            games.Add(new GameEntry(name, folder,
                artwork is not null && File.Exists(artwork) ? artwork : null));
        }
        return games;
    }

    public async Task<IReadOnlyList<GameEntry>> CustomGamesAsync()
    {
        var (exit, output) = await RunAsync(new[] { "--custom-games-json" });
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var games = new List<GameEntry>();
        foreach (var item in document.RootElement.EnumerateArray())
        {
            var name = item.GetProperty("name").GetString();
            var folder = item.GetProperty("folder").GetString();
            if (string.IsNullOrWhiteSpace(name) || string.IsNullOrWhiteSpace(folder))
                continue;
            var artwork = item.GetProperty("artwork").GetString();
            games.Add(new GameEntry(name, folder,
                artwork is not null && File.Exists(artwork) ? artwork : null, true));
        }
        return games;
    }

    public async Task AddCustomGameAsync(string folder, string name)
    {
        var (exit, output) = await RunAsync(new[] {
            "--add-custom-game", folder, "--custom-name", name
        });
        if (exit != 0) throw new InvalidOperationException(output);
    }

    public async Task RenameCustomGameAsync(string folder, string name)
    {
        var (exit, output) = await RunAsync(new[] {
            "--rename-custom-game", folder, "--custom-name", name
        });
        if (exit != 0) throw new InvalidOperationException(output);
    }

    public async Task RemoveCustomGameAsync(string folder)
    {
        var (exit, output) = await RunAsync(new[] {
            "--remove-custom-game", folder
        });
        if (exit != 0) throw new InvalidOperationException(output);
    }

    public async Task<IReadOnlyList<InstalledGameSummary>> InstalledGamesAsync(
        CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] { "--installed-games-json" }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var results = new List<InstalledGameSummary>();
        foreach (var row in document.RootElement.EnumerateArray())
        {
            string? StringValue(string name) =>
                row.TryGetProperty(name, out var item) &&
                item.ValueKind == JsonValueKind.String ? item.GetString() : null;
            var folder = StringValue("folder");
            var executable = StringValue("executable");
            if (string.IsNullOrWhiteSpace(folder) || string.IsNullOrWhiteSpace(executable))
                continue;
            results.Add(new InstalledGameSummary(
                StringValue("name") ?? Path.GetFileName(folder),
                folder, executable, StringValue("status") ?? "invalid_record",
                StringValue("alias"),
                row.GetProperty("tracked_files").GetInt32(),
                StringValue("source_archive"),
                row.GetProperty("custom").GetBoolean(), StringValue("record_kind"),
                StringValue("installed_runtime")));
        }
        return results;
    }

    public async Task<ExtensionInventory> ExtensionsAsync(string executable,
        CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(
            new[] { "--extensions-json", "--exe", executable }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var root = document.RootElement;
        var entries = root.GetProperty("plugins").EnumerateArray()
            .Select(item => new ExtensionEntry(
                item.GetProperty("name").GetString() ?? "",
                item.GetProperty("size").GetInt64(),
                item.TryGetProperty("managed", out var managed) && managed.GetBoolean(),
                item.TryGetProperty("modified", out var modified) && modified.GetBoolean()))
            .ToArray();
        bool? enabled = root.TryGetProperty("enabled", out var enabledNode) &&
            enabledNode.ValueKind is JsonValueKind.True or JsonValueKind.False
            ? enabledNode.GetBoolean() : null;
        return new ExtensionInventory(
            root.GetProperty("folder").GetString() ?? "",
            entries, enabled,
            root.GetProperty("ini_present").GetBoolean());
    }

    public async Task<string> PrepareMochiFromCommunityAsync(string executable,
        CancellationToken token = default)
    {
        // Explicit opt-in is handled by the user's dedicated button action.
        var (exit, output) = await RunAsync(new[] {
            "--auto-prepare-mochi-model", "--accept-community-source",
            "--exe", executable }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var doc = JsonDocument.Parse(output);
        var models = doc.RootElement.GetProperty("models");
        var report = new StringBuilder("Verified Mochi model prepared from opt-in community source.");
        foreach (var model in models.EnumerateObject())
        {
            var bytes = model.Value.GetProperty("bytes").GetInt64();
            report.AppendLine();
            report.Append(model.Name).Append(": ")
                .Append((bytes / (1024.0 * 1024)).ToString("F1"))
                .Append(" MiB");
        }
        return report.ToString();
    }

    public async Task<string> PrepareMochiModelAsync(string executable, string localSource,
        CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] {
            "--prepare-mochi-model", localSource, "--exe", executable }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var doc = JsonDocument.Parse(output);
        var models = doc.RootElement.GetProperty("models");
        var report = new StringBuilder("Verified Mochi model preparation completed.");
        foreach (var model in models.EnumerateObject())
        {
            var bytes = model.Value.GetProperty("bytes").GetInt64();
            report.AppendLine();
            report.Append(model.Name).Append(": ")
                .Append((bytes / (1024.0 * 1024)).ToString("F1"))
                .Append(" MiB (SHA-256 verified per model weight)");
        }
        return report.ToString();
    }

    public async Task<string> RuntimeDiagnosticsAsync(string executable,
        CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(
            new[] { "--runtime-diagnostics-json", "--exe", executable }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var doc = JsonDocument.Parse(output);
        var root = doc.RootElement;
        var files = root.GetProperty("files");
        bool Exists(string name) => files.GetProperty(name).GetProperty("exists").GetBoolean();
        var report = new StringBuilder();
        report.AppendLine("Game runtime folder: " +
            root.GetProperty("folder").GetString());
        foreach (var name in new[] {
            "MochizukiNrRuntime.dll", "dlssnr-amd/dlssnr.bin",
            "dlssnr_amd_pass1.dll", "dlssnr_amd_pass2.dll",
            "dlssnr_amd_pass3.dll", "dlssnr_on_amd_weights.bin",
            "LmxxfNrRuntime.dll", "LmxxfNrRuntime.pak" })
            report.AppendLine((Exists(name) ? "FOUND  " : "MISSING  ") + name);
        bool mochiDll = root.GetProperty("mochi_runtime_present").GetBoolean();
        bool mochiModel = root.GetProperty("mochi_model_present").GetBoolean();
        bool mochiShaders = root.GetProperty("mochi_shader_dir_present").GetBoolean();
        bool mochiAco = root.GetProperty("mochi_aco_dir_present").GetBoolean();
        report.AppendLine("Mochi native DLL present: " + (mochiDll ? "yes" : "no"));
        report.AppendLine("Mochi locally extracted model present: " + (mochiModel ? "yes" : "no"));
        report.AppendLine("Mochi shader directory present: " + (mochiShaders ? "yes" : "no"));
        report.AppendLine("Mochi ACO directory present: " + (mochiAco ? "yes" : "no"));
        report.AppendLine("Legacy dlssnr-amd.asi is NOT required by current Mochi native DLL releases.");
        if (mochiDll && !mochiModel)
            report.AppendLine("MOCHI SETUP INCOMPLETE: Runtime DLL exists but dlssnr-amd/dlssnr.bin is missing. " +
                "This model must be prepared locally from a verified user-supplied NVIDIA source. " +
                "Installing the component ZIP alone does not provide extracted model weights.");
        if (mochiDll && mochiModel)
            report.AppendLine("Mochi DLL and model are present; in-game initialization is still unverified.");
        report.AppendLine("Daniel pass DLL set complete: " +
            (root.GetProperty("daniel_pass_present").GetBoolean() ? "yes" : "no"));
        report.AppendLine("Daniel weights present: " +
            (root.GetProperty("daniel_weights_present").GetBoolean() ? "yes" : "no"));
        foreach (var component in root.GetProperty("components").EnumerateArray())
        {
            report.AppendLine("Installed record: " + component.GetProperty("asset").GetString());
            report.AppendLine("Cached ZIP available: " +
                (component.GetProperty("cached_archive_present").GetBoolean() ? "yes" : "no"));
            report.AppendLine("Runtime-like files inside official ZIP:");
            foreach (var path in component.GetProperty("archive_candidates").EnumerateArray())
                report.AppendLine("  ZIP: " + path.GetString());
            report.AppendLine("Runtime-like files installed/managed:");
            foreach (var path in component.GetProperty("runtime_paths").EnumerateArray())
                report.AppendLine("  FILE: " + path.GetString());
        }
        report.AppendLine("File presence does not guarantee Proton runtime compatibility.");
        return report.ToString();
    }

    public async Task<IReadOnlyList<ReleaseEntry>> ComponentsAsync(
        CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] { "--components-json" }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var results = new List<ReleaseEntry>();
        foreach (var item in document.RootElement.EnumerateArray())
            results.Add(new ReleaseEntry(
                item.GetProperty("tag").GetString() ?? "",
                item.GetProperty("name").GetString() ?? "",
                item.GetProperty("asset").GetString() ?? "",
                item.GetProperty("bytes").GetInt64(),
                item.GetProperty("prerelease").GetBoolean()));
        return results;
    }

    public async Task<IReadOnlyList<ManagedComponent>> InstalledComponentsAsync(
        string executable, CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(
            new[] { "--installed-components-json", "--exe", executable }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        return document.RootElement.EnumerateArray()
            .Select(item => new ManagedComponent(
                item.GetProperty("asset").GetString() ?? "",
                item.GetProperty("tag").GetString() ?? "",
                item.GetProperty("files").GetInt32(),
                item.GetProperty("modified").EnumerateArray()
                    .Select(x => x.GetString() ?? "").ToArray()))
            .ToArray();
    }

    public async Task<ComponentPreview> PreviewComponentAsync(string executable,
        string tag, string asset, CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] {
            "--component-preview", tag, "--component-asset", asset,
            "--exe", executable }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var root = document.RootElement;
        return new ComponentPreview(
            root.GetProperty("asset").GetString() ?? "",
            root.GetProperty("files").EnumerateArray()
                .Select(x => x.GetString() ?? "").ToArray(),
            root.GetProperty("conflicts").EnumerateArray()
                .Select(x => x.GetString() ?? "").ToArray(),
            root.GetProperty("installable").GetBoolean(),
            root.GetProperty("extracted_bytes").GetInt64(),
            root.GetProperty("safety_limit_exceeded").GetBoolean(),
            root.GetProperty("file_count").GetInt32(),
            root.GetProperty("conflict_count").GetInt32(),
            root.GetProperty("replaceable_count").GetInt32(),
            root.GetProperty("too_many_files").GetBoolean(),
            root.GetProperty("identical_count").GetInt32(),
            root.GetProperty("new_file_count").GetInt32(),
            root.GetProperty("largest_files").EnumerateArray()
                .Select(x => new ComponentFileSize(
                    x.GetProperty("name").GetString() ?? "",
                    x.GetProperty("bytes").GetInt64())).ToArray(),
            root.GetProperty("managed_conflicts").EnumerateArray()
                .Select(x => x.GetString() ?? "").ToArray());
    }

    public async Task InstallComponentAsync(string executable, string tag,
        string asset, bool replaceConflicts = false, CancellationToken token = default)
    {
        var args = new List<string> {
            "--install-component", tag, "--component-asset", asset,
            "--exe", executable };
        if (replaceConflicts) args.Add("--replace-component-conflicts");
        var (exit, output) = await RunAsync(args, token);
        if (exit != 0) throw new InvalidOperationException(output);
    }

    public async Task RemoveComponentAsync(string executable, string asset,
        CancellationToken token = default, bool backupModified = false, bool forceRemove = false)
    {
        var args = new List<string> { "--remove-component", asset, "--exe", executable };
        if (backupModified) args.Add("--backup-modified-component");
        if (forceRemove) args.Add("--force-remove-component");
        var (exit, output) = await RunAsync(args, token);
        if (exit != 0) throw new InvalidOperationException(output);
    }

    public async Task<IniSaveResult> SetExtensionLoaderAsync(string exe, string previousSha,
        bool enabled, CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] {
            "--set-extension-loader", enabled ? "true" : "false",
            "--ini-expected-sha", previousSha, "--exe", exe }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var root = document.RootElement;
        return new IniSaveResult(root.GetProperty("status").GetString() ?? "",
            root.GetProperty("backup").GetString() ?? "",
            root.GetProperty("sha256").GetString() ?? "");
    }

    public async Task ImportExtensionAsync(string exe, string source,
        CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] {
            "--import-extension", source, "--exe", exe }, token);
        if (exit != 0) throw new InvalidOperationException(output);
    }

    public async Task RemoveExtensionAsync(string exe, string name,
        CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] {
            "--remove-managed-extension", name, "--exe", exe }, token);
        if (exit != 0) throw new InvalidOperationException(output);
    }

    public async Task<LauncherSettings> SettingsAsync(CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] { "--settings-json" }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var root = document.RootElement;
        return new LauncherSettings(
            root.GetProperty("default_alias").GetString() ?? "dxgi.dll",
            root.GetProperty("download_directory").GetString() ?? "",
            root.GetProperty("show_prereleases").GetBoolean());
    }

    public async Task<LauncherSettings> SaveSettingsAsync(LauncherSettings settings,
        CancellationToken token = default)
    {
        var payload = JsonSerializer.Serialize(new
        {
            default_alias = settings.DefaultAlias,
            download_directory = settings.DownloadDirectory,
            show_prereleases = settings.ShowPrereleases,
        });
        var encoded = Convert.ToBase64String(Encoding.UTF8.GetBytes(payload));
        var (exit, output) = await RunAsync(new[] { "--save-settings-base64", encoded }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        return await SettingsAsync(token);
    }

    public async Task<IniSnapshot> ReadIniAsync(string exe, CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] { "--ini-json", "--exe", exe }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var root = document.RootElement;
        var sections = root.GetProperty("sections").EnumerateArray()
            .Select(s => new IniSection(
                s.GetProperty("name").GetString() ?? "(Unnamed)",
                s.GetProperty("keys").EnumerateArray()
                    .Select(k => k.GetString() ?? "").ToArray())).ToArray();
        return new IniSnapshot(root.GetProperty("path").GetString() ?? "",
            root.GetProperty("text").GetString() ?? "",
            root.GetProperty("sha256").GetString() ?? "", sections);
    }

    public async Task<IniSaveResult> SaveIniAsync(string exe, string previousSha,
        string content, CancellationToken token = default)
    {
        var bytes = Encoding.UTF8.GetBytes(content);
        if (bytes.Length > 512 * 1024) throw new InvalidOperationException("INI too large");
        // Avoid Linux's per-argument size limit for real-world INI files.
        // Path.GetTempFileName creates an exclusive temporary file; the backend
        // validates its type and size and this code deletes it on completion.
        var temp = Path.GetTempFileName();
        try
        {
            await File.WriteAllBytesAsync(temp, bytes, token);
            var (exit, output) = await RunAsync(new[] {
                "--save-ini-source", temp, "--ini-expected-sha", previousSha, "--exe", exe
            }, token);
            if (exit != 0) throw new InvalidOperationException(output);
            using var document = JsonDocument.Parse(output);
            var root = document.RootElement;
            return new IniSaveResult(root.GetProperty("status").GetString() ?? "",
                root.GetProperty("backup").GetString() ?? "",
                root.GetProperty("sha256").GetString() ?? "");
        }
        finally { File.Delete(temp); }
    }

    public async Task<InstallationReport> InstallationAsync(string executable)
    {
        var (exit, output) = await RunAsync(new[] { "--installation-json", "--exe", executable });
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var record = document.RootElement;
        string? ReadString(string name) =>
            record.TryGetProperty(name, out var item) && item.ValueKind == JsonValueKind.String
                ? item.GetString() : null;
        int ReadInt(string name) => record.TryGetProperty(name, out var item) &&
            item.ValueKind == JsonValueKind.Number ? item.GetInt32() : 0;
        return new InstallationReport(
            record.GetProperty("installed").GetBoolean(), ReadString("status") ?? "unknown",
            ReadString("alias"), ReadString("source_archive"), ReadString("source_sha256"),
            ReadInt("files"), ReadInt("verified"), ReadInt("missing"), ReadInt("modified"),
            ReadInt("backups_missing"), ReadString("error"));
    }

    public async Task<string?> SavedExecutableAsync(string folder)
    {
        var (exit, output) = await RunAsync(new[] { "--saved-exe", folder });
        if (exit != 0) throw new InvalidOperationException(output);
        return string.IsNullOrWhiteSpace(output) ? null : output;
    }

    public async Task RememberExecutableAsync(string folder, string executable)
    {
        var (exit, output) = await RunAsync(new[]
            { "--remember-exe", folder, "--exe", executable });
        if (exit != 0) throw new InvalidOperationException(output);
    }

    public async Task<ExecutableScan> ScanExecutablesAsync(
        string gameFolder, CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] { "--exe-scan-json", gameFolder }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var root = document.RootElement;
        var results = new List<ExecutableEntry>();
        foreach (var item in root.GetProperty("candidates").EnumerateArray())
        {
            var path = item.GetProperty("path").GetString();
            if (string.IsNullOrWhiteSpace(path) || !File.Exists(path)) continue;
            results.Add(new ExecutableEntry(path,
                item.GetProperty("recommended").GetBoolean(),
                item.GetProperty("suspicious").GetBoolean(),
                item.GetProperty("auto_select").GetBoolean()));
        }
        var native = root.GetProperty("native").EnumerateArray()
            .Select(x => x.GetString() ?? "").Where(x => x.Length > 0).ToArray();
        var steam = root.TryGetProperty("steam_launch", out var launch)
            && launch.ValueKind == JsonValueKind.Object ? launch : default;
        var preferred = steam.ValueKind == JsonValueKind.Object &&
            steam.TryGetProperty("selected", out var target) &&
            target.ValueKind == JsonValueKind.String ? target.GetString() : null;
        var steamReason = steam.ValueKind == JsonValueKind.Object &&
            steam.TryGetProperty("reason", out var cause) &&
            cause.ValueKind == JsonValueKind.String ? cause.GetString() : null;
        var missingWindows = steam.ValueKind == JsonValueKind.Object &&
            steam.TryGetProperty("windows_missing", out var missing) &&
            missing.ValueKind == JsonValueKind.Array
            ? missing.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String)
                .Select(x => x.GetString() ?? "").Where(x => x.Length > 0).ToArray()
            : Array.Empty<string>();
        return new ExecutableScan(results, native,
            root.GetProperty("reason").GetString() ?? "unknown",
            root.GetProperty("partial").GetBoolean(), preferred, steamReason,
            missingWindows);
    }

    public Task<IReadOnlyList<LibraryAuditEntry>> AuditLibraryAsync(
        CancellationToken token = default)
        => ReadLibraryAuditAsync("--library-audit-json", token);

    public Task<IReadOnlyList<LibraryAuditEntry>> SavedLibraryAuditAsync(
        CancellationToken token = default)
        => ReadLibraryAuditAsync("--library-audit-cache-json", token);

    private async Task<IReadOnlyList<LibraryAuditEntry>> ReadLibraryAuditAsync(
        string command, CancellationToken token)
    {
        var (exit, output) = await RunAsync(new[] { command }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var entries = new List<LibraryAuditEntry>();
        foreach (var item in document.RootElement.EnumerateArray())
        {
            var folder = item.GetProperty("folder").GetString();
            if (string.IsNullOrWhiteSpace(folder)) continue;
            entries.Add(new LibraryAuditEntry(
                folder,
                item.GetProperty("status").GetString() ?? "scan_error",
                item.TryGetProperty("executable", out var exe) &&
                    exe.ValueKind == JsonValueKind.String ? exe.GetString() : null,
                item.GetProperty("installed_record").GetBoolean(),
                item.GetProperty("custom").GetBoolean(),
                item.TryGetProperty("source", out var source) &&
                    source.ValueKind == JsonValueKind.String ? source.GetString() : null));
        }
        return entries;
    }

    public async Task<SteamUserOptions> SteamUserOptionsAsync(
        string folder, string alias, CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(
            new[] { "--steam-user-options-json", folder, "--alias", alias }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var root = document.RootElement;
        string? ReadString(string name) =>
            root.TryGetProperty(name, out var item) &&
            item.ValueKind == JsonValueKind.String ? item.GetString() : null;
        return new SteamUserOptions(ReadString("status") ?? "unavailable",
            ReadString("existing"), ReadString("preview"),
            ReadString("compose_status"));
    }

    public async Task<IReadOnlyList<ExecutableEntry>> ExecutablesAsync(
        string gameFolder, CancellationToken token = default)
        => (await ScanExecutablesAsync(gameFolder, token)).Candidates;

    public async Task<IReadOnlyList<ReleaseEntry>> ReleasesAsync(CancellationToken token = default)
    {
        var (exit, output) = await RunAsync(new[] { "--releases-json" }, token);
        if (exit != 0) throw new InvalidOperationException(output);
        using var document = JsonDocument.Parse(output);
        var releases = new List<ReleaseEntry>();
        foreach (var item in document.RootElement.EnumerateArray())
        {
            releases.Add(new ReleaseEntry(
                item.GetProperty("tag").GetString() ?? "",
                item.GetProperty("name").GetString() ?? "",
                item.GetProperty("asset").GetString() ?? "",
                item.GetProperty("bytes").GetInt64(),
                item.GetProperty("prerelease").GetBoolean()));
        }
        return releases;
    }

}

public sealed record SteamUserOptions(string Status, string? Existing,
    string? Preview, string? ComposeStatus);

public sealed record InstalledGameSummary(string Name, string Folder,
    string Executable, string Status, string? Alias, int TrackedFiles,
    string? SourceArchive, bool Custom, string? RecordKind = null, string? Runtime = null);

public sealed record ManagedComponent(string Asset, string Tag, int FileCount,
    IReadOnlyList<string> Modified);
public sealed record ComponentFileSize(string Name, long Bytes);
public sealed record ComponentPreview(string Asset, IReadOnlyList<string> Files,
    IReadOnlyList<string> Conflicts, bool Installable, long ExtractedBytes,
    bool SafetyLimitExceeded, int FileCount, int ConflictCount, int ReplaceableCount, bool TooManyFiles,
    int IdenticalCount, int NewFileCount, IReadOnlyList<ComponentFileSize> LargestFiles,
    IReadOnlyList<string> ManagedConflicts);

public sealed record ExtensionEntry(string Name, long Bytes, bool Managed, bool Modified);
public sealed record ExtensionInventory(string Folder,
    IReadOnlyList<ExtensionEntry> Plugins, bool? Enabled, bool IniPresent);

public sealed record LauncherSettings(string DefaultAlias, string DownloadDirectory,
    bool ShowPrereleases);

public sealed record IniSection(string Name, IReadOnlyList<string> Keys);
public sealed record IniSnapshot(string Path, string Text, string Sha256,
    IReadOnlyList<IniSection> Sections);
public sealed record IniSaveResult(string Status, string Backup, string Sha256);

public sealed record GameEntry(string Name, string Folder, string? Artwork, bool Custom = false);

public sealed record IndexedGameEntry(GameEntry Game, string? Executable);

public sealed record LibraryAuditEntry(string Folder, string Status, string? Executable,
    bool InstalledRecord, bool Custom, string? Source);

public sealed record InstallationReport(bool Installed, string Status, string? Alias,
    string? SourceArchive, string? SourceSha256, int Files, int Verified,
    int Missing, int Modified, int BackupsMissing, string? Error);


public sealed record ExecutableScan(IReadOnlyList<ExecutableEntry> Candidates,
    IReadOnlyList<string> NativeFiles, string Reason, bool Partial,
    string? SteamPreferred, string? SteamReason,
    IReadOnlyList<string> SteamMissingWindows);

public sealed record ExecutableEntry(string Path, bool Recommended, bool Suspicious, bool AutoSelect)
{
    public override string ToString() =>
        (Recommended ? "★  " : Suspicious ? "⚠  " : "") + Path;
}


public sealed record ReleaseEntry(string Tag, string Name, string Asset, long Bytes, bool Prerelease)
{
    public override string ToString() => $"{Name}  ·  {Asset}  ({Bytes / (1024.0 * 1024):F0} MiB){(Prerelease ? " · prerelease" : "")}";
}

