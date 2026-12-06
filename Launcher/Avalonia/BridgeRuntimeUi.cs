using System.Text.Json;

namespace Amdnr.Linux.Desktop;

internal sealed record BridgeHostChoice(string Version, string[] Runtimes, string? DefaultRuntime);

internal sealed record NeuralHubChoice(string Version, string Name, bool Installable, string Reason)
{
    public override string ToString() => Installable ? Name : Name + " · unavailable";
}

internal sealed record BridgeRuntimeCatalog(string DefaultHost, BridgeHostChoice[] Hosts,
    NeuralHubChoice[] NeuralHub)
{
    internal static BridgeRuntimeCatalog Parse(string raw)
    {
        using var document = JsonDocument.Parse(raw);
        var root = document.RootElement;
        var hosts = root.GetProperty("hosts").EnumerateArray().Select(entry =>
        {
            var version = ReadString(entry, "version");
            if (string.IsNullOrWhiteSpace(version)) throw new JsonException("Host version is missing.");
            var runtimes = entry.GetProperty("runtime_choices").EnumerateArray()
                .Select(x => x.GetString()).OfType<string>().Where(x => !string.IsNullOrWhiteSpace(x))
                .Distinct(StringComparer.Ordinal).ToArray();
            return new BridgeHostChoice(version, runtimes, ReadString(entry, "default_runtime"));
        }).ToArray();
        if (hosts.Length == 0) throw new JsonException("No reviewed AMDNR hosts.");
        var neuralHub = root.TryGetProperty("newer_runtime_options", out var options)
            ? options.EnumerateArray().Select(entry =>
            {
                var version = ReadString(entry, "version");
                if (string.IsNullOrWhiteSpace(version)) throw new JsonException("NeuralHub version is missing.");
                return new NeuralHubChoice(version, ReadString(entry, "name") ?? "Daniel NeuralHub " + version,
                    ReadFlag(entry, "installable"), ReadString(entry, "reason") ?? "");
            }).DistinctBy(entry => entry.Version).ToArray()
            : Array.Empty<NeuralHubChoice>();
        return new BridgeRuntimeCatalog(ReadString(root, "default") ?? hosts[0].Version, hosts, neuralHub);
    }

    internal static string? ReadString(JsonElement root, string key) =>
        root.TryGetProperty(key, out var item) && item.ValueKind == JsonValueKind.String ? item.GetString() : null;

    internal static string[] ReadStringArray(JsonElement root, string key) =>
        root.TryGetProperty(key, out var item) && item.ValueKind == JsonValueKind.Array
            ? item.EnumerateArray().Where(value => value.ValueKind == JsonValueKind.String)
                .Select(value => value.GetString()!).Where(value => !string.IsNullOrWhiteSpace(value))
                .Distinct(StringComparer.OrdinalIgnoreCase).ToArray()
            : Array.Empty<string>();

    internal static bool ReadFlag(JsonElement root, string key) =>
        root.TryGetProperty(key, out var item) && item.ValueKind == JsonValueKind.True;

    internal static bool IsManagedNeuralHub(JsonElement root) => ReadString(root, "record_kind") == "neuralhub";

    internal static bool RequiresRecovery(JsonElement root) =>
        ReadFlag(root, "recovery_pending") || ReadFlag(root, "migration_pending");

    internal static bool MatchesPair(JsonElement root, string host, string version) =>
        IsManagedNeuralHub(root) && ReadFlag(root, "community_installed") &&
        ReadString(root, "installed_host_version") == host && ReadString(root, "installed_runtime") == version;

    internal static bool IsPrepared(JsonElement root, string host, string version) =>
        ReadFlag(root, "prepared") && ReadString(root, "host_version") == host &&
        ReadString(root, "selected_runtime") == version;
}
