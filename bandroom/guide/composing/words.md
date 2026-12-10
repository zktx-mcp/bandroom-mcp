# Words used in this guide

Each idea has one name, used the same way in the tools, their results, the errors and this guide.

| Word | Meaning |
|---|---|
| project | The folder that holds one song and everything about it. |
| song | The music in a project. |
| the person | The human you work with. They listen and select in the studio. |
| song info | The song's title, key and time signature, and the bars where the time signature or key changes. |
| section | A named stretch of the song with a length in bars (`Intro`, `A`, `Chorus`). A section can come back later; each time it plays is an occurrence. |
| structure | The order of the sections, their lengths and the chords of each. Answers list it as `sections`: each name, its bars and the bar it starts at. |
| track | One instrument, named such as `Piano`; the tools take the name as `track`. |
| clip | What one track plays in one section. Every occurrence of the section plays the same clip. |
| automation | Values that change over time while notes sound: controllers, pitch bend, pressure (on the whole channel or on one key) and NRPN parameters. Each one is a curve: points joined in time. |
| parameter | A synthesizer setting chosen by number rather than by a controller: an NRPN (non-registered parameter number) in a clip's `parameters`, or a registered one the export sends from a track setting (tuning, bend range). |
| mode message | A channel mode message (controllers 120–127): mono or poly, all notes off, reset all controllers. A track's `mode_messages`. |
| sound | What an instrument plays, from a soundfont in `soundfonts/` (the default one unless the instrument names another): a General MIDI program, a variation of one (another sound at the same program number, chosen by its bank), or a drum kit. `get_sounds` lists them. |
| controller | A MIDI control change (CC; CC7 is control change number 7), such as volume, expression or the sustain pedal, by name or number. |
| bank LSB | The second bank select number (CC32) after the bank (CC0), which some devices use to choose a variation. An instrument's `bank_lsb`. |
| mix | A track's five mix settings: volume, pan, and the reverb, chorus and delay sends. |
| effects | The reverb, chorus and delay the whole song uses, and its equalizer. |
| GS part settings | Settings a Roland GS synthesizer keeps for one part (channel) that no channel message reaches, such as its scale tuning. A track's `gs`. |
| system exclusive | A message to the synthesizer itself rather than to one channel. `system_exclusive` on the song or a track. |
| reset message | A system exclusive message that sets the whole synthesizer to a format's basic settings: `gm_on` (General MIDI 1 System On), `gs_reset` (GS Reset). It undoes what was sent before it, so it belongs first, at the start of the song. |
| tick | The unit of time: 480 ticks per quarter note. |
| revision | The number of a change. Every change gets the next number. |
| agent | An AI app connected to the project. Its id is like `ai.main`. |
| main agent | The agent the person talks to. It is the only one that changes the song. |
| role | What an agent may do: `main` changes the song; `player` reads it. |
| owner | Who may change a track: the main agent, or `human` when the person has locked it in the studio. |
| author | Who made a change: an agent id, `human` (the person) or `system` (the main agent's registration when the project was created). |
| library | The instruments and agents the song has added, each with a version: `gm.cello@1` is version 1 of the General MIDI cello. |
| style | Free text kept with a track on how it should be played. It is for you and the person to read; it does not change the sound. |
| studio | The local web page where the person sees and hears the song and selects tracks and bars. |
| tag | A name on a part of the song (tracks over bars) or on the whole song, with memos under it. Not in the MIDI file; a revert does not touch it. |
| memo | Free text under a tag. The first says what the tag is about; the rest are replies. `#name` points at a tag, `@agent_id` calls an agent. |
| selection | The tracks and bars the person selected in the studio. Its `labels` (`Piano@9-16`) name it in chat. |
| position | A point on the song's bars: `bar`, counted over the whole song, with `beat` and `tick` when it is not the bar's start. A note's `position` (`bar:beat:tick`) counts within its section. |
| not played | What the song keeps without playing it: what lies on bars or beats the song no longer has, and the clips and chords of a section left out of it. Shortening deletes nothing; results list it as `not_played`. |
| returned | What plays again after a change of the song's bars, and the tags found again, listed as `returned` by `set_structure`. |
| marker | A named position in the song, in the MIDI file. Every section's name is one; `set_song_info` adds more. Different from a tag: a marker goes into the MIDI file. |
| cue point | A position where something happens alongside the music (a sound effect, a scene), in the MIDI file. |
| unset | In `set_song_info`, `set_track` and `set_effects`: names of settings to take away or return to their default, or of whole lists to take away. |

Track and section names, like the title and texts, have no length limit, and the tools never shorten them. Keep names short labels (`Piano`, `Chorus`): you and the person point at the music with them, and the studio shortens long ones on screen. A name is kept exactly as given; a call finds a track, section or tag by it without counting white space at either end or how its letters are composed (Unicode NFC), so `Piano ` calls `Piano`. For the same reason a song cannot have two tracks, two sections or two tags whose names differ only so: in `set_structure` such a name is the section that already has it. To respell a section's name, give it with `copy_of` naming that same section (`{"name": "Verse", "copy_of": "Verse "}`) and leave the old spelling out.
