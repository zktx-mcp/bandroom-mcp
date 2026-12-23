# Words used in this guide

Use these definitions to match the terms in tool inputs, results and error messages.

| Word | Meaning |
|---|---|
| project | The folder that holds one song and everything about it. |
| song | The music in a project. |
| the person | The human you work with. They listen and select in the studio. |
| song info | Song-wide metadata and starting values. |
| starting values | The stored `starting_values` of `time_sig`, `bpm` and `key`. |
| section | Shared writing with a name, bar count, grid and optional chords, tempo and key. |
| time signature | A section's `time_sig` at its first bar, and `time_sig_changes` at subsequent section bars. |
| structure | Sections, occurrence order and occurrence settings. |
| layout | The section grids and the performed bars that the order and settings produce. |
| occurrence | One visit to a section, with a stable `id` and its ordinal within the section. The performed read uses `occurrence` for the ID. A selection uses `occurrence` for the ordinal and `occurrence_id` for the ID. |
| occurrences | Visits in playing order, with `id`, `section`, `start_bar` and performed `bars`. |
| id | Identity that survives moving an occurrence or renaming a track or section. Selection calls it `occurrence_id` when it identifies a visit. |
| occurrence settings | `occurrence_settings` stored by selector. An `id` follows one visit, and `last` follows the final visit to its section. |
| repeat bars | `repeat_bars` gives the inclusive range of section bars and total traversal count. A `pass` numbers a traversal from 1. |
| written form | How much of a section, repeat or appended bars is written: `written_bars` of a section or appended bars, `written_count` of a repeat, the same as what plays when absent. Tempo and key marks and curves are laid out on it. |
| play range | How much of the written form plays: a section's `bars`, a repeat's `count`, the appended `bars`. |
| transition | Where two played bars are neighbours that are not neighbours in the written form, so a value can jump at the seam. |
| appended bars | `appended_bars` extends an occurrence with bars in a stored signature. `appended_bar` addresses a bar in that extension. |
| tempo map | `tempo_map` is the occurrence's tempo points, including ramp targets. |
| key changes | `key_changes` sets key signatures within an occurrence. |
| transpose | `transpose` shifts pitched notes, key pressure and key signatures by semitones. |
| chords | A chart written bar by bar on the section grid. |
| rebar | Redraw barlines with performance ticks fixed. |
| time signature resolution | `time_sig_resolution` supplies choices after `TIME_SIG_RESOLUTION_REQUIRED`, which lists `affected` sections, items and `choices`. A deletion reports `deleted`. |
| pedal lifts | `pedal_lifts` stores lift ticks and the covered end tick to preserve the automatic pedal on rebar. |
| track | A named part such as `Piano`. Tools use its name as `track`. A track can change instruments as the song plays. |
| clip | One track’s writing for one section. Occurrences share the clip and can play it differently through their settings. |
| lyrics | Words to sing, kept apart from the notes under a name (`"verse1"`): their `text`, `language`, `marks`, `voice`, `vocoder`, `lexicons`, `fit` and `mix`. A melody edit never changes them. `write_lyrics` writes them, `get_state` with `detail="lyrics"` reads them. |
| render | A whole lyrics part sung by its voicebank in the studio (Sing, or `sing`), rests silent, kept with the project and never edited. Play and `listen` mix it while it is `current`; once what is sung changes (words, marks, voice, vocoder, lexicon, notes or tempo) the part's `line` is `stale` and it is rendered again whole. See `singing`. |
| muted | A track or lyrics the person switched off in the studio: left out of Play and `listen` alike, with the song unchanged. |
| fit | Which notes of one track's melody sing which syllable of lyrics. It holds while that melody stays as it was read: its state is `current`; `stale` once the melody changed or its track is gone; `none` without a fit. |
| syllable | A piece of the lyrics' text, up to its end, with the notes that sing it: the first is its onset, the rest hold it. A note no syllable lists is not sung. |
| performed note number | A note of a track's melody, counted from 1 in the order the song plays it: each time a section plays, each pass of a repeat. `get_state` with `detail="melody"` numbers them. Not a pitch (a MIDI note number). |
| melody identity | The `melody` of a track as read: its notes' song ticks, lengths and pitches in order, and the track itself. A fit is written with it, and holds while it is the track's. |
| voice | The voicebank that sings lyrics, by its folder's path inside `Resources/`. `get_voices` lists them. |
| vocoder | What turns a voicebank's output into sound, chosen per lyrics by its folder's path inside `Resources/`; none unless chosen. Parts may share one or use different ones. |
| marks | Ranges of the lyrics' text with their own `language` or a pronunciation `hint`. |
| input | What a lyrics part is rendered from while its fit is current: the sung notes with their seconds, what each sung span says and how, the voice, vocoder and lexicons. `get_state` with `detail="lyrics"` gives it as `input`, which changes when any of these does. |
| note lyric | A note's own `lyric`: text the MIDI file carries on that note, played again wherever its clip plays. Not lyrics: no voice sings it. |
| automation | Values that change over time while notes sound: controllers, pitch bend, pressure (on the whole channel or on one key) and NRPN parameters. Each one is a curve: points joined in time. |
| parameter | A synthesizer setting chosen by number rather than by a controller: an NRPN (non-registered parameter number) in a clip's `parameters`, or a registered one the export sends from a track setting (tuning, bend range). |
| mode message | A channel mode message (controllers 120–127 except 122): mono or poly, all notes off, reset all controllers. A track's `mode_messages`. |
| sound | What an instrument plays, from a soundfont in `Resources/` (taken from the default one unless the instrument names another): a General MIDI program, a variation of one (another sound at the same program number, chosen by its bank), or a drum kit. `get_sounds` lists them. The instrument keeps the soundfont it was taken from as its `resource` (path and content) and plays only that file. |
| controller | A MIDI control change (CC; CC7 is control change number 7), such as volume, expression or the sustain pedal, by name or number. |
| RMIDI | A MIDI file with its sound bank embedded (`.rmi`). The studio checks it on download and shows any number changes or the reason it cannot supply a file. |
| bank LSB | The second bank select number (CC32) after the bank (CC0), which some devices use to choose a variation. An instrument's `bank_lsb`. |
| mix | A track's five mix settings: volume, pan, and the reverb, chorus and delay sends. Lyrics have volume and pan for their sung line. |
| effects | The reverb, chorus and delay the whole song uses, and its equalizer. |
| GS part settings | Settings a Roland GS synthesizer keeps for one part (channel) that no channel message reaches, such as its scale tuning. A track's `gs`. |
| system exclusive | A message to the synthesizer itself rather than to one channel. `system_exclusive` on the song or a track. |
| reset message | A system exclusive message that sets the whole synthesizer to a format's basic settings: `gm_on` (General MIDI 1 System On), `gs_reset` (GS Reset). It can clear earlier settings. Put an initial reset first in the song. |
| tick | The unit of time: 480 ticks per quarter note. |
| revision | The number of a change. Every change gets the next number. |
| agent | An AI app connected to the project. Its id is like `ai.main`. |
| main agent | The agent the person talks to. It can edit the song, subject to track ownership. The person can also make changes in the studio. |
| role | What an agent may do: `main` changes the song, a track's content only as its owner; `player` reads it. |
| owner | Who besides the person may edit a track’s content. A new track is the main agent's; `human` is a locked track, and unlocking gives it back to the main agent. Rebar can rewrite addresses while keeping performance ticks fixed. |
| author | Who made a change: an agent id, `human` (the person) or `system` (the main agent's registration when the project was created). A memo's `author` wrote its current text; who started it keeps the right to change it. |
| library | The instruments and agents the song has added, each with a version: `gm.cello@1` is version 1 of the General MIDI cello. |
| style | Free text kept with a track on how it should be played. It is for you and the person to read; it does not change the sound. |
| studio | The local web page where the person sees and hears the song, selects tracks and bars, sings lyrics and mutes parts. |
| listening permission | Whether the person lets an AI listen in this project. Only the person turns it on or off, in the studio. |
| common audio output | The sound of song bars as the studio plays the song from its beginning, which `listen` puts in its answer as WAV audio, with the `work`, `revision` and `bars` it was made from. It is in that answer only; the person hears the same by playing those bars in the studio with the same mutes. Bandroom knows it put it in the answer, not whether you heard it. |
| tag | A name on a part of the song (tracks over bars) or on the whole song, with memos under it. Not in the MIDI file; a revert does not touch it. |
| memo | Text under a tag. Use `#name` to refer to a tag or `@agent_id` to mention an agent. |
| selection | The tracks and bars the person selected in the studio. Its `labels` (`Piano@9-16`) name it in chat. It describes each performed span. |
| position | Song metadata uses song `bar`, `beat` and `tick`. Notes and curves use section `position` (`bar:beat:tick`). Occurrence marks use section bars with optional pass or appended bars. |
| location | A tag’s tracks and section identities, numeric occurrence and performed bar range. |
| warning | A message such as the `warnings` naming tags whose tick coverage changed on rebar. |
| not played | What the song keeps without playing it, including silent entries preserved by rebar and pitched material outside MIDI range after transpose. Results list it as `not_played`. |
| returned | What plays again after a write, and the tags found again, listed as `returned` in its answer. |
| marker | A named position in the song, in the MIDI file. Every section's name is one; `set_song_info` adds more. Different from a tag: a marker goes into the MIDI file. |
| cue point | A position where something happens alongside the music (a sound effect, a scene), in the MIDI file. |
| unset | In song info, track, effects, section and occurrence settings, names of settings to take away or return to their default, or of whole lists to take away; in a clip, whole automation fields, kept points included. |

Track and section names, like the title and texts, have no length limit, and the tools never shorten them. Keep names short labels (`Piano`, `Chorus`): you and the person point at the music with them, and the studio shortens long ones on screen. A name is kept exactly as given; a call finds a track, section or tag by it without counting white space at either end or how its letters are composed (Unicode NFC), so `Piano ` calls `Piano`. For the same reason a song cannot have two tracks, two sections or two tags whose names differ only so: in `set_structure` such a name is the section that already has it. To respell a section's name, give it with `copy_of` naming that same section (`{"name": "Verse", "copy_of": "Verse "}`) and leave the old spelling out.
