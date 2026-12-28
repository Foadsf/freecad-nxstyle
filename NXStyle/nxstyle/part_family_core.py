# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python NX Part Families, ISO 13584-20 PLIB export, and Reuse Library (no FreeCAD).

Part Families (NX Tools > Part Families):
- Maps Expressions spreadsheet parameters + optional feature suppressions to named
  variant rows carrying ``DB_PART_NO`` (ready for Strata PLM / Carbon ERP).
- Supports CSV/JSON import/export and ISO 13584-20 (Parts Library) clear-text STEP
  Part 21 expression dictionary export.

Reuse Library (NX Reuse Library):
- Parametric standard mechanical hardware tables (dimensions in mm) for clean native
  OCCT solid generation without external downloads:
  ISO 4762 SHCS, ISO 4017 Hex Bolts, ISO 4032 Hex Nuts, ISO 7089 Flat Washers,
  ISO 2338 Parallel Dowel Pins, and ISO 15 Deep Groove Ball Bearings.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field as dataclass_field
import io
import json
import math


# ---------------------------------------------------------------------------
# NX Part Families & ISO 13584-20 PLIB dictionary export
# ---------------------------------------------------------------------------
@dataclass
class FamilyMember:
    part_no: str
    values: dict[str, float | str] = dataclass_field(default_factory=dict)
    suppressed: list[str] = dataclass_field(default_factory=list)
    description: str = ""

    def as_dict(self) -> dict:
        return {
            "part_no": self.part_no,
            "values": dict(self.values),
            "suppressed": list(self.suppressed),
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, d: dict) -> FamilyMember:
        return cls(
            part_no=str(d["part_no"]),
            values=dict(d.get("values") or {}),
            suppressed=list(d.get("suppressed") or []),
            description=str(d.get("description") or ""),
        )


@dataclass
class PartFamilyTable:
    family_name: str
    parameters: list[str]
    members: list[FamilyMember] = dataclass_field(default_factory=list)
    features: list[str] = dataclass_field(default_factory=list)      # the features a member may leave out

    def validate(self) -> list[str]:
        problems: list[str] = []
        if not self.family_name.strip():
            problems.append("Family name cannot be empty")
        if not self.parameters:
            problems.append("Part family needs at least one driving parameter")
        seen: set[str] = set()
        for m in self.members:
            if not m.part_no.strip():
                problems.append("Every family member requires a DB_PART_NO")
            elif m.part_no in seen:
                problems.append(f"Duplicate DB_PART_NO {m.part_no!r}")
            seen.add(m.part_no)
            for p in self.parameters:
                if p not in m.values:
                    problems.append(f"Member {m.part_no!r} missing parameter {p!r}")
                else:
                    v = m.values[p]
                    if isinstance(v, (int, float)) and not math.isfinite(float(v)):
                        problems.append(f"Member {m.part_no!r} parameter {p!r} is not finite")
        return problems

    def to_json(self) -> str:
        return json.dumps({
            "family_name": self.family_name,
            "parameters": list(self.parameters),
            "members": [m.as_dict() for m in self.members],
            "features": list(self.features),
        }, indent=2)

    @classmethod
    def from_json(cls, text: str) -> PartFamilyTable:
        data = json.loads(text)
        return cls(
            family_name=str(data.get("family_name", "Family")),
            parameters=list(data.get("parameters") or []),
            members=[FamilyMember.from_dict(m) for m in (data.get("members") or [])],
            features=list(data.get("features") or []),
        )

    def to_csv(self) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["DB_PART_NO", *self.parameters, "SUPPRESSED", "DESCRIPTION"])
        for m in self.members:
            row = [m.part_no] + [m.values.get(p, "") for p in self.parameters]
            row.append(";".join(m.suppressed))
            row.append(m.description)
            writer.writerow(row)
        return buf.getvalue()

    @classmethod
    def from_csv(cls, text: str, family_name: str = "Family") -> PartFamilyTable:
        reader = csv.reader(io.StringIO(text))
        rows = [r for r in reader if any(cell.strip() for cell in r)]
        if not rows:
            raise ValueError("CSV table is empty")
        header = [h.strip() for h in rows[0]]
        if not header or header[0] != "DB_PART_NO":
            raise ValueError("First CSV column must be DB_PART_NO")
        sup_idx = header.index("SUPPRESSED") if "SUPPRESSED" in header else None
        desc_idx = header.index("DESCRIPTION") if "DESCRIPTION" in header else None
        skip = {0} | ({sup_idx} if sup_idx is not None else set()) | ({desc_idx} if desc_idx is not None else set())
        params = [header[i] for i in range(len(header)) if i not in skip]
        members: list[FamilyMember] = []
        for raw in rows[1:]:
            pno = raw[0].strip() if raw else ""
            vals: dict[str, float | str] = {}
            for i in range(len(header)):
                if i in skip or i >= len(raw):
                    continue
                cell = raw[i].strip()
                try:
                    vals[header[i]] = float(cell)
                except ValueError:
                    vals[header[i]] = cell
            sup = [s.strip() for s in raw[sup_idx].split(";") if s.strip()] if sup_idx is not None and sup_idx < len(raw) else []
            desc = raw[desc_idx].strip() if desc_idx is not None and desc_idx < len(raw) else ""
            members.append(FamilyMember(pno, vals, sup, desc))
        features = sorted({s for m in members for s in m.suppressed})
        return cls(family_name, params, members, features)

    def to_iso13584_p21(self) -> str:
        """Export the part family as ISO 13584-20 / ISO 10303-21 clear-text expressions."""
        lines = [
            "ISO-10303-21;",
            "HEADER;",
            f"FILE_DESCRIPTION(('ISO 13584-20 Part Family: {self.family_name}'),'2;1');",
            f"FILE_NAME('{self.family_name}.stp','',(''),(''),'NX-Style Part Families','','');",
            "FILE_SCHEMA(('ISO13584_EXPRESSIONS_SCHEMA'));",
            "ENDSEC;",
            "DATA;",
        ]
        eid = 1
        param_ids: dict[str, int] = {}
        for p in self.parameters:
            lines.append(f"#{eid}=REAL_VARIABLE('{p}');")
            param_ids[p] = eid
            eid += 1
        for m in self.members:
            assign_refs: list[str] = []
            for p in self.parameters:
                val = m.values.get(p, 0.0)
                if isinstance(val, (int, float)):
                    sval = f"{float(val):.12g}"
                    if "." not in sval and "e" not in sval and "E" not in sval:
                        sval += "."
                    lines.append(f"#{eid}=REAL_LITERAL({sval});")
                else:
                    safe = str(val).replace("'", "''")
                    lines.append(f"#{eid}=STRING_LITERAL('{safe}');")
                lit_id = eid
                eid += 1
                lines.append(f"#{eid}=EQUALS_EXPRESSION((#{param_ids[p]},#{lit_id}));")
                assign_refs.append(f"#{eid}")
                eid += 1
            safe_no = m.part_no.replace("'", "''")
            lines.append(
                f"#{eid}=SIMPLE_GENERIC_EXPRESSION('{safe_no}',({','.join(assign_refs)}));"
            )
            eid += 1
        lines.extend(["ENDSEC;", "END-ISO-10303-21;"])
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Standard Mechanical Reuse Library (ISO metric hardware, dimensions in mm)
# ---------------------------------------------------------------------------
# ISO 4762 Socket Head Cap Screw: (d, head_d dk, head_h k, hex_s s)
ISO_4762_SHCS = {
    "M3":  (3.0,  5.5,  3.0,  2.5),
    "M4":  (4.0,  7.0,  4.0,  3.0),
    "M5":  (5.0,  8.5,  5.0,  4.0),
    "M6":  (6.0,  10.0, 6.0,  5.0),
    "M8":  (8.0,  13.0, 8.0,  6.0),
    "M10": (10.0, 16.0, 10.0, 8.0),
    "M12": (12.0, 18.0, 12.0, 10.0),
    "M16": (16.0, 24.0, 16.0, 14.0),
    "M20": (20.0, 30.0, 20.0, 17.0),
}

# ISO 4017 Hex Head Bolt: (d, across_flats s, head_h k)
ISO_4017_HEX_BOLT = {
    "M3":  (3.0,  5.5,  2.0),
    "M4":  (4.0,  7.0,  2.8),
    "M5":  (5.0,  8.0,  3.5),
    "M6":  (6.0,  10.0, 4.0),
    "M8":  (8.0,  13.0, 5.3),
    "M10": (10.0, 16.0, 6.4),
    "M12": (12.0, 18.0, 7.5),
    "M16": (16.0, 24.0, 10.0),
    "M20": (20.0, 30.0, 12.5),
}

# ISO 4032 Hex Nut: (d_bore, across_flats s, thickness m)
ISO_4032_HEX_NUT = {
    "M3":  (3.0,  5.5,  2.4),
    "M4":  (4.0,  7.0,  3.2),
    "M5":  (5.0,  8.0,  4.7),
    "M6":  (6.0,  10.0, 5.2),
    "M8":  (8.0,  13.0, 6.8),
    "M10": (10.0, 16.0, 8.4),
    "M12": (12.0, 18.0, 10.8),
    "M16": (16.0, 24.0, 14.8),
    "M20": (20.0, 30.0, 18.0),
}

# ISO 7089 Plain Washer: (d_inner d1, d_outer d2, thickness h)
ISO_7089_WASHER = {
    "M3":  (3.2,  7.0,  0.5),
    "M4":  (4.3,  9.0,  0.8),
    "M5":  (5.3,  10.0, 1.0),
    "M6":  (6.4,  12.0, 1.6),
    "M8":  (8.4,  16.0, 1.6),
    "M10": (10.5, 20.0, 2.0),
    "M12": (13.0, 24.0, 2.5),
    "M16": (17.0, 30.0, 3.0),
    "M20": (21.0, 37.0, 3.0),
}

# ISO 2338 Parallel Dowel Pin: diameter mm -> chamfer mm
ISO_2338_DOWEL = {
    "2 mm": 2.0, "3 mm": 3.0, "4 mm": 4.0, "5 mm": 5.0, "6 mm": 6.0,
    "8 mm": 8.0, "10 mm": 10.0, "12 mm": 12.0, "16 mm": 16.0, "20 mm": 20.0,
}

# ISO 15 Deep Groove Ball Bearings: (bore d, outer D, width B)
ISO_15_BEARING = {
    "608":  (8.0,  22.0, 7.0),
    "6000": (10.0, 26.0, 8.0),
    "6001": (12.0, 28.0, 8.0),
    "6002": (15.0, 32.0, 9.0),
    "6004": (20.0, 42.0, 12.0),
    "6200": (10.0, 30.0, 9.0),
    "6201": (12.0, 32.0, 10.0),
    "6202": (15.0, 35.0, 11.0),
    "6203": (17.0, 40.0, 12.0),
    "6204": (20.0, 47.0, 14.0),
    "6205": (25.0, 52.0, 15.0),
}

# T-Slot Aluminum Extrusions: (size, bore_d, slot_open, slot_inner_w, slot_depth)
TSLOT_EXTRUSION = {
    "2020": (20.0, 5.0, 6.0, 11.0, 5.5),
    "3030": (30.0, 6.8, 8.0, 16.0, 8.5),
    "4040": (40.0, 8.5, 8.2, 18.0, 11.0),
}

# EN 10219 Square / Rectangular Hollow Structural Sections: (width, height, wall)
EN_10219_SHS = {
    "20x20x2": (20.0, 20.0, 2.0),
    "30x30x2": (30.0, 30.0, 2.0),
    "40x40x3": (40.0, 40.0, 3.0),
    "50x50x3": (50.0, 50.0, 3.0),
    "60x40x3": (60.0, 40.0, 3.0),
}

# EN 10056 Equal Leg Angle (L-Profile): (leg_a, thickness_t)
EN_10056_ANGLE = {
    "20x20x3": (20.0, 3.0),
    "30x30x3": (30.0, 3.0),
    "40x40x4": (40.0, 4.0),
    "50x50x5": (50.0, 5.0),
}

REUSE_CATEGORIES = [
    ("iso4762", "ISO 4762 Socket Head Cap Screw", ISO_4762_SHCS, True),
    ("iso4017", "ISO 4017 Hex Head Bolt", ISO_4017_HEX_BOLT, True),
    ("iso4032", "ISO 4032 Hex Nut", ISO_4032_HEX_NUT, False),
    ("iso7089", "ISO 7089 Flat Washer", ISO_7089_WASHER, False),
    ("iso2338", "ISO 2338 Parallel Dowel Pin", ISO_2338_DOWEL, True),
    ("iso15",   "ISO 15 Deep Groove Ball Bearing", ISO_15_BEARING, False),
    ("tslot",   "T-Slot Aluminum Extrusion (2020/3030/4040)", TSLOT_EXTRUSION, True),
    ("en10219", "EN 10219 Structural Hollow Tube (SHS/RHS)", EN_10219_SHS, True),
    ("en10056", "EN 10056 Equal Leg Angle (L-Profile)", EN_10056_ANGLE, True),
]


def file_name(part_no: str) -> str:
    """The file a member is written to: its part number, without what a file name cannot have."""
    return "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in part_no).strip(" .") + ".FCStd"


def size_for_hole(category: str, diameter: float) -> str | None:
    """The size that belongs in a hole: a pin of that diameter, the largest screw that goes through with ordinary
    clearance (up to ISO 273 coarse, about a fifth over the thread), and the nut or washer of that screw."""
    tables = {"iso4762": ISO_4762_SHCS, "iso4017": ISO_4017_HEX_BOLT, "iso4032": ISO_4032_HEX_NUT,
              "iso7089": ISO_7089_WASHER, "iso2338": ISO_2338_DOWEL}
    if category not in tables:
        return None
    best = None
    for size in tables[category]:
        nominal = reuse_spec(category, size)["d"] if category == "iso2338" else float(size.upper().lstrip("M").split("X")[0])
        fits = abs(nominal - diameter) < 0.02 if category == "iso2338" else nominal <= diameter + 1e-6 <= 1.35 * nominal + 0.2
        if fits and (best is None or nominal > best[0]):
            best = (nominal, size)
    return best[1] if best else None


def reuse_spec(category: str, size: str, length: float = 20.0) -> dict:
    """Return validated geometric dimensions (mm) for a standard Reuse Library part."""
    if category == "iso4762":
        d, dk, k, s = ISO_4762_SHCS[size]
        if length <= 0:
            raise ValueError("Screw length must be positive")
        return {"category": category, "size": size, "label": f"ISO4762_{size}x{length:g}",
                "d": d, "dk": dk, "k": k, "s": s, "length": float(length)}
    if category == "iso4017":
        d, s, k = ISO_4017_HEX_BOLT[size]
        if length <= 0:
            raise ValueError("Bolt length must be positive")
        return {"category": category, "size": size, "label": f"ISO4017_{size}x{length:g}",
                "d": d, "s": s, "k": k, "length": float(length)}
    if category == "iso4032":
        d, s, m = ISO_4032_HEX_NUT[size]
        return {"category": category, "size": size, "label": f"ISO4032_{size}",
                "d": d, "s": s, "m": m}
    if category == "iso7089":
        d1, d2, h = ISO_7089_WASHER[size]
        return {"category": category, "size": size, "label": f"ISO7089_{size}",
                "d1": d1, "d2": d2, "h": h}
    if category == "iso2338":
        d = ISO_2338_DOWEL[size]
        if length <= 0:
            raise ValueError("Dowel pin length must be positive")
        return {"category": category, "size": size, "label": f"ISO2338_D{d:g}x{length:g}",
                "d": d, "length": float(length)}
    if category == "iso15":
        d, D, B = ISO_15_BEARING[size]
        return {"category": category, "size": size, "label": f"ISO15_{size}",
                "d": d, "D": D, "B": B}
    if category == "tslot":
        sz, bore, s_open, s_inner, s_depth = TSLOT_EXTRUSION[size]
        if length <= 0:
            raise ValueError("Extrusion length must be positive")
        return {"category": category, "size": size, "label": f"TSlot_{size}x{length:g}",
                "width": sz, "bore": bore, "slot_open": s_open, "slot_inner": s_inner,
                "slot_depth": s_depth, "length": float(length)}
    if category == "en10219":
        w, h, t = EN_10219_SHS[size]
        if length <= 0:
            raise ValueError("Tube length must be positive")
        return {"category": category, "size": size, "label": f"SHS_{size}x{length:g}",
                "width": w, "height": h, "wall": t, "length": float(length)}
    if category == "en10056":
        a, t = EN_10056_ANGLE[size]
        if length <= 0:
            raise ValueError("Angle length must be positive")
        return {"category": category, "size": size, "label": f"Angle_{size}x{length:g}",
                "leg": a, "thickness": t, "length": float(length)}
    raise KeyError(f"Unknown reuse library category {category!r}")
