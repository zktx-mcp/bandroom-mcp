"""Key signatures and their enharmonic spelling."""

from __future__ import annotations

# Each mode, ordered by the signed number of accidentals from seven flats to seven sharps.
MAJOR = ("Cb", "Gb", "Db", "Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#")
MINOR = ("Abm", "Ebm", "Bbm", "Fm", "Cm", "Gm", "Dm", "Am", "Em", "Bm", "F#m", "C#m", "G#m", "D#m", "A#m")
KEYS = (*MAJOR, *MINOR)


def transpose_key(key: str, semitones: int) -> str:
    if not semitones:
        return key
    mode = MINOR if key.endswith("m") else MAJOR
    source = mode.index(key) - 7
    target = (source * 7 + semitones) % 12
    candidates = (n for n in range(-7, 8) if n * 7 % 12 == target)
    return mode[min(candidates, key=lambda n: (abs(n), n > 0 if source < 0 else n < 0)) + 7]
