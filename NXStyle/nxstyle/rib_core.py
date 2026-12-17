# SPDX-License-Identifier: LGPL-2.1-or-later
"""What NX's Rib command decides, without FreeCAD.

NX's Rib (gap analysis §3: missing entirely, P1) thickens a section sketch into a rib:
section, thickness, draft angle, direction, Boolean. PartDesign has no Rib feature. What it
can honour exactly is the closed-profile case: a PartDesign::Pad of the section, symmetric
about the sketch plane (Midplane), Length = thickness, TaperAngle = draft, in the sketch's
Body, named Rib so Edit Parameters reopens this dialog. The Boolean is therefore Unite only
(a Pad adds to its Body) and is named as such in the dialog, never shown as a choice the
host cannot keep.

The open-profile case -- NX extends an open section to the surrounding faces and thickens
the result -- has no PartDesign equivalent and is refused with the reason, not approximated
by padding the open wire (which would build a wall of the wrong extent, or nothing).

Profile validation is pure: given the section's edge endpoint records it reuses
command_core.section_gaps (the closed-loop check Extrude's section uses), so an open or
branching section is refused before any feature is created.
"""

import math
import re

from . import feature_core as fc
from .command_core import section_gaps

FEATURE_TYPE = "PartDesign::Pad"
FEATURE_NAME = "Rib"

NOT_OFFERED = [
    ("open profile extended to faces",
     "PartDesign has no Rib: an open section cannot be extended to the surrounding faces; "
     "close the section in the sketch"),
    ("Boolean Subtract / Intersect / None",
     "a Rib here is a Pad in the sketch's Body, which unites; there is no second Boolean"),
    ("parallel / vector direction",
     "the rib is symmetric about the sketch plane; move the sketch to move the rib"),
    ("extent until face / two-sided limits",
     "thickness is symmetric about the sketch plane, with draft; no face extent exists"),
    ("rib network from several sections",
     "one closed section per Rib; start Rib again for the next section"),
]

DEFAULTS = {
    "thickness": 3.0,
    "draft_angle": 0.0,           # degrees, Pad TaperAngle; positive narrows away from sketch
    "preview": True,
}

_RIB_NAME = re.compile(r"^Rib(?:\d+|[\s_-]|$)")


def merged(params=None, remembered=None):
    """DEFAULTS <- remembered <- params, known keys only."""
    return fc.merged(DEFAULTS, params, remembered)


def validate(params):
    """Problems with a Rib parameter set, in dialog order; empty when it can build."""
    p = merged(params)
    problems = []
    fc.positive(problems, p, "thickness", "Thickness")
    draft = fc.num(p.get("draft_angle"))
    if draft is None or not math.isfinite(draft) or not -45 < draft < 45:
        problems.append("Draft Angle must be between -45 and 45 degrees")
    return problems


def profile_problem(records, edges=None):
    """Why a section cannot be a Rib profile, or '' when it is closed loops.

    records: {edge name: (start key, end key, ...)} as command_core.section_gaps takes;
    edges: the section's edge names (default: every record). A closed curve (circle) has
    start == end and closes itself. Open ends are the NX open-profile case, refused by name.
    """
    names = list(records) if edges is None else list(edges)
    if not names:
        return "the section is empty: the Rib sketch needs a closed profile"
    missing = [e for e in names if e not in records]
    if missing:
        return f"{', '.join(missing)} not found in the sketch"
    ends, branches = section_gaps(records, names)
    if ends:
        return (f"the section is open at {len(ends)} point{'s' if len(ends) != 1 else ''}: "
                "Rib here needs a closed profile (an open profile extended to the "
                "surrounding faces is not offered -- see Not offered)")
    if branches:
        return (f"the section branches at {len(branches)} point"
                f"{'s' if len(branches) != 1 else ''} (three or more curves meet): "
                "a Rib section is one closed loop")
    return ""


def apply_to_feature(feature, params):
    """Write Rib params onto a PartDesign::Pad-like feature; [(property, reason)] unhonoured.

    Type is written first (a Pad left in an UpToFace extent would ignore Length), then the
    symmetric thickness and the draft. Midplane is what makes Length the full thickness
    centred on the sketch plane, as NX's rib is centred on its section.
    """
    p = merged(params)
    return fc.apply_props(feature, [
        ("Type", "Length"),
        ("Length", float(p["thickness"])),
        ("Midplane", True),
        ("Reversed", False),
        ("TaperAngle", float(p["draft_angle"])),
    ])


def params_from_feature(feature):
    """The Rib dialog parameters an existing Rib Pad carries (Edit Parameters)."""
    p = dict(DEFAULTS)
    fc.read_nums(feature, (("thickness", "Length"), ("draft_angle", "TaperAngle")), p)
    return p


def editable(obj):
    """The Rib Pad Edit Parameters reopens in the NX dialog for obj, else None.

    Only a Pad this command named (Rib, Rib001, 'Rib 2', ...) is claimed: a plain Extrude
    Pad keeps FreeCAD's / Extrude's dialog, never this one.
    """
    if obj is None or getattr(obj, "TypeId", None) != FEATURE_TYPE:
        return None
    for name in (getattr(obj, "Name", ""), getattr(obj, "Label", "")):
        if name and _RIB_NAME.match(str(name)):
            return obj
    return None


def not_offered_note():
    return fc.not_offered_note(NOT_OFFERED)
