using System.Runtime.InteropServices;
using System.Text.Json;
using NAudio.Wave;
using OpenUtau.Api;
using OpenUtau.Classic;
using OpenUtau.Core;
using OpenUtau.Core.DiffSinger;
using OpenUtau.Core.Editing;
using OpenUtau.Core.Format;
using OpenUtau.Core.Render;
using OpenUtau.Core.SignalChain;
using OpenUtau.Core.Ustx;

namespace Bandroom.Vocal;

/// <summary>One vocal track sung with OpenUtau, from the job to its samples.</summary>
sealed class Singing(Job job, Action<string, object> tell) {
    /// <summary>Where OpenUtau reads a Classic voice: a copy in the folder this render has to itself.</summary>
    readonly string copy = Path.Join(job.Home, "voice");
    readonly DocManager core = DocManager.Inst;
    readonly Files files = new(job.Resources);
    readonly Notices notices = new(tell);
    /// <summary>The syllable each note sings, and the ticks it was written with.</summary>
    readonly Dictionary<UNote, (int Syllable, int Ticks)> written = new(ReferenceEqualityComparer.Instance);
    /// <summary>The words sung over connected notes, by the note each one begins on.</summary>
    readonly Dictionary<UNote, (Said Word, Segment Segment)> connected = new(ReferenceEqualityComparer.Instance);
    /// <summary>What the person who wrote the song is told of a track that was sung.</summary>
    readonly List<string> remarks = [];
    readonly UProject project = Ustx.Create();
    readonly UVoicePart part = new() { trackNo = 0, position = 0 };
    Expression expression = null!; // of the notes, made as they are written

    UTrack Track => project.tracks[0];

    public async Task Run(Task go) {
        try {
            core.AddSubscriber(notices);
            var voice = LoadVoice(out string? vocoder);
            var words = new Words(job, files, voice, project);
            tell("files", files.Told());
            await go;

            if (voice is DiffSingerSinger neural) {
                neural.vocoder = new DsVocoder(vocoder);
                // OpenUtau asks for the name of the voice's own vocoder even where another is set.
                if (string.IsNullOrEmpty(neural.dsConfig.vocoder)) {
                    neural.dsConfig.vocoder = Path.GetFileName(vocoder);
                }
            }
            Track.Singer = voice;
            string color = ChooseColor();
            Write(words);
            bool predicted = voice is DiffSingerSinger { HasPitchPredictor: true };
            expression.Write(voice, predicted);
            expression.GiveSounds(16);
            core.ExecuteCmd(new LoadProjectNotification(project));
            await Say();
            if (expression.NameSounds()) { // single sounds were given something
                await Say();
            }
            RequireSaid();
            foreach (var (first, (word, segment)) in connected) {
                words.RequireSyllables(word, segment, part.phonemes
                    .Where(phoneme => (phoneme.Parent.Extends ?? phoneme.Parent) == first).Select(phoneme => phoneme.phoneme));
            }
            await KeepFirstSounds();
            if (predicted) {
                await PredictPitch();
            }
            RequirePhrases();
            expression.RequireTaken();
            if (voice is ClassicSinger) {
                RemarkRecordings();
            }
            remarks.AddRange(expression.Remarks());
            var phrases = Sung(voice);
            float[] samples = await Task.Run(Render);
            notices.Require();
            files.RequireUnchanged();
            using (var stream = File.Create(job.Output)) {
                stream.Write(MemoryMarshal.AsBytes(samples.AsSpan()));
            }
            tell("result", new {
                Rate = 44100,
                Samples = samples.Length,
                Renderer = $"{Track.RendererSettings.Renderer}",
                Vocoder = vocoder == null ? null : files.Named(vocoder),
                Methods = words.Methods,
                Color = color,
                Pitch = predicted ? "predicted" : "notes",
                Remarks = remarks,
                Phrases = phrases,
                Expression = expression.Told(),
            });
        } catch (Refusal refusal) {
            throw new Refusal(Clean(refusal.Message), refusal.Syllables, refusal.Notes, refusal.Words);
        } catch (Exception e) {
            Console.Error.WriteLine(e);
            throw new Refusal(Clean($"OpenUtau could not sing the track: {Why(e)}"));
        }
    }

    /// <summary>
    /// The voice, as the type OpenUtau finds it to be, and the vocoder it is sung with: the one the track names for a
    /// DiffSinger voice, none for a Classic one, whose sounds are recordings.
    /// </summary>
    USinger LoadVoice(out string? vocoder) {
        string folder = files.Inside(job.Resources, job.Voice);
        const string character = VoicebankLoader.kCharTxt;
        // OpenUtau tells the type by what character.yaml says, else by which of the other two is there.
        foreach (string name in new[] { character, VoicebankLoader.kCharYaml, VoicebankLoader.kEnuconfigYaml, VoicebankLoader.kDsconfigYaml }) {
            files.Inside(folder, name);
        }
        if (!File.Exists(Path.Join(folder, character))) {
            throw new Refusal($"{job.Voice} has no {character}, which every OpenUtau voice has");
        }
        var bank = new Voicebank();
        VoicebankLoader.LoadInfo(bank, Path.Join(folder, character), job.Resources);
        vocoder = null;
        if (bank.SingerType == USingerType.Classic) {
            files.CopyVoice(folder, copy);
            // OpenUtau looks for the picture and for every recording an oto.ini names as it loads the voice. Its own reader,
            // set to look for none, gives the names before that.
            bank = new Voicebank { File = Path.Join(copy, character), BasePath = job.Home };
            VoicebankLoader.IsTest = true;
            bank.Reload();
            VoicebankLoader.IsTest = false;
            var recorded = new ClassicSinger(bank);
            Files.RequireOwn(copy, recorded.Avatar);
            foreach (var set in bank.OtoSets) {
                foreach (var oto in set.Otos.Where(oto => oto.IsValid)) {
                    Files.RequireOwn(copy, Path.Combine(Path.GetDirectoryName(set.File)!, oto.Wav));
                }
            }
            recorded.EnsureLoaded();
            if (!recorded.Loaded) {
                throw new Refusal($"OpenUtau could not load {job.Voice}; why is in the studio's error output");
            }
            if (recorded.Otos.Count == 0) {
                throw new Refusal($"{job.Voice} has no sound to sing with: none of its recordings is named in an {VoicebankLoader.kOtoIni}");
            }
            return recorded;
        }
        if (bank.SingerType != USingerType.DiffSinger) {
            throw new Refusal($"{job.Voice} is a voice of the type {bank.SingerType}, and Bandroom sings Classic UTAU and DiffSinger ones");
        }
        if (job.Vocoder == null) {
            throw new Refusal($"{job.Voice} is a DiffSinger voice, which is sung with a vocoder, and the track names none");
        }
        files.UseVoice(folder);
        if (!string.IsNullOrEmpty(bank.Image)) { // OpenUtau opens it as it loads the voice
            files.Inside(folder, bank.Image);
        }
        var voice = new DiffSingerSinger(bank);
        if (voice.Errors.Count > 0) {
            throw new Refusal(string.Join("; ", voice.Errors));
        }
        vocoder = files.Inside(job.Resources, job.Vocoder);
        files.UseVocoder(vocoder);
        return voice;
    }

    /// <summary>
    /// Writes the fitted lyrics as OpenUtau's notes: a word on its first note, "+" where its next sung syllable starts
    /// and "+~" where a syllable goes on over another note. A script OpenUtau writes a syllable a note, and a method that
    /// says syllables, take each syllable's own piece. What a word on one note cannot say so (a word sung across a rest,
    /// a syllable held over one, several words on a note) is written with its phonemes.
    /// </summary>
    void Write(Words words) {
        project.tempos = [.. job.Tempos.Select(tempo => new UTempo((int)tempo[0], tempo[1]))];
        project.timeAxis.BuildSegments(project);
        part.Duration = job.Phrases[^1][^1].Notes[^1][1];
        project.parts.Add(part);
        expression = new(job, project, part);
        UNote? word = null; // the note the word being sung begins on
        foreach (var phrase in job.Phrases) {
            foreach (var segment in phrase) {
                Said said = segment.Said[0];
                bool alone = segment.Role == "whole" && segment.Said.Length == 1, whole = false;
                string lyric;
                if (alone && words.BySyllable(said)) {
                    lyric = words.Piece(said, segment);
                } else if (alone && phrase.Count(other => other.Role == "whole" && other.Said.Length == 1
                        && other.Said[0].Span == said.Span) == said.Pieces.Length) {
                    lyric = said.At > 0 ? "+" : words.Hint(said) is string hint ? $"{said.Text}[{hint}]" : said.Text;
                    whole = said.At == 0 && said.Pieces.Length > 1;
                } else {
                    lyric = $"{said.Text}[{string.Join(' ', words.Symbols(segment))}]";
                }
                foreach (var (placed, set) in segment.Notes.Zip(segment.Expression ?? new Dictionary<string, JsonElement>?[segment.Notes.Length])) {
                    var note = project.CreateNote(placed[2], placed[0], placed[1] - placed[0]);
                    note.lyric = lyric;
                    if (!lyric.StartsWith('+')) {
                        note.PhonemizerOverride = words.MethodOf(said).name;
                        word = note;
                    }
                    part.notes.Add(note);
                    expression.Add(note, word ?? note, set);
                    written[note] = (segment.Syllable, note.duration);
                    if (whole) {
                        connected[note] = (said, segment);
                        whole = false;
                    }
                    lyric = "+~";
                }
            }
        }
        Track.Phonemizer = words.MethodOf(job.Phrases[0][0].Said[0]).Create();
    }

    /// <summary>
    /// Has OpenUtau say the notes, whose sounds reach the score on this loop. A word of more sounds than were given what
    /// they are said with (<see cref="Expression.GiveSounds"/>) is said again with it.
    /// </summary>
    async Task Say() {
        do {
            core.ExecuteCmd(new ValidateProjectNotification());
            await Settle();
        } while (expression.GiveSounds(part.phonemes.Select(phoneme => phoneme.index + 1).DefaultIfEmpty().Max()));
    }

    async Task Settle() {
        while (!part.PhonemesUpToDate) {
            await Task.Delay(50);
        }
    }

    /// <summary>Refuses what OpenUtau could not say, once the notes have all that is written for them.</summary>
    void RequireSaid() {
        var changed = part.notes.Where(note => note.duration != written[note].Ticks).ToArray();
        if (changed.Length > 0) {
            var (note, ticks) = (changed[0], written[changed[0]].Ticks);
            throw new Refusal($"A note lasts {Lasting(note.position, note.position + ticks)}, and OpenUtau sings none there "
                + $"shorter than {Lasting(note.position, note.End)}", changed.Select(one => written[one].Syllable).Distinct());
        }
        var overlapping = part.notes.Where(note => note.OverlapError).Select(note => written[note].Syllable).Distinct().ToArray();
        if (overlapping.Length > 0) {
            throw new Refusal("Notes overlap, and one voice sings one note at a time", overlapping);
        }
        var unsaid = part.phonemes.Where(phoneme => phoneme.Error).DistinctBy(phoneme => phoneme.Parent).ToArray();
        if (unsaid.Length > 0) {
            throw new Refusal(Clean(string.Join("; ", unsaid.Select(phoneme => $"'{phoneme.Parent.lyric}': {phoneme.ErrorException?.Message}"
                    // OpenUtau places a sound at or after the one that follows it where the time for them runs out.
                    + (phoneme.Duration > 0 ? "" : $" The note lasts {Lasting(phoneme.Parent.position, phoneme.Parent.End)}, and "
                        + $"its sounds lack {Lasting(phoneme.End, phoneme.position + 1)} at least")))),
                unsaid.Select(phoneme => written[phoneme.Parent].Syllable));
        }
        if (part.phonemes.Count == 0) {
            throw new Refusal("OpenUtau found nothing to sing");
        }
        notices.Require();
    }

    /// <summary>The time between two ticks of the song, as a person is told it.</summary>
    string Lasting(int from, int to) =>
        FormattableString.Invariant($"{(project.timeAxis.TickPosToMsPos(to) - project.timeAxis.TickPosToMsPos(from)) / 1000:0.000} s");

    /// <summary>
    /// The voice's color for the whole track, chosen before OpenUtau says a word with it: the one the track names, or
    /// OpenUtau's own default. OpenUtau reads the colors a voice has where it validates the track.
    /// </summary>
    string ChooseColor() {
        Track.Validate(new ValidateOptions(), project);
        string[] colors = Track.VoiceColorExp?.options ?? [""];
        int color = job.Color == null ? 0 : Array.IndexOf(colors, job.Color);
        if (color < 0) {
            throw new Refusal($"{job.Voice} has no voice color '{job.Color}'; it has {string.Join(", ", colors.Select(name => $"'{name}'"))}");
        }
        if (Track.VoiceColorExp != null) {
            Track.VoiceColorExp.CustomDefaultValue = color;
        }
        return colors[color];
    }

    /// <summary>
    /// OpenUtau sings the sounds before a note's vowel ahead of the note, and writes nothing of what lies before the
    /// song's start. There the first note starts later by what those sounds lack, its end and every other note staying
    /// where they are, but leaves its vowel half of the note at least, as OpenUtau's own phonemizers do. OpenUtau then
    /// says the note anew, and what it still lacks its sounds are shortened by, all alike.
    /// </summary>
    async Task KeepFirstSounds() {
        if (Starts() >= 0) {
            return;
        }
        var first = part.notes.First();
        double start = first.PositionMs, lead = start - Starts(); // of the note and of the sounds before it
        int later = Math.Min(project.timeAxis.MsPosToTickPos(-Starts()) + 1, first.duration / 2);
        part.notes.Remove(first);
        first.position += later;
        first.duration -= later;
        written[first] = (written[first].Syllable, first.duration);
        part.notes.Add(first);
        await Say();
        RequireSaid();
        bool shortened = Starts() < 0;
        if (shortened) {
            double vowel = project.timeAxis.TickPosToMsPos(first.position), share = vowel / (vowel - Starts());
            foreach (var phoneme in part.phonemes.TakeWhile(phoneme => phoneme.position <= first.position)) {
                var given = phoneme.Parent.GetPhonemeOverride(phoneme.index);
                given.offset = first.position - (int)Math.Floor((first.position - phoneme.position) * share) - phoneme.rawPosition;
                given.preutterDelta = (float)(phoneme.preutter * (share - 1) + (phoneme.preutter - phoneme.autoPreutter)); // with what is written for it
            }
            await Say();
            RequireSaid();
        }
        if (Starts() <= -1) { // a millisecond is less than a tick
            throw new Refusal(FormattableString.Invariant($"The song's first note starts {start / 1000:0.000} s into the song and lasts ")
                + FormattableString.Invariant($"{(first.EndMs - start) / 1000:0.000} s, and the sounds before its vowel take {lead / 1000:0.000} s"),
                [written[first].Syllable]);
        }
        remarks.Add(FormattableString.Invariant($"The first note starts {(first.PositionMs - start) / 1000:0.000} s later than written, as the song has no ")
            + FormattableString.Invariant($"time before it for the sounds ahead of its vowel ({lead / 1000:0.000} s)")
            + (shortened ? ", which are shortened as well" : ""));
    }

    /// <summary>Where the first sound starts, in milliseconds from the song's start: a recording starts its preutterance
    /// ahead of its phoneme.</summary>
    double Starts() => part.phonemes.Min(phoneme => phoneme.PositionMs - phoneme.preutter);

    async Task PredictPitch() {
        await Task.Run(() => new LoadRenderedPitch().RunAsync(
            project, part, [], core, (done, total) => notices.Progress("pitch", 100.0 * done / total), CancellationToken.None));
        // OpenUtau writes the pitch into the score on this loop, before this goes on, and validates the score again.
        await Settle();
        RequireSaid();
    }

    /// <summary>OpenUtau leaves out a phrase it could not build and renders the rest.</summary>
    void RequirePhrases() {
        if (part.renderPhrases.Sum(phrase => phrase.phones.Length) != part.phonemes.Count) {
            throw new InvalidOperationException("OpenUtau did not build every phrase of the track");
        }
    }

    /// <summary>The whole track from the song's start, as OpenUtau exports a track.</summary>
    float[] Render() {
        notices.Stage = "render";
        CancellationTokenSource? cancellation = null;
        var mix = new RenderEngine(project).RenderTracks(core.MainScheduler, ref cancellation, new MixPlanner())[0];
        var source = new ExportAdapter(mix).ToMono(1, 0);
        var samples = new List<float>();
        var buffer = new float[source.WaveFormat.SampleRate];
        for (int read; (read = source.Read(buffer, 0, buffer.Length)) > 0;) {
            samples.AddRange(buffer.AsSpan(0, read));
        }
        if (samples.Exists(sample => !float.IsFinite(sample))) {
            throw new InvalidOperationException("The models gave samples that are not numbers");
        }
        return [.. samples];
    }

    /// <summary>
    /// Tells where OpenUtau took another recording of a Classic voice than the color asked for, and where it left out the
    /// beginning of one, as the sound or the rest before leaves less time than the voice gives it ahead of its vowel.
    /// </summary>
    void RemarkRecordings() {
        string List(IEnumerable<string> sounds) => string.Join(", ", sounds.Distinct());
        foreach (var other in part.phonemes.Where(phoneme => Track.VoiceColorExp?.options.Length > 1)
                .GroupBy(phoneme => phoneme.GetVoiceColor(project, Track)).Select(one => (Color: one.Key, Sounds: one.Where(phoneme => !phoneme.oto.IsColorMatch(one.Key)).ToArray()))) {
            if (other.Sounds.Length > 0) {
                remarks.Add($"The voice has no recording of these sounds in the color '{other.Color}', and they are sung with another: "
                    + List(other.Sounds.Select(phoneme => phoneme.phoneme)));
            }
        }
        var cut = part.phonemes.Where(phoneme => phoneme.maxOtoPreutter - phoneme.preutter >= 1).ToArray(); // milliseconds
        if (cut.Length > 0) {
            remarks.Add("These sounds begin later in their recordings than the voice sets, for want of time before them: "
                + List(cut.Select(phoneme => FormattableString.Invariant($"{phoneme.phoneme} at {phoneme.PositionMs / 1000:0.00} s ")
                    + FormattableString.Invariant($"({phoneme.preutter:0} of {phoneme.maxOtoPreutter:0} ms)"))));
        }
    }

    /// <summary>
    /// What was sung, phrase by phrase, as the score has it: each phoneme as [its symbol, the start and end of its sound
    /// on the song's time in seconds, the lowest and the highest pitch written there (MIDI), and where it belongs
    /// (<see cref="Expression.Place"/>)]. The symbol is the voice's own, by which a write names the sound
    /// (<see cref="Expression.Source"/>). A recording sounds from its preutterance on; a DiffSinger model rounds these times
    /// to its own frames.
    /// </summary>
    object[][][] Sung(USinger voice) {
        int at = 0;
        double End(UPhoneme phoneme) => voice is ClassicSinger ? phoneme.EndMs - phoneme.tailIntrude + phoneme.tailOverlap : phoneme.EndMs;
        return [.. part.renderPhrases.Select(phrase => phrase.phones.Select(phone => {
            var phoneme = part.phonemes[at++];
            int Index(int tick) => Math.Clamp((tick - phrase.position + phrase.leading) / UCurve.interval, 0, phrase.pitches.Length - 1);
            var given = phrase.pitches[Index(phoneme.position)..(Index(phoneme.End) + 1)];
            object[] row = [
                expression.Source(phoneme), Math.Round((phoneme.PositionMs - phoneme.preutter) / 1000, 3), Math.Round(End(phoneme) / 1000, 3),
                Math.Round(given.Min() / 100.0, 2), Math.Round(given.Max() / 100.0, 2), .. expression.Place(new(phoneme, phone)),
            ];
            return row;
        }).ToArray())];
    }

    static string Why(Exception e) {
        var inner = e is AggregateException all ? all.Flatten().InnerExceptions[0] : e;
        return inner is MessageCustomizableException told && string.IsNullOrWhiteSpace(told.Message)
            ? told.SubstanceException.Message : inner.Message;
    }

    /// <summary>A message without the folders of this computer.</summary>
    string Clean(string message) =>
        message.Replace(copy, job.Voice).Replace(job.Resources, "Resources").Replace(job.Home, "the engine's folder");
}

/// <summary>Tells how far OpenUtau is, and keeps the errors it would show in a window.</summary>
sealed class Notices(Action<string, object> tell) : ICmdSubscriber {
    readonly List<ErrorMessageNotification> errors = [];

    /// <summary>What OpenUtau is doing while it reports a percentage of its own.</summary>
    public string Stage { get; set; } = "phonemes";

    public void Progress(string stage, double percent) => tell("progress", new { Stage = stage, Percent = percent });

    public void OnNext(UCommand cmd, bool isUndo) {
        if (cmd is ErrorMessageNotification error) {
            if (error.e?.Message == "Failed to load frq file") {
                // OpenUtau goes on without a recording's frequency table: it finds the pitch in the recording.
                Console.Error.WriteLine(error.e);
                return;
            }
            errors.Add(error);
        } else if (cmd is ProgressBarNotification progress) {
            Progress(Stage, progress.Progress);
        }
    }

    public void Require() {
        if (errors.Count > 0) {
            throw errors[0].e ?? new InvalidOperationException(errors[0].message);
        }
    }
}
