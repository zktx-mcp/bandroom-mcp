# Words used in this guide

Each idea has one name, used the same way in the tools, their results, the errors and this guide.

| Word | Meaning |
|---|---|
| section | A named part of the song with a length in bars (`Intro`, `A`, `Chorus`). A section can come back later; each time it plays is an occurrence. |
| structure | The order of the sections, their lengths and the chords of each. |
| track | One instrument. Its id is a short name such as `Piano`. |
| clip | What one track plays in one section. Every occurrence of the section plays the same clip. |
| automation | Values that change over time while notes sound: controllers (volume, expression, sustain pedal, ...), pitch bend and pressure. Each one is a curve of points. |
| tick | The unit of time: 480 ticks per quarter note. |
| revision | The number of a change. Every change gets the next number. |
| agent | An AI app connected to the project. Its id is like `ai.main`. |
| role | What an agent may do: `main` changes the song; `player` reads it. |
| author | Who made a change: an agent id, `human` (the person) or `system`. |
| library | The instruments and other items the song has registered, each with a version (`gm.cello@1`). |
| style | Free text kept with a track on how it should be played. It is for you and the person to read; it does not change the sound. |
| studio | The local web page where the person sees, hears and selects parts of the song. |
