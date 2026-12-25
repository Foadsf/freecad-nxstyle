# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Measure and mass properties: the pure maths.

No Qt and no FreeCAD here. ``commands.py`` reads the host's shapes into plain numbers
(volume, centre of mass, the inertia tensor about the centre of mass at unit density —
FreeCAD's ``Shape.MatrixOfInertia``, verified against analytic box/cylinder values on the
real host in ``tests/fc_measure.py``) and this module does the rest: principal moments and
axes, radii of gyration, the assembly roll-up (parallel-axis theorem), and the distance /
angle inference NX's Measure dialog makes from a selection.

Units in and out are the host's internal ones: mm, mm², mm³, kg, kg·mm² for inertia (the report also gives kg·m², NX's unit, by dividing by 1e6).
"""

import math

# ------------------------------------------------------------------ vectors
def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _norm(a)
    if n == 0:
        raise ValueError("zero-length direction")
    return tuple(x / n for x in a)


def distance_point_point(a, b):
    return _norm(_sub(a, b))


def distance_point_line(point, line_point, line_dir):
    d = _unit(line_dir)
    rel = _sub(point, line_point)
    return _norm(_sub(rel, tuple(_dot(rel, d) * x for x in d)))


def distance_point_plane(point, plane_point, plane_normal):
    return abs(_dot(_sub(point, plane_point), _unit(plane_normal)))


def distance_line_line(p1, d1, p2, d2):
    """Shortest distance between two lines; parallel lines measure point-to-line."""
    u, v = _unit(d1), _unit(d2)
    n = _cross(u, v)
    if _norm(n) < 1e-12:
        return distance_point_line(p2, p1, u)
    return abs(_dot(_sub(p2, p1), _unit(n)))


def angle_between(a, b):
    """The acute angle between two directions, degrees (NX reports the smaller angle)."""
    cos = abs(_dot(_unit(a), _unit(b)))
    return math.degrees(math.acos(min(1.0, cos)))


def angle_directed(a, b):
    """The angle from a to b, 0..180 degrees (for two edges meeting at a vertex)."""
    cos = _dot(_unit(a), _unit(b))
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


# ------------------------------------------------------------------ inertia
def principal(tensor):
    """Principal moments and axes of a symmetric 3x3 inertia tensor (rows of 3).

    Jacobi rotations, so no numpy: returns [(moment, axis), ...] sorted ascending, axes
    unit vectors. A repeated moment (a cylinder's transverse pair) keeps any orthonormal
    pair in its plane, which is the honest answer: every axis there is principal."""
    a = [[float(tensor[i][j]) for j in range(3)] for i in range(3)]
    v = [[1.0 if i == j else 0.0 for j in range(3)] for i in range(3)]
    for _ in range(100):
        # largest off-diagonal
        p, q, biggest = 0, 1, abs(a[0][1])
        for i, j in ((0, 2), (1, 2)):
            if abs(a[i][j]) > biggest:
                p, q, biggest = i, j, abs(a[i][j])
        scale = max(abs(a[0][0]), abs(a[1][1]), abs(a[2][2]), 1e-300)
        if biggest <= 1e-14 * scale:
            break
        theta = 0.5 * math.atan2(2 * a[p][q], a[q][q] - a[p][p]) if a[p][p] != a[q][q] \
            else math.pi / 4
        c, s = math.cos(theta), math.sin(theta)
        for k in range(3):
            akp, akq = a[k][p], a[k][q]
            a[k][p] = c * akp - s * akq
            a[k][q] = s * akp + c * akq
        for k in range(3):
            apk, aqk = a[p][k], a[q][k]
            a[p][k] = c * apk - s * aqk
            a[q][k] = s * apk + c * aqk
        for k in range(3):
            vkp, vkq = v[k][p], v[k][q]
            v[k][p] = c * vkp - s * vkq
            v[k][q] = s * vkp + c * vkq
    pairs = [(a[i][i], _unit((v[0][i], v[1][i], v[2][i]))) for i in range(3)]
    return sorted(pairs, key=lambda pair: pair[0])


def shift_tensor(tensor, mass, offset):
    """Inertia tensor about a point `offset` from the centre of mass (parallel-axis theorem):
    I' = I + m[(d·d)E - d dᵀ]. It always grows away from the centre; moving a tensor that is
    about another point back to the centre subtracts the same term."""
    d = offset
    dd = _dot(d, d)
    return tuple(tuple(tensor[i][j] + mass * ((dd if i == j else 0.0) - d[i] * d[j])
                       for j in range(3)) for i in range(3))


def mass_properties(volume_mm3, com, tensor_unit_density, density_kg_m3=None):
    """One body's mass properties from the host's numbers.

    tensor_unit_density is the inertia tensor about the centre of mass at density
    1 kg/mm³ (FreeCAD's MatrixOfInertia), so the real tensor scales by density·1e-9.
    Without a density the tensor and radii are still exact per unit density and the mass
    is None: NX asks for a material, it does not invent one. Radii of gyration need no
    density (k = sqrt(I/m) cancels it), so they are always reported."""
    rho = density_kg_m3 * 1e-9 if density_kg_m3 else None      # kg/mm^3
    mass = volume_mm3 * rho if rho else None
    scale = rho if rho else 1.0
    tensor = tuple(tuple(tensor_unit_density[i][j] * scale for j in range(3)) for i in range(3))
    moments = principal(tensor)
    # per unit mass: divide the unit-density tensor by the volume (mass at unit density)
    per_mass = principal(tuple(tuple(tensor_unit_density[i][j] / volume_mm3
                                     for j in range(3)) for i in range(3))) if volume_mm3 else []
    return {
        "volume_mm3": volume_mm3,
        "com": tuple(com),
        "density_kg_m3": density_kg_m3,
        "mass_kg": mass,
        # kg·mm² when a density is known, else at unit density (named, not hidden)
        "inertia": tensor,
        "inertia_unit": "kg·mm²" if rho else "kg·mm² at unit density",
        "principal_moments": [m for m, _axis in moments],
        "principal_axes": [axis for _m, axis in moments],
        "radii_of_gyration_mm": [math.sqrt(max(m, 0.0)) for m, _axis in per_mass],
    }


def roll_up(bodies):
    """Assembly roll-up over bodies as mass_properties() returns them (plus "area_mm2").

    Bodies without a density cannot join a mass roll-up honestly: they are counted in
    "without_density" and left out of mass/centre/inertia, which the report names. With no
    density anywhere the roll-up is volume-weighted at unit density and says so."""
    if not bodies:
        return None
    weighted = [b for b in bodies if b.get("mass_kg")]
    unit_density = not weighted
    if unit_density:
        weighted = bodies
    weights = [(b["volume_mm3"] if unit_density else b["mass_kg"]) for b in weighted]
    total = sum(weights)
    if total <= 0:
        return None
    com = tuple(sum(w * b["com"][i] for w, b in zip(weights, weighted)) / total for i in range(3))
    # each tensor to the common centre: about its own centre -> about the roll-up centre.
    # In unit-density mode the tensors are already per unit density and weights are volumes.
    tensor = [[0.0] * 3 for _ in range(3)]
    for w, b in zip(weights, weighted):
        shifted = shift_tensor(b["inertia"], w, _sub(com, b["com"]))
        for i in range(3):
            for j in range(3):
                tensor[i][j] += shifted[i][j]
    moments = principal(tensor)
    return {
        "bodies": len(bodies),
        "without_density": 0 if unit_density else len(bodies) - len(weighted),
        "unit_density": unit_density,
        "volume_mm3": sum(b["volume_mm3"] for b in bodies),
        "area_mm2": sum(b.get("area_mm2") or 0.0 for b in bodies),
        "mass_kg": None if unit_density else total,
        "com": com,
        "inertia": tuple(tuple(row) for row in tensor),
        "inertia_unit": "kg·mm² at unit density" if unit_density else "kg·mm²",
        "principal_moments": [m for m, _axis in moments],
        "principal_axes": [axis for _m, axis in moments],
        "radii_of_gyration_mm": [math.sqrt(max(m / total, 0.0)) for m, _axis in moments],
    }


# ------------------------------------------------------------------ Measure inference
# A selection descriptor is a dict the host adapter fills from one picked sub-shape:
#   {"kind": "vertex", "point": (x,y,z)}
#   {"kind": "edge", "curve": "line"|"circle"|"arc"|other, "length", "ends": (a,b),
#    "direction" (line), "radius", "centre", "axis" (circle/arc)}
#   {"kind": "face", "surface": "plane"|"cylinder"|other, "area", "centre",
#    "normal" (plane), "radius", "axis_point", "axis_dir" (cylinder)}
#   {"kind": "solid", "volume", "area", "centre"}
# infer() returns [(label, value, unit)] in NX's order: the headline result first.


def _one(d):
    kind = d.get("kind")
    if kind == "vertex":
        p = d["point"]
        return [("Point", p, "point")]
    if kind == "edge":
        if d.get("curve") in ("circle", "arc") and d.get("radius"):
            out = [("Radius", d["radius"], "mm"), ("Diameter", 2 * d["radius"], "mm"),
                   ("Length", d.get("length"), "mm")]
            if d.get("curve") == "circle":
                out.append(("Circumference", 2 * math.pi * d["radius"], "mm"))
            return [(label, v, u) for label, v, u in out if v is not None]
        return [("Length", d.get("length"), "mm")] if d.get("length") is not None else []
    if kind == "face":
        out = [("Area", d.get("area"), "mm²")]
        if d.get("surface") == "cylinder" and d.get("radius"):
            out += [("Radius", d["radius"], "mm"), ("Diameter", 2 * d["radius"], "mm")]
        return [(label, v, u) for label, v, u in out if v is not None]
    if kind == "solid":
        return [(label, v, u) for label, v, u in
                (("Volume", d.get("volume"), "mm³"), ("Surface area", d.get("area"), "mm²"))
                if v is not None]
    return []


def _centre(d):
    if d.get("kind") == "vertex":
        return d["point"]
    if d.get("kind") == "edge" and d.get("curve") in ("circle", "arc"):
        return d.get("centre")
    return d.get("centre")


def _two(a, b):
    ka, kb = a.get("kind"), b.get("kind")
    out = []
    # distance, the way NX infers it from the pair
    if ka == kb == "vertex":
        d = _sub(b["point"], a["point"])
        out += [("Distance", _norm(d), "mm"),
                ("ΔX", abs(d[0]), "mm"), ("ΔY", abs(d[1]), "mm"), ("ΔZ", abs(d[2]), "mm")]
        return out
    if {ka, kb} == {"vertex", "edge"}:
        v, e = (a, b) if ka == "vertex" else (b, a)
        if e.get("curve") == "line" and e.get("direction") and e.get("ends"):
            out.append(("Distance (point to line)",
                        distance_point_line(v["point"], e["ends"][0], e["direction"]), "mm"))
    if {ka, kb} == {"vertex", "face"}:
        v, f = (a, b) if ka == "vertex" else (b, a)
        if f.get("surface") == "plane" and f.get("normal") and f.get("centre"):
            out.append(("Distance (point to plane)",
                        distance_point_plane(v["point"], f["centre"], f["normal"]), "mm"))
    if ka == kb == "edge" and a.get("curve") == b.get("curve") == "line" \
            and a.get("direction") and b.get("direction") and a.get("ends") and b.get("ends"):
        out.append(("Distance (line to line)",
                    distance_line_line(a["ends"][0], a["direction"], b["ends"][0], b["direction"]),
                    "mm"))
        out.append(("Angle", angle_between(a["direction"], b["direction"]), "°"))
    if ka == kb == "face" and a.get("surface") == b.get("surface") == "plane" \
            and a.get("normal") and b.get("normal"):
        out.append(("Angle", angle_between(a["normal"], b["normal"]), "°"))
        # parallel: acos of a rotated part's normals is noisy to about 1e-6 degrees
        if angle_between(a["normal"], b["normal"]) < 1e-4 and a.get("centre") and b.get("centre"):
            out.append(("Distance (plane to plane)",
                        distance_point_plane(a["centre"], b["centre"], b["normal"]), "mm"))
    if {ka, kb} == {"edge", "face"}:
        e, f = (a, b) if ka == "edge" else (b, a)
        if e.get("curve") == "line" and e.get("direction") \
                and f.get("surface") == "plane" and f.get("normal"):
            # line-to-plane angle: 90° minus the angle to the normal
            out.append(("Angle (line to plane)",
                        90.0 - angle_between(e["direction"], f["normal"]), "°"))
    if not out:
        ca, cb = _centre(a), _centre(b)
        if ca and cb:
            out.append(("Distance (centre to centre)", distance_point_point(ca, cb), "mm"))
    return out


def infer(selection):
    """[(label, value, unit)] for a selection of 1..n descriptors. Two objects get the pair
    inference; more get the centre-to-centre span of the extremes plus each object's own
    headline, which is what can be said honestly without a picking order."""
    selection = [d for d in selection if d]
    if not selection:
        return []
    if len(selection) == 1:
        return _one(selection[0])
    if len(selection) == 2:
        pair = _two(selection[0], selection[1])
        return pair + _one(selection[0])[:1] + _one(selection[1])[:1]
    centres = [c for c in (_centre(d) for d in selection) if c]
    out = []
    if len(centres) >= 2:
        span = max(distance_point_point(a, b) for i, a in enumerate(centres)
                   for b in centres[i + 1:])
        out.append(("Distance (farthest centres)", span, "mm"))
    for d in selection:
        out += _one(d)[:1]
    return out


# ------------------------------------------------------------------ formatting
UNITS = {"mm": ("mm", 1.0), "inch": ("in", 1 / 25.4)}


def format_value(value, unit, display="mm", digits=3):
    """A measured value in the dialog's units. Areas/volumes scale with the length unit;
    angles and points pass through (a point's coordinates convert)."""
    if value is None:
        return "—"
    name, factor = UNITS.get(display, UNITS["mm"])
    if unit == "point":
        return ", ".join(f"{c * factor:,.{digits}f}" for c in value) + f" {name}"
    if unit == "°":
        return f"{value:,.{digits}f} °"
    power = {"mm": 1, "mm²": 2, "mm³": 3}.get(unit)
    if power:
        suffix = name if power == 1 else f"{name}{'²' if power == 2 else '³'}"
        return f"{value * factor ** power:,.{digits}f} {suffix}"
    return f"{value:,.{digits}f} {unit}"
