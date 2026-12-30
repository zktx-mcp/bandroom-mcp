"""General MIDI program names (program numbers 0-127), their families and common drum notes."""

from __future__ import annotations

import difflib
import unicodedata

from bandroom.core.state import body_drums
from bandroom.midi.numbers import DATA_BYTE_VALUES

PROGRAMS = (
    "Acoustic Grand Piano", "Bright Acoustic Piano", "Electric Grand Piano", "Honky-tonk Piano",
    "Electric Piano 1", "Electric Piano 2", "Harpsichord", "Clavinet",
    "Celesta", "Glockenspiel", "Music Box", "Vibraphone", "Marimba", "Xylophone", "Tubular Bells", "Dulcimer",
    "Drawbar Organ", "Percussive Organ", "Rock Organ", "Church Organ",
    "Reed Organ", "Accordion", "Harmonica", "Tango Accordion",
    "Acoustic Guitar (nylon)", "Acoustic Guitar (steel)", "Electric Guitar (jazz)", "Electric Guitar (clean)",
    "Electric Guitar (muted)", "Overdriven Guitar", "Distortion Guitar", "Guitar Harmonics",
    "Acoustic Bass", "Electric Bass (finger)", "Electric Bass (pick)", "Fretless Bass",
    "Slap Bass 1", "Slap Bass 2", "Synth Bass 1", "Synth Bass 2",
    "Violin", "Viola", "Cello", "Contrabass", "Tremolo Strings", "Pizzicato Strings", "Orchestral Harp", "Timpani",
    "String Ensemble 1", "String Ensemble 2", "Synth Strings 1", "Synth Strings 2",
    "Choir Aahs", "Voice Oohs", "Synth Voice", "Orchestra Hit",
    "Trumpet", "Trombone", "Tuba", "Muted Trumpet", "French Horn", "Brass Section", "Synth Brass 1", "Synth Brass 2",
    "Soprano Sax", "Alto Sax", "Tenor Sax", "Baritone Sax", "Oboe", "English Horn", "Bassoon", "Clarinet",
    "Piccolo", "Flute", "Recorder", "Pan Flute", "Blown Bottle", "Shakuhachi", "Whistle", "Ocarina",
    "Lead 1 (square)", "Lead 2 (sawtooth)", "Lead 3 (calliope)", "Lead 4 (chiff)",
    "Lead 5 (charang)", "Lead 6 (voice)", "Lead 7 (fifths)", "Lead 8 (bass + lead)",
    "Pad 1 (new age)", "Pad 2 (warm)", "Pad 3 (polysynth)", "Pad 4 (choir)",
    "Pad 5 (bowed)", "Pad 6 (metallic)", "Pad 7 (halo)", "Pad 8 (sweep)",
    "FX 1 (rain)", "FX 2 (soundtrack)", "FX 3 (crystal)", "FX 4 (atmosphere)",
    "FX 5 (brightness)", "FX 6 (goblins)", "FX 7 (echoes)", "FX 8 (sci-fi)",
    "Sitar", "Banjo", "Shamisen", "Koto", "Kalimba", "Bagpipe", "Fiddle", "Shanai",
    "Tinkle Bell", "Agogo", "Steel Drums", "Woodblock", "Taiko Drum", "Pitched Tom", "Synth Drum", "Reverse Cymbal",
    "Guitar Fret Noise", "Breath Noise", "Seashore", "Bird Tweet", "Telephone Ring", "Helicopter", "Applause", "Gunshot",
)  # fmt: skip

DRUM_KIT = "Drum Kit"

DRUM_NOTES = {
    35: "Kick 2", 36: "Kick", 37: "Side Stick", 38: "Snare", 39: "Clap", 40: "Snare 2",
    41: "Low Floor Tom", 42: "Closed Hat", 43: "High Floor Tom", 44: "Pedal Hat", 45: "Low Tom",
    46: "Open Hat", 47: "Low-Mid Tom", 48: "Hi-Mid Tom", 49: "Crash", 50: "High Tom",
    51: "Ride", 52: "China", 53: "Ride Bell", 54: "Tambourine", 55: "Splash", 56: "Cowbell",
    57: "Crash 2", 59: "Ride 2",
}  # fmt: skip

assert len(PROGRAMS) == DATA_BYTE_VALUES  # a program number is a data byte

# The General MIDI families, eight programs each (program // 8).
FAMILIES = (
    "Piano", "Chromatic percussion", "Organ", "Guitar", "Bass", "Strings", "Ensemble", "Brass",
    "Reed", "Pipe", "Synth lead", "Synth pad", "Synth effects", "Ethnic", "Percussive", "Sound effects",
)


def family(program: int) -> int:
    """A General MIDI program's family (``FAMILIES``): programs go in groups of eight."""
    return program // 8


def instrument_name(body: dict) -> str:
    """The name to show: the soundfont's own name for the sound where the instrument keeps one, else the General MIDI
    name of one chosen from a General MIDI soundfont (``general_midi``). A program number alone names no sound, so one
    chosen from any other soundfont, or while none could be read, is shown by its number."""
    if body.get("name"):
        return body["name"]
    if body_drums(body):
        return DRUM_KIT
    return PROGRAMS[body["program"]] if body.get("general_midi") else f"Program {body['program']}"


def letters(text: str, sep: str = "") -> str:
    """``text`` in lower case, its letters and digits only: each run of anything else becomes one ``sep``, and none is
    left at either end."""
    return sep.join("".join(ch if ch.isalnum() else " " for ch in text.lower()).split())


def slug(text: str) -> str:
    """A name as it is spelled as one part of a library id the song makes (a program's, a sound's, a soundfont's path):
    in lower case, its letters without their accents (compatibility decomposition) and its digits, anything else between
    words as one '_'; empty when no ASCII letter or digit is left. Finding a name (``letters``) is another rule."""
    plain = "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch)).lower()
    return "_".join("".join(ch if ch.isascii() and ch.isalnum() else " " for ch in plain).split())


def gm_item_id(program: int) -> str:
    """The library id of a General MIDI program chosen from a General MIDI soundfont, e.g. 73 -> gm.flute."""
    return "gm." + slug(PROGRAMS[program])


def close_programs(name: str, limit: int = 6) -> list[str]:
    """General MIDI names near the given text (an instrument's text as `tracks.instrument_text` reads it), for "did you
    mean" hints.

    First the names that contain every word (a plural matches its singular:
    "strings" finds "String Ensemble 1"), then names spelled almost the same
    ("Flutee" finds "Flute"). A number gets no suggestion.
    """
    words = [letters(word) for word in name.split()]
    words = [word for word in words if word]
    if not words or all(word.isdigit() for word in words):
        return []
    stems = [word[:-1] if len(word) > 3 and word.endswith("s") else word for word in words]
    found = [program for program in PROGRAMS if all(stem in program.lower() for stem in stems)]
    if not found:
        lowered = {program.lower(): program for program in PROGRAMS}
        found = [lowered[near] for near in difflib.get_close_matches(name.lower(), list(lowered), n=limit, cutoff=0.75)]
    return found[:limit]


def find_program(name: str) -> int | None:
    """A General MIDI program by its name, ignoring case and punctuation ("flute", "Acoustic Guitar (nylon)")."""
    key = letters(name)
    for number, program in enumerate(PROGRAMS):
        if letters(program) == key:
            return number
    return None
