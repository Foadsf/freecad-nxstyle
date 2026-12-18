# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Sketcher parity over a real sketch (tranche 5): no Gui, so freecadcmd
exercises it (tests/fc_sketcher.py).

Host semantics measured on FreeCAD 1.1.4: geometry scales in place per curve
(Part geometry .scale about a centre, assigned back to Sketch.Geometry, the
constraints ride along); a dimension's datum, driving flag, name and expression
binding are the host's (setDatum / setDriving / renameConstraint /
setExpression('Constraints[i]')); addExternal(obj, sub, defining) makes a
projected curve defining (in the profile Shape) or reference (ExternalGeo
only); delExternal also deletes constraints to that curve, so converting a
projected curve refuses while such constraints exist rather than losing them.
Dimension tolerances have no host field: they are stored as JSON in a dynamic
string property on the sketch, keyed by the dimension's name (auto-named when
a tolerance is set on an unnamed dimension), inside the same undo step.
"""

import json
import math

import FreeCAD as App
import Sketcher

from . import sketch_parity_core as core

TOLERANCE_PROPERTY = "NXDimensionTolerances"
GEO_UNDEF = -2000


# ------------------------------------------------------------------ relations model
def constraint_rows(sk):
    """The Relations Browser model from the host sketch, solver status included."""
    sk.solve()
    redundant = set(sk.RedundantConstraints or [])
    partial = set(getattr(sk, "PartiallyRedundantConstraints", []) or [])
    conflicting = set(sk.ConflictingConstraints or [])
    malformed = set(getattr(sk, "MalformedConstraints", []) or [])
    rows = []
    for i, c in enumerate(sk.Constraints):
        geos = []
        for geo in (c.First, c.Second, c.Third):
            if geo != GEO_UNDEF and geo not in geos:
                geos.append(geo)
        rows.append({
            "index": i, "type": c.Type, "name": c.Name or "",
            "value": float(c.Value) if core.is_dimension(c.Type) else None,
            "driving": bool(sk.getDriving(i)) if core.is_dimension(c.Type) else True,
            "active": bool(getattr(c, "IsActive", True)),
            "geos": geos,
            "redundant": (i + 1) in redundant,
            "partially_redundant": (i + 1) in partial,
            "conflicting": (i + 1) in conflicting,
            "malformed": (i + 1) in malformed,
        })
    return rows


def dof_status(sk):
    rows = constraint_rows(sk)
    return {
        "dof": int(sk.DoF), "fully_constrained": bool(sk.FullyConstrained),
        "conflicting": sum(1 for r in rows if r["conflicting"]),
        "redundant": sum(1 for r in rows if r["redundant"] or r["partially_redundant"]),
        "phrase": core.dof_phrase(int(sk.DoF), bool(sk.FullyConstrained),
                                   sum(1 for r in rows if r["conflicting"]),
                                   sum(1 for r in rows if r["redundant"]
                                       or r["partially_redundant"])),
    }


def delete_relation(sk, index):
    doc = sk.Document
    doc.openTransaction("Delete Relation")
    try:
        sk.delConstraint(index)
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    sk.solve()
    doc.recompute()


def set_relation_driving(sk, index, driving):
    """Driving <-> reference for a dimension, one undo step."""
    if not core.is_dimension(sk.Constraints[index].Type):
        raise ValueError("only a dimension can be driving or reference")
    doc = sk.Document
    doc.openTransaction("Driving Dimension" if driving else "Reference Dimension")
    try:
        sk.setDriving(index, bool(driving))
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    sk.solve()
    doc.recompute()


# ------------------------------------------------------------------ scaling
def _profile_points(sk):
    points = []
    for geo in sk.Geometry:
        for attr in ("StartPoint", "EndPoint", "Center"):
            p = getattr(geo, attr, None)
            if p is not None:
                points.append((p.x, p.y))
    return points


def _origin_held(sk):
    for c in sk.Constraints:
        if c.Type == "Coincident" and -1 in (c.First, c.Second) \
                and 1 in (int(c.FirstPos), int(c.SecondPos)):
            return True
    return False


def scale_sketch(sk, factor):
    """Scale every own curve (defining and reference/construction) uniformly.

    External/projected geometry is not scaled: it belongs to its source. The
    anchor is the origin when a point is held there, else the centroid."""
    anchor = core.scale_anchor(_profile_points(sk), _origin_held(sk))
    centre = App.Vector(anchor[0], anchor[1], 0)
    scaled = []
    for geo in sk.Geometry:
        copy = geo.copy()
        copy.scale(centre, float(factor))
        scaled.append(copy)
    sk.Geometry = scaled
    sk.solve()
    return anchor


# ------------------------------------------------------------------ dimensions
def tolerances(sk):
    raw = getattr(sk, TOLERANCE_PROPERTY, "") or ""
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _store_tolerance(sk, index, values):
    """Persist the tolerance beside the dimension (inside the caller's transaction)."""
    tol = values.get("tolerance_type") or "none"
    data = tolerances(sk)
    name = sk.Constraints[index].Name
    if tol == "none":
        if name and name in data:
            del data[name]
    else:
        if not name:
            taken = {c.Name for c in sk.Constraints}
            n = index + 1
            while f"dimension_{n}" in taken:
                n += 1
            name = f"dimension_{n}"
            sk.renameConstraint(index, name)
        data[name] = {"type": tol, "upper": values.get("upper"),
                      "lower": values.get("lower")}
    if not hasattr(sk, TOLERANCE_PROPERTY):
        if not data:
            return
        sk.addProperty("App::PropertyString", TOLERANCE_PROPERTY, "NXStyle",
                       "NX dimension tolerances by dimension name (JSON)")
    sk.NXDimensionTolerances = json.dumps(data, sort_keys=True)


def dimension_values(sk, index):
    """The dimension dialog's starting values for a constraint."""
    c = sk.Constraints[index]
    expression = ""
    for path, expr in getattr(sk, "ExpressionEngine", []) or []:
        if path in (f"Constraints[{index}]", f".Constraints[{index}]",
                    f"Constraints.{c.Name}", f".Constraints.{c.Name}"):
            expression = expr
    tol = tolerances(sk).get(c.Name, {}) if c.Name else {}
    value = float(c.Value)
    if c.Type == "Angle":
        value = math.degrees(value)
    return {"type": c.Type, "method": core.method_of(c.Type), "value": value,
            "driving": bool(sk.getDriving(index)), "name": c.Name or "",
            "expression": expression, "tolerance_type": tol.get("type", "none"),
            "upper": tol.get("upper"), "lower": tol.get("lower")}


def _datum_value(constraint_type, value):
    """Dialog value (mm, or degrees for Angle) -> host datum (mm / radians)."""
    return math.radians(float(value)) if constraint_type == "Angle" else float(value)


def apply_dimension(sk, index, values, scale_first=True):
    """Apply a dimension-dialog edit as one undo step. Returns a report dict.

    values as core.validate_dimension; method conversion replaces the constraint
    type in place (same geometry, value rescaled for radius<->diameter), and
    scale-to-first-dimension scales the whole profile before the datum is set
    so the solver keeps the drawn proportions. An expression is bound first and
    the profile then scaled to the value it evaluates to."""
    problems = core.validate_dimension(values)
    if problems:
        raise ValueError("; ".join(problems))
    doc = sk.Document
    report = {"scaled": None, "reason": "", "index": index}
    doc.openTransaction("Dimension")
    try:
        _apply_dimension_inner(sk, index, values, scale_first, report)
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    doc.recompute()
    sk.solve()
    report["value"] = float(sk.Constraints[report["index"]].Value)
    return report


def _apply_dimension_inner(sk, index, values, scale_first, report):
    doc = sk.Document
    if True:
        c = sk.Constraints[index]
        method = values.get("method") or core.method_of(c.Type)
        target_type = core.METHOD_TYPE.get(method, c.Type)
        if target_type != c.Type:
            index = _convert_method(sk, index, target_type)
            report["index"] = index
            c = sk.Constraints[index]
        rows = constraint_rows(sk)
        current = abs(float(c.Value))
        expression = (values.get("expression") or "").strip()
        target = None
        if not expression and values.get("value") is not None:
            target = abs(_datum_value(c.Type, values["value"]))
        driving = bool(values.get("driving", True))
        if driving and target is not None:
            factor, reason = core.should_scale(rows, c.Type, current, target,
                                               exclude=index, enabled=scale_first)
            report["reason"] = reason
            if factor:
                report["anchor"] = scale_sketch(sk, factor)
                report["scaled"] = factor
        if expression:
            sk.setExpression(f"Constraints[{index}]", expression)
            doc.recompute()
            sk.solve()
            if driving:
                evaluated = abs(float(sk.Constraints[index].Value))
                factor, reason = core.should_scale(rows, c.Type, current, evaluated,
                                                   exclude=index, enabled=scale_first)
                report["reason"] = reason
                if factor:
                    report["anchor"] = scale_sketch(sk, factor)
                    report["scaled"] = factor
                    doc.recompute()
                    sk.solve()
        elif target is not None:
            signed = _datum_value(c.Type, values["value"])
            sk.setDatum(index, App.Units.Quantity(
                signed, App.Units.Angle if c.Type == "Angle" else App.Units.Length))
        else:
            sk.setExpression(f"Constraints[{index}]", None)
        if bool(sk.getDriving(index)) != driving:
            sk.setDriving(index, driving)
        name = (values.get("name") or "").strip()
        if name and name != sk.Constraints[index].Name:
            sk.renameConstraint(index, name)
        _store_tolerance(sk, index, values)
        sk.solve()
        if sk.ConflictingConstraints:
            raise ValueError("the dimension conflicts with the existing relations; "
                             "nothing was changed")


def _convert_method(sk, index, target_type):
    """Replace a dimension with another method on the same geometry.

    Radius<->diameter keeps the measured size; distance methods keep the datum
    (the dialog's value then applies). The new constraint takes the old one's
    place in the list order only approximately (host appends): the index
    returned is the one to edit."""
    c = sk.Constraints[index]
    geos = [g for g in (c.First, c.Second, c.Third) if g != GEO_UNDEF]
    positions = [(c.First, int(c.FirstPos)), (c.Second, int(c.SecondPos)),
                 (c.Third, int(c.ThirdPos))]
    value = float(c.Value)
    if c.Type == "Radius" and target_type == "Diameter":
        value *= 2
    elif c.Type == "Diameter" and target_type == "Radius":
        value /= 2
    if target_type in ("Radius", "Diameter"):
        spec = (target_type, geos[0], value)
    elif len(geos) == 1:
        spec = (target_type, geos[0], value)
    elif int(c.FirstPos) and int(c.SecondPos):
        spec = (target_type, positions[0][0], positions[0][1],
                positions[1][0], positions[1][1], value)
    else:
        spec = (target_type, positions[0][0], positions[0][1], geos[1], value) \
            if int(c.FirstPos) else (target_type, geos[0], geos[1], value)
    driving, name = bool(sk.getDriving(index)), c.Name
    sk.delConstraint(index)
    new = sk.addConstraint(Sketcher.Constraint(*spec))
    if not driving:
        sk.setDriving(new, False)
    if name:
        sk.renameConstraint(new, name)
    return new


def measured_value(sk, spec):
    """The current measured value (mm / radians) a dimension spec would hold."""
    ctype = spec[0]
    if ctype in ("Radius", "Diameter"):
        radius = sk.Geometry[spec[1]].Radius
        return radius if ctype == "Radius" else 2 * radius
    if ctype == "Angle" and len(spec) == 3:
        def direction(geo):
            g = sk.Geometry[geo]
            return g.EndPoint - g.StartPoint
        return direction(spec[1]).getAngle(direction(spec[2]))
    if len(spec) == 2:                       # one line: its length / extents
        g = sk.Geometry[spec[1]]
        if ctype == "Distance":
            return (g.EndPoint - g.StartPoint).Length
        if ctype == "DistanceX":
            return g.EndPoint.x - g.StartPoint.x
        if ctype == "DistanceY":
            return g.EndPoint.y - g.StartPoint.y
        if ctype == "Angle":
            d = g.EndPoint - g.StartPoint
            return math.atan2(d.y, d.x)
    if len(spec) == 5:                       # two points
        p = sk.getPoint(spec[1], spec[2])
        q = sk.getPoint(spec[3], spec[4])
        if ctype == "Distance":
            return (q - p).Length
        if ctype == "DistanceX":
            return q.x - p.x
        if ctype == "DistanceY":
            return q.y - p.y
    if len(spec) == 4:                       # point to line
        p = sk.getPoint(spec[1], spec[2])
        g = sk.Geometry[spec[3]]
        d = g.EndPoint - g.StartPoint
        return abs((p - g.StartPoint).cross(d).z) / d.Length if d.Length else 0.0
    raise ValueError(f"cannot measure dimension spec {spec!r}")


def create_dimension(sk, spec, values=None, scale_first=True):
    """Rapid Dimension: add the dimension at its measured value, then apply the
    dialog values (scale-to-first included) — one undo step in total."""
    values = dict(values or {})
    current = measured_value(sk, spec)
    doc = sk.Document
    report = {"scaled": None, "reason": ""}
    doc.openTransaction("Rapid Dimension")
    try:
        index = sk.addConstraint(Sketcher.Constraint(*spec, current))
        report["index"] = report["created"] = index
        if values:
            values.setdefault("type", spec[0])
            problems = core.validate_dimension(values)
            if problems:
                raise ValueError("; ".join(problems))
            _apply_dimension_inner(sk, index, values, scale_first, report)
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    doc.recompute()
    sk.solve()
    report["value"] = float(sk.Constraints[report["index"]].Value)
    return report


# ------------------------------------------------------------------ Project Curve
def project_curve(sk, obj_name, sub, defining=False, intersection=False):
    """Project an edge into the sketch: reference by default (NX), defining on
    request. Returns the external GeoId (-3, -4, …)."""
    doc = sk.Document
    doc.openTransaction("Project Curve")
    try:
        before = len(sk.ExternalGeometry)
        sk.addExternal(obj_name, sub, bool(defining), bool(intersection))
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    doc.recompute()
    sk.solve()
    if len(sk.ExternalGeometry) != before + 1:
        raise ValueError(f"the host did not project {sub} of {obj_name} "
                         "(it may already be projected)")
    return -3 - before


def external_defining_map(sk):
    """{external index: defining?} read from the sketch Shape.

    The host exposes no defining flag (ExternalTypes stayed [0] for both on
    1.1.4), but defining external geometry joins the profile Shape and
    reference geometry does not, so each projected curve is matched against
    the Shape's edges (type and end/centre points, in global coordinates).
    A defining curve identical to an own curve can read as defining when it is
    reference; conversion then keeps it defining, which is the safe direction
    only for that duplicate case and is named in the docs."""
    out = {}
    shape = sk.Shape
    edges = [] if shape is None or shape.isNull() else shape.Edges
    placement = sk.getGlobalPlacement()
    for i in range(len(sk.ExternalGeometry)):
        geo = sk.ExternalGeo[i + 2] if i + 2 < len(sk.ExternalGeo) else None
        out[i] = False
        if geo is None:
            continue
        points = []
        for attr in ("StartPoint", "EndPoint", "Center"):
            point = getattr(geo, attr, None)
            if point is not None:
                points.append(placement.multVec(point))
        for edge in edges:
            curve = edge.Curve
            if curve.TypeId.replace("Part::Geom", "") not in geo.TypeId:
                continue
            ends = [v.Point for v in edge.Vertexes]
            centre = getattr(curve, "Center", None)
            candidates = ends + ([centre] if centre is not None else [])
            if points and all(any((p - q).Length < 1e-6 for q in candidates)
                              for p in points):
                out[i] = True
                break
    return out


def convert_projected(sk, ext_index, defining):
    """Reference <-> defining for a projected curve, by re-projecting in place.

    Refuses while constraints reference any projected curve: the host deletes
    those constraints with the external link (measured on 1.1.4), and losing
    relations silently is worse than refusing."""
    links = list(sk.ExternalGeometry)
    if not 0 <= ext_index < len(links):
        raise ValueError("no such projected curve")
    if any(c.First < -2 or c.Second < -2 or c.Third < -2 for c in sk.Constraints):
        raise ValueError("relations reference projected geometry; converting it "
                         "would delete them on this host, so it is refused — "
                         "delete those relations first")
    was_defining = external_defining_map(sk)
    doc = sk.Document
    doc.openTransaction("Project Curve: " + ("Defining" if defining else "Reference"))
    try:
        for i in reversed(range(len(links))):
            sk.delExternal(i)
        for i, (obj, subs) in enumerate(links):
            for sub in subs:
                keep = bool(defining) if i == ext_index else was_defining.get(i, False)
                sk.addExternal(obj.Name, sub, keep)
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    doc.recompute()
    sk.solve()


def region_boundary_copy(sk, external_geo):
    """A defining copy of a projected curve, held on it by relations, so it can
    bound a region the Extrude section picker takes (trim the crossing curve
    to it). Returns the new GeoId. The copy follows the projection through its
    relations; if the source edge is renamed by a modelling change (toponaming)
    the projection itself is what breaks first, as on the host generally."""
    ext = sk.ExternalGeo[-external_geo - 1]
    doc = sk.Document
    doc.openTransaction("Region Boundary")
    try:
        geo = sk.addGeometry(ext.copy(), False)
        # the copy of external geometry carries its construction facade on
        # 1.1.4 (measured): force defining so it joins the profile Shape
        sk.setConstruction(geo, False)
        if ext.TypeId in ("Part::GeomLineSegment", "Part::GeomArcOfCircle",
                          "Part::GeomArcOfEllipse"):
            sk.addConstraint(Sketcher.Constraint("Coincident", geo, 1, external_geo, 1))
            sk.addConstraint(Sketcher.Constraint("Coincident", geo, 2, external_geo, 2))
        elif ext.TypeId == "Part::GeomCircle":
            sk.addConstraint(Sketcher.Constraint("Coincident", geo, 3, external_geo, 3))
            sk.addConstraint(Sketcher.Constraint("Equal", geo, external_geo))
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    doc.recompute()
    sk.solve()
    return geo


# ------------------------------------------------------------------ Pattern Curve
def pattern_curve(sk, geo_ids, transforms):
    """Copy curves at each transform [(dx, dy, angle_deg, centre)]; one undo step.

    Copies keep the original's construction/reference flag and get an Equal
    relation to the original where that is not redundant (lines, circles,
    arcs), so a later size edit follows. Position is not constrained: NX's
    pattern relations for copies have no host equivalent, and inventing
    distance/angle dimensions would over-constrain edited sketches."""
    if not geo_ids:
        raise ValueError("select the curves to pattern first")
    if not transforms:
        raise ValueError("the pattern layout makes no copies")
    doc = sk.Document
    made = []
    doc.openTransaction("Pattern Curve")
    try:
        for dx, dy, angle, centre in transforms:
            for geo_id in geo_ids:
                copy = sk.Geometry[geo_id].copy()
                if angle:
                    # geometry rotate() takes a Placement about the origin
                    # (measured on 1.1.4), so move the centre there and back
                    copy.translate(App.Vector(-centre[0], -centre[1], 0))
                    copy.rotate(App.Placement(
                        App.Vector(0, 0, 0),
                        App.Rotation(App.Vector(0, 0, 1), float(angle))))
                    copy.translate(App.Vector(centre[0], centre[1], 0))
                if dx or dy:
                    copy.translate(App.Vector(float(dx), float(dy), 0))
                new = sk.addGeometry(copy, bool(sk.getConstruction(geo_id)))
                made.append(new)
                if copy.TypeId in ("Part::GeomLineSegment", "Part::GeomCircle",
                                   "Part::GeomArcOfCircle"):
                    k = sk.addConstraint(Sketcher.Constraint("Equal", geo_id, new))
                    sk.solve()
                    if sk.RedundantConstraints or sk.ConflictingConstraints:
                        sk.delConstraint(k)
                        sk.solve()
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    doc.recompute()
    sk.solve()
    return made
