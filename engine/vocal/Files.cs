using System.Security.Cryptography;
using System.Text;
using OpenUtau.Core;
using OpenUtau.Core.DiffSinger;

namespace Bandroom.Vocal;

/// <summary>
/// The files a track is sung with, each under the choice it belongs to: the voice, a DiffSinger voice's vocoder, and the
/// pronunciation data and lexicon of a language. Only files inside the project's Resources folder are used, and no link is followed.
/// </summary>
sealed class Files(string root) {
    readonly Dictionary<(string Choice, string Path), (string Sha256, long Size, DateTime Written)> found = [];
    readonly Dictionary<string, string> copied = [];

    static readonly char[] separators = [Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar];

    /// <summary>
    /// The path of <paramref name="name"/> in <paramref name="folder"/>, which is inside Resources. The name is walked as
    /// it is written, as OpenUtau opens it so: a link followed by ".." leads elsewhere than its shortened path says.
    /// </summary>
    public string Inside(string folder, string name) {
        string full = Path.GetFullPath(Path.Join(folder, name));
        if (Path.IsPathRooted(name) || !Within(root, full)) {
            throw new Refusal($"{name} is not inside Resources/, and nothing outside it is read");
        }
        if (new DirectoryInfo(root).LinkTarget != null) {
            throw new Refusal("Resources/ is a link, and no link is followed");
        }
        string at = root;
        foreach (string step in Path.GetRelativePath(root, folder).Split(separators).Concat(name.Split(separators))) {
            at = Path.Join(at, step);
            if (new FileInfo(at).LinkTarget != null) {
                throw new Refusal($"{Named(at)} is a link, and no link is followed");
            }
        }
        return full;
    }

    static bool Within(string folder, string path) =>
        Path.GetRelativePath(folder, path) is string way && !Path.IsPathRooted(way) && way.Split(separators)[0] != "..";

    /// <summary>
    /// Refuses a file a copied Classic voice names outside its own folder, before OpenUtau looks for it. There are no
    /// links in a copy.
    /// </summary>
    public static void RequireOwn(string copy, string? named) {
        if (!string.IsNullOrEmpty(named) && !Within(copy, Path.GetFullPath(named))) {
            throw new Refusal($"The voice names a file outside its own folder, which is not read: {named}");
        }
    }

    /// <summary>A file as the work names it: its path inside Resources, with "/" on every system.</summary>
    public string Named(string path) => Path.GetRelativePath(root, path).Replace(Path.DirectorySeparatorChar, '/');

    /// <summary>Whether a file is there, looked for where <see cref="Inside"/> allows alone.</summary>
    public bool Has(string folder, string name) => File.Exists(Inside(folder, name));

    /// <summary>Counts a file as used by a choice and gives its path.</summary>
    public string Use(string choice, string folder, string name) {
        string path = Inside(folder, name);
        if (!File.Exists(path)) {
            throw new Refusal($"{Named(path)} is not there");
        }
        if (!found.ContainsKey((choice, path))) {
            var info = new FileInfo(path);
            using var stream = File.OpenRead(path);
            found[(choice, path)] = (Convert.ToHexStringLower(SHA256.HashData(stream)), info.Length, info.LastWriteTimeUtc);
        }
        return path;
    }

    /// <summary>
    /// What OpenUtau reads of a Classic voice: its text files (character.txt and .yaml, prefix maps, oto.ini, and what a
    /// phonemizer looks for beside them), its recordings and their frequency tables.
    /// </summary>
    static readonly HashSet<string> classic = new(StringComparer.OrdinalIgnoreCase) {
        ".txt", ".yaml", ".ini", ".map", ".frq",
        ".wav", ".mp3", ".ogg", ".opus", ".flac", ".aif", ".aiff", ".aifc", ".m4a", ".mp4",
    };

    /// <summary>
    /// Copies what is read of a Classic voice, and counts it as one: a voice has thousands of recordings, and which of
    /// them are sung changes with the words. OpenUtau is given the copy, as its phonemizers rewrite, add and delete
    /// files in the folder of the voice they read (SyllableBasedPhonemizer, KoreanCVPhonemizer, BaseIniManager).
    /// </summary>
    public void CopyVoice(string voice, string to) {
        using var all = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        foreach (string name in Classic(new DirectoryInfo(voice))
                .Select(path => Path.GetRelativePath(voice, path).Replace(Path.DirectorySeparatorChar, '/')).Order(StringComparer.Ordinal)) {
            string copy = Path.Join(to, name);
            Directory.CreateDirectory(Path.GetDirectoryName(copy)!);
            using var sha = SHA256.Create();
            using (var source = File.OpenRead(Path.Join(voice, name)))
            using (var target = new CryptoStream(File.Create(copy), sha, CryptoStreamMode.Write)) {
                source.CopyTo(target);
            }
            all.AppendData(Encoding.UTF8.GetBytes($"{name}\n{Convert.ToHexStringLower(sha.Hash!)}\n"));
        }
        copied[voice] = Convert.ToHexStringLower(all.GetHashAndReset());
    }

    /// <summary>The files of a Classic voice, in its folder and those inside it; hidden ones are no part of it.</summary>
    IEnumerable<string> Classic(DirectoryInfo folder) {
        foreach (var entry in folder.EnumerateFileSystemInfos("*", new EnumerationOptions { IgnoreInaccessible = false })) {
            if (entry.LinkTarget != null) {
                throw new Refusal($"{Named(entry.FullName)} is a link, and no link is followed");
            }
            if (entry is DirectoryInfo inner) {
                foreach (string path in Classic(inner)) {
                    yield return path;
                }
            } else if (classic.Contains(entry.Extension)) {
                yield return entry.FullName;
            }
        }
    }

    /// <summary>The files used, as the server keeps them with the render: a copied voice is told as its folder.</summary>
    public object[] Told() => [.. found.Select(file => (file.Key.Choice, file.Key.Path, file.Value.Sha256))
        .Concat(copied.Select(file => (Choice: "voice", Path: file.Key, Sha256: file.Value)))
        .OrderBy(file => file.Choice, StringComparer.Ordinal).ThenBy(file => file.Path, StringComparer.Ordinal)
        .Select(file => new { file.Choice, Path = Named(file.Path), file.Sha256 })];

    /// <summary>OpenUtau reads the files after they were told: one changed meanwhile is another file.</summary>
    public void RequireUnchanged() {
        foreach (var ((_, path), (_, size, written)) in found) {
            var now = new FileInfo(path);
            if (!now.Exists || now.Length != size || now.LastWriteTimeUtc != written) {
                throw new Refusal($"{Named(path)} changed while the track was sung");
            }
        }
    }

    /// <summary>The files OpenUtau reads of a DiffSinger voice, as its own configurations name them.</summary>
    public void UseVoice(string voice) {
        const string choice = "voice";
        foreach (string name in new[] { "character.txt", "character.yaml" }) {
            if (Has(voice, name)) {
                Use(choice, voice, name);
            }
        }
        var sound = UseModels(choice, voice, config => [config.acoustic]);
        UseModels(choice, Path.Join(voice, "dsdur"), config => [config.linguistic, config.dur]);
        string pitch = Path.Join(voice, "dspitch"), variance = Path.Join(voice, "dsvariance");
        if (Has(pitch, Config)) {
            UseModels(choice, pitch, config => [config.linguistic, config.pitch]);
            UseDictionary(choice, pitch);
        }
        if (sound.useEnergyEmbed || sound.useBreathinessEmbed || sound.useVoicingEmbed || sound.useTensionEmbed) {
            UseModels(choice, variance, config => [config.linguistic, config.variance]);
            UseDictionary(choice, variance);
        } else {
            KeepInside(variance);
        }
    }

    public const string Dictionary = "dsdict.yaml";
    const string Config = "dsconfig.yaml";

    void UseDictionary(string choice, string folder) {
        if (Has(folder, Dictionary)) {
            Use(choice, folder, Dictionary);
        }
    }

    DsConfig UseModels(string choice, string folder, Func<DsConfig, string?[]> models) {
        string path = Use(choice, folder, Config);
        var config = Read<DsConfig>(path);
        foreach (string? name in models(config).Concat(Shared(config))) {
            if (string.IsNullOrEmpty(name)) {
                throw new Refusal($"{Named(path)} leaves out a file it needs (a model, its phonemes or its languages)");
            }
            Use(choice, folder, name);
        }
        return config;
    }

    /// <summary>The files a configuration names beside its models.</summary>
    static IEnumerable<string?> Shared(DsConfig config) => [
        config.phonemes, .. config.use_lang_id ? new[] { config.languages } : [],
        .. (config.speakers ?? []).Select(speaker => speaker + ".emb"),
    ];

    /// <summary>
    /// The variance models of a voice whose sound takes nothing from them. OpenUtau opens them all the same, for curves
    /// it would draw, once the sound is made and whatever comes of it: they may be missing or broken, but not elsewhere.
    /// </summary>
    void KeepInside(string folder) {
        string path = Inside(folder, Config);
        if (!File.Exists(path)) {
            return;
        }
        Inside(folder, Dictionary);
        DsConfig config;
        try {
            config = Read<DsConfig>(path);
        } catch (Refusal) {
            return;
        }
        foreach (string? name in Shared(config).Append(config.linguistic).Append(config.variance)) {
            if (!string.IsNullOrEmpty(name)) {
                Inside(folder, name);
            }
        }
    }

    public void UseVocoder(string vocoder) {
        string path = Use("vocoder", vocoder, "vocoder.yaml");
        Use("vocoder", vocoder, Read<DsVocoderConfig>(path).model);
    }

    T Read<T>(string path) {
        try {
            return Yaml.DefaultDeserializer.Deserialize<T>(File.ReadAllText(path))
                ?? throw new InvalidDataException("it is empty");
        } catch (Exception e) {
            throw new Refusal($"{Named(path)} cannot be read: {e.Message}");
        }
    }
}
