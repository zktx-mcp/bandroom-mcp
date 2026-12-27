using System;
using System.IO;
using System.Runtime.CompilerServices;

namespace OpenUtau.Core.G2p.Data {
    /// <summary>
    /// Compiled into OpenUtau.Core in place of its generated class of the same name. Each pronunciation pack is read
    /// from the file the project names for it, instead of from the assembly.
    /// </summary>
    static class Resources {
        /// <summary>The file of a pack, by OpenUtau's own name of the pack (g2p-ko.zip).</summary>
        internal static Func<string, string> Find { get; set; } = pack => throw new FileNotFoundException(pack);

        internal static byte[] g2p_arpabet => Read();
        internal static byte[] g2p_arpabet_plus => Read();
        internal static byte[] g2p_de => Read();
        internal static byte[] g2p_de_marzipan => Read();
        internal static byte[] g2p_es => Read();
        internal static byte[] g2p_fil => Read();
        internal static byte[] g2p_fr => Read();
        internal static byte[] g2p_fr_millefeuille => Read();
        internal static byte[] g2p_it => Read();
        internal static byte[] g2p_ja_mono => Read();
        internal static byte[] g2p_ko => Read();
        internal static byte[] g2p_pt => Read();
        internal static byte[] g2p_ru => Read();

        static byte[] Read([CallerMemberName] string name = "") =>
            File.ReadAllBytes(Find(name.Replace('_', '-') + ".zip"));
    }
}
