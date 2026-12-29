# Words used in this guide

Use these definitions to match the terms in tool inputs, results and error messages.

| Word | Meaning |
|---|---|
| project | A folder for one active work, backups and resources. |
| work file | The active song, history, mutes and renders in `Work/work.bandroom`. |
| song | The instrument and vocal tracks in a work. |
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
| transpose | `transpose` shifts pitched notes, the curves of single keys (key pressure, key bend) and key signatures by semitones. |
| chords | A chart written bar by bar on the section grid. |
| rebar | Redraw barlines with performance ticks fixed. |
| time signature resolution | `time_sig_resolution` supplies choices after `TIME_SIG_RESOLUTION_REQUIRED`, which lists `affected` sections, items and `choices`. A deletion reports `deleted`. |
| pedal lifts | `pedal_lifts` stores lift ticks and the covered end tick to preserve the automatic pedal on rebar. |
| track | A named part such as `Piano` or `Lead vocal`, named in tools as `track`; names are unique across kinds. Its `kind`, fixed when made, is `instrument` (the default) or `vocal`. |
| clip | One instrument track’s writing for one section. Occurrences share the clip and can play it differently through their settings. |
| lyrics | A vocal track's words to sing, kept apart from the notes: `text`, `language`, `marks` and `fit`. `write_lyrics` writes them; a melody edit never changes them. |
| vocal track | A track of kind `vocal`: its owner, `mix` (volume, pan and effect sends), what sings it (`voice`, `voice_color`, `vocoder`, `pronunciation`, `lexicons`), its lyrics, its expression and the render it keeps. No channel, instrument or clips; its guide supplies the melody. |
| guide | The instrument track a vocal track's lyrics are fitted to (`fit.track`). Only read: its owner, lock and mute do not matter. |
| expression (of a vocal track) | How its notes are sung: level, pitch gestures, the voice's tone and single sounds, written for each note as the song plays it and kept on the vocal track (`write_expression`). Not CC 11 of an instrument, the controller of the same name. |
| render | A vocal track rendered whole, rests included, by the studio; the work keeps one per vocal track, played until it is rendered again (`singing`). |
| muted | A track switched off in the studio, instrument or vocal: left out of Play, `listen` and the WAV export, the song unchanged. A new vocal track starts muted, an instrument track on. |
| singing engine | The program that renders vocal tracks, downloaded once by the MCP server as it starts. Whether it is ready (`engine_ready` in `get_voices`) is a fact of the computer, apart from the song and its mutes; only a new render needs it (`singing`). |
| fit | Which notes of one instrument track's melody sing which syllable of a vocal track's lyrics. It is `current` while that melody stays as read, `stale` once it changed or the guide is gone, `none` without a fit. It determines caption timing, MIDI lyric events and readiness to render. Saved audio plays independently. |
| syllable | A piece of the lyrics' text, up to its end, with the notes that sing it: the first is its onset, the rest hold it. A note no syllable lists is not sung. |
| performed note number | A note of a track's melody, counted from 1 in the order the song plays it, each pass included (`detail="melody"`). Not a pitch. |
| melody identity | The `melody` of a track as read: its notes' song ticks, lengths and pitches in order, and the track itself. A fit is written with it, and holds while it is the track's. |
| voice | The voicebank that sings a vocal track, a Classic UTAU or a DiffSinger one, by its folder's path inside `Resources/`. `get_voices` lists them. |
| vocoder | What turns a DiffSinger voicebank's output into sound, chosen per vocal track by its folder's path inside `Resources/`; none unless chosen. |
| marks | Ranges of the lyrics' text with their own `language` or a pronunciation `hint`. |
| input | What a vocal track is rendered from while its fit is current: the sung notes with their seconds, the expression they are written with, what each sung span says and how, and what sings them, as `detail="lyrics"` gives it (`input`); it changes when any of these does. |
| note lyric | A note's own `lyric`: text the MIDI file carries on that note, played again wherever its clip plays. Not lyrics: no voice sings it. |
| automation | Values that change over time while notes sound: controllers, pitch bend and pressure (each on the whole channel or on one key) and NRPN parameters. Each one is a curve: points joined in time. |
| parameter | A synthesizer setting chosen by number rather than by a controller: an NRPN (non-registered parameter number) in a clip's `parameters`, or a registered one the export sends from a track setting (tuning, bend range). |
| mode message | A channel mode message (controllers 120–127 except 122): mono or poly, all notes off, reset all controllers. An instrument track’s `mode_messages`. |
| sound | What an instrument plays, from a soundfont in `Resources/` (taken from the default one unless the instrument names another): a General MIDI program, a variation of one (another sound at the same program number, chosen by its bank), or a drum kit. `get_sounds` lists them. The instrument keeps the soundfont it was taken from as its `resource` (path and content), and the studio asks for the sound from that file (see `instruments`). |
| controller | A MIDI control change (CC; CC7 is control change number 7), such as volume, expression or the sustain pedal, by name or number. |
| RMIDI | A MIDI file with its sound bank embedded (`.rmi`). The studio checks it on download and shows any number changes or the reason it cannot supply a file. |
| bank LSB | The second bank select number (CC32) after the bank (CC0), which some devices use to choose a variation. An instrument's `bank_lsb`. |
| mix | A track's mix settings, instrument or vocal: volume, pan and the reverb, chorus and delay sends. See `mix`. |
| system | The rules the synthesizer plays by: General MIDI 1 or 2, Roland GS or Yamaha XG. A reset message chooses it. It decides which bank finds a sound and which effects run. |
| effects | What `set_effects` chooses: the reverb, chorus and delay the whole song shares and its equalizer, the insertion effects, and XG's own (see `effects`). |
| insertion effect | An effect an instrument track's whole sound goes through, instead of being sent to beside the dry sound. |
| effect type | Which effect a block plays, by name (`type`). The GS insertion and XG effects have `parameters` of their own for each type. |
| GS part settings, XG part settings | Settings a Roland GS or Yamaha XG synthesizer keeps for one part (channel) that no channel message reaches, such as its scale tuning. An instrument track’s `gs` and `xg`. |
| synthesizer settings | What the studio's own synthesizer can do that no MIDI message carries, such as the song's `gain`. `synthesizer` on the song or an instrument track. No MIDI file has them. |
| drum map, drum setup | Where a drum part keeps the settings of its kit's single keys: drum map 1 or 2 in GS (`drum_map`), drum setup 1 to 16 in XG (`part_mode`). Tracks on the same one share them; drum map 2 and drum setup 1 are one in the studio's synthesizer. |
| user drum set | One of two GS drum kits put together key by key from other kits: `user_drum_set` in the song's `system_exclusive`. |
| key tuning | The pitch of single keys of a program, for every track that plays it: `key_tuning` in the song's `system_exclusive`. |
| key bend | One key's own pitch curve while the track's other notes hold: `key_bend` in a clip. No MIDI file has it. |
| generator | One value of a soundfont's sound, such as its filter cutoff, which an NRPN can move. |
| system exclusive | A message to the synthesizer itself rather than to one channel. `system_exclusive` on the song or an instrument track, by name or as bytes. |
| reset message | A system exclusive message that sets the whole synthesizer to a format's basic settings: `gm_on` (General MIDI 1 System On), `gm2_on` (General MIDI 2 System On), `gs_reset` (GS Reset), `xg_on` (XG System On). It can clear earlier settings. Put an initial reset first in the song. |
| tick | The unit of time: 480 ticks per quarter note. |
| revision | A recorded edit’s number within a work. |
| agent | Who works through the tools: each connected AI app is the main agent, `ai.main`. |
| main agent | The agent the person talks to. It can edit the song, subject to track ownership. The person can also make changes in the studio. |
| role | What an agent may do: `main` for the main agent. See `tools`. |
| owner | Who besides the person may edit a track’s content. A new track is the main agent's; `human` is a locked track, and unlocking gives it back to the main agent. Rebar can rewrite addresses while keeping performance ticks fixed. |
| author | Who made a change: an agent id, `human` (the person) or `system` (the main agent's registration when the song was created). A memo's `author` wrote its current text and holds the right to change it. |
| library | The instruments and agents the song has added, each with a version: `gm.cello@1` is version 1 of the General MIDI cello. |
| style | Text about how to play an instrument track. You and the person can read it. It has no effect on the sound. |
| studio | The local page for playback, Track focus, Mix and editing. |
| common audio output | The studio processor’s audio from the start, cut to the requested bars with the saved mix and mutes. `listen` returns it in its reply only (`listening`). |
| WAV export | The whole common audio output as one file, on request only, refused while a vocal track switched on has no render: `export_wav` writes `common.wav`; the studio's **Download WAV** goes to the person's browser. |
| tag | A name on a part of the song (tracks over bars) or on the whole song, with memos under it. Not in the MIDI file. |
| memo | Text under a tag. Use `#name` to refer to a tag or `@agent_id` to mention an agent. |
| selection | Track lanes and bars marked with Shift (`labels` such as `Piano@9-16`). Separate from Track focus and Mix picks. |
| position | Song metadata uses song `bar`, `beat` and `tick`. Notes and curves use section `position` (`bar:beat:tick`). Occurrence marks use section bars with optional pass or appended bars. |
| location | A tag’s tracks and section identities, numeric occurrence and performed bar range. |
| warning | A message such as the `warnings` naming tags whose tick coverage changed on rebar. |
| not played | What the song keeps without playing it, including silent entries preserved by rebar and pitched material outside MIDI range after transpose. Results list it as `not_played`. |
| returned | What plays again after a write, and the tags found again, listed as `returned` in its answer. |
| marker | A named position in the song, in the MIDI file. Every section's name is one; `set_song_info` adds more. Different from a tag: a marker goes into the MIDI file. |
| cue point | A position where something happens alongside the music (a sound effect, a scene), in the MIDI file. |
| unset | In song info, track, effects, section and occurrence settings, names of settings to take away or return to their default, or of whole lists to take away; in a clip, whole automation fields, kept points included. |

Track and section names, like the title and texts, have no length limit, and the tools never shorten them. Keep names short labels (`Piano`, `Chorus`): you and the person point at the music with them, and the studio shortens long ones on screen. A name is kept exactly as given; a call finds a track, section or tag by it without counting white space at either end or how its letters are composed (Unicode NFC), so `Piano ` calls `Piano`. For the same reason a song cannot have two tracks, two sections or two tags whose names differ only so: in `set_structure` such a name is the section that already has it. To respell a section's name, give it with `copy_of` naming that same section (`{"name": "Verse", "copy_of": "Verse "}`) and leave the old spelling out.
