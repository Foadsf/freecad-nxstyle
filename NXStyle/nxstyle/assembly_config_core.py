# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python Assembly Reference Sets and Arrangements (no FreeCAD).

Closes two core Siemens NX assembly workflows taught in the NX manuals:
- Reference Sets: Model (solids only), Entire Part (solids + datums + sketches),
  and Empty (hidden), per component or assembly-wide.
- Arrangements: named multi-configuration component placements and joint values
  stored inside one assembly document (e.g. Default, Open, Closed, Service).
"""

from __future__ import annotations

import json

REFERENCE_SETS = ("Model", "Entire Part", "Empty")

_SOLID_TYPES = ("PartDesign::Body", "Part::Feature", "App::Link", "App::Part")
_NON_MODEL_PREFIXES = (
    "Sketcher::",
    "PartDesign::Plane",
    "PartDesign::Line",
    "PartDesign::Point",
    "PartDesign::CoordinateSystem",
    "Part::Datum",
    "App::Plane",
    "App::Line",
    "App::Origin",
)


def classify_for_reference_set(type_id: str, ref_set: str) -> bool:
    """Return whether an object of ``type_id`` should be visible under ``ref_set``."""
    if ref_set not in REFERENCE_SETS:
        raise ValueError(f"Unknown reference set {ref_set!r}; expected one of {REFERENCE_SETS}")
    if ref_set == "Empty":
        return False
    if ref_set == "Entire Part":
        return True
    # "Model": hide sketches, datums, and origin features; keep solid bodies/parts
    for prefix in _NON_MODEL_PREFIXES:
        if type_id.startswith(prefix):
            return False
    return True


class ArrangementStore:
    """In-memory / JSON-serializable store of named Assembly Arrangements."""

    def __init__(self, data: dict | None = None) -> None:
        raw = dict(data or {})
        self.active: str = str(raw.get("active") or "Default")
        self.arrangements: dict[str, dict] = {
            str(k): {
                "placements": dict(v.get("placements") or {}),
                "joints": dict(v.get("joints") or {}),
                "suppressed": list(v.get("suppressed") or []),
            }
            for k, v in (raw.get("arrangements") or {}).items()
        }

    def names(self) -> list[str]:
        return sorted(self.arrangements)

    def save(
        self,
        name: str,
        placements: dict[str, list[float]],
        joints: dict[str, float] | None = None,
        suppressed: list[str] | None = None,
    ) -> None:
        clean = name.strip()
        if not clean:
            raise ValueError("Arrangement name cannot be empty")
        self.arrangements[clean] = {
            "placements": {str(k): [float(x) for x in v] for k, v in placements.items()},
            "joints": {str(k): float(v) for k, v in (joints or {}).items()},
            "suppressed": [str(s) for s in (suppressed or [])],
        }
        self.active = clean

    def get(self, name: str) -> dict:
        if name not in self.arrangements:
            raise KeyError(f"Arrangement {name!r} does not exist")
        return self.arrangements[name]

    def delete(self, name: str) -> None:
        if name not in self.arrangements:
            raise KeyError(f"Arrangement {name!r} does not exist")
        del self.arrangements[name]
        if self.active == name:
            self.active = self.names()[0] if self.arrangements else "Default"

    def diff(self, name_a: str, name_b: str) -> dict:
        """Compare component placements and joint values between two arrangements."""
        a, b = self.get(name_a), self.get(name_b)
        moved = {}
        all_parts = sorted(set(a["placements"]) | set(b["placements"]))
        for part in all_parts:
            pa = a["placements"].get(part)
            pb = b["placements"].get(part)
            if pa != pb:
                moved[part] = {"from": pa, "to": pb}
        joints_diff = {}
        for j in sorted(set(a["joints"]) | set(b["joints"])):
            ja, jb = a["joints"].get(j), b["joints"].get(j)
            if ja != jb:
                joints_diff[j] = {"from": ja, "to": jb}
        return {"moved_components": moved, "changed_joints": joints_diff}

    def to_json(self) -> str:
        return json.dumps({"active": self.active, "arrangements": self.arrangements}, indent=2)

    @classmethod
    def from_json(cls, text: str) -> ArrangementStore:
        if not text or not text.strip():
            return cls()
        return cls(json.loads(text))
