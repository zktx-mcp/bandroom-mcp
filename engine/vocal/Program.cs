using System.Collections.Concurrent;
using System.Text;
using System.Text.Json;
using OpenUtau.Classic;
using OpenUtau.Core;
using OpenUtau.Core.DiffSinger;
using OpenUtau.Core.Util;
using Serilog;
using Serilog.Core;
using Serilog.Events;

namespace Bandroom.Vocal;

/// <summary>
/// Sings one vocal track with OpenUtau's own loading, phonemizing, pitch prediction and rendering, without a window.
/// Started by Bandroom's studio (bandroom/engine/vocal.py) with HOME set to a folder of its own inside the project, and
/// talked to in lines of JSON: the job in (<see cref="Job"/>); the files it will be sung with out ("files"); "go" in,
/// once the person's choice of files is settled; how far it is ("progress"); then the render ("result", its samples in
/// the file the job names) or why it cannot be sung ("refused"). Everything else goes to standard error. It ends with
/// its input: a studio that is gone leaves no engine behind.
/// With "about" and an empty folder as its home, it writes what Bandroom tells of this build, which build.mjs keeps
/// beside it (engine.json): its pronunciation methods, the controls it takes a note's expression by and what each needs
/// of a voice (<see cref="Expression"/>), and what OpenUtau takes a DiffSinger voice's and a vocoder's configuration to
/// hold where it leaves a key out.
/// </summary>
static class Program {
    static readonly JsonSerializerOptions Json = new() {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };
    static readonly TextWriter output = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };

    static void Main(string[] args) {
        // OpenUtau answers an unhandled exception by writing a backup beside the score, so none leaves Main.
        int status = 1;
        try {
            Console.SetOut(Console.Error);
            // OpenUtau reads voice text files as Shift-JIS unless the voice names another encoding.
            Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
            // Some failures reach only OpenUtau's log.
            Log.Logger = new LoggerConfiguration().MinimumLevel.Error().WriteTo.Sink(new ErrorLog()).CreateLogger();
            if (args is ["about", string home]) {
                Start(new MainLoop(), home);
                output.WriteLine(JsonSerializer.Serialize(
                    new { Methods = Method.Probe(), Expressions = Expression.About(), Dsconfig = new DsConfig(), Vocoder = new DsVocoderConfig() },
                    new JsonSerializerOptions(Json) { IncludeFields = true })); // what is not there is said, as null
            } else {
                Sing();
            }
            status = 0;
        } catch (Refusal refusal) {
            Tell("refused", new { refusal.Message, refusal.Syllables, refusal.Notes, refusal.Words });
            status = 0;
        } catch (Exception e) {
            Console.Error.WriteLine(e);
        }
        Environment.Exit(status);
    }

    static void Tell(string what, object value) {
        lock (output) {
            output.WriteLine(JsonSerializer.Serialize(new Dictionary<string, object> { [what] = value }, Json));
        }
    }

    static void Sing() {
        var input = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false));
        var job = JsonSerializer.Deserialize<Job>(input.ReadLine() ?? throw new EndOfStreamException(), Json)!;
        var go = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        new Thread(() => {
            while (input.ReadLine() is string line) {
                if (line == "go") {
                    go.TrySetResult();
                }
            }
            Environment.Exit(1);
        }) { IsBackground = true }.Start();
        var mainLoop = new MainLoop();
        Start(mainLoop, job.Home);
        mainLoop.RunUntil(new Singing(job, Tell).Run(go.Task));
    }

    /// <summary>
    /// OpenUtau keeps its settings and cache under the user's home, and on Windows in the folder of its own program: here
    /// all of it is in <paramref name="home"/>. It decides where once, and deletes an old cache there, so the home is
    /// checked before any OpenUtau code runs, and what it decided before anything is written.
    /// </summary>
    static void KeepIn(string home) {
        const string baseDirectory = "APP_CONTEXT_BASE_DIRECTORY";
        string kept = Path.GetFullPath(home);
        if (OperatingSystem.IsWindows()) {
            object? program = AppContext.GetData(baseDirectory);
            AppContext.SetData(baseDirectory, kept);
            _ = PathManager.Inst;
            AppContext.SetData(baseDirectory, program);
        } else if (Path.GetFullPath(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile)) != kept) {
            throw new InvalidOperationException("The engine is started with a home of its own inside the project");
        }
        foreach (string path in new[] { PathManager.Inst.DataPath, PathManager.Inst.CachePath }) {
            string inside = Path.GetRelativePath(kept, path);
            if (inside.StartsWith("..") || Path.IsPathRooted(inside)) {
                throw new InvalidOperationException($"OpenUtau would write in {path}, outside the folder it was given");
            }
        }
    }

    static void Start(MainLoop mainLoop, string home) {
        KeepIn(home);
        SynchronizationContext.SetSynchronizationContext(mainLoop);
        var core = DocManager.Inst;
        core.PostOnUIThread = action => mainLoop.Post(_ => action(), null);
        core.Initialize(Thread.CurrentThread, TaskScheduler.FromCurrentSynchronizationContext());
        // The Classic renderers ask it for a resampler, their own included.
        ToolsManager.Inst.Initialize();
        // A track is rendered once, when it is asked to be.
        Preferences.Default.PreRender = false;
        Directory.CreateDirectory(PathManager.Inst.CachePath);
        // Without its worker OpenUtau builds the phrases where it validates the score, so none is waited for.
        OpenUtau.Core.Pipeline.PhraseSourceBuilder.Current?.Dispose();
    }
}

/// <summary>
/// What is sung and with what, as the server decided it (bandroom/core/singing.py). Paths are inside Resources. The
/// vocoder is the one the track names, if any: the voice decides whether one is used.
/// </summary>
sealed record Job(
    string Home, string Resources, string Output, string Voice, string? Vocoder, string? Color,
    Dictionary<string, Pronunciation> Pronunciation, Dictionary<string, string> Lexicons,
    double[][] Tempos, Segment[][] Phrases);

/// <summary>How a language's words are said: OpenUtau's method, by its name, and the data it needs.</summary>
sealed record Pronunciation(string? Method, string? Data);

/// <summary>
/// A sung syllable's part in one phrase (bandroom/core/phrases.py), its notes [start tick, end tick, pitch], and, where
/// any of them is written with expression, what each is written with, by control (null: nothing).
/// </summary>
sealed record Segment(int Syllable, string Role, int[][] Notes, Said[] Said, Dictionary<string, JsonElement>?[]? Expression = null);

/// <summary>A spoken span as one sung syllable says it: its number, its text, its pieces, and which this syllable says.</summary>
sealed record Said(int Span, string Text, string[] Pieces, int At, string? Language, string? Hint);

/// <summary>
/// Why the track cannot be sung as it is written, with the syllables it is about, and the notes whose expression it is
/// about, by the tick each was written at, and of those that go on with a word [the note, the note the word begins on].
/// </summary>
sealed class Refusal(string message, IEnumerable<int>? syllables = null, IEnumerable<int>? notes = null, IEnumerable<int[]>? words = null) : Exception(message) {
    public int[] Syllables { get; } = [.. syllables ?? []];
    public int[] Notes { get; } = [.. notes ?? []];
    public int[][] Words { get; } = [.. words ?? []];
}

/// <summary>The main thread's work queue, which OpenUtau expects a window to provide.</summary>
sealed class MainLoop : SynchronizationContext {
    readonly BlockingCollection<(SendOrPostCallback Callback, object? State)> queue = new();

    public override void Post(SendOrPostCallback d, object? state) => queue.Add((d, state));

    public void RunUntil(Task task) {
        // Wakes the queue when the task ends on another thread.
        task.ContinueWith(ended => Post(state => { }, null), TaskScheduler.Default);
        while (!task.IsCompleted) {
            var (callback, state) = queue.Take();
            callback(state);
        }
        task.GetAwaiter().GetResult();
    }
}

/// <summary>Writes OpenUtau's logged errors to standard error.</summary>
sealed class ErrorLog : ILogEventSink {
    public void Emit(LogEvent logEvent) {
        Console.Error.WriteLine(logEvent.RenderMessage());
        if (logEvent.Exception != null) {
            Console.Error.WriteLine(logEvent.Exception);
        }
    }
}
