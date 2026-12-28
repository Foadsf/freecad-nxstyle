# SPDX-License-Identifier: LGPL-2.1-or-later
"""Reference Sets and Arrangements without FreeCAD: what belongs to which set, and the store of named arrangements."""

from __future__ import annotations

import json

REFERENCE_SETS = ("Model", "Entire Part", "Empty")

_NOT_MODEL = (
    "Sketcher::",
    "PartDesign::Plane",
    "PartDesign::Line",
    "PartDesign::Point",
    "PartDesign::CoordinateSystem",
    "Part::Datum",
    "Part::LocalCoordinateSystem",
    "App::Plane",
    "App::Line",
    "App::Point",
    "App::Origin",
)


def classify_for_reference_set(type_id: str, ref_set: str) -> bool:
    """Whether an object of this type shows in one of the sets every part has: Model is the solids without sketches
    and datums, Entire Part everything, Empty nothing."""
    if ref_set not in REFERENCE_SETS:
        raise ValueError(f"Unknown reference set {ref_set!r}; expected one of {REFERENCE_SETS}")
    if ref_set == "Empty":
        return False
    return ref_set == "Entire Part" or not type_id.startswith(_NOT_MODEL)


class ArrangementStore:
    """The named arrangements of an assembly: for each, component placements, constraint values and what is
    suppressed; which one is active, and which one is the default."""

    def __init__(self, data: dict | None = None) -> None:
        raw = dict(data or {})
        self.active: str = str(raw.get("active") or "Default")
        self.default: str = str(raw.get("default") or "")
        self.arrangements: dict[str, dict] = {
            str(k): {
                "placements": dict(v.get("placements") or {}),
                "joints": dict(v.get("joints") or {}),
                "suppressed": list(v.get("suppressed") or []),
            }
            for k, v in (raw.get("arrangements") or {}).items()
        }
        if self.default not in self.arrangements and self.arrangements:
            self.default = "Default" if "Default" in self.arrangements else next(iter(self.arrangements))

    def names(self) -> list[str]:
        return sorted(self.arrangements, key=str.lower)

    def save(self, name: str, placements: dict, joints: dict | None = None, suppressed: list | None = None) -> None:
        clean = name.strip()
        if not clean:
            raise ValueError("Arrangement name cannot be empty")
        self.arrangements[clean] = {
            "placements": {str(k): [float(x) for x in v] for k, v in placements.items()},
            "joints": dict(joints or {}),
            "suppressed": [str(s) for s in (suppressed or [])],
        }
        self.active = clean
        self.default = self.default or clean

    def get(self, name: str) -> dict:
        if name not in self.arrangements:
            raise KeyError(f"Arrangement {name!r} does not exist")
        return self.arrangements[name]

    def rename(self, name: str, new: str) -> None:
        new = new.strip()
        if not new:
            raise ValueError("Arrangement name cannot be empty")
        if new == name:
            return
        if new in self.arrangements:
            raise ValueError(f"there is an arrangement {new} already")
        entry = self.get(name)
        self.arrangements = {new if k == name else k: v for k, v in self.arrangements.items()}
        assert self.arrangements[new] is entry
        self.active = new if self.active == name else self.active
        self.default = new if self.default == name else self.default

    def delete(self, name: str) -> None:
        self.get(name)
        if name == self.active:
            raise ValueError(f"{name} is the active arrangement; make another one active first")
        del self.arrangements[name]
        if self.default == name:
            self.default = self.active

    def to_json(self) -> str:
        return json.dumps({"active": self.active, "default": self.default, "arrangements": self.arrangements})

    @classmethod
    def from_json(cls, text: str) -> ArrangementStore:
        if not text or not text.strip():
            return cls()
        return cls(json.loads(text))
