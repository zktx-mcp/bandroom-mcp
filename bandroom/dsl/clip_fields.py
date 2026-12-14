"""The fields of a notes clip: what a clip holds, and the automation curves it carries."""

from __future__ import annotations

# The lists of curves a clip carries, each with the key that names what a curve of it moves: a controller, a pitch (key
# pressure), an NRPN.
CURVE_KEYS = {"controllers": "controller", "key_pressure": "pitch", "parameters": "nrpn"}
# The curves a clip carries one of each.
SINGLE_CURVES = ("bend", "pressure")
# Every automation field of a clip, in the order a clip's automation is read.
CURVE_FIELDS = (*CURVE_KEYS, *SINGLE_CURVES)
CLIP_FIELDS = frozenset({"section", "kind", "notes", *CURVE_FIELDS})
