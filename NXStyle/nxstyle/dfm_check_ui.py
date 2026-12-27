# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX CNC and moulding manufacturability check: wall thickness all over the body, holes against drills, corners
against cutters, the internal corners no cutter reaches, and how much of the stock is cut away."""

from __future__ import annotations

import math

import FreeCAD as App

from . import dfm_check_core as core
from . import face_finder_core as ff_core
from . import geomcheck
from .body_dialog import BodyDialog, Command
from .qt import QtWidgets

THIN, WARN, GOOD, NONE = (0.88, 0.15, 0.15), (0.95, 0.72, 0.15), (0.20, 0.72, 0.42), (0.70, 0.74, 0.78)


def _normal(face, point):
    """Out of the material: a face of a solid is oriented that way."""
    n = face.normalAt(*face.Surface.parameter(point))
    return n.normalize() if n.Length > 1e-12 else None


def _reached(mesh, point, ways):
    """Whether a cutter can come in to a point along one of these directions."""
    import numpy as np
    ways = [w for w in ways if w is not None and w.Length > 1e-9]
    if not ways:
        return False
    far = mesh.rays([tuple(point)] * len(ways), [tuple(App.Vector(w).normalize()) for w in ways])
    return bool(np.isinf(far).any())


def internal_corners(shape, mesh):
    """The sharp internal edges that cannot be milled: an end mill leaves one sharp only where it can stand on one of
    the two faces, so a pocket's floor edge is made and the upright edge between its walls is not."""
    from .body_mesh import edge_faces
    out = []
    faces = shape.Faces
    for i, own in edge_faces(shape).items():
        if len(own) != 2:
            continue
        edge = shape.Edges[i]
        if edge.Length < 1e-4:
            continue
        a, b = edge.ParameterRange
        p = edge.valueAt((a + b) / 2)
        try:
            n1, n2 = (_normal(faces[k], p) for k in own)
        except Exception:
            continue
        if n1 is None or n2 is None or n1.dot(n2) > 0.94:       # within 20 degrees of smooth
            continue
        step = max(min(edge.Length, mesh.size) * 1e-3, 1e-4)
        if not shape.isInside(p + (n1 - n2) * step, 1e-7, False):
            continue                                            # the material is on the inside of the edge
        if not _reached(mesh, p + (n1 + n2) * step, (n1, n2)):
            out.append(f"Edge{i + 1}")
    return out


def analyze_shape_dfm(shape, min_wall_mm: float = 1.0, max_hole_ld: float = 5.0, max_flute_ld: float = 4.0) -> dict:
    """Run the full audit. Everything in it is measured on the body: walls at thousands of places, and what a cutter
    can reach by looking along its axis."""
    if shape is None or shape.isNull() or not shape.Solids:
        raise ValueError("DFM Analyzer requires a valid solid")
    from .body_mesh import Mesh, Walls

    mesh = Mesh(shape)
    walls = Walls(mesh, 9000)
    bb = geomcheck.exact_box(shape)
    btf = core.buy_to_fly_metrics(float(shape.Volume), bb.XLength, bb.YLength, bb.ZLength)
    findings = []                                            # (what, measured, sentence, place)
    if btf["severity"] != "ok":
        findings.append(("Stock", btf["buy_to_fly_ratio"],
                         f"{btf['material_removal_pct']:.0f}% of the block is cut away; consider near-net stock", None))
    holes, corners = [], []
    for name, face, desc in ((f"Face{i}", f, d) for i, (f, d) in
                             enumerate(zip(shape.Faces, ff_core.extract_face_descriptors_occt(shape)), 1)):
        if desc.surface_type != "Cylinder" or not desc.is_concave or desc.radius is None:
            continue
        axis, centre = App.Vector(*desc.axis), App.Vector(*desc.origin)
        along = [(v.Point - centre).dot(axis) for v in face.Vertexes]
        depth = max(along) - min(along) if len(along) >= 2 else 0.0
        if desc.is_full_cylinder:
            hole = core.audit_hole_dfm(name, 2.0 * desc.radius, depth, max_ld_warn=max_hole_ld)
            holes.append(hole)
            findings += [("Hole", hole["ld_ratio"] if "Deep" in f else hole["diameter_mm"], f, name) for f in hole["flags"]]
            continue
        u0, u1, v0, v1 = face.ParameterRange
        middle = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
        start = middle + (_normal(face, middle) or App.Vector()) * mesh.size * 1e-3
        floor = [_normal(face, face.valueAt(u, (v0 + v1) / 2)) for u in (u0, u1)]
        if _reached(mesh, start, floor):
            continue                                          # a fillet round a floor: a ball or bull nose makes it
        corner = core.audit_pocket_corner_dfm(name, desc.radius, depth, max_flute_ld=max_flute_ld)
        corners.append(corner)
        flags = list(corner["flags"])
        if not _reached(mesh, start, (axis, axis * -1)):
            flags.append("Closed at both ends: no cutter reaches along it")
        corner["flags"] = flags
        findings += [("Corner", corner["radius_mm"], f, name) for f in flags]

    least = walls.thinnest(len(shape.Faces))
    wt = core.audit_wall_thickness_dfm([(f"Face{i}", float(t)) for i, t in enumerate(least, 1)], min_wall_mm=min_wall_mm)
    findings += [("Thin wall", t["thickness_mm"], f"under {min_wall_mm:g} mm", t["face"]) for t in wt["thin_faces"]]
    sharp = internal_corners(shape, mesh)
    findings += [("Sharp corner", 0.0, "no cutter leaves this sharp: add a fillet, or plan for EDM or broaching", e)
                 for e in sharp]
    return {
        "buy_to_fly": btf, "holes": holes, "corners": corners, "wall_thickness": wt,
        "sharp_internal_edges": len(sharp), "sharp_edges": sharp, "findings": findings,
        "all_flags": [f"{what}{' ' + place if place else ''}: {text}" for what, _v, text, place in findings],
        "walls": walls,
    }


class DFMCheckDialog(BodyDialog):
    NAME, TITLE = "NXDFMCheckDialog", "Manufacturability Check"
    HEAD = ("Finding", "Measured", "Detail", "Place")

    def settings(self, form):
        self.show_as = QtWidgets.QComboBox(self)
        self.show_as.addItem("Findings", "findings")
        self.show_as.addItem("Wall thickness", "walls")
        self.show_as.currentIndexChanged.connect(self._repaint)
        form.addRow("Colour by", self.show_as)
        self.numbers = {}
        for key, text, low, high, value, suffix in (
                ("wall", "Least wall", 0.05, 100.0, 1.0, " mm"),
                ("hole", "Deepest hole, in diameters", 1.0, 40.0, 5.0, ""),
                ("reach", "Longest cutter reach, in diameters", 1.0, 20.0, 4.0, "")):
            w = QtWidgets.QDoubleSpinBox(self)
            w.setRange(low, high)
            w.setValue(value)
            w.setSuffix(suffix)
            w.valueChanged.connect(self.later)
            form.addRow(text, w)
            self.numbers[key] = w

    def _repaint(self, *_):
        if self.result is not None and self.drawing() is not None:
            self.paint(self.target, self.result)

    def analyse(self, target):
        n = self.numbers
        return analyze_shape_dfm(target.shape, n["wall"].value(), n["hole"].value(), n["reach"].value())

    def rows(self, r):
        return [((what, float(value), text, place or "whole body"), place) for what, value, text, place in r["findings"]]

    def summary(self, r):
        b, w = r["buy_to_fly"], r["wall_thickness"]
        wall = "no two faces opposite each other" if w["measured_min_mm"] is None else f"thinnest wall {w['measured_min_mm']:g} mm"
        return (f"{len(r['findings']) or 'No'} findings: {wall}, {len(r['holes'])} holes, {len(r['corners'])} pocket corners, "
                f"{r['sharp_internal_edges']} corners no cutter reaches. The stock is {b['buy_to_fly_ratio']:g} times the part.")

    def paint(self, target, r):
        from . import view_overlay
        import numpy as np
        walls = r["walls"]
        least = self.numbers["wall"].value()
        t = np.where(np.isfinite(walls.thickness), walls.thickness, 1e9)
        if self.show_as.currentData() == "walls":
            stops = [(least * 0.98, THIN), (least, WARN), (least * 2, GOOD), (least * 10, (0.20, 0.45, 0.85))]
            colours = view_overlay.ramp(np.log(np.maximum(t, 1e-6)), [(math.log(a), c) for a, c in stops])
            self.legend.show_stops([(f"< {least:g} mm", THIN), (f"{least:g}", WARN), (f"{2 * least:g}", GOOD),
                                    (f"> {10 * least:g} mm", stops[3][1])])
        else:
            colours = np.tile(np.array(NONE), (len(t), 1))
            flagged = [int(p[4:]) - 1 for _w, _v, _t, p in r["findings"] if p and p.startswith("Face") and _w != "Thin wall"]
            colours[np.isin(walls.face, flagged)] = WARN
            colours[t < least] = THIN
            self.legend.show_stops([("nothing found", NONE), ("hole or corner", WARN), ("thin wall", THIN)], blended=False)
        self.overlay.faces(walls.points, walls.triangles, colours, each="triangle")
        self.overlay.lines([[v for v in target.element(e).discretize(24)] for e in r["sharp_edges"]], THIN, 5)

    def read(self, target, element, point):
        if not element.startswith("Face") or point is None or self.result is None:
            return ""
        import numpy as np
        walls = self.result["walls"]
        own = np.flatnonzero(walls.face == int(element[4:]) - 1)
        if not len(own):
            return ""
        near = own[((walls.centre[own] - np.array(tuple(point))) ** 2).sum(axis=1).argmin()]
        t = float(walls.thickness[near])
        return f"{element}: {t:.3f} mm thick here." if math.isfinite(t) else f"{element}: nothing opposite it here."

    def report(self):
        return core.format_dfm_markdown({**self.result, "target": self.target.label})


COMMANDS = {
    "NXStyle_DFMCheck": Command(
        DFMCheckDialog, "CNC / Molding DFM Check",
        "Measure wall thickness all over a body, holes against drills, pocket corners against cutters, internal corners no cutter reaches, and the stock cut away"),
}
