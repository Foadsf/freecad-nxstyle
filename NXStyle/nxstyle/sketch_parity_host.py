# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Sketcher parity over a real sketch (tranche 5): no Gui, so freecadcmd
exercises it (tests/fc_sketcher.py).

Host semantics measured on FreeCAD 1.1: geometry scales in place per curve
(Part geometry .scale about a centre, assigned back to Sketch.Geometry, the
constraints ride along); a dimension's datum, driving flag, name and expression
binding are the host's (setDatum / setDriving / renameConstraint /
setExpression('Constraints[i]')); addExternal(obj, sub, defining) makes a
projected curve defining (in the profile Shape) or reference (ExternalGeo
only), and toggleConstruction on its GeoId switches that in place, keeping
relations. ExternalGeometry groups the sub-names by source object, so curves are
counted on ExternalGeo (its first two entries are the axes).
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


def constraint_key(sk, index):
    """What tells a dimension apart from the others: the host's constraints have no id, and their indices
    move when an earlier one is deleted. A reference dimension's value follows the geometry, so it is left out."""
    c = sk.Constraints[index]
    value = round(float(c.Value), 9) if core.is_dimension(c.Type) and sk.getDriving(index) else None
    return (c.Type, c.First, c.FirstPos, c.Second, c.SecondPos, c.Third, c.ThirdPos, c.Name, value)


def find_constraint(sk, index, key):
    """Where the constraint with this key is now (index first), or None when it is gone or changed, or when
    it cannot be told from another."""
    count = len(sk.Constraints)
    if index < count and constraint_key(sk, index) == key:
        return index
    found = [i for i in range(count) if constraint_key(sk, i) == key]
    return found[0] if len(found) == 1 else None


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


def _bindings(sk, index):
    """[(path, expression)] bound to a constraint, by index or by name."""
    name = sk.Constraints[index].Name
    paths = {f"Constraints[{index}]", f".Constraints[{index}]",
             f"Constraints.{name}", f".Constraints.{name}"}
    return [(path, expr) for path, expr in getattr(sk, "ExpressionEngine", []) or []
            if path in paths]


def _geos(constraint):
    return [g for g in (constraint.First, constraint.Second, constraint.Third)
            if g != GEO_UNDEF]


def _dimension_head(c, target_type):
    """The constraint spec, without its value, for target_type on c's geometry."""
    geos = _geos(c)
    if target_type in ("Radius", "Diameter") or len(geos) == 1:
        return (target_type, geos[0])
    if int(c.FirstPos) and int(c.SecondPos):
        return (target_type, c.First, int(c.FirstPos), c.Second, int(c.SecondPos))
    if int(c.FirstPos):
        return (target_type, c.First, int(c.FirstPos), geos[1])
    return (target_type, geos[0], geos[1])


def method_values(sk, index):
    """{method: dialog value} for the methods this dimension's geometry can take."""
    c = sk.Constraints[index]
    out = {}
    for method, _label in core.METHODS.get(c.Type, ()):
        target = core.METHOD_TYPE[method]
        if target == c.Type:
            value = float(c.Value)
        else:
            head = _dimension_head(c, target)
            if target not in ("Radius", "Diameter"):
                if len(_geos(c)) == 1 and int(c.FirstPos):
                    continue                # one point's offset from the origin
                if len(head) == 4 and target != "Distance":
                    continue                # point to line has no X or Y form
            try:
                value = measured_value(sk, head)
            except Exception:
                continue
        out[method] = math.degrees(value) if c.Type == "Angle" else value
    return out


def dimension_values(sk, index):
    """The dimension dialog's starting values for a constraint."""
    c = sk.Constraints[index]
    bound = _bindings(sk, index)
    expression = bound[-1][1] if bound else ""
    tol = tolerances(sk).get(c.Name, {}) if c.Name else {}
    value = float(c.Value)
    if c.Type == "Angle":
        value = math.degrees(value)
    return {"type": c.Type, "method": core.method_of(c.Type), "value": value,
            "driving": bool(sk.getDriving(index)), "name": c.Name or "",
            "expression": expression, "tolerance_type": tol.get("type", "none"),
            "method_values": method_values(sk, index),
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
        if not expression:
            for path, _bound in _bindings(sk, index):
                sk.setExpression(path, None)     # cleared in the dialog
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

    The new dimension starts at the measured size, so converting does not move
    anything by itself (the dialog's value then applies). The new constraint
    takes the old one's place in the list order only approximately (host
    appends): the index returned is the one to edit."""
    c = sk.Constraints[index]
    head = _dimension_head(c, target_type)
    value = float(c.Value)
    if c.Type == "Radius" and target_type == "Diameter":
        value *= 2
    elif c.Type == "Diameter" and target_type == "Radius":
        value /= 2
    else:
        try:
            value = measured_value(sk, head)
        except Exception:
            pass
    driving, name = bool(sk.getDriving(index)), c.Name
    sk.delConstraint(index)
    new = sk.addConstraint(Sketcher.Constraint(*head, value))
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


def _counterclockwise(sk, spec):
    """An angle between two lines is measured from the first to the second, counterclockwise: taken in the
    other order, the host turns the geometry to suit the (unsigned) measured value."""
    if spec[0] != "Angle" or len(spec) != 3:
        return spec
    a, b = (sk.Geometry[geo].EndPoint - sk.Geometry[geo].StartPoint for geo in spec[1:])
    return spec if a.x * b.y - a.y * b.x >= 0 else (spec[0], spec[2], spec[1])


def create_dimension(sk, spec, values=None, scale_first=True):
    """Rapid Dimension: add the dimension at its measured value, then apply the
    dialog values (scale-to-first included) — one undo step in total."""
    values = dict(values or {})
    spec = _counterclockwise(sk, spec)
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
def external_links(sk):
    """[(object name, sub)] of the projected curves. ExternalGeometry holds one entry per source object, whatever
    the number of its curves, so neither its length nor its tail tells which curve was added."""
    return [(obj.Name, sub) for obj, subs in sk.ExternalGeometry for sub in subs]


def external_count(sk):
    """How many external curves the sketch holds (ExternalGeo starts with the axes)."""
    return max(0, len(sk.ExternalGeo) - 2)


def _in_one_step(sk, name, make):
    """make() as one undo step, or none of it."""
    doc = sk.Document
    doc.openTransaction(name)
    try:
        made = make()
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        doc.recompute()
        sk.solve()
        raise
    doc.recompute()
    sk.solve()
    return made


def _project(sk, obj_name, sub, defining, intersection):
    before = external_count(sk)
    sk.addExternal(obj_name, sub, bool(defining), bool(intersection))
    sk.Document.recompute()
    sk.solve()
    if external_count(sk) <= before:
        raise ValueError(f"the host did not project {sub} of {obj_name} "
                         "(it may already be projected)")
    return -3 - before


def project_curve(sk, obj_name, sub, defining=False, intersection=False):
    """Project an edge into the sketch: reference by default (NX), defining on
    request. Returns the external GeoId (-3, -4, …)."""
    return _in_one_step(sk, "Project Curve",
                        lambda: _project(sk, obj_name, sub, defining, intersection))


def project_curves(sk, picks, defining=False, intersection=False, region_copy=False):
    """Project [(object name, sub)] as one step: one that fails leaves none. Returns their GeoIds."""
    def make():
        made = []
        for obj_name, sub in picks:
            made.append(_project(sk, obj_name, sub, defining, intersection))
            if region_copy:
                _region_copy(sk, made[-1])
        return made
    return _in_one_step(sk, "Project Curve", make)


def finish_picked(sk, first, defining=False, intersection=False, region_copy=False):
    """What the host's pick tool projected from external index `first` on, given the dialog's options, as one step:
    the type is set in place; an intersection or a region copy needs the curve made anew. Returns the GeoIds."""
    def make():
        last = external_count(sk)
        if not (intersection or region_copy):
            now = external_defining_map(sk)
            for i in range(first, last):
                if now[i] != bool(defining):
                    sk.toggleConstruction(-3 - i)
            return [-3 - i for i in range(first, last)]
        links = drop_external(sk, first)
        made = []
        for obj_name, sub in links:
            made.append(_project(sk, obj_name, sub, defining, intersection))
            if region_copy:
                _region_copy(sk, made[-1])
        return made
    return _in_one_step(sk, "Project Curve", make)


def drop_external(sk, first):
    """Take the projected curves from external index `first` on out again; returns their links."""
    before = external_links(sk)
    for i in range(external_count(sk) - 1, first - 1, -1):
        sk.delExternal(i)
    left = external_links(sk)
    return [link for link in before if link not in left]


def cancel_picked(sk, first):
    """Cancel in Project Curve: the curves its pick tool added are gone, as one step."""
    if external_count(sk) > first:
        _in_one_step(sk, "Cancel Project Curve", lambda: drop_external(sk, first))


def external_defining_map(sk):
    """{external index: defining?}, from the host's flag on each external curve."""
    return {i: bool(Sketcher.ExternalGeometryFacade(sk.ExternalGeo[i + 2]).testFlag("Defining"))
            for i in range(external_count(sk))}


def set_defining(sk, ext_index, defining):
    """Make one projected curve defining or reference, in place, as one undo step."""
    was = external_defining_map(sk).get(ext_index)
    if was is None:
        raise ValueError("no such projected curve")
    if was == bool(defining):
        return
    doc = sk.Document
    doc.openTransaction("Project Curve: " + ("Defining" if defining else "Reference"))
    try:
        sk.toggleConstruction(-3 - ext_index)
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    doc.recompute()
    sk.solve()


def convert_projected(sk, ext_index, defining):
    """Reference <-> defining for a projected curve.

    Refuses while relations reference any projected curve."""
    if not 0 <= ext_index < external_count(sk):
        raise ValueError("no such projected curve")
    if any(geo < -2 for c in sk.Constraints for geo in _geos(c)):
        raise ValueError("relations reference projected geometry; delete them "
                         "first, then convert")
    set_defining(sk, ext_index, defining)


def region_boundary_copy(sk, external_geo):
    """A defining copy of a projected curve, held on it by relations, so it can
    bound a region the Extrude section picker takes (trim the crossing curve
    to it). Returns the new GeoId. The copy follows the projection through its
    relations; if the source edge is renamed by a modelling change (toponaming)
    the projection itself is what breaks first, as on the host generally."""
    return _in_one_step(sk, "Region Boundary", lambda: _region_copy(sk, external_geo))


def _region_copy(sk, external_geo):
    ext = sk.ExternalGeo[-external_geo - 1]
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
