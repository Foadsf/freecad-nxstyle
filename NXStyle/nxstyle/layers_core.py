# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python Siemens NX 1-256 Layer Settings & Categories model (no FreeCAD).

Standard NX layer convention (from the NX manuals, e.g. Datums/Sketches on Layer 61):
-   1..20 : Solids (work layer 1)
-  21..40 : Sketches
-  41..60 : Curves & Wires
-  61..80 : Datums (planes, axes, CSYS, points)
-  81..100: Sheets & Surfaces
- 101..120: PMI & Annotations
- 121..140: Reference / Assembly / Misc
"""

from __future__ import annotations

import json

MIN_LAYER = 1
MAX_LAYER = 256
STATES = ("work", "selectable", "visible_only", "invisible")

DEFAULT_CATEGORIES = {
    "Solids":    (1, 20),
    "Sketches":  (21, 40),
    "Curves":    (41, 60),
    "Datums":    (61, 80),
    "Sheets":    (81, 100),
    "PMI":       (101, 120),
    "Reference": (121, 140),
}


def default_layer_for_type(type_id: str, label: str = "") -> int:
    """Assign a FreeCAD object TypeId to its conventional NX layer number."""
    t = str(type_id or "")
    lbl = str(label or "").lower()
    if t.startswith("Sketcher::"):
        return 21
    if t.startswith(("PartDesign::Plane", "PartDesign::Line", "PartDesign::Point",
                     "PartDesign::CoordinateSystem", "Part::Datum", "App::Origin",
                     "App::Plane", "App::Line")):
        return 61
    if "pmi" in lbl or t.startswith("TechDraw::"):
        return 101
    if t.startswith("Surface::") or "shell" in lbl or "sheet" in lbl:
        return 81
    if t.startswith(("PartDesign::Body", "Part::Feature", "Part::Box", "Part::Cylinder",
                     "Part::Sphere", "Part::Cone")):
        return 1
    if t.startswith(("App::Link", "Assembly::")):
        return 121
    return 1


class LayerManager:
    """Manages NX layer states (1..256), categories, and object assignments."""

    def __init__(self, work_layer: int = 1) -> None:
        self.work_layer = self._check_layer(work_layer)
        self.states: dict[int, str] = {self.work_layer: "work"}
        self.categories: dict[str, tuple[int, int]] = dict(DEFAULT_CATEGORIES)

    @staticmethod
    def _check_layer(layer: int) -> int:
        val = int(layer)
        if not (MIN_LAYER <= val <= MAX_LAYER):
            raise ValueError(f"Layer {val} out of range {MIN_LAYER}..{MAX_LAYER}")
        return val

    def state_of(self, layer: int) -> str:
        lay = self._check_layer(layer)
        if lay == self.work_layer:
            return "work"
        return self.states.get(lay, "selectable")

    def set_work_layer(self, layer: int) -> None:
        old = self.work_layer
        new = self._check_layer(layer)
        if old != new and self.states.get(old) == "work":
            self.states[old] = "selectable"
        self.work_layer = new
        self.states[new] = "work"

    def set_state(self, layer: int, state: str) -> None:
        lay = self._check_layer(layer)
        if state not in STATES:
            raise ValueError(f"Unknown layer state {state!r}")
        if state == "work":
            self.set_work_layer(lay)
            return
        if lay == self.work_layer:
            raise ValueError(f"Work layer {lay} cannot be set to {state!r}; switch work layer first")
        self.states[lay] = state

    def set_category_state(self, category: str, state: str) -> list[int]:
        if category not in self.categories:
            raise KeyError(f"Unknown layer category {category!r}")
        if state not in ("selectable", "visible_only", "invisible"):
            raise ValueError(f"Category state must be selectable/visible_only/invisible, got {state!r}")
        lo, hi = self.categories[category]
        changed: list[int] = []
        for lay in range(lo, hi + 1):
            if lay == self.work_layer:
                continue
            self.states[lay] = state
            changed.append(lay)
        return changed

    def add_category(self, name: str, low: int, high: int) -> None:
        name = str(name).strip()
        if not name:
            raise ValueError("Give the category a name")
        low, high = self._check_layer(low), self._check_layer(high)
        self.categories[name] = (min(low, high), max(low, high))

    def remove_category(self, name: str) -> None:
        self.categories.pop(name, None)

    def category_of(self, layer: int) -> str:
        """The categories a layer is in, the narrowest first."""
        own = [(hi - lo, name) for name, (lo, hi) in self.categories.items() if lo <= layer <= hi]
        return ", ".join(name for _width, name in sorted(own))

    def is_visible(self, layer: int) -> bool:
        return self.state_of(layer) != "invisible"

    def is_selectable(self, layer: int) -> bool:
        return self.state_of(layer) in ("work", "selectable")

    def to_json(self) -> str:
        return json.dumps({
            "work_layer": self.work_layer,
            "states": {str(k): v for k, v in self.states.items()},
            "categories": {k: list(v) for k, v in self.categories.items()},
        }, indent=2)

    @classmethod
    def from_json(cls, text: str) -> LayerManager:
        if not text or not text.strip():
            return cls()
        data = json.loads(text)
        mgr = cls(int(data.get("work_layer", 1)))
        for k, v in (data.get("states") or {}).items():
            lay = int(k)
            if lay != mgr.work_layer and v in STATES and v != "work":
                mgr.states[lay] = v
        if isinstance(data.get("categories"), dict):
            mgr.categories = {}
            for name, span in data["categories"].items():
                mgr.add_category(name, *span)
        return mgr
