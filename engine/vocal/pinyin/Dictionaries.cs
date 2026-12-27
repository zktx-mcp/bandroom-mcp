using System;
using System.IO;

namespace Pinyin
{
    /// <summary>
    /// The dictionaries the library reads characters with, from the folder a project names for a language instead of from
    /// the assembly. The library asks its assembly for each of them (DictUtil.LoadDict), and Assembly and Environment are
    /// the ones below there, as names in its own namespace come before those it imports.
    /// </summary>
    public sealed class Dictionaries
    {
        /// <summary>The files of a language, as the library names them (ChineseG2p) and its source holds them in dict/.</summary>
        public static readonly string[] Files = { "phrases_map.txt", "phrases_dict.txt", "user_dict.txt", "word.txt", "trans_word.txt" };

        /// <summary>The folder of a language's files, by the library's own name of the language ("mandarin", "cantonese"),
        /// or null where the project names none and no character is to be read.</summary>
        public static Func<string, string?> Find { get; set; } = language => throw new NotNamed(language);

        /// <summary>A language's dictionaries were asked for before any were named.</summary>
        public sealed class NotNamed : Exception
        {
            public string Language { get; }
            public NotNamed(string language) : base($"No dictionaries are named for {language}") { Language = language; }
        }

        internal Stream GetManifestResourceStream(string name)
        {
            string[] parts = name.Split('.', 4); // Pinyin.dict.mandarin.word.txt
            return Find(parts[2]) is string folder ? new MemoryStream(File.ReadAllBytes(Path.Join(folder, parts[3]))) : Stream.Null;
        }
    }

    static class Assembly
    {
        internal static Dictionaries GetExecutingAssembly() => new Dictionaries();
    }

    static class Environment
    {
        /// <summary>The library splits a file into lines by it and trims each one, so a file of any system reads the same.</summary>
        internal const string NewLine = "\n";
    }
}
