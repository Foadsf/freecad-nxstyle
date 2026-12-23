# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Assembly decisions: constraint names, DOF, diagnostics, inference (no Qt/FreeCAD).

Tranche 6 of the NX parity programme. The host solver (FreeCAD Assembly, MbD)
exposes no DOF count and no redundant/conflicting report, and it can report
success while a constraint is not satisfied (measured on FreeCAD 1.1.4: a
Parallel joint between exactly-perpendicular faces is silently dropped, and a
second Distance joint that contradicts the first also solves "successfully"
with the part unmoved). So DOF here is *computed* from the constraint graph
and the host joint types, and every constraint's status is decided from a
geometric residual measured on the real placements (assembly_host), never
from the solver's return code. The UI labels the DOF "computed" for exactly
that reason.

Host joint semantics relied on, measured on FreeCAD 1.1.4:
- Distance between planar faces moves the part along the face normal only
  (lateral offset is untouched): it removes 1 DOF, where NX Touch/Align
  between planes also removes the two tilts. That divergence is named in the
  dialog and docs, not hidden.
- Revolute removes 5 (spin remains); NX Concentric leaves axial slide too.
- Cylindrical removes 4 (axial slide + spin remain): NX Align Axes.
- Slider removes 5 (axial slide remains): NX Align/Lock.
- Fixed removes 6: NX Bond. Ground removes 6: NX Fix. Ball removes 3.
- Parallel removes 2 (the tilts), Perpendicular 1, Angle 1.
- RackPinion/Screw/Gears/Belt have no NX counterpart here and their DOF
  removal is not asserted: a component held only by one reports DOF unknown
  rather than a made-up number.
"""

import math

# host JointType -> (NX name, DOF removed or None when not asserted)
JOINT_TYPES = {
    "Fixed": ("Bond", 6),
    "Revolute": ("Concentric", 5),
    "Cylindrical": ("Align Axes", 4),
    "Slider": ("Align/Lock", 5),
    "Ball": ("Ball", 3),
    "Distance": ("Touch/Align", 1),
    "Parallel": ("Parallel", 2),
    "Perpendicular": ("Perpendicular", 1),
    "Angle": ("Angle", 1),
    "RackPinion": ("Rack and Pinion", None),
    "Screw": ("Screw", None),
    "Gears": ("Gear", None),
    "Belt": ("Belt", None),
    "Grounded": ("Fix", 6),
}

NX_CONSTRAINTS = ["Touch/Align", "Concentric", "Distance", "Angle", "Parallel",
                  "Perpendicular", "Center", "Fit", "Bond", "Fix"]

NOT_OFFERED = [
    ("Arrangements",
     "the host has no arrangement concept: one assembly, one set of component "
     "placements; exploded views are the nearest saved alternative"),
    ("Reference sets (Empty/Entire/Model/Simplified/user)",
     "the host document model has visibility and suppression only; there is no "
     "per-component representation set to switch"),
    ("Lightweight / partial loading",
     "blocked by the host document/link architecture: a component link loads "
     "its whole part; there is no faceted lightweight representation"),
    ("Tangent, Path and symmetric assembly constraints",
     "no host joint removes exactly those freedoms; Fit and Center cover the "
     "pin/hole and centred cases"),
    ("Assembly PMI",
     "PMI attaches to part faces in this profile, not in assembly context"),
    ("NX Touch/Align tilt removal",
     "the host Distance joint removes the normal separation only (1 DOF); "
     "add Parallel to remove the two tilts as NX Touch would"),
    ("NX Concentric axial freedom",
     "the host Revolute joint also seats the faces; use Align Axes "
     "(Cylindrical) plus Touch/Align when axial position must stay free, "
     "which is what Fit builds"),
    ("Component pattern following a feature pattern / pattern of a pattern",
     "Pattern Component patterns one component instance over a link array; "
     "it does not read another pattern's occurrences"),
    ("Exploded view in a drawing as a live NX explosion",
     "the exploded shape (with tracelines) can be placed on a drawing page "
     "as a view of a saved shape; it does not stay a live explosion there"),
    ("WAVE timestamp / update-on-demand per link in NX's form",
     "the host binder offers Synchronized (always current), Frozen (current "
     "only when updated here) and Detached; there is no timestamp comparison "
     "against the source part's save time"),
    ("Interpart expressions and component promotion",
     "expressions live in the part; there is no interpart expression browser "
     "or promotion of component geometry to the assembly"),
]


def not_offered_note():
    return "Not offered: " + "; ".join(f"{n} ({w})" for n, w in NOT_OFFERED)


def nx_name(host_type, distance=None):
    """NX constraint name for a host joint; Distance 0 is Touch/Align, else Distance."""
    if host_type == "Distance" and distance not in (None, 0, 0.0):
        return "Distance"
    return JOINT_TYPES.get(host_type, (host_type or "Constraint", None))[0]


def dof_removed(host_type):
    return JOINT_TYPES.get(host_type, (None, None))[1]


# ------------------------------------------------------------------ DOF graph
def analyse(components, joints, grounded=()):
    """Computed DOF and constraint status from the constraint graph.

    components: [name, ...]; joints: dicts with name, host_type, components
    (1 or 2 names), suppressed, residual (mm or degrees, None when not
    measurable), residual_tol, signature (duplicate detection), broken
    (reason string or ''). grounded: names held by a Fix/Ground joint (the
    Fix joints themselves are also in joints, with one component).

    Returns {"dof": {name: int or None}, "status": {joint name: (status,
    reason)}, "fully_constrained": [names]}. Status is one of satisfied,
    conflicting, redundant, suppressed, broken, unknown.

    Allocation rule: a joint removes its DOF from the less-constrained side
    (the side with more DOF left; ties go to the second component), capped
    at what that side has left. A joint that can remove nothing because both
    sides are already fully constrained, or that duplicates an earlier joint
    exactly, is redundant when its residual is satisfied and conflicting
    when it is not. A joint whose residual is not satisfied is conflicting
    however much DOF it would have removed -- that is how a constraint the
    solver silently dropped is reported instead of shown satisfied.
    """
    dof = {name: 6 for name in components}
    for name in grounded:
        if name in dof:
            dof[name] = 0
    status = {}
    seen_signatures = {}
    unknown_dof = set()
    fixed_by = set()
    for joint in joints:
        name = joint["name"]
        comps = [c for c in joint.get("components") or [] if c in dof]
        if joint.get("broken"):
            status[name] = ("broken", joint["broken"])
            continue
        if joint.get("suppressed"):
            status[name] = ("suppressed", "suppressed: it removes no freedom")
            continue
        residual = joint.get("residual")
        tol = joint.get("residual_tol", 1e-4)
        satisfied = residual is None or abs(residual) <= tol
        signature = joint.get("signature")
        if signature and signature in seen_signatures:
            other = seen_signatures[signature]
            if satisfied:
                status[name] = ("redundant",
                                f"duplicates {other}: same constraint, same geometry; "
                                "it removes no further freedom")
            else:
                status[name] = ("conflicting",
                                f"duplicates {other} but is not satisfied "
                                f"(residual {residual:.4g}); the solver left the "
                                "earlier constraint in force")
            continue
        if signature:
            seen_signatures[signature] = name
        removed = dof_removed(joint.get("host_type"))
        if removed is None:
            status[name] = ("satisfied" if satisfied else "conflicting",
                            "DOF removal of this host joint is not asserted; "
                            "the component DOF is unknown")
            unknown_dof.update(comps)
            continue
        if not comps:
            status[name] = ("broken", "its components are not in this assembly")
            continue
        if not satisfied:
            # A constraint the solver left unsatisfied is not in force: it
            # removes no freedom (measured: the dropped Parallel and the
            # contradicting Distance leave the part exactly as it was).
            status[name] = ("conflicting",
                            f"not satisfied after solving (residual {residual:.4g}); "
                            "the host solver reports success even when it drops a "
                            "constraint, so this is measured from the placements")
            continue
        if len(comps) == 1:
            target = comps[0]
            if removed >= 6 and target not in fixed_by:
                # the Fix that grounds this component (grounded was seeded
                # from these joints): satisfied, not redundant
                fixed_by.add(target)
                dof[target] = 0
                status[name] = ("satisfied", "")
                continue
            take = min(removed, dof[target])
            if take == 0:
                status[name] = ("redundant", f"{target} is already fully constrained")
                continue
            dof[target] -= take
        else:
            a, b = comps[0], comps[1]
            if dof[a] == 0 and dof[b] == 0:
                status[name] = ("redundant",
                                "both components are already fully constrained; "
                                "it removes no further freedom")
                continue
            target = b if dof[b] >= dof[a] else a
            dof[target] = max(0, dof[target] - removed)
        status[name] = ("satisfied", "" if residual is not None else
                        "residual not measurable for this joint; shown "
                        "satisfied on the solver's word only")
    for name in unknown_dof:
        # only unknown when nothing asserted holds it fully
        if dof.get(name, 0) > 0:
            dof[name] = None
    return {"dof": dof, "status": status,
            "fully_constrained": [n for n in components if dof.get(n) == 0]}


def dof_text(value):
    if value is None:
        return "DOF unknown"
    if value == 0:
        return "fully constrained (0 DOF)"
    return f"{value} DOF left"


# ------------------------------------------------------------------ inference
def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _norm(a):
    n = math.sqrt(_dot(a, a))
    return tuple(x / n for x in a) if n else (0.0, 0.0, 0.0)


def angle_between(a, b):
    """Degrees between two directions, 0..180."""
    c = max(-1.0, min(1.0, _dot(_norm(a), _norm(b))))
    return math.degrees(math.acos(c))


def infer_touch_align(face1, face2):
    """Plan for Touch/Align from two face descriptors, or a refusal.

    A descriptor: {"kind": "plane"|"cylinder"|..., "normal": (x,y,z),
    "axis": (x,y,z), "radius": float}. Planar faces with opposite normals
    Touch, with the same normal Align; both are the host Distance joint at
    offset 0 (measured: same-normal faces become coplanar). Cylindrical
    faces are Fit/Align Axes, not Touch.
    """
    kinds = (face1.get("kind"), face2.get("kind"))
    if kinds == ("plane", "plane"):
        angle = angle_between(face1["normal"], face2["normal"])
        mode = "Touch" if angle > 90 else "Align"
        return {"ok": True, "mode": mode, "host_type": "Distance", "distance": 0.0,
                "note": f"{mode}: planar faces, normals {angle:.1f} degrees apart. "
                        "The host joint removes the normal separation only; add "
                        "Parallel to remove the tilts as NX Touch/Align would."}
    if "cylinder" in kinds:
        return {"ok": False,
                "reason": "a cylindrical face is centred with Fit (pin in hole) "
                          "or Align Axes, not Touch/Align"}
    return {"ok": False,
            "reason": f"Touch/Align needs two planar faces, not {kinds[0]} and {kinds[1]}"}


def infer_fit(face1, face2, seat=False):
    """Plan for Fit: a pin in a hole. Cylindrical pair -> Align Axes
    (Cylindrical, axial slide + spin left); with seat faces, plus Touch/Align
    on the seats, leaving spin only. Measured on the host: the pin ends
    coaxial and seated on the seat face."""
    if (face1.get("kind"), face2.get("kind")) != ("cylinder", "cylinder"):
        return {"ok": False,
                "reason": "Fit needs two cylindrical faces (a pin and its hole); "
                          f"got {face1.get('kind')} and {face2.get('kind')}"}
    r1, r2 = face1.get("radius"), face2.get("radius")
    notes = []
    if r1 is not None and r2 is not None:
        if abs(r1 - r2) <= 1e-6:
            notes.append(f"equal radii ({r1:g} mm): a line-to-line fit")
        else:
            notes.append(f"radii {r1:g} and {r2:g} mm: "
                         f"{abs(r1 - r2):.3g} mm radial "
                         + ("clearance" if max(r1, r2) == r2 else "difference")
                         + "; Fit centres the axes, it does not size the parts")
    angle = angle_between(face1["axis"], face2["axis"])
    if min(angle, 180 - angle) > 45:
        return {"ok": False,
                "reason": f"the cylinder axes are {angle:.1f} degrees apart; "
                          "Fit centres near-parallel axes"}
    plan = [{"host_type": "Cylindrical", "role": "axes"}]
    if seat:
        plan.append({"host_type": "Distance", "role": "seat", "distance": 0.0})
    return {"ok": True, "plan": plan, "dof_left": 1 if seat else 2,
            "note": " ".join(notes)}


def center_distance(boundary1, boundary2, thickness):
    """Distance-joint offset that centres a component between two planes.

    boundary1/boundary2: signed positions of the two boundary planes along
    their common normal; thickness: the component's extent along that
    normal. Returns (offset, problem): offset is the clearance on each side,
    which is the Distance value from boundary1's plane to the component's
    near face (measured on the host)."""
    gap = abs(boundary2 - boundary1)
    if thickness is None or thickness < 0:
        return None, "the component thickness along the centre direction is unknown"
    if thickness > gap + 1e-9:
        return None, (f"the component is {thickness:.3g} mm thick along the centre "
                      f"direction but the gap is {gap:.3g} mm; it cannot centre")
    return (gap - thickness) / 2.0, ""


def infer_center(comp_face, boundary1, boundary2, thickness):
    """Plan for Center: component centred between two parallel planes."""
    for label, face in (("component", comp_face), ("first boundary", boundary1),
                        ("second boundary", boundary2)):
        if face.get("kind") != "plane":
            return {"ok": False,
                    "reason": f"Center needs planar faces; the {label} face is "
                              f"{face.get('kind')}"}
    angle = angle_between(boundary1["normal"], boundary2["normal"])
    if min(angle, 180 - angle) > 1.0:
        return {"ok": False,
                "reason": f"the boundary planes are {angle:.1f} degrees apart; "
                          "Center needs parallel boundaries"}
    angle = angle_between(comp_face["normal"], boundary1["normal"])
    if min(angle, 180 - angle) > 1.0:
        return {"ok": False,
                "reason": f"the component face is {angle:.1f} degrees from the boundary planes; "
                          "Center needs a face parallel to them"}
    axis = _norm(boundary1["normal"])
    p1 = _dot(axis, boundary1["center"])
    p2 = _dot(axis, boundary2["center"])
    offset, problem = center_distance(p1, p2, thickness)
    if problem:
        return {"ok": False, "reason": problem}
    # the joint places the picked face: it is the near one of the part when it faces the first boundary,
    # else the far one, which lies the thickness further on
    towards = 1.0 if p2 >= p1 else -1.0
    far = _dot(axis, _norm(comp_face["normal"])) * towards > 0
    return {"ok": True, "host_type": "Distance", "distance": offset + thickness if far else offset,
            "clearance": offset,
            "note": f"centred: {offset:.3g} mm clearance on each side. Center "
                    "is a Distance joint at that offset, so it does not follow "
                    "if a boundary later moves; re-run Center after moving one."}


# ------------------------------------------------------------------ patterns
PATTERN_LAYOUTS = [("linear", "Linear"), ("circular", "Circular")]
PATTERN_DEFAULTS = {"layout": "linear", "count": 3, "pitch": 25.0,
                    "direction": (1.0, 0.0, 0.0), "angle_pitch": 90.0,
                    "axis": (0.0, 0.0, 1.0), "center": (0.0, 0.0, 0.0)}


def validate_pattern(params):
    p = dict(PATTERN_DEFAULTS, **(params or {}))
    problems = []
    if p["layout"] not in dict(PATTERN_LAYOUTS):
        problems.append(f"unknown pattern layout {p['layout']!r}")
    count = p.get("count")
    if isinstance(count, bool) or not isinstance(count, (int, float)) \
            or int(count) != count or count < 2:
        problems.append("Count must be a whole number of at least 2 (the original included)")
        count = None
    if p["layout"] == "linear":
        if not isinstance(p.get("pitch"), (int, float)) or p["pitch"] == 0 \
                or not math.isfinite(p["pitch"]):
            problems.append("Pitch must be a non-zero distance")
        if not any(p.get("direction") or ()):
            problems.append("Direction must not be the zero vector")
    if p["layout"] == "circular":
        ap = p.get("angle_pitch")
        if not isinstance(ap, (int, float)) or ap == 0 or not math.isfinite(ap):
            problems.append("Pitch Angle must be a non-zero angle")
        elif count is not None and abs(ap) * (count - 1) >= 360:
            problems.append("Pitch Angle x (Count - 1) must be less than 360 degrees, "
                            "or the last instance lands on the original")
        if not any(p.get("axis") or ()):
            problems.append("Axis must not be the zero vector")
    return problems


def _rotate(vec, axis, degrees):
    """Rodrigues rotation of vec about unit axis."""
    a = _norm(axis)
    t = math.radians(degrees)
    cross = (a[1] * vec[2] - a[2] * vec[1],
             a[2] * vec[0] - a[0] * vec[2],
             a[0] * vec[1] - a[1] * vec[0])
    d = _dot(a, vec)
    return tuple(vec[i] * math.cos(t) + cross[i] * math.sin(t)
                 + a[i] * d * (1 - math.cos(t)) for i in range(3))


def pattern_offsets(params):
    """[(translation, (axis, degrees))] per instance, original first at zero.

    Linear: instance i at direction * pitch * i, orientation unchanged.
    Circular: instance i rotated about axis through center by angle_pitch*i;
    the translation is where the original's origin lands, and the rotation
    turns the instance with it (NX clocking follows the pattern)."""
    p = dict(PATTERN_DEFAULTS, **(params or {}))
    count = int(p["count"])
    out = []
    if p["layout"] == "linear":
        d = _norm(p["direction"])
        for i in range(count):
            out.append((tuple(d[k] * p["pitch"] * i for k in range(3)),
                        ((0.0, 0.0, 1.0), 0.0)))
    else:
        center = tuple(p["center"])
        for i in range(count):
            angle = p["angle_pitch"] * i
            # origin (0,0,0) relative to center, rotated, back to world:
            rel = tuple(-center[k] for k in range(3))
            moved = _rotate(rel, p["axis"], angle)
            out.append((tuple(center[k] + moved[k] for k in range(3)),
                        (_norm(p["axis"]), angle)))
    return out


# ------------------------------------------------------------------ exploded
def exploded_steps(steps, distance=None):
    """Normalise exploded steps: [(component, vector)] with an optional
    distance field scaling every step so the longest move is `distance`
    (NX's Explode distance). Returns [(component, vector, length)]."""
    out = []
    lengths = [math.sqrt(_dot(v, v)) for _c, v in steps]
    longest = max(lengths) if lengths else 0.0
    scale = (distance / longest) if distance and longest else 1.0
    for (comp, vec), length in zip(steps, lengths):
        scaled = tuple(v * scale for v in vec)
        out.append((comp, scaled, length * scale))
    return out


def traceline(center, vector):
    """(start, end) of an explosion traceline through a component centre."""
    return tuple(center), tuple(center[k] + vector[k] for k in range(3))


# ------------------------------------------------------------------ WAVE
WAVE_TYPES = [("body", "Body"), ("face", "Face"), ("edge", "Edge"),
              ("sketch", "Sketch"), ("datum", "Datum")]
WAVE_UPDATE = [("synchronized", "Update automatically"),
               ("frozen", "Update on demand"),
               ("detached", "Detached (no link)")]
# host SubShapeBinder BindMode values, measured on FreeCAD 1.1.4
BIND_MODES = {"synchronized": "Synchronized", "frozen": "Frozen",
              "detached": "Detached"}


def wave_type(type_id, sub=""):
    """Geometry type of a WAVE pick from the host type and sub-element."""
    sub = sub or ""
    if sub.startswith("Face"):
        return "face"
    if sub.startswith("Edge"):
        return "edge"
    if type_id == "Sketcher::SketchObject":
        return "sketch"
    if type_id in ("PartDesign::Plane", "PartDesign::Line",
                   "PartDesign::Point", "PartDesign::CoordinateSystem"):
        return "datum"
    return "body"


def wave_problem(wanted, type_id, sub=""):
    """Why a pick does not match the dialog's geometry type, or ''."""
    actual = wave_type(type_id, sub)
    if actual == wanted:
        return ""
    return (f"the pick is a {actual}, but the Geometry Type is {wanted}; "
            "change the type or pick again")


# ------------------------------------------------------------------ components
def quantities(components):
    """{linked-object key: count} for component rows (NX Quantity column).

    A patterned component counts its instances; suppressed components still
    count (NX lists them, struck through)."""
    out = {}
    for comp in components:
        key = comp.get("source") or comp["name"]
        out[key] = out.get(key, 0) + int(comp.get("instances") or 1)
    return out
