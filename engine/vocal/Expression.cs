using System.Text;
using System.Text.Json;
using OpenUtau.Classic;
using OpenUtau.Core;
using OpenUtau.Core.DiffSinger;
using OpenUtau.Core.ExpressionGraph;
using OpenUtau.Core.Format;
using OpenUtau.Core.Render;
using OpenUtau.Core.Ustx;

namespace Bandroom.Vocal;

/// <summary>
/// The switch of a configuration, by its file and key, that says a model of a DiffSinger voice, or its vocoder, has the
/// input a control goes to.
/// </summary>
sealed record Switch(string File, string Key, Func<DiffSingerSinger, bool> On);

/// <summary>
/// A control the expression of a note is written with: OpenUtau's own description of it where it is one of its
/// expressions, which renderers take it, and what else it needs: voice colors, or an input of a DiffSinger voice.
/// </summary>
sealed record Control(UExpressionDescriptor? Described, Func<IRenderer, bool> Taken, Switch? Needs = null, bool Colors = false);

/// <summary>
/// The expression the notes of a track are written with (bandroom/core/expression.py), sung by OpenUtau's own controls:
/// its curves, the notes' pitch points, vibrato and tuning, the values and timing of single sounds, and, where a pitch is
/// fixed or laid over a predicted one, an expression graph. What the voice, its vocoder or the renderer is known not to
/// take is refused before anything is sung, naming the notes. A note written with nothing is sung as without all this.
/// </summary>
sealed class Expression(Job job, UProject project, UVoicePart part) {
    /// <summary>A note as it was written, the note its word begins on, and what is written for it, by control.</summary>
    sealed record Sung(UNote Note, UNote Lead, int Start, int End, Dictionary<string, JsonElement> Set) {
        /// <summary>The last tick a line is the note's at: its end, or, where another note begins there, the one before.</summary>
        public int Last { get; set; } = End;
    }

    const int Step = UCurve.interval; // ticks between the places OpenUtau reads a line at
    const int Beyond = 1920; // ticks a line goes on before the first note, for the sounds sung ahead of it, and after the last
    const string withWord = "with_word"; // what a note holds of the next from a write that named the note before it too
    static readonly string[] perSound = ["vel", "vol", "atk", "dec", "norm", "mod+", "alt", "shft", "dir", "clr", "clry"];

    /// <summary>The notes in the order they are sung, those written with nothing included.</summary>
    readonly List<Sung> sung = [];
    /// <summary>The sounds of each word, by the note it begins on: OpenUtau's number and name of each, as it says the word
    /// before anything is given to one of them alone (<see cref="NameSounds"/>).</summary>
    readonly Dictionary<UNote, Dictionary<int, string>> sources = new();
    /// <summary>Why something written cannot be sung, with the controls and the notes (by the tick each was written at) it is said of.</summary>
    readonly Dictionary<string, (SortedSet<string> Controls, SortedSet<int> Notes)> faults = new();
    /// <summary>Of the notes named so, those that go on with a word: the note it begins on (both by the ticks they were written at).</summary>
    readonly SortedDictionary<int, int> words = new();
    Dictionary<string, Control> controls = new();
    USinger voice = null!;
    bool predicted, layered;
    int numbered; // sounds of each note that were given what they are said with

    UTrack Track => project.tracks[0];
    IRenderer Renderer => Track.RendererSettings.Renderer;
    string[] Colors => Track.VoiceColorExp?.options ?? [""];
    string TrackColor => Colors[(int)(Track.VoiceColorExp?.CustomDefaultValue ?? 0)];

    static UNote Lead(UPhoneme phoneme) => phoneme.Parent.Extends ?? phoneme.Parent;

    /// <summary>The note the word a note sings begins on: OpenUtau keeps a word's sounds, and all they are said with, there.</summary>
    Sung Word(Sung one) => one.Lead == one.Note ? one : sung.Find(other => other.Note == one.Lead)!;

    // --- what is taken -----------------------------------------------------------------------------------------------

    /// <summary>What Bandroom tells of each control: its range, the types of voice whose renderer takes it, and what it needs.</summary>
    public static Dictionary<string, object> About() {
        var classic = Renderers.GetOrCreate(Renderers.GetDefaultRenderer(USingerType.Classic));
        var neural = Renderers.GetOrCreate(Renderers.DIFFSINGER);
        return Table(Ustx.Create(), null).ToDictionary(one => one.Key, one => {
            var (described, taken, needs, colors) = one.Value;
            bool ranged = described != null && described.type != UExpressionType.Options;
            return (object)new {
                Min = ranged ? described!.min : (float?)null, Max = ranged ? described!.max : (float?)null,
                Utau = taken(classic), Diffsinger = taken(neural), Colors = colors, Needs = needs == null ? null : new { needs.File, needs.Key },
            };
        });
    }

    /// <summary>Every control, by the name the song gives it.</summary>
    static Dictionary<string, Control> Table(UProject project, USinger? voice) {
        const string voiceConfig = VoicebankLoader.kDsconfigYaml, pitchConfig = $"dspitch/{voiceConfig}", vocoderConfig = "vocoder.yaml";
        var suggested = Suggested(voice);
        Control Of(string abbr, Switch? needs = null, bool colors = false) {
            var described = project.expressions.GetValueOrDefault(abbr) ?? suggested[abbr];
            return new(described, renderer => renderer.SupportsExpression(described), needs, colors);
        }
        // What WORLDLINE-R sings with and does not list: how far it brings a recording to one level (the flag P), and the
        // heights of the envelope of a sound played as it was recorded. It lists MOD too and sings nothing by it, so that
        // is no control here.
        Control Sings(string abbr) => new(project.expressions[abbr], renderer => renderer is WorldlineRenderer);
        var any = new Control(null, _ => true);
        var envelope = new Control(null, renderer => renderer.SupportsPhonemeEnvelope);
        return new() {
            ["dyn"] = Of(Ustx.DYN),
            ["bend"] = Of(Ustx.PITD),
            ["tenc"] = Of(Ustx.TENC, new(voiceConfig, "use_tension_embed", neural => neural.dsConfig.useTensionEmbed)),
            ["brec"] = Of(Ustx.BREC, new(voiceConfig, "use_breathiness_embed", neural => neural.dsConfig.useBreathinessEmbed)),
            ["voic"] = Of(Ustx.VOIC, new(voiceConfig, "use_voicing_embed", neural => neural.dsConfig.useVoicingEmbed)),
            ["genc"] = Of(Ustx.GENC, new(voiceConfig, "use_key_shift_embed", neural => neural.dsConfig.useKeyShiftEmbed)),
            ["shfc"] = Of(Ustx.SHFC, new(vocoderConfig, "pitch_controllable", neural => neural.vocoder.pitch_controllable)),
            ["velc"] = Of(DiffSingerUtils.VELC, new(voiceConfig, "use_speed_embed", neural => neural.dsConfig.useSpeedEmbed)),
            ["ene"] = Of(DiffSingerUtils.ENE, new(voiceConfig, "use_energy_embed", neural => neural.dsConfig.useEnergyEmbed)),
            ["pexp"] = Of(DiffSingerUtils.PEXP, new(pitchConfig, "use_expr", neural => neural.HasPitchPredictor && Yaml.DefaultDeserializer
                .Deserialize<DsConfig>(File.ReadAllText(Path.Join(neural.Location, pitchConfig), Encoding.UTF8)).use_expr)),
            ["xsy"] = Of(Ustx.XSY, colors: true),
            ["colors"] = new(null, renderer => renderer.SupportsExpression(new() { abbr = DiffSingerUtils.VoiceColorHeader + "01" }), Colors: true),
            ["accent"] = Of(Ustx.DYN),
            ["tuning"] = any, ["vibrato"] = any, ["glide"] = any, ["fixed_pitch"] = any,
            ["vel"] = Of(Ustx.VEL), ["vol"] = Of(Ustx.VOL), ["atk"] = Sings(Ustx.ATK), ["dec"] = Sings(Ustx.DEC), ["norm"] = Sings(Ustx.NORM),
            ["mod+"] = Of(Ustx.MODP), ["alt"] = Of(Ustx.ALT), ["shft"] = Of(Ustx.SHFT), ["dir"] = Of(Ustx.DIR),
            ["clr"] = Of(Ustx.CLR, colors: true), ["clry"] = Of(Ustx.CLRY, colors: true),
            ["offset"] = any, ["preutter"] = envelope, ["overlap"] = envelope, ["attack_time"] = envelope, ["release_time"] = envelope,
        };
    }

    /// <summary>The expressions the DiffSinger renderer brings itself, a line for each color of the voice included.</summary>
    static Dictionary<string, UExpressionDescriptor> Suggested(USinger? voice) =>
        Renderers.GetOrCreate(Renderers.DIFFSINGER).GetSuggestedExpressions(voice!, null!).ToDictionary(one => one.abbr);

    /// <summary>The line that mixes a color of a DiffSinger voice in: OpenUtau numbers them by the voice's own list.</summary>
    UExpressionDescriptor? Mixed(string color) {
        int at = voice.Subbanks.Select(bank => bank.Color).ToList().IndexOf(color);
        return at < 0 ? null : Suggested(voice).GetValueOrDefault(DiffSingerUtils.VoiceColorHeader + (at + 1).ToString("D2"));
    }

    /// <summary>Why the voice does not take what is written for a note with a control, or null when it does or nothing says
    /// otherwise.</summary>
    string? Lacking(Sung one, string control, JsonElement value) {
        var (_, taken, needs, colors) = controls[control];
        if (Idle(one, control, value)) {
            return null;
        }
        if (!taken(Renderer)) {
            return $"OpenUtau takes it from no {(voice is DiffSingerSinger ? "DiffSinger" : "Classic UTAU")} voice";
        }
        if (colors && Uncolored(one, control, value) is string why) {
            return why;
        }
        if (voice is not DiffSingerSinger neural) {
            return null;
        }
        if (needs != null) {
            bool vocoders = needs.File == "vocoder.yaml";
            string file = $"{(vocoders ? job.Vocoder : job.Voice)}/{needs.File}";
            if (!vocoders && !File.Exists(Path.Join(neural.Location, needs.File))) {
                return $"there is no {file}";
            }
            if (!needs.On(neural)) {
                return $"{needs.Key} is not on in {file}";
            }
        }
        if (control == "genc") { // it reaches as far as the voice was trained with its pitch shifted, to either side
            var range = neural.dsConfig.augmentationArgs.randomPitchShifting.range;
            var line = Line(one, value);
            if ((range[0] == 0 && line.Any(shift => shift > 0)) || (range[1] == 0 && line.Any(shift => shift < 0))) {
                return $"{job.Voice} was trained with no such shift to that side (augmentation_args in its {VoicebankLoader.kDsconfigYaml})";
            }
        }
        return null;
    }

    /// <summary>
    /// Why the voice has not the colors a note is written with, or null when it has them. A DiffSinger voice has a color by a
    /// speaker its configuration names: without any there is no line to mix one in, and for a color whose speaker is not
    /// named OpenUtau sings with the first one.
    /// </summary>
    string? Uncolored(Sung one, string control, JsonElement value) {
        const string config = VoicebankLoader.kDsconfigYaml;
        if (Colors.All(string.IsNullOrEmpty)) {
            return $"{job.Voice} names no voice colors";
        }
        var neural = voice as DiffSingerSinger;
        if (neural != null && neural.dsConfig.speakers is not { Count: > 0 }) {
            return $"{job.Voice} names no speakers in its {config}, which a DiffSinger voice has its colors by";
        }
        string[] asked = control switch {
            "clr" or "clry" => [value.GetString()!],
            "colors" => [.. value.EnumerateObject().Where(line => Line(one, line.Value).Any(mixed => mixed != 0)).Select(line => line.Name)],
            _ => [],
        };
        if (Array.Find(asked, color => !Colors.Contains(color)) is string other) {
            return $"{job.Voice} has no voice color '{other}'; it has {string.Join(", ", Colors.Select(name => $"'{name}'"))}";
        }
        return neural != null && Array.Find(asked, color => !HasSpeaker(neural, color)) is string unnamed
            ? $"the speaker of the voice color '{unnamed}' is not one {job.Voice} names in its {config}, and OpenUtau would sing with the first of those"
            : null;
    }

    static bool HasSpeaker(DiffSingerSinger neural, string color) {
        string speaker = neural.Subbanks.First(bank => bank.Color == color).Suffix ?? "";
        return neural.getSpeakerEmbedManager().getSpeakerIndexBySuffix(speaker) > 0 // else the first: named so, or in its place
            || $"/{neural.dsConfig.speakers[0]}".Replace('\\', '/').EndsWith($"/{speaker}".Replace('\\', '/'));
    }

    /// <summary>Whether what is written for a note is what OpenUtau does without it, which any voice has: nothing is left out
    /// where the voice does not take the control.</summary>
    bool Idle(Sung one, string control, JsonElement value) => control switch {
        "glide" or "fixed_pitch" or "clry" => false,
        "clr" => value.GetString() == TrackColor,
        "dir" => !value.GetBoolean(),
        "vibrato" => value.GetProperty("length").GetDouble() == 0,
        "colors" => value.EnumerateObject().All(line => Line(one, line.Value).All(mixed => mixed == 0)),
        _ when value.ValueKind == JsonValueKind.Array => Line(one, value).All(made => made == controls[control].Described!.defaultValue),
        _ => value.GetDouble() == (controls[control].Described?.defaultValue ?? 0),
    };

    /// <summary>Whether a note is written with a control that asks for something (<see cref="Idle"/>).</summary>
    bool Asks(Sung one, string control) => one.Set.TryGetValue(control, out var value) && !Idle(one, control, value);

    void Fault(string control, string why, Sung one) {
        if (!faults.TryGetValue(why, out var about)) {
            faults[why] = about = ([], []);
        }
        about.Controls.Add(control);
        about.Notes.Add(one.Start);
    }

    void RequireNoFault() {
        if (faults.Count > 0) {
            throw new Refusal("What is written for these notes cannot be sung: "
                + string.Join("; ", faults.Select(one => $"{string.Join(", ", one.Value.Controls)}: {one.Key}")),
                notes: faults.Values.SelectMany(one => one.Notes).Distinct().Order(), words: words.Select(one => new[] { one.Key, one.Value }));
        }
    }

    // --- what is written ---------------------------------------------------------------------------------------------

    /// <summary>
    /// A note of the score, where it was written, with the note its word begins on, in the order they are sung. What it was
    /// written with together with the note before it (<c>with_word</c>) is its own where a word begins on it; where the word
    /// goes on, the note that one begins on says it, and nothing here is read.
    /// </summary>
    public void Add(UNote note, UNote lead, Dictionary<string, JsonElement>? set) {
        set ??= new();
        if (note == lead && set.Remove(withWord, out var shared)) {
            foreach (var value in shared.EnumerateObject()) { // of the two places only single sounds may be in both, each in one
                set[value.Name] = set.TryGetValue(value.Name, out var own)
                    ? JsonSerializer.SerializeToElement(own.EnumerateArray().Concat(value.Value.EnumerateArray()).ToArray()) : value.Value;
            }
        }
        if (sung.Count > 0 && sung[^1].End == note.position) {
            sung[^1].Last = sung[^1].End - 1;
        }
        sung.Add(new(note, lead, note.position, note.End, set));
    }

    /// <summary>
    /// Writes into the score what is written for whole notes, once they are all there, or refuses what the voice does not
    /// take.
    /// </summary>
    public void Write(USinger voice, bool predicted) {
        this.voice = voice;
        this.predicted = predicted;
        if (sung.All(one => one.Set.Count == 0)) {
            return;
        }
        controls = Table(project, voice);
        foreach (var one in sung) {
            Require(one);
        }
        RequireNoFault();
        foreach (var one in sung) {
            Shape(one);
        }
        foreach (string name in new[] { "bend", "tenc", "brec", "voic", "genc", "shfc", "velc", "ene", "pexp", "xsy" }) {
            if (controls[name].Taken(Renderer)) {
                Draw(controls[name].Described!, one => one.Set.TryGetValue(name, out var line) ? Line(one, line) : null);
            }
        }
        Draw(controls["dyn"].Described!, Level);
        foreach (string color in sung.Where(one => one.Set.ContainsKey("colors")).SelectMany(one => one.Set["colors"].EnumerateObject()).Select(line => line.Name).Distinct()) {
            if (Mixed(color) is { } described) {
                Draw(described, one => one.Set.TryGetValue("colors", out var lines) && lines.TryGetProperty(color, out var line) ? Line(one, line) : null);
            }
        }
        FixPitch();
        layered = sung.Exists(one => Fixed(one).Any() || (predicted && (Asks(one, "bend") || Asks(one, "vibrato") || Asks(one, "glide"))));
        if (layered) {
            Layer();
            for (int i = 0; predicted && i < sung.Count; i++) {
                Join(i);
            }
        }
    }

    void Require(Sung one) {
        var lead = Word(one);
        foreach (var (control, value) in one.Set.Where(held => held.Key != withWord)) {
            if (lead != one && (control == "sounds" || perSound.Contains(control))) {
                Fault(control, "the note goes on with a word begun before it, and OpenUtau keeps all its sounds on the note the word begins on", one);
                words[one.Start] = lead.Start;
            } else if (control == "sounds") {
                foreach (var single in value.EnumerateArray().SelectMany(Values)) {
                    if (Lacking(one, single.Name, single.Value) is string without) {
                        Fault(single.Name, without, one);
                    }
                }
            } else if (Lacking(one, control, value) is string why) {
                Fault(control, why, one);
            }
        }
        bool second = one.Set.ContainsKey("clry") || (one.Set.TryGetValue("sounds", out var sounds) && sounds.EnumerateArray().SelectMany(Values).Any(value => value.Name == "clry"));
        if (lead == one && second && controls["clry"].Taken(Renderer) && !sung.Exists(other => other.Lead == one.Note && other.Set.ContainsKey("xsy"))) {
            Fault("clry", "it is the color xsy mixes in, and no xsy is written for the word", one);
        }
        var level = controls["dyn"].Described!;
        if (Level(one)?.Any(made => made < level.min || made > level.max) == true) {
            Fault("dyn and accent", FormattableString.Invariant($"together they must stay from {level.min} to {level.max} all along the note but where dyn is {level.min}, which is silence"), one);
        }
        var range = project.expressions[Ustx.PITO];
        if (Fixed(one).Any(stretch => stretch.Pitch.Any(made => made < range.min || made > range.max))) {
            Fault("fixed_pitch", FormattableString.Invariant($"the pitch must stay from C1 to C8 ({range.min / 100} to {range.max / 100} in MIDI)"), one);
        }
    }

    /// <summary>What is written for a single sound: all of its entry but what names it.</summary>
    static IEnumerable<JsonProperty> Values(JsonElement sound) => sound.EnumerateObject().Where(value => value.Name is not ("index" or "sound"));

    /// <summary>The note's own pitch, in cents.</summary>
    static int Own(Sung one) => one.Note.tone * 100 + (one.Set.TryGetValue("tuning", out var tuning) ? tuning.GetInt32() : 0);

    /// <summary>
    /// The level a note sings, tick by tick (<see cref="Drawn"/>): its line with its accent on top. The lowest level is silence
    /// in either: a line is silent where it is at it and nowhere else, so on its way from there or to there it has the accent
    /// on all but that place.
    /// </summary>
    int[]? Level(Sung one) {
        bool lined = one.Set.TryGetValue("dyn", out var dyn), accented = one.Set.TryGetValue("accent", out var accent);
        if (!lined && !accented) {
            return null;
        }
        int silence = (int)controls["dyn"].Described!.min, more = accented ? accent.GetInt32() : 0;
        return Drawn(lined ? Points(dyn, one.Start) : [(one.Start, 0)], one.Start, one.Last,
            level => level == silence || more == silence ? silence : level + more);
    }

    /// <summary>A note's own pitch gestures: OpenUtau's tuning, vibrato and pitch points.</summary>
    static void Shape(Sung one) {
        var note = one.Note;
        if (one.Set.TryGetValue("tuning", out var tuning)) {
            note.tuning = tuning.GetInt32();
        }
        if (one.Set.TryGetValue("vibrato", out var written)) {
            var vibrato = note.vibrato;
            float Given(string name, float held) => written.TryGetProperty(name, out var value) ? value.GetSingle() : held;
            vibrato.length = Given("length", vibrato.length);
            vibrato.period = Given("period", vibrato.period);
            vibrato.depth = Given("depth", vibrato.depth);
            vibrato.shift = Given("shift", vibrato.shift);
            vibrato.drift = Given("drift", vibrato.drift);
            vibrato.volLink = Given("vol_link", vibrato.volLink);
            float fadeIn = Given("in", vibrato.@in), fadeOut = Given("out", vibrato.@out);
            vibrato.@out = 0; // each fade is held to what the other leaves, as it stands when one is set
            vibrato.@in = fadeIn;
            vibrato.@out = fadeOut;
        }
        if (one.Set.TryGetValue("glide", out var glide)) {
            var points = glide.EnumerateArray().ToArray();
            // A curve through two points is the gentle move to OpenUtau; said so, it stays that whatever points join them.
            PitchPointShape Move(string name) => name == "sp" && points.Length == 2 ? PitchPointShape.io : Enum.Parse<PitchPointShape>(name);
            note.pitch.data = [.. points.Select(point => new PitchPoint(point[0].GetSingle(),
                point[1].ValueKind == JsonValueKind.Null ? 0 : point[1].GetSingle() / 10, Move(point[2].GetString()!)))];
            note.pitch.snapFirst = points[0][1].ValueKind == JsonValueKind.Null; // from the pitch of the note before, where they touch
        }
    }

    /// <summary>
    /// A note's pitch points where they are added to a predicted pitch (<see cref="Layer"/>): the glide written for it, or
    /// two that move nothing, as OpenUtau's own default glide would come on top of the way the model goes from note to note.
    /// OpenUtau reads them from the last of its places ahead of the first point, which may still be in the note before: that
    /// one's pitch is held until it ends, so that a glide that starts with the note, or none, moves nothing of it.
    /// </summary>
    void Join(int i) {
        var note = sung[i].Note;
        double start = project.timeAxis.TickPosToMsPos(note.position);
        PitchPoint At(int tick, float tenths) => new((float)(project.timeAxis.TickPosToMsPos(tick) - start), tenths, PitchPointShape.l);
        int before = i == 0 ? int.MinValue : sung[i - 1].End; // where the note before ends
        float from = i == 0 ? 0 : (sung[i - 1].Note.AdjustedTone - note.AdjustedTone) * 10; // its pitch, in tenths of a semitone from this one's
        var points = sung[i].Set.ContainsKey("glide") ? note.pitch.data : [At(note.position, 0), At(note.End, 0)];
        if (sung[i].Set.ContainsKey("glide") && note.pitch.snapFirst) {
            points[0].Y = before == note.position ? from : 0;
        }
        if (note.position - (long)before < Step && project.timeAxis.MsPosToTickPos(start + points[0].X) >= before) {
            points = [At(before - 1 - Step, from), At(before - 1, from), At(before, points[0].Y), .. points];
        }
        note.pitch.data = points;
        note.pitch.snapFirst = false; // what it starts from is said
    }

    /// <summary>
    /// A line as it is written, as (song tick, value): one value, or points in ticks from the note's start, the first held
    /// before it and the last after it. Where a line over a passage was cut at a note's end, its value there is unrounded.
    /// </summary>
    static (int Tick, double Value)[] Points(JsonElement value, int start) => value.ValueKind == JsonValueKind.Array
        ? [.. value.EnumerateArray().Select(point => (start + point[0].GetInt32(), point[1].GetDouble()))]
        : [(start, value.GetDouble())];

    /// <summary>
    /// The whole values OpenUtau takes of a line, at each tick from one to another: the one place they are made, from the
    /// line as it is written, with what is to be made of its value there (<paramref name="then"/>) before they are. What is
    /// checked of a line and what is drawn of it are these, so a line is the same however many points say it, wherever it is
    /// cut and whatever is past the end of the note.
    /// </summary>
    static int[] Drawn((int Tick, double Value)[] line, int first, int last, Func<double, double>? then = null) {
        var drawn = new int[last - first + 1];
        for (int i = 0, next = 0; i < drawn.Length; i++) {
            while (next < line.Length && line[next].Tick < first + i) {
                next++;
            }
            double value = next == 0 ? line[0].Value : next == line.Length ? line[^1].Value
                : MusicMath.Linear(line[next - 1].Tick, line[next].Tick, line[next - 1].Value, line[next].Value, first + i);
            value = Math.Round(value, 9); // without the last digits, which are not the line's but a double's
            drawn[i] = (int)Math.Round(then == null ? value : then(value));
        }
        return drawn;
    }

    /// <summary>
    /// A line written for a note as the note sings it: up to its last tick (<see cref="Sung.Last"/>). What is written past
    /// that, where the song's end cuts the note short or the next note begins, is kept with the note and asks for nothing.
    /// </summary>
    static int[] Line(Sung one, JsonElement value) => Drawn(Points(value, one.Start), one.Start, one.Last);

    static void Put(UCurve curve, int tick, int value) {
        if (curve.xs.Count == 0 || tick > curve.xs[^1]) {
            curve.xs.Add(tick);
            curve.ys.Add(value);
        }
    }

    /// <summary>
    /// The first and last tick a note's lines are drawn at: its own, and, where no note touches it, up to the middle of the
    /// rest, for the sounds that end it and those sung ahead of it.
    /// </summary>
    (int From, int To) Extent(int i) {
        var (start, end) = (sung[i].Start, sung[i].End);
        return (i == 0 ? start - Beyond : sung[i - 1].End == start ? start : (sung[i - 1].End + start) / 2 + 1,
            i == sung.Count - 1 ? end - 1 + Beyond : sung[i + 1].Start == end ? end - 1 : (end + sung[i + 1].Start) / 2);
    }

    /// <summary>
    /// Draws one of OpenUtau's curves from the lines of the notes, each on its own ticks (<see cref="Extent"/>), its first
    /// value held before the note and its last after it: a note without one has the curve's default. A point stands wherever
    /// the value changes, so between two of them OpenUtau has nothing to work out. Nothing is drawn where every line is the
    /// default.
    /// </summary>
    void Draw(UExpressionDescriptor described, Func<Sung, int[]?> line) {
        int rest = (int)described.defaultValue;
        var lines = sung.Select(line).ToArray();
        if (lines.All(drawn => drawn?.All(value => value == rest) ?? true)) {
            return;
        }
        project.RegisterExpression(described);
        var curve = new UCurve(described);
        for (int i = 0; i < sung.Count; i++) {
            var (start, last) = (sung[i].Start, sung[i].Last);
            var (from, to) = Extent(i);
            int[] drawn = lines[i] ?? [rest];
            Put(curve, from, drawn[0]);
            Put(curve, start, drawn[0]);
            for (int k = 1; k < drawn.Length - 1; k++) {
                if (drawn[k] != drawn[k - 1] || drawn[k] != drawn[k + 1]) {
                    Put(curve, start + k, drawn[k]);
                }
            }
            Put(curve, last, drawn[^1]);
            Put(curve, to, drawn[^1]); // held after it, where no note touches it
        }
        part.curves.Add(curve);
    }

    /// <summary>
    /// The stretches of fixed pitch a note sings, each its pitch at every tick from its start: up to that of its last point,
    /// or, for one written to the note's end or past it, to the note's last and that one too (<see cref="Sung.Last"/>).
    /// </summary>
    static IEnumerable<(int Start, int[] Pitch)> Fixed(Sung one) {
        if (!one.Set.TryGetValue("fixed_pitch", out var stretches)) {
            yield break;
        }
        foreach (var stretch in stretches.EnumerateArray()) {
            var line = Points(stretch, one.Start);
            if (line[0].Tick < one.End) { // else it is of what the song's end cut off
                yield return (line[0].Tick, Drawn(line, line[0].Tick, line[^1].Tick < one.End ? line[^1].Tick - 1 : one.Last, cents => Own(one) + cents));
            }
        }
    }

    /// <summary>
    /// Writes the stretches of fixed pitch as OpenUtau's pitch override, which has a value there and nowhere else. OpenUtau
    /// reads it every few ticks from where a phrase begins, wherever that is, and joins the values of a run by straight
    /// lines: a run for each tick, so that what it reads at one is the line written there, wherever the stretch begins.
    /// </summary>
    void FixPitch() {
        var fixedPitch = new UMaskedCurve(Ustx.PITO);
        foreach (var one in sung) {
            foreach (var (start, pitch) in Fixed(one)) {
                for (int k = 0; k < pitch.Length; k++) {
                    fixedPitch.runs.Add(new() { x = start + k, ys = [pitch[k]] });
                }
            }
        }
        if (fixedPitch.runs.Count > 0) {
            part.maskedCurves.Add(fixedPitch);
        }
    }

    /// <summary>
    /// Sets the graph that makes the pitch, OpenUtau's own for the renderer: the pitch override where it has a value, else
    /// the pitch sung without one. OpenUtau's own over a predicted pitch leaves the notes' glides and vibrato out: here what
    /// each of them moves the pitch by from the notes' own is added to the predicted one, as the bend is.
    /// </summary>
    void Layer() {
        var graph = ExpressionGraphEdits.CreateDefault("bandroom", "bandroom", Track.RendererSettings.renderer, rendersPitch: predicted);
        if (predicted) {
            UGraphNode Node(string type, string? source = null) {
                var node = ExpressionGraphEdits.AddNode(graph, type, 0, 0);
                if (source != null) {
                    node.Set("source", source);
                }
                return node;
            }
            UGraphNode Join(string type, UGraphNode a, UGraphNode b, UGraphNode? to = null) {
                to ??= Node(type);
                foreach (var (from, port) in new[] { (a, "a"), (b, "b") }) {
                    if (!ExpressionGraphEdits.TryLink(graph, from.id, to.id, port)) {
                        throw new InvalidOperationException($"OpenUtau did not link {from.type} to {port} of {to.type}");
                    }
                }
                return to;
            }
            var rendered = graph.nodes.First(node => node.type == GraphNodeTypes.MaskedCurveInput && node.GetString("abbr") == Ustx.RPIT);
            var bend = graph.nodes.First(node => node.type == GraphNodeTypes.CurveInput && node.GetString("abbr") == Ustx.PITD);
            var sum = graph.nodes.First(node => node.type == GraphNodeTypes.Add); // of these two
            var glides = Join(GraphNodeTypes.Subtract, Node(GraphNodeTypes.PitchInput, "pitch_bend"), Node(GraphNodeTypes.PitchInput, "notes"));
            var moved = Join(GraphNodeTypes.Add, glides, Node(GraphNodeTypes.PitchInput, "vibrato"));
            Join(GraphNodeTypes.Add, Join(GraphNodeTypes.Add, rendered, moved), bend, to: sum);
        }
        project.expressionGraphs = [graph];
        Track.ExpressionGraph = graph.id;
        if (ExpressionGraphProgram.ForTrack(project, Track) == null) {
            throw new InvalidOperationException("OpenUtau did not take the graph of the pitch");
        }
    }

    // --- the sounds --------------------------------------------------------------------------------------------------

    /// <summary>What is written for single sounds of the word a note begins, each with its number there.</summary>
    static IEnumerable<(int Index, JsonElement Sound)> Singles(Sung one) => one.Set.TryGetValue("sounds", out var sounds)
        ? sounds.EnumerateArray().Select(sound => (sound.GetProperty("index").GetInt32(), sound)) : [];

    /// <summary>Whether the word a note begins has the sound a write names, by its number and name (<see cref="NameSounds"/>):
    /// none does before the sounds are known.</summary>
    bool Has(Sung one, int index, JsonElement sound) =>
        sources.TryGetValue(one.Note, out var names) && names.GetValueOrDefault(index) == sound.GetProperty("sound").GetString();

    /// <summary>What is written for one sound alone of the word a note begins, by control.</summary>
    Dictionary<string, JsonElement> Single(Sung one, int index) => Singles(one).Where(single => single.Index == index && Has(one, index, single.Sound))
        .SelectMany(single => Values(single.Sound)).ToDictionary(value => value.Name, value => value.Value);

    /// <summary>
    /// What is written for a sound of the word a note begins, by control: the note's values for all of them, and over them
    /// those of that sound alone.
    /// </summary>
    Dictionary<string, JsonElement> Written(Sung one, int index) {
        var written = Single(one, index);
        foreach (var (control, value) in one.Set.Where(value => perSound.Contains(value.Key))) {
            written.TryAdd(control, value);
        }
        return written;
    }

    /// <summary>
    /// Gives a number of sounds of each note what they are said with, and tells whether any lacked it: the track's color,
    /// which OpenUtau's methods take from a note's sounds, by their number in the word, and not from the track; and what is
    /// written for them, for single ones once they are known (<see cref="NameSounds"/>). A note that goes on with a word has
    /// the word's.
    /// </summary>
    public bool GiveSounds(int count) {
        bool any = false;
        numbered = Math.Max(numbered, count);
        foreach (var one in sung) {
            var word = Word(one);
            for (int index = 0; index < numbered; index++) {
                var written = Written(word, index);
                if (Track.VoiceColorExp is { options.Length: > 1 } color && !written.ContainsKey("clr")) {
                    any |= Give(one.Note, color, index, color.CustomDefaultValue);
                }
                foreach (var (name, value) in written.Where(value => perSound.Contains(value.Key) && controls[value.Key].Taken(Renderer))) {
                    Track.TryGetExpDescriptor(project, name, out var described);
                    any |= Give(one.Note, described, index, name switch {
                        "dir" => value.GetBoolean() ? 1 : 0,
                        "clr" or "clry" => Array.IndexOf(Colors, value.GetString()),
                        _ => value.GetSingle(),
                    });
                }
            }
        }
        return any;
    }

    static bool Give(UNote note, UExpressionDescriptor described, int index, float value) {
        var held = note.phonemeExpressions.Find(one => one.abbr == described.abbr && one.index == index);
        if (held?.value == value) {
            return false;
        }
        if (held == null) {
            note.phonemeExpressions.Add(held = new UExpression(described) { index = index });
        }
        held.value = value;
        return true;
    }

    /// <summary>
    /// Takes the sounds the words are said with now, with all that is written for each word whole, for the ones a write can
    /// name, and gives those written for alone what is written for them, their timing included. Tells whether any was, so
    /// that the notes are to be said anew with it. One that a word has not is refused later (<see cref="RequireNamed"/>),
    /// after what OpenUtau could not say.
    /// </summary>
    public bool NameSounds() {
        var said = part.phonemes.ToLookup(Lead);
        bool timed = false;
        foreach (var one in sung.Where(one => one.Lead == one.Note)) {
            sources[one.Note] = said[one.Note].ToDictionary(phoneme => phoneme.index, phoneme => phoneme.rawPhoneme);
            foreach (var (index, sound) in Singles(one).Where(single => Has(one, single.Index, single.Sound))) {
                timed = true;
                var given = one.Note.GetPhonemeOverride(index);
                float? Delta(string name, float? held) => sound.TryGetProperty(name, out var value) ? value.GetSingle() : held;
                given.offset = sound.TryGetProperty("offset", out var offset) ? offset.GetInt32() : given.offset;
                (given.preutterDelta, given.overlapDelta) = (Delta("preutter", given.preutterDelta), Delta("overlap", given.overlapDelta));
                (given.attackTimeDelta, given.releaseTimeDelta) = (Delta("attack_time", given.attackTimeDelta), Delta("release_time", given.releaseTimeDelta));
            }
        }
        return GiveSounds(numbered) || timed;
    }

    /// <summary>A sound of the score, and as the renderer is given it.</summary>
    public sealed record Made(UPhoneme Phoneme, RenderPhone Phone);

    IEnumerable<Made> Said() => part.phonemes.Zip(part.renderPhrases.SelectMany(phrase => phrase.phones), (phoneme, phone) => new Made(phoneme, phone));

    /// <summary>Whether a sound is sung over a note, by its place in the score.</summary>
    static bool Over(Sung one, Made sound) => sound.Phoneme.position < one.End && one.Start < sound.Phoneme.End;

    /// <summary>
    /// Refuses what is written for a single sound that is not there to be given it: the word has none of that number and name
    /// (<see cref="NameSounds"/>), or, said anew with what is written for single ones, none of that number any more.
    /// OpenUtau knows a sound by its number: which recording it then sings by that number is told (<see cref="Place"/>).
    /// </summary>
    void RequireNamed() {
        foreach (var one in sung.Where(one => one.Lead == one.Note)) {
            foreach (var (index, sound) in Singles(one)) {
                string named = $"sound {index} '{sound.GetProperty("sound").GetString()}'";
                if (!Has(one, index, sound)) {
                    string there = string.Join(", ", sources[one.Note].OrderBy(known => known.Key).Select(known => $"{known.Key} '{known.Value}'"));
                    Fault("sounds", $"the word has no {named} now; its sounds are {there}", one);
                } else if (!part.phonemes.Exists(phoneme => Lead(phoneme) == one.Note && phoneme.index == index)) {
                    Fault("sounds", $"with what is written for its single sounds, OpenUtau says the word without {named}", one);
                }
            }
        }
        RequireNoFault();
    }

    /// <summary>
    /// Refuses what is written and OpenUtau is known to have found nothing for, which only shows once the notes are said: a
    /// single sound that is not there (<see cref="RequireNamed"/>); and of a Classic voice, whose recordings OpenUtau
    /// goes on with where there is no other, what none of its own sounds has (<see cref="Missed"/>): a word's held against
    /// all of them that have no value of their own for it, a single sound's against that one, a note's xsy against those sung
    /// over it. One that some of them have is sung, and told of the rest (<see cref="Place"/>). What the renderer makes of
    /// what it is given is OpenUtau's own, and no ground to refuse.
    /// </summary>
    public void RequireTaken() {
        RequireNamed();
        if (voice is not ClassicSinger || sung.All(one => one.Set.Count == 0)) {
            return;
        }
        var said = Said().ToArray();
        foreach (var one in sung.Where(one => one.Set.Count > 0)) {
            if (one.Lead == one.Note) {
                var word = said.Where(sound => Lead(sound.Phoneme) == one.Note)
                    .Select(sound => (Sound: sound, Single: Single(one, sound.Phoneme.index), Written: Written(one, sound.Phoneme.index))).ToArray();
                foreach (string control in perSound) {
                    var of = word.Where(sound => sound.Written.ContainsKey(control)).ToLookup(
                        sound => sound.Single.ContainsKey(control), sound => Missed(one, control, sound.Written, sound.Sound));
                    if (of[false].Any() && of[false].All(why => why != null)) {
                        Fault(control, of[false].First()!, one);
                    }
                    foreach (string? why in of[true].Where(why => why != null)) {
                        Fault(control, why!, one);
                    }
                }
            }
            if (Asks(one, "xsy") && !said.Any(sound => Over(one, sound) && Second(sound))) {
                Fault("xsy", "none of the sounds it is written over has a recording of its own in the color it mixes in (clry)", one);
            }
        }
        RequireNoFault();
    }

    /// <summary>Whether a sound has another recording in the color xsy mixes in. Where that color has none, OpenUtau takes
    /// the one of the voice without any.</summary>
    bool Second(Made sound) => sound.Phone.oto2 is { } second && second != sound.Phone.oto && second.IsColorMatch(sound.Phoneme.GetVoiceColor2(project, Track));

    /// <summary>
    /// Why OpenUtau is known to have found nothing for what is <paramref name="written"/> for a sound of the word
    /// <paramref name="one"/> begins, of a Classic voice, with one control, or null when it found something or nothing says
    /// it did not: by what it settled for the sound, the recordings it found, their color and frequency table, and whether it
    /// plays one as it is. Of another take (alt) and a shift (shft) OpenUtau does not say whether it found a recording for
    /// it, and nothing here says so either: the evidence names the one sung.
    /// </summary>
    string? Missed(Sung one, string control, Dictionary<string, JsonElement> written, Made sound) {
        var value = written[control];
        if (Idle(one, control, value)) {
            return null;
        }
        var (phoneme, phone) = (sound.Phoneme, sound.Phone);
        return control switch {
            "atk" or "dec" when !phone.direct => "it shapes only a sound played as it was recorded (dir)",
            "clr" when !phoneme.oto.IsColorMatch(value.GetString()!) => $"{job.Voice} has no recording of the sounds in the color '{value.GetString()}'",
            "mod+" when phoneme.oto.Frq is not { loaded: true } => "it takes the frequency table of a recording (frq), and the sounds have none",
            "clry" when !Second(sound) && sung.Exists(other => other.Lead == one.Note && Asks(other, "xsy")) =>
                $"{job.Voice} has no other recording of the sounds in the color '{value.GetString()}' for xsy to mix in",
            _ => null,
        };
    }

    // --- what was sung -----------------------------------------------------------------------------------------------

    /// <summary>
    /// Where a sound belongs: the tick its word was written to begin at and its number in the word; and, where anything is
    /// written for it or OpenUtau sings by that number another recording or phoneme than the one a write names
    /// (<see cref="Source"/>), what OpenUtau settled: the recording or phoneme sung, the values it was made with, its times whole,
    /// as they came out (<c>offset</c> in ticks, the rest in milliseconds), and, of a Classic voice, what is written for it
    /// that OpenUtau found nothing for (<c>not_reached</c>, <see cref="Missed"/>).
    /// </summary>
    public object[] Place(Made sound) {
        var phoneme = sound.Phoneme;
        var one = sung.Find(other => other.Note == Lead(phoneme))!;
        var written = Written(one, phoneme.index);
        if (written.Count == 0 && phoneme.phoneme == Source(phoneme)) {
            return [one.Start, phoneme.index];
        }
        var edge = phoneme.envelope.data;
        var settled = new Dictionary<string, object?> { ["sung"] = phoneme.phoneme };
        foreach (string name in written.Keys) {
            settled[name] = name switch {
                "clr" => phoneme.GetVoiceColor(project, Track),
                "clry" => phoneme.GetVoiceColor2(project, Track),
                "dir" => phoneme.GetExpression(project, Track, name).Item1 == 1,
                "offset" => phoneme.position - phoneme.rawPosition,
                "preutter" => Math.Round(phoneme.preutter, 1),
                "overlap" => Math.Round(phoneme.overlap, 1),
                "attack_time" => Math.Round(edge[1].X - edge[0].X, 1),
                "release_time" => Math.Round(edge[4].X - edge[3].X, 1),
                _ => phoneme.GetExpression(project, Track, name).Item1,
            };
        }
        if (voice is ClassicSinger) {
            var missed = written.Keys.Where(name => Missed(one, name, written, sound) != null).ToList();
            if (!Second(sound) && sung.Exists(note => Over(note, sound) && Asks(note, "xsy"))) {
                missed.Add("xsy");
            }
            if (missed.Count > 0) {
                settled["not_reached"] = missed;
            }
        }
        return [one.Start, phoneme.index, settled];
    }

    /// <summary>The name a write gives the sound of this number by (<see cref="NameSounds"/>), which says nothing of what it is
    /// sung with; OpenUtau's own where the word had none of that number then.</summary>
    public string Source(UPhoneme phoneme) =>
        sources.TryGetValue(Lead(phoneme), out var names) ? names.GetValueOrDefault(phoneme.index, phoneme.rawPhoneme) : phoneme.rawPhoneme;

    /// <summary>What whoever wrote the expression is told of how it was sung: phrases whose pitch the graph
    /// (<see cref="Layer"/>) makes with none of the model's, as OpenUtau's own record of that (RPIT), which it reads, has
    /// none at any of its places (without the graph OpenUtau does not tell where the model gave none); a stretch of fixed
    /// pitch that falls between two of the places OpenUtau reads the pitch at, as what another write left of a stretch can;
    /// and sounds played as they were recorded, over what is synthesized, of which OpenUtau does not tell how much is heard.</summary>
    public IEnumerable<string> Remarks() {
        if (layered && predicted) {
            var given = part.maskedCurves.FirstOrDefault(curve => curve.abbr == Ustx.RPIT);
            var without = part.renderPhrases.Where(phrase => !Enumerable.Range(0, phrase.pitches.Length)
                .Any(k => given?.TrySample(phrase.position - phrase.leading + k * Step, out _) == true))
                .Select(phrase => FormattableString.Invariant($"{phrase.positionMs / 1000:0.000} s")).ToArray();
            if (without.Length > 0) {
                yield return $"The pitch model of {job.Voice} gave no pitch where OpenUtau reads it in these phrases, and what is not fixed there goes by the notes' own: at {string.Join(", ", without)}";
            }
        }
        bool Read(int start, int end) => part.renderPhrases.Exists(phrase => {
            int from = phrase.position - phrase.leading, next = from + Math.Max(0, (start - from + Step - 1) / Step) * Step;
            return next < end && next < from + phrase.pitches.Length * Step;
        });
        var unread = sung.SelectMany(one => Fixed(one)).Where(stretch => !Read(stretch.Start, stretch.Start + stretch.Pitch.Length)).Select(stretch =>
            FormattableString.Invariant($"{project.timeAxis.TickPosToMsPos(stretch.Start) / 1000:0.000} s")).ToArray();
        if (unread.Length > 0) {
            yield return $"OpenUtau reads the pitch every {Step} ticks, and these stretches of fixed pitch are between two of its readings and change nothing: at {string.Join(", ", unread)}";
        }
        var direct = Said().Where(sound => sound.Phone.direct).Select(sound => sound.Phoneme.phoneme).Distinct().ToArray();
        if (direct.Length > 0) {
            yield return "OpenUtau plays these sounds as they were recorded (dir), over what it synthesizes, for as long as each recording lasts. Pitch, tone, norm and mod+ act on what is "
                + $"synthesized alone, and how much of them is heard there is not known: {string.Join(", ", direct)}";
        }
    }

    /// <summary>
    /// What the notes written with expression were sung with, as the score OpenUtau rendered has it: for each, by the tick it
    /// was written at, its lines at the places OpenUtau reads them; and the settings of the voice and its vocoder that say a
    /// model takes a control (<c>switches</c>), by control. What a model makes of either is its own.
    /// </summary>
    public object? Told() {
        var written = sung.Where(one => one.Set.Count > 0).ToArray();
        if (written.Length == 0) {
            return null;
        }
        var switches = new Dictionary<string, string>();
        foreach (string name in voice is DiffSingerSinger ? written.SelectMany(one => one.Set.Keys).Where(controls.ContainsKey).Distinct() : []) {
            if (controls[name].Needs is { } needs && needs.On((DiffSingerSinger)voice)) {
                switches[name] = needs.Key;
            }
        }
        return new { Switches = switches, Lines = Enumerable.Range(0, sung.Count).Where(i => sung[i].Set.Count > 0).Select(i => new object[] { sung[i].Start, Lines(i) }).ToArray() };
    }

    /// <summary>A note's lines, in the units they are written in; the pitch, all that makes it together, in cents of MIDI.</summary>
    Dictionary<string, object> Lines(int i) {
        var one = sung[i];
        var (from, to) = Extent(i);
        var lines = new Dictionary<string, object>();
        void Tell(string name, object? line) {
            if (line != null) {
                lines[name] = line;
            }
        }
        bool Has(params string[] names) => names.Any(one.Set.ContainsKey);
        if (Has("dyn", "accent") || one.Note.vibrato is { length: > 0, volLink: not 0 }) {
            // OpenUtau's gain, the vibrato's part in it included: silence where it is none, and lower than dyn can ask for where that makes it so.
            Tell("dyn", Sampled(one, from, to, phrase => phrase.dynamics, gain => gain > 0 ? 200 * Math.Log10(gain) : null));
        }
        if (Has("bend", "tuning", "vibrato", "glide", "fixed_pitch")) {
            // A glide moves the pitch from its first point on, which may be in the note before.
            int first = one.Set.TryGetValue("glide", out var glide)
                ? project.timeAxis.MsPosToTickPos(project.timeAxis.TickPosToMsPos(one.Start) + glide[0][0].GetDouble()) : from;
            Tell("pitch", Sampled(one, Math.Min(first, from), to, phrase => phrase.pitches));
        }
        foreach (var (name, sampled) in new (string, Func<RenderPhrase, float[]?>)[] {
            ("tenc", phrase => phrase.tension), ("brec", phrase => phrase.breathiness), ("voic", phrase => phrase.voicing),
            ("genc", phrase => phrase.gender), ("shfc", phrase => phrase.toneShift), ("xsy", phrase => phrase.xsy),
            ("velc", phrase => Own(phrase, DiffSingerUtils.VELC)), ("ene", phrase => Own(phrase, DiffSingerUtils.ENE)), ("pexp", phrase => Own(phrase, DiffSingerUtils.PEXP)),
        }) {
            if (Has(name)) {
                Tell(name, Sampled(one, from, to, sampled));
            }
        }
        if (Has("colors")) {
            var mixed = new Dictionary<string, object>();
            foreach (string color in one.Set["colors"].EnumerateObject().Select(line => line.Name)) {
                if (Mixed(color) is { } described && Sampled(one, from, to, phrase => Own(phrase, described.abbr)) is { } line) {
                    mixed[color] = line;
                }
            }
            Tell("colors", mixed.Count > 0 ? mixed : null);
        }
        return lines;
    }

    /// <summary>One of the curves a renderer brings itself.</summary>
    static float[]? Own(RenderPhrase phrase, string abbr) => Array.Find(phrase.curves, curve => curve.Item1 == abbr)?.Item2;

    /// <summary>
    /// A line of the phrases from one tick to another, at the places OpenUtau reads it: [ticks from the note's start, value]
    /// (<see cref="Thinned"/>), or the value where it has one throughout, "silence" for a level that is none; null where the
    /// renderer is given none. <paramref name="unit"/> gives what is read in the unit it is told in, or null for silence.
    /// </summary>
    object? Sampled(Sung one, int from, int to, Func<RenderPhrase, float[]?> sampled, Func<float, double?>? unit = null) {
        var read = new List<(int Tick, int? Value)>();
        foreach (var phrase in part.renderPhrases) {
            var values = sampled(phrase) ?? [];
            int first = phrase.position - phrase.leading;
            for (int k = Math.Max(0, (from - first + Step - 1) / Step); k < values.Length && first + k * Step <= to; k++) {
                int tick = first + k * Step - one.Start;
                if (read.Count == 0 || tick > read[^1].Tick) {
                    double? value = unit == null ? values[k] : unit(values[k]);
                    read.Add((tick, value is double told ? (int)Math.Round(told) : (int?)null));
                }
            }
        }
        object Told(int? value) => value is int level ? level : "silence";
        return read.Count == 0 ? null : read.All(point => point.Value == read[0].Value) ? Told(read[0].Value)
            : Thinned(read).Select(point => new[] { point.Tick, Told(point.Value) }).ToArray();
    }

    /// <summary>A line read at many ticks, told by those of its points that straight lines between keep within one of every
    /// value read. Silence is no value a line goes to: its first and last places are told, and those beside them.</summary>
    static List<(int Tick, int? Value)> Thinned(List<(int Tick, int? Value)> read) {
        var kept = new List<(int Tick, int? Value)> { read[0] };
        double low = double.NegativeInfinity, high = double.PositiveInfinity; // the slopes from the last point kept that do so far
        void Keep(int i) {
            if (kept[^1].Tick != read[i].Tick) {
                kept.Add(read[i]);
            }
            (low, high) = (double.NegativeInfinity, double.PositiveInfinity);
        }
        for (int i = 1; i < read.Count; i++) {
            if (read[i].Value == null != (read[i - 1].Value == null)) {
                Keep(i - 1);
                Keep(i);
            } else if (read[i].Value is int value) {
                double Slope(int off) => (double)(value + off - kept[^1].Value!.Value) / (read[i].Tick - kept[^1].Tick);
                if (Slope(0) < low || Slope(0) > high) {
                    Keep(i - 1);
                }
                (low, high) = (Math.Max(low, Slope(-1)), Math.Min(high, Slope(1)));
            }
        }
        Keep(read.Count - 1);
        return kept;
    }
}
