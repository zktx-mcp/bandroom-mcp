# Bandroom

**Make music with AI.** Describe a short piece, listen to it in Studio and highlight a passage to revise. Bandroom keeps the song in a folder on your Mac. You can mix instruments and vocals, mark a save point and export your work.

[Get started](../../README.md#getting-started) · [Studio](../studio.md) · [Project files](../projects.md) · [MCP tools](../../bandroom/guide/composing/tools.md) · [Listing and assets](listing.md)

![Bandroom Studio with a vocal waveform and instrumental tracks](../images/bandroom-studio.jpg)

## Try a complete song

Use a new folder in a local session. The repository plugin needs Git, Node.js 22.14.0 or later and npm. Use an app with an embedded browser for Studio. You do not need a Bandroom account, subscription or API key. Your AI app may have its own requirements.

1. “I want to use Bandroom MCP in this folder. Check whether a piano sound is available.” Review the folder and any setup prompts. Setup tries to download about 40 MB of instrument sounds and a license.
2. “Write four bars of gentle piano in C major at 90 BPM. End on C and open Studio.” Press **Play**. You should see the playhead move across the four bars.
3. In the piano lane, Shift+click the last bar. “Make only the marked bar softer.” The assistant should use the selection. Play the ending again.
4. “Mark a save point called First mix and list the points in this work.” Check the revision and filename against Studio.
5. “Export the current mix as WAV in this project.” Look for a WAV named for the work in `exports/`. Only approve replacement if you want to overwrite an earlier export.

The [review cases](review-cases.json) also cover requests the assistant should decline or clarify. Use a disposable project.

## Optional recording analysis

[Separate or transcribe a project WAV](../studio.md#compare-a-recording) on a Mac with Apple silicon, arm64 Node.js and macOS 13.3 or later. Review any required downloads before consenting in conversation or Studio. Analysis runs locally. Asking your assistant to hear a source excerpt can send it to your app’s model provider.

## Optional vocals

On a Mac, rendering requires Apple silicon and arm64 Node.js. In `resources/`, supply a Classic UTAU voicebank, or a DiffSinger one with a matching vocoder, and any necessary pronunciation files. Ask the assistant to check the files with `get_voices`, create a vocal track with the chosen voice and fit original words to a melody that plays one note at a time. Open Studio and check [the singing engine](../studio.md#the-singing-engine) in **Studio status** beside **Play**. If it’s missing, review the download and approve it in conversation or Studio. Once it’s ready, select the vocal in **Track**, open **Lyrics** and press **Sing** with its name, or ask the assistant to request the render. The voice is made locally. Keep Studio open until the waveform appears. Unmute the vocal, mute its guide if desired, and play the mix.

Bandroom supplies no voicebanks, vocoders or pronunciation files. A missing voicebank does not prevent instrumental composition. MIDI carries no recorded vocals. [Vocal instructions and limits](../studio.md#add-singing)

## Control and support

The assistant can edit tracks it owns, including replacing notes. Lock tracks in Studio and keep your own project backups. All connected assistants share one project identity. A listening request can send audio to your AI app and potentially to an external model. Ordinary playback does not send audio to the assistant.

[Privacy](privacy.md) · [Terms](terms.md) · [Report a problem](https://github.com/zktx-mcp/bandroom-mcp/issues)

GitHub Issues is public. Include the app, Bandroom version, operation and a redacted error. Never post tokens, credentials, complete settings, personal file paths, or private songs.
