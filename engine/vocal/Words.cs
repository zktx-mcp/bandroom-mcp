using System.Collections;
using System.Reflection;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using OpenUtau.Api;
using OpenUtau.Core;
using OpenUtau.Core.DiffSinger;
using OpenUtau.Core.Format;
using OpenUtau.Core.Ustx;
using OpenUtau.Core.Util;
using Packs = OpenUtau.Core.G2p.Data.Resources;

namespace Bandroom.Vocal;

/// <summary>
/// A way OpenUtau says a language with one type of voice (a phonemizer): its name, the type of voice it is for
/// (OpenUtau's name of it: "utau" or "diffsinger"), its language, the pronunciation data it reads (OpenUtau's own file
/// name of a pack, g2p-ko.zip, or the folder csharp-pinyin holds a language's dictionaries of Chinese characters in,
/// dict/mandarin) and, for a DiffSinger voice, the voice's dictionary it reads.
/// </summary>
sealed record Method(string Name, string Voice, string? Language, string? Author, string? Pack, string? Dictionary) {
    /// <summary>The folder of csharp-pinyin's dictionaries, one of each language in it.</summary>
    public const string Characters = "dict/";
    const BindingFlags Own = BindingFlags.Instance | BindingFlags.NonPublic;

    /// <summary>
    /// OpenUtau's methods for a type of voice. It keeps no list by type: the DiffSinger ones share a base, and the Classic
    /// ones are its default one and its built-in assembly's, but for those there that sing an Enunu or a Voicevox voice.
    /// </summary>
    public static PhonemizerFactory[] All(USingerType voice) => [.. PhonemizerFactory.GetAll().Where(factory => voice switch {
        USingerType.DiffSinger => factory.type.IsAssignableTo(typeof(DiffSingerBasePhonemizer)),
        USingerType.Classic => factory.type == typeof(DefaultPhonemizer)
            || factory.type.Assembly.GetName().Name == "OpenUtau.Plugin.Builtin"
                && Base(factory.type, "EnunuOnnxPhonemizer") == null && factory.type.Name != "SimpleVoicevoxENtoJAPhonemizer",
        _ => false,
    })];

    /// <summary>The type of that name a type is or comes from. OpenUtau loads its built-in methods as a plugin, whose
    /// types are not the ones a reference here would name.</summary>
    public static Type? Base(Type? type, string name) => type == null || type.Name == name ? type : Base(type.BaseType, name);

    /// <summary>
    /// The methods of this build. Which data one reads is seen by letting it ask: for its pack as it loads, and for the
    /// dictionaries of characters as it is given one. OpenUtau keeps a failed load for the life of the process, so only
    /// the build does this, and forgets a pack's before the next method asks.
    /// </summary>
    public static Method[] Probe() {
        var loaded = typeof(G2pPack).Assembly.GetTypes().Where(type => type.IsSubclassOf(typeof(G2pPack)))
            .Select(type => type.GetField("graphemeIndexes", BindingFlags.Static | BindingFlags.NonPublic)!).ToArray();
        var project = Ustx.Create();
        return [.. new[] { USingerType.Classic, USingerType.DiffSinger }.SelectMany(voice => All(voice).Select(factory => {
            string? pack = null;
            Packs.Find = name => throw new FileNotFoundException(pack = name);
            foreach (var field in loaded) {
                field.SetValue(null, null);
            }
            var phonemizer = factory.Create();
            bool ofDiffSinger = voice == USingerType.DiffSinger;
            string load = ofDiffSinger ? "LoadBaseG2p" : Base(factory.type, "SyllableBasedPhonemizer") != null ? "LoadBaseDictionary" : "LoadG2p";
            try {
                factory.type.GetMethod(load, Own)?.Invoke(phonemizer, null);
            } catch (TargetInvocationException) when (pack != null) {
            }
            if (pack == null) {
                try {
                    phonemizer.SetUp([[new Phonemizer.Note { lyric = "中", duration = 480, phonemeAttributes = [] }]], project, project.tracks[0]);
                } catch (Pinyin.Dictionaries.NotNamed asked) {
                    pack = Characters + asked.Language;
                } catch (Exception) {
                    // Without a voice a method may go no further, and one that reads characters has asked by then.
                }
            }
            string? dictionary = ofDiffSinger ? (string)factory.type.GetMethod("GetDictionaryName", Own)!.Invoke(phonemizer, null)! : null;
            return new Method(factory.name, SingerTypeUtils.SingerTypeNames[voice], factory.language, factory.author, pack, dictionary);
        }))];
    }
}

/// <summary>What the build wrote of the engine beside it (engine.json), as far as it is read here.</summary>
sealed record About(Method[] Methods);

/// <summary>How the job's words are said: by which method, with which data, and with which phonemes where a note cannot
/// say it as a word.</summary>
sealed class Words {
    const BindingFlags Own = BindingFlags.Instance | BindingFlags.NonPublic;
    static readonly Regex endingDigits = new("[0-9]+$");
    static readonly Regex furtherPronunciation = new(@"\([0-9]+\)$");
    static readonly Regex character = new(@"[\p{IsCJKUnifiedIdeographs}\p{IsCJKUnifiedIdeographsExtensionA}]");

    readonly Job job;
    readonly USinger voice;
    readonly UProject project;
    readonly Dictionary<string, PhonemizerFactory> methods = [];
    readonly Dictionary<string, Dictionary<string, string[]>> lexicons = [];
    /// <summary>The phonemes of a unit in a DiffSinger voice's dictionary of a language, by the unit.</summary>
    readonly Dictionary<string, Dictionary<string, string[]>> units = [];
    readonly Dictionary<PhonemizerFactory, Phonemizer> speaking = [];

    public Words(Job job, Files files, USinger voice, UProject project) {
        this.job = job;
        this.voice = voice;
        this.project = project;
        var known = JsonSerializer.Deserialize<About>(
            File.ReadAllText(Path.Join(AppContext.BaseDirectory, "engine.json")),
            new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.CamelCase })!.Methods.ToDictionary(method => method.Name);
        var packs = new Dictionary<string, string>();
        Said[] spoken = [.. job.Phrases.SelectMany(phrase => phrase).SelectMany(segment => segment.Said)];
        foreach (string language in spoken.Select(Language).Distinct()) {
            var chosen = job.Pronunciation.GetValueOrDefault(language);
            var method = methods[language] = Choose(language, chosen?.Method);
            if (voice.SingerType == USingerType.DiffSinger) {
                UseDictionary(files, language, method.name, known[method.name].Dictionary!);
            }
            if (job.Lexicons.TryGetValue(language, out string? lexicon)) {
                lexicons[language] = Lexicon(files.Use($"lexicon {language}", job.Resources, lexicon));
            }
            if (known[method.name].Pack is string pack) {
                bool characters = pack.StartsWith(Method.Characters);
                if (chosen?.Data == null) {
                    // A Chinese method reads its dictionaries for characters alone, and a hint is said in their place (Piece).
                    if (characters && !spoken.Any(said => Language(said) == language && character.IsMatch(Hint(said) ?? said.Text))) {
                        continue;
                    }
                    throw new Refusal(characters
                        ? $"{method.name} reads Chinese characters with csharp-pinyin's dictionaries, its folder {pack}, and none is named for {Told(language)}"
                        : $"{method.name} needs its pronunciation data, OpenUtau's {pack}, and none is named for {Told(language)}");
                }
                string choice = $"pronunciation {language}", data = files.Inside(job.Resources, chosen.Data);
                if (characters) {
                    foreach (string file in Pinyin.Dictionaries.Files) {
                        files.Use(choice, data, file);
                    }
                } else {
                    files.Use(choice, job.Resources, chosen.Data);
                }
                if (packs.TryAdd(pack, data) is false && packs[pack] != data) {
                    throw new Refusal($"Two sets of data are named for {pack}, and OpenUtau reads one");
                }
            }
        }
        Packs.Find = pack => packs[pack];
        Pinyin.Dictionaries.Find = language => packs.GetValueOrDefault(Method.Characters + language);
    }

    /// <summary>The method each language is said with, by name.</summary>
    public Dictionary<string, string> Methods => methods.ToDictionary(chosen => chosen.Key, chosen => chosen.Value.name);

    public PhonemizerFactory MethodOf(Said said) => methods[Language(said)];

    /// <summary>The language a span is said in, as the server tells it; none is "".</summary>
    static string Language(Said said) => said.Language ?? "";

    static string Told(string language) => language == "" ? "words without a language" : language;

    /// <summary>The method chosen for a language, else the voice's own, else the only one there is for it.</summary>
    PhonemizerFactory Choose(string language, string? chosen) {
        var all = Method.All(voice.SingerType);
        if (chosen != null) {
            return all.FirstOrDefault(method => method.name == chosen) ?? throw new Refusal(
                PhonemizerFactory.GetAll().Any(method => method.name == chosen)
                    ? $"The pronunciation method '{chosen}' is not one for a voice like {job.Voice}"
                    : $"This engine has no pronunciation method '{chosen}'");
        }
        var exact = all.Where(method => language.Equals(method.language, StringComparison.OrdinalIgnoreCase)).ToArray();
        var ofLanguage = exact.Length > 0 ? exact
            : all.Where(method => method.language != null && language.StartsWith(method.language + "-", StringComparison.OrdinalIgnoreCase)).ToArray();
        var own = all.FirstOrDefault(method => method.type.FullName == voice.DefaultPhonemizer);
        if (own != null && (own.language == null || language == "" || ofLanguage.Contains(own))) {
            return own;
        }
        if (language == "") {
            return all.First(method => method.language == null);
        }
        return ofLanguage.Length == 1 ? ofLanguage[0] : throw new Refusal(ofLanguage.Length == 0
            ? $"OpenUtau has no pronunciation method of its own for {language}, and none is chosen"
            : $"No pronunciation method is chosen for {language}; OpenUtau has {string.Join(" and ", ofLanguage.Select(method => method.name))}");
    }

    /// <summary>The DiffSinger voice's dictionary a method reads, told apart from the voice's own files: which
    /// dictionaries are read changes with the words.</summary>
    void UseDictionary(Files files, string language, string method, string own) {
        string duration = Path.Join(voice.Location, "dsdur");
        string[] dictionaries = [own, Files.Dictionary];
        string dictionary = dictionaries.FirstOrDefault(name => files.Has(duration, name))
            ?? throw new Refusal($"{job.Voice} has no dictionary for {method} (dsdur/{string.Join(" or dsdur/", dictionaries.Distinct())})");
        string path = files.Use($"dictionary {language}", duration, dictionary);
        var entries = units[language] = [];
        foreach (var entry in Yaml.DefaultDeserializer.Deserialize<G2pDictionaryData>(File.ReadAllText(path)).entries ?? []) {
            entries.TryAdd(entry.grapheme, entry.phonemes);
        }
    }

    /// <summary>
    /// The words of a lexicon with their units. A line is a word and its units, "#" begins a comment, and a further
    /// pronunciation "word(2)" is passed over.
    /// </summary>
    static Dictionary<string, string[]> Lexicon(string path) {
        var words = new Dictionary<string, string[]>();
        foreach (string line in File.ReadLines(path)) {
            string[] tokens = [.. line.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries).TakeWhile(token => !token.StartsWith('#'))];
            if (tokens.Length > 1 && !furtherPronunciation.IsMatch(tokens[0])) {
                words.TryAdd(tokens[0], tokens[1..]);
            }
        }
        return words;
    }

    /// <summary>
    /// The phonemes of a lexicon's unit. With a DiffSinger voice, the unit without the digits that end it is said as the
    /// voice's dictionary says it, else it is a phoneme itself. With a Classic one it is a phoneme of the method as
    /// written, else without those digits and in lower case (as CMUdict's are read); a method that says a syllable takes
    /// it as written.
    /// </summary>
    string[] Unit(Said said, string unit) {
        string plain = endingDigits.Replace(unit, "").ToLowerInvariant();
        if (units.TryGetValue(Language(said), out var entries)) {
            return entries.GetValueOrDefault(plain) ?? [plain];
        }
        return [BySyllable(MethodOf(said)) || SoundsOf(Speaking(MethodOf(said))).Has(unit) ? unit : plain];
    }

    /// <summary>The phonemes written for a span, as OpenUtau's phonetic hint: its own hint, or its lexicon's.</summary>
    public string? Hint(Said said) {
        if (said.Hint != null) {
            return said.Hint;
        }
        if (!lexicons.TryGetValue(Language(said), out var lexicon)) {
            return null;
        }
        string written = said.Text.Normalize(NormalizationForm.FormC);
        string plain = written.Replace('\u2019', '\'').Replace('\u02bc', '\'');
        string[] spellings = [.. new[] { written, plain }.SelectMany(text => new[] { text, text.ToLowerInvariant(), text.ToUpperInvariant() })];
        string? found = spellings.FirstOrDefault(lexicon.ContainsKey);
        return found == null ? null : string.Join(' ', lexicon[found].SelectMany(unit => Unit(said, unit)));
    }

    /// <summary>Whether a method says the syllable a note names, and knows no words: OpenUtau's Classic ones that do not
    /// give a word's phonemes (IG2pSymbols).</summary>
    static bool BySyllable(PhonemizerFactory method) =>
        !method.type.IsAssignableTo(typeof(IG2pSymbols)) && !method.type.IsAssignableTo(typeof(DiffSingerBasePhonemizer));

    /// <summary>Whether a method that says syllables finds its sounds by the lyric and never reads a phonetic hint, as the
    /// source of these in OpenUtau does (the Cantonese CVVC one is a Chinese CVVC one). OpenUtau tells it nowhere else.</summary>
    static bool ReadsLyricAlone(PhonemizerFactory method) => method.type == typeof(DefaultPhonemizer)
        || new[] { "ChineseCVVCPhonemizer", "CantoneseSyoPhonemizer", "ItalianCVVCPhonemizer", "TurkishCVVCPhonemizer" }
            .Any(name => Method.Base(method.type, name) != null);

    /// <summary>Whether each syllable of a span takes a note of its own piece: its method says syllables, or OpenUtau
    /// splits its script so.</summary>
    public bool BySyllable(Said said) => BySyllable(MethodOf(said)) || Hint(said) == null && SplitLyrics.Split(said.Text).Count > 1;

    /// <summary>
    /// What a note says of a span whose syllables take a note each: the syllable's piece, with its part of the phonemes
    /// written for the span, one for each syllable. That part is the lyric itself for a method that reads nothing else, as
    /// a person writes it for one in OpenUtau. The others read the phonemes beside the piece, which stays for the notes
    /// around it: a Korean method and the dictionaries of Chinese characters read those by it.
    /// </summary>
    public string Piece(Said said, Segment segment) {
        string piece = said.Pieces[said.At];
        if (Hint(said) is not string hint) {
            return piece;
        }
        if (said.Pieces.Length > 1) {
            string[] each = hint.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries);
            if (each.Length != said.Pieces.Length) {
                throw new Refusal($"'{said.Text}' is sung over {said.Pieces.Length} syllables, and {MethodOf(said).name} takes one sound written "
                    + $"for each: {each.Length} are ({hint})", [segment.Syllable]);
            }
            hint = each[said.At];
        }
        return ReadsLyricAlone(MethodOf(said)) ? hint : $"{piece}[{hint}]";
    }

    /// <summary>
    /// The phonemes a sung syllable's part says, as OpenUtau gives its words: a word sung over several syllables gives
    /// each one vowel, the consonants before a vowel going with it and those after the last with the last. The first
    /// part of a syllable split by a rest ends with its vowel, the next sing the vowel, and the last ends the syllable.
    /// </summary>
    public string[] Symbols(Segment segment) {
        if (segment.Said.FirstOrDefault(word => BySyllable(MethodOf(word))) is Said one) {
            string method = MethodOf(one).name;
            throw new Refusal(segment.Role == "whole"
                ? $"Several words are sung on one note, and {method} says one syllable on a note"
                : $"'{one.Text}' is held over a rest, and {method} cannot go on with a syllable after one", [segment.Syllable]);
        }
        var said = segment.Said.SelectMany(word => BySyllable(word)
            ? Say(word, word.Pieces[word.At], segment) : Share(word, Say(word, word.Text, segment), segment)).ToArray();
        int vowel = Array.FindIndex(said, sound => sound.Vowel);
        var part = segment.Role == "whole" || vowel < 0 ? said : segment.Role switch {
            "first" => said[..(vowel + 1)],
            "middle" => said[vowel..(vowel + 1)],
            _ => said[vowel..],
        };
        return [.. part.Select(sound => sound.Symbol)];
    }

    /// <summary>
    /// Refuses a word sung over connected notes that has no vowel of its own for each of its syllables: OpenUtau goes on
    /// with what vowels there are and says nothing. The phonemes are a DiffSinger method's own answer
    /// (<paramref name="given"/>), else the word's, as a Classic one answers with the voice's names of its sounds.
    /// </summary>
    public void RequireSyllables(Said word, Segment segment, IEnumerable<string> given) {
        var phonemizer = Speaking(MethodOf(word));
        var sounds = phonemizer is IG2pSymbols ? null : SoundsOf(phonemizer).IsVowel;
        Share(word, sounds == null ? Say(word, word.Text, segment) : [.. given.Select(symbol => (symbol, sounds(symbol)))], segment);
    }

    (string Symbol, bool Vowel)[] Share(Said word,(string Symbol, bool Vowel)[] sounds, Segment segment) {
        if (word.Pieces.Length == 1) {
            return sounds;
        }
        int[] vowels = [.. Enumerable.Range(0, sounds.Length).Where(i => sounds[i].Vowel)];
        if (vowels.Length != word.Pieces.Length) {
            throw new Refusal($"'{word.Text}' is sung over {word.Pieces.Length} syllables and has {vowels.Length} vowels "
                + $"({string.Join(' ', sounds.Select(sound => sound.Symbol))})", [segment.Syllable]);
        }
        int from = word.At == 0 ? 0 : vowels[word.At - 1] + 1;
        int to = word.At == vowels.Length - 1 ? sounds.Length : vowels[word.At] + 1;
        return sounds[from..to];
    }

    Phonemizer Speaking(PhonemizerFactory method) {
        if (!speaking.TryGetValue(method, out var phonemizer)) {
            phonemizer = speaking[method] = method.Create();
            phonemizer.SetSinger(voice);
        }
        return phonemizer;
    }

    /// <summary>A word's phonemes, asked of OpenUtau's method on a note of its own, with the lyric the method put there as
    /// it was set up: the ones that read Chinese characters write their reading over them.</summary>
    (string Symbol, bool Vowel)[] Say(Said said, string text, Segment segment) {
        try {
            var phonemizer = Speaking(MethodOf(said));
            phonemizer.SetTiming(project.timeAxis);
            Phonemizer.Note[] note = [new() {
                lyric = text, phoneticHint = Hint(said), tone = segment.Notes[0][2],
                position = segment.Notes[0][0], duration = segment.Notes[0][1] - segment.Notes[0][0], phonemeAttributes = [],
            }];
            try {
                phonemizer.SetUp([note], project, project.tracks[0]);
                string[] symbols = phonemizer is IG2pSymbols known
                    ? known.GetSymbols(note[0]) ?? throw new InvalidDataException($"{MethodOf(said).name} has no pronunciation of it")
                    : [.. phonemizer.Process(note, null, null, null, null, []).phonemes.Select(phoneme => phoneme.phoneme)];
                var sounds = SoundsOf(phonemizer);
                return [.. symbols.Select(symbol => (symbol, sounds.IsVowel(symbol)))];
            } finally {
                phonemizer.CleanUp();
            }
        } catch (Exception e) when (e is not Refusal) {
            throw new Refusal($"'{text}': {e.Message}", [segment.Syllable]);
        }
    }

    /// <summary>Which phonemes a method has, and which of them are vowels, as it reads them itself.</summary>
    static (Func<string, bool> Has, Func<string, bool> IsVowel) SoundsOf(Phonemizer phonemizer) {
        var type = phonemizer.GetType();
        if (Method.Base(type, "SyllableBasedPhonemizer") is Type syllables) {
            var vowels = (IList)syllables.GetMethod("GetVowels", Own)!.Invoke(phonemizer, null)!;
            var consonants = (IList)syllables.GetField("consonants", Own)!.GetValue(phonemizer)!;
            return (symbol => vowels.Contains(symbol) || consonants.Contains(symbol), vowels.Contains);
        }
        var ofWords = phonemizer is DiffSingerBasePhonemizer ? typeof(DiffSingerBasePhonemizer) : Method.Base(type, "PhonemeBasedPhonemizer")!;
        var g2p = (IG2p)ofWords.GetField("g2p", Own)!.GetValue(phonemizer)!;
        return (g2p.IsValidSymbol, g2p.IsVowel);
    }
}
