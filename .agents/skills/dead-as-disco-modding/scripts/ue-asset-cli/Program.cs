// ue-asset-cli: read-only, game-agnostic inspection of cooked Unreal Engine content via CUE4Parse.
// Never writes into the game directory. Outputs JSON to stdout or files.
using System.Diagnostics;
using System.Text.RegularExpressions;
using CUE4Parse.Compression;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.FileProvider;
using CUE4Parse.MappingsProvider;
using CUE4Parse.MappingsProvider.Usmap;
using CUE4Parse.UE4.Objects.Core.Misc;
using CUE4Parse.UE4.Versions;
using CUE4Parse_Conversion;
using CUE4Parse_Conversion.Options;
using Newtonsoft.Json;

static class Program
{
    static Dictionary<string, string> Opts = new(StringComparer.OrdinalIgnoreCase);
    static List<string> Positional = new();
    // options that take no value; anything else takes the next argument
    static readonly HashSet<string> Flags = new(StringComparer.OrdinalIgnoreCase) { "recursive", "no-materials" };

    static string Opt(string k, string? def = null) =>
        Opts.TryGetValue(k, out var v) ? v : def ?? throw new ArgumentException($"missing --{k}");

    static int Main(string[] args)
    {
        if (args.Length == 0 || args[0] is "-h" or "--help") { Usage(); return 2; }
        var cmd = args[0];
        for (int i = 1; i < args.Length; i++)
        {
            if (args[i].StartsWith("--"))
            {
                var key = args[i][2..];
                if (!Flags.Contains(key) && i + 1 < args.Length && !args[i + 1].StartsWith("--")) Opts[key] = args[++i]; else Opts[key] = "true";
            }
            else Positional.Add(args[i]);
        }
        try
        {
            var sw = Stopwatch.StartNew();
            using var provider = Mount();
            Log($"mounted in {sw.ElapsedMilliseconds} ms; files={provider.Files.Count}");
            return cmd switch
            {
                "info" => Info(provider),
                "list" => List(provider),
                "json" => Json(provider),
                "export" => Export(provider).GetAwaiter().GetResult(),
                "raw" => Raw(provider),
                "refskel" => RefSkel(provider),
                _ => Fail($"unknown command {cmd}")
            };
        }
        catch (Exception e) { Console.Error.WriteLine($"ERROR: {e}"); return 1; }
    }

    static void Usage() => Console.Error.WriteLine(@"ue-asset-cli <info|list|json|export> --game <ContentPaksDir> [options]
  common:  --engine GAME_UE5_7  --usmap <file.usmap>  --oodle <oo2core_9_win64.dll>  --aes 0x...  --project <Name>
  list:    [--filter <regex>] [--limit N]
  json:    <package path>... [--out <file.json>]          (path like /Game/X/Y or Project/Content/X/Y)
  export:  <package path>... --out <dir> [--format gltf|uemodel|psk] [--no-materials]");

    static int Fail(string m) { Console.Error.WriteLine(m); return 2; }
    static void Log(string m) => Console.Error.WriteLine($"[ue-asset-cli] {m}");

    static DefaultFileProvider Mount()
    {
        var oodle = Opts.GetValueOrDefault("oodle");
        if (oodle != null) OodleHelper.Initialize(oodle);
        var engine = Enum.Parse<EGame>(Opt("engine", "GAME_UE5_7"));
        var search = Opts.ContainsKey("recursive") ? SearchOption.AllDirectories : SearchOption.TopDirectoryOnly;
        DefaultFileProvider p;
        if (Opts.TryGetValue("extra-dir", out var extra))
            p = new DefaultFileProvider(new DirectoryInfo(Opt("game")), extra.Split(';').Select(d => new DirectoryInfo(d)).ToArray(), search, true, new VersionContainer(engine));
        else
            p = new DefaultFileProvider(Opt("game"), search, true, new VersionContainer(engine));
        if (Opts.TryGetValue("usmap", out var usmap)) p.MappingsContainer = new FileUsmapTypeMappingsProvider(usmap);
        p.Initialize();
        var key = Opts.GetValueOrDefault("aes") ?? "0x0000000000000000000000000000000000000000000000000000000000000000";
        p.SubmitKey(new FGuid(), new FAesKey(key));
        p.PostMount();
        return p;
    }

    static string Resolve(string path)
    {
        var project = Opt("project", "Pagoda");
        var p = path.Replace('\\', '/');
        if (p.StartsWith("/Game/")) p = project + "/Content/" + p[6..];
        var dot = p.LastIndexOf('.');
        if (dot > p.LastIndexOf('/')) p = p[..dot]; // strip .ObjectName
        return p;
    }

    static int Info(DefaultFileProvider p)
    {
        var vfs = p.MountedVfs.Select(v => new { v.Name, v.MountPoint, FileCount = v.FileCount, Encrypted = v.IsEncrypted, Version = v.Ver.ToString() });
        var unmounted = p.UnloadedVfs.Select(v => new { v.Name, Encrypted = v.IsEncrypted, v.EncryptionKeyGuid });
        Console.WriteLine(JsonConvert.SerializeObject(new { Files = p.Files.Count, Mounted = vfs, Unmounted = unmounted, Mappings = p.MappingsForGame != null }, Formatting.Indented));
        return 0;
    }

    static int List(DefaultFileProvider p)
    {
        var re = new Regex(Opt("filter", "."), RegexOptions.IgnoreCase);
        var limit = int.Parse(Opt("limit", "1000000"));
        foreach (var f in p.Files.Keys.Where(k => re.IsMatch(k)).OrderBy(k => k).Take(limit)) Console.WriteLine(f);
        return 0;
    }

    static int Json(DefaultFileProvider p)
    {
        var result = new Dictionary<string, object?>();
        foreach (var path in Positional)
        {
            var rp = Resolve(path);
            try { result[rp] = p.LoadPackageObjects(rp).ToList(); }
            catch (Exception e) { result[rp] = new { Error = e.Message }; Log($"FAILED {rp}: {e.Message}"); }
        }
        var json = JsonConvert.SerializeObject(result, Formatting.Indented);
        if (Opts.TryGetValue("out", out var outFile)) { Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(outFile))!); File.WriteAllText(outFile, json); Log($"wrote {outFile}"); }
        else Console.WriteLine(json);
        return result.Values.Any(v => v?.GetType().GetProperty("Error") != null) ? 1 : 0;
    }

    static int RefSkel(DefaultFileProvider p)
    {
        // Dump the reference skeleton (bone names, parents, local TRS in UE space/cm) of SkeletalMesh or Skeleton exports.
        var result = new Dictionary<string, object>();
        foreach (var path in Positional)
        {
            var rp = Resolve(path);
            foreach (var obj in p.LoadPackageObjects(rp))
            {
                CUE4Parse.UE4.Assets.Exports.Animation.FReferenceSkeleton? rs = obj switch
                {
                    CUE4Parse.UE4.Assets.Exports.SkeletalMesh.USkeletalMesh m => m.ReferenceSkeleton,
                    CUE4Parse.UE4.Assets.Exports.Animation.USkeleton s => s.ReferenceSkeleton,
                    _ => null
                };
                if (rs == null) continue;
                var bones = rs.FinalRefBoneInfo.Select((b, i) => new
                {
                    index = i,
                    name = b.Name.Text,
                    parent = b.ParentIndex,
                    rotation = new[] { rs.FinalRefBonePose[i].Rotation.X, rs.FinalRefBonePose[i].Rotation.Y, rs.FinalRefBonePose[i].Rotation.Z, rs.FinalRefBonePose[i].Rotation.W },
                    translation = new[] { rs.FinalRefBonePose[i].Translation.X, rs.FinalRefBonePose[i].Translation.Y, rs.FinalRefBonePose[i].Translation.Z },
                    scale = new[] { rs.FinalRefBonePose[i].Scale3D.X, rs.FinalRefBonePose[i].Scale3D.Y, rs.FinalRefBonePose[i].Scale3D.Z },
                }).ToList();
                result[rp + "." + obj.Name] = new { type = obj.ExportType, bone_count = bones.Count, bones };
            }
        }
        var json = JsonConvert.SerializeObject(result, Formatting.Indented);
        if (Opts.TryGetValue("out", out var outFile)) { Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(outFile))!); File.WriteAllText(outFile, json); Log($"wrote {outFile}"); }
        else Console.WriteLine(json);
        return 0;
    }

    static int Raw(DefaultFileProvider p)
    {
        // Save raw file bytes (e.g. ini, uplugin, AssetRegistry.bin) to --out <dir>, preserving the virtual path.
        var outDir = Path.GetFullPath(Opt("out"));
        var root = Path.EndsInDirectorySeparator(outDir) ? outDir : outDir + Path.DirectorySeparatorChar;
        var cmp = OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        foreach (var path in Positional)
        {
            // a rooted path or '..' would escape --out; keep every file under it
            var dest = Path.GetFullPath(Path.Combine(outDir, path.Replace('\\', '/').TrimStart('/').Replace('/', Path.DirectorySeparatorChar)));
            if (!dest.StartsWith(root, cmp)) throw new ArgumentException($"{path} would be written outside --out");
            var data = p.SaveAsset(path);
            Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
            File.WriteAllBytes(dest, data);
            Log($"saved {path} ({data.Length} bytes)");
        }
        return 0;
    }

    static async Task<int> Export(DefaultFileProvider p)
    {
        var fmt = Opt("format", "gltf").ToLowerInvariant() switch
        {
            "gltf" => EMeshFormat.Gltf2, "uemodel" => EMeshFormat.UEFormat, "psk" => EMeshFormat.ActorX,
            var f => throw new ArgumentException($"unknown format {f}")
        };
        var options = new ExportOptions(meshFormat: fmt, exportMaterials: !Opts.ContainsKey("no-materials"), exportMorphTargets: true);
        var session = new ExportSession();
        foreach (var path in Positional)
            foreach (var obj in p.LoadPackageObjects(Resolve(path)))
            {
                try { session.Add(obj); Log($"queued {obj.GetPathName()} ({obj.ExportType})"); }
                catch (NotSupportedException) { /* sub-objects such as AssetUserData have no exporter */ }
            }
        var outDir = Path.GetFullPath(Opt("out"));
        Directory.CreateDirectory(outDir);
        var results = await session.RunAsync(outDir, options);
        Console.WriteLine(JsonConvert.SerializeObject(results, Formatting.Indented));
        return 0;
    }
}
