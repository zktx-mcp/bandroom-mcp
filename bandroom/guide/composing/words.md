# Words used in this guide

Use these definitions to match the terms in tool inputs, results and error messages.

| Word | Meaning |
|---|---|
| project | A folder where several works share resources and settings. |
| system skill | A Bandroom usage manual in `skills/system/`. All works here use the same project copy. |
| user skill | A personal method kept in `skills/user/` and used as the creator directs. |
| project preset | Named reusable settings in the project's optional `presets.json`. See the manage-presets system skill. |
| soundfont preset | The sound a soundfont provides at a program and bank. A track can show the file's own name as `preset`. |
| work | One independent song and everything saved with it. |
| work target | The file shown by a Studio tab or selected on one MCP connection. |
| work lock | Protection against music edits by the person and the AI. Only the person can change it. |
| save point | A named revision with the mutes and resource comparison facts saved at that moment. It keeps no vocal recordings. |
| work file | A `.bandroom` file in `works/` containing one work, its history, points, mutes and recordings. |
| song | The instrument and vocal tracks in a work. |
| the person | The human you work with. They listen and select in the studio. |
| song info | Song-wide metadata and starting values. |
| starting values | The stored `starting_values` of `time_sig`, `bpm` and `key`. |
| section | A named run of bars with everything written in it. The song plays each section of its order once. |
| time signature | A section's `time_sig` at its first bar, and `time_sig_changes` at subsequent section bars. |
| metronome | What a time signature event says of the click, for a device that clicks along: `metronome` on the song, a section or a signature change. |
| structure | The sections and their order. |
| order | `order` in `set_structure`: the names of the sections the song plays, one after another, each once. |
| set aside | A section kept out of the order, with all that is written in it. Reads list it in `set_aside`. |
| layout | The section grids and the performed bars that the order produces. |
| copy | A new section made from another, or from some of its bars (`copy_of`, `copy_bars`, `copy_tracks`). It takes what is written there and shares nothing afterwards. |
| address | Where something on the song or a track is placed: `section`, `bar` counted in it, `beat` and `tick`. |
| item | One written note, curve point, entry placed in a section, or tempo or key mark. `patch_midi` changes, deletes and copies items (see `editing`). |
| target | What names an item: `track`, `section`, the list it is `in`, its `position` and what tells it from others there. Without a position it names a range. |
| tick order | `tick_order` puts what a track sends at one tick in order: lower goes first. A note's end has `end_tick_order`. |
| written bars | How much of a section is written: `written_bars`, the same as `bars` when absent. Tempo and key marks and curves are laid out on it, and `bars` is how much of it plays. |
| transition | Where a section that plays fewer bars than it has written meets the next one, so a value can jump at the seam. |
| tempo map | `tempo_map` is a section's tempo marks, including ramp targets. |
| cut move, cut ramp | The part of a curve's move or a tempo ramp that a copy of some bars holds, given by `from`, `to` and `ticks`. |
| key changes | `key_changes` sets key signatures within a section. |
| transpose | `transpose` shifts pitched notes, the curves of single keys (key pressure, key bend) and key signatures by semitones. |
| chords | A chart written bar by bar on the section grid. |
| rebar | Redraw barlines with performance ticks fixed. |
| time signature resolution | `time_sig_resolution` supplies choices after `TIME_SIG_RESOLUTION_REQUIRED`, which lists `affected` sections, items and `choices`. A deletion reports `deleted`. |
| kept silent | An entry a rebar left without a place, marked `kept_silent`. It stays silent at the address it was written at until a later edit opens that address. |
| track | A named part such as `Piano` or `Lead vocal`, named in tools as `track`; names are unique across kinds. Its `kind`, fixed when made, is `instrument` (the default) or `vocal`. |
| conductor track | The MIDI file's first track, with what is the song's own: title, tempo, signatures, keys, markers, texts, system exclusive and effects. |
| file stop | A short last bar caused by the end of a file or pattern. In section detail, `file_stop` gives the bar and its length in ticks. Extending the sequence fills it out. Meter changes can leave other short bars in `partial_bars`. |
| track end | Where a track of the MIDI file ends (its End of Track). An explicit `track_end` can differ from the end of the song or independent pattern. |
| clip | One instrument track’s notes and automation in one section. |
| lyrics | A vocal track's words to sing, kept apart from the notes: `text`, `language`, `marks` and `fit`. `write_lyrics` writes them; a melody edit never changes them. |
| vocal track | A track of kind `vocal`: its owner, `mix` (volume, pan and effect sends), what sings it (`voice`, `voice_color`, `vocoder`, `pronunciation`, `lexicons`), its lyrics, its expression and the render it keeps. No channel, instrument or clips; its guide supplies the melody. |
| guide | The instrument track a vocal track's lyrics are fitted to (`fit.track`). Only read: its owner, lock and mute do not matter. |
| expression (of a vocal track) | How its notes are sung: level, pitch gestures, the voice's tone and single sounds, written for each note as the song plays it and kept on the vocal track (`write_expression`). Not CC 11 of an instrument, the controller of the same name. |
| render | A vocal track rendered whole, rests included, by the studio; the work keeps one per vocal track, played until it is rendered again (`singing`). |
| muted | A track switched off in the studio, instrument or vocal: left out of Play, `listen` and WAV files made without an explicit track list. A new vocal track starts muted, an instrument track on. |
| stem separation | Estimating vocals, drums, bass and other instruments in one recording. Each estimate is a separate WAV called a stem. |
| transcription | Detecting notes and parts in a recording to make an editable MIDI draft. |
| transcription origin | `transcription_origin` identifies where a recording begins in a song for requested elapsed-time placement. |
| singing engine | The program that renders vocal tracks, downloaded only with the person’s consent in conversation or Studio. Whether it is ready (`engine_ready` in `get_voices`) is a fact of the computer, apart from the song and its mutes; only a new render needs it (`singing`). |
| fit | Which notes of one instrument track's melody sing which syllable of a vocal track's lyrics. It is `current` while that melody stays as read, `stale` once it changed or the guide is gone, `none` without a fit. It determines caption timing, MIDI lyric events and readiness to render. Saved audio plays independently. |
| syllable | A piece of the lyrics' text, up to its end, with the notes that sing it: the first is its onset, the rest hold it. A note no syllable lists is not sung. |
| performed note number | A note of a track's melody, counted from 1 in the order the song plays it (`detail="melody"`). Not a pitch. |
| melody identity | The `melody` of a track as read: its notes' song ticks, lengths and pitches in order, and the track itself. A fit is written with it, and holds while it is the track's. |
| voice | The voicebank that sings a vocal track, a Classic UTAU or a DiffSinger one, by its folder's path inside `resources/`. `get_voices` lists them. |
| vocoder | What turns a DiffSinger voicebank's output into sound, chosen per vocal track by its folder's path inside `resources/`; none unless chosen. |
| marks | Ranges of the lyrics' text with their own `language` or a pronunciation `hint`. |
| input | What a vocal track is rendered from while its fit is current: the sung notes with their seconds, the expression they are written with, what each sung span says and how, and what sings them, as `detail="lyrics"` gives it (`input`); it changes when any of these does. |
| note lyric | A note's own `lyric`: text the MIDI file carries on that note. Not lyrics: no voice sings it. |
| automation | Values that change over time while notes sound: controllers, pitch bend and pressure (each on the whole channel or on one key) and NRPN parameters. Each one is a curve: points joined in time. |
| parameter | A synthesizer setting chosen by number rather than by a controller: an NRPN (non-registered parameter number) in a clip's `parameters`, or a registered one the export sends from a track setting (tuning, bend range). |
| channel | One of the 16 numbered lines of a MIDI port that messages are sent on. A track has its own, and its notes, curves and entries can name another; tracks can share one. |
| port | A group of 16 MIDI channels. A song uses port 1 and, for more channels, further ones. |
| part | What a synthesizer plays a channel's messages with: a sound, its mix and settings. Usually the one of the channel's own number. |
| mode message | A channel mode message (controllers 120–127): mono or poly, all notes off, reset all controllers, local control. An instrument track’s `mode_messages`. |
| channel message | One bank select, program change, parameter message or wheel position a track sends exactly as written: its `channel_messages`. |
| sound | What an instrument plays, from a soundfont in `resources/` (taken from the default one unless the instrument names another): the sound at a program number, a variation (another sound at the same program number, chosen by its bank), or a drum kit. `get_sounds` lists them. The instrument keeps the soundfont it was taken from as its `resource` (path and content), and the studio asks for the sound from that file (see `instruments`). |
| General MIDI soundfont | A soundfont whose programs 0–127 are the General MIDI instruments. The file does not say so; the person does, and the project keeps it (`set_soundfont`). General MIDI names, families and their mix count only for sounds chosen from one (see `instruments`). |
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
| owner | Who besides the person may edit a track’s content. Tracks made with `create_track` belong to the main agent. Imported tracks start locked to `human`. Unlocking a track gives it to the main agent. Rebar can rewrite addresses while keeping performance ticks fixed. |
| author | Who made a change: an agent id, `human` (the person) or `system` (the main agent's registration when the song was created). A memo's `author` wrote its current text and holds the right to change it. |
| library | The instruments and agents the song has added, each with a version: `gm.cello@1` is version 1 of the General MIDI cello, and a sound of any other soundfont starts with `sound.`. |
| style | Text about how to play an instrument track. You and the person can read it. It has no effect on the sound. |
| studio | The local page for playback, Track focus, Mix and editing. |
| common audio output | The studio processor’s audio from the start, cut to the requested bars with the saved mix. `listen` returns it in its reply only (`listening`). |
| WAV export | One requested file of the common audio output. `export_wav` saves the whole mix or specified bars and tracks in `exports/`. Studio's **Download WAV** sends the whole mix to the browser. A track list includes exactly those tracks even if muted. Otherwise saved mutes apply. Every included vocal needs a recording. |
| tag | A named discussion about bars or the whole song. Not in the MIDI file. |
| memo | The first text under a tag or a direct reply. Use `#name` to refer to a tag or `@agent_id` to mention an agent. |
| all-track lock | A single action that sets every track’s AI edit lock. Each lock can still change separately. |
| selection | Tracks and bars marked with Select bars or Shift (`labels` such as `Piano@9-16`). Separate from Track focus and Mix picks. |
| position | Notes and curve points use `position` (`bar:beat:tick`), counted in the section. Reads of what plays give positions over the song. |
| location | The whole song or the sections and bars a tag covers. A missing location preserves the original bounds. |
| warning | A message such as the `warnings` naming tags whose tick coverage changed on rebar. |
| not played | What the song keeps without playing it, including silent entries preserved by rebar and pitched material outside MIDI range after transpose. Results list it as `not_played`. |
| returned | What plays again after a write, and the tags found again, listed as `returned` in its answer. |
| marker | A named position in the song, in the MIDI file. A section starts with its name as a marker unless `marker` supplies other text or `""` suppresses it. Use `set_song_info` to add separate markers. |
| cue point | A position where something happens alongside the music (a sound effect, a scene), in the MIDI file. |
| unset | In song info, track, effects and section settings, names of settings to take away or return to their default, or of whole lists to take away; in a clip, whole automation fields, kept points included. |

Track and section names, like the title and texts, have no length limit, and the tools never shorten them. Keep names short labels (`Piano`, `Chorus`): you and the person point at the music with them, and the studio shortens long ones on screen. A name is kept exactly as given; a call finds a track, section or tag by it without counting white space at either end or how its letters are composed (Unicode NFC), so `Piano ` calls `Piano`. For the same reason a song cannot have two tracks, two sections or two tags whose names differ only so. `new_name` renames a track (`set_track`), a section (its row in `set_structure`) or a tag (`set_tag`), a mere respelling included.
