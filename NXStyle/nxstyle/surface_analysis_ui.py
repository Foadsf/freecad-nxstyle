# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Face Analysis: draft with real undercuts, curvature, reflection stripes and curvature combs, over the whole
of every face and not at one point of it."""

from __future__ import annotations

import math

import FreeCAD as App

from . import surface_analysis_core as core
from .body_dialog import BodyDialog, Command
from .qt import QtWidgets

DRAFT_COLOURS = {"ok": (0.20, 0.72, 0.42), "away": (0.25, 0.50, 0.90), "insufficient": (0.95, 0.72, 0.15),
                 "undercut": (0.88, 0.15, 0.15)}
DRAFT_WORDS = {"ok": "drafted", "away": "drafted, other half", "insufficient": "too steep", "undercut": "undercut"}
SPREAD = ((0.15, 0.35, 0.90), (0.20, 0.75, 0.75), (0.30, 0.75, 0.35), (0.95, 0.80, 0.20), (0.85, 0.15, 0.15))
FLAT = (0.62, 0.72, 0.82)


def _outward_normal(shape, face, u: float, v: float):
    n = face.normalAt(u, v)
    if n.Length < 1e-12:
        return None
    n.normalize()
    pt = face.valueAt(u, v)
    diag = max(shape.BoundBox.DiagonalLength, 1.0)
    eps = max(min(diag * 1e-4, 0.05), 1e-4)
    try:
        if shape.isInside(pt + n * eps, 1e-6, False):
            n = n * -1.0
    except Exception:
        pass
    return n


def analyze_draft(shape, pull_dir=(0.0, 0.0, 1.0), min_draft_deg: float = 2.0) -> dict:
    """The draft of every face against the pull direction, and what is trapped: a place is an undercut when the
    mould half that forms it cannot be drawn off, because the part itself is in the way."""
    import numpy as np
    from .body_mesh import Mesh, everywhere
    p = core.normalize(pull_dir)
    mesh = Mesh(shape)
    angles = mesh.draft(p)
    points, triangles, face, normals, centres = mesh.fine()
    angle = np.degrees(np.arcsin(np.clip(normals @ np.array(p), -1, 1)))
    limit = max(float(min_draft_deg), 0.0)
    side = np.where(angle >= 0, 1.0, -1.0)
    out = np.outer(side, p)
    start = centres + normals * mesh.size * 1e-3           # clear of the surface
    wall = np.abs(angle) <= 0.05                           # along the pull: either half may form it
    twice = np.linalg.norm(np.cross(points[triangles[:, 1]] - points[triangles[:, 0]],
                                    points[triangles[:, 2]] - points[triangles[:, 0]]), axis=1)

    def blocked(which):
        met = np.isfinite(mesh.rays(start[which] + out[which] * mesh.size * 1e-4, out[which]))
        both = np.flatnonzero(met & wall[which])
        if len(both) and shape.Solids:
            met[both] = np.isfinite(mesh.rays(start[which[both]], -out[which[both]]))
        return met

    trapped = everywhere(centres, face, 9000, blocked)
    kinds = np.where(trapped, "undercut",
                     np.where(np.abs(angle) < limit, "insufficient", np.where(angle > 0, "ok", "away")))
    rows, counts = [], dict.fromkeys(DRAFT_COLOURS, 0)
    for i, (f, span) in enumerate(zip(shape.Faces, mesh.by_face(angles))):
        own = face == i
        total = twice[own].sum() or 1.0
        shares = {k: float(twice[own & (kinds == k)].sum() / total) for k in DRAFT_COLOURS}
        status = next((k for k in ("undercut", "insufficient") if shares[k] > 0.002),
                      "ok" if shares["ok"] >= shares["away"] else "away")
        low, high = span or (0.0, 0.0)
        counts[status] += 1
        rows.append({"face": f"Face{i + 1}", "angle_deg": low if abs(low) < abs(high) else high, "low_deg": low,
                     "high_deg": high, "status": status, "share": shares[status], "area_mm2": float(f.Area)})
    return {
        "mode": "draft", "pull_dir": p, "min_draft_deg": limit,
        "min_angle_deg": min((r["low_deg"] for r in rows), default=0.0),
        "max_angle_deg": max((r["high_deg"] for r in rows), default=0.0),
        "counts": counts, "rows": rows,
        "drawing": (points, triangles, np.array([DRAFT_COLOURS[k] for k in kinds])),
    }


def analyze_curvature(shape, min_radius_mm: float = 1.0) -> dict:
    """The curvature over every face: where it is tightest, and whether the surface bulges or is hollow there."""
    import numpy as np
    from .body_mesh import Mesh
    mesh = Mesh(shape)
    k = mesh.curvature()
    strongest = np.where(np.abs(k[:, 0]) >= np.abs(k[:, 1]), k[:, 0], k[:, 1])
    gauss, mean = k[:, 0] * k[:, 1], k.mean(axis=1)
    rows, counts = [], {"planar": 0, "smooth": 0, "moderate": 0, "tight": 0}
    for i, f in enumerate(shape.Faces):
        own = mesh.vertex_face == i
        at = strongest[own]
        peak = float(at[np.abs(at).argmax()]) if len(at) else 0.0
        status, radius, _rgb = core.classify_curvature(peak, min_radius_mm)
        counts[status] += 1
        rows.append({"face": f"Face{i + 1}", "surface": type(f.Surface).__name__, "max_curvature": abs(peak),
                     "min_radius_mm": radius, "hollow": peak < 0,
                     "gaussian": (float(gauss[own].min()), float(gauss[own].max())) if len(at) else (0.0, 0.0),
                     "mean": (float(mean[own].min()), float(mean[own].max())) if len(at) else (0.0, 0.0),
                     "status": status})
    finite = [r["min_radius_mm"] for r in rows if math.isfinite(r["min_radius_mm"])]
    hollow = [r["min_radius_mm"] for r in rows if r["hollow"] and math.isfinite(r["min_radius_mm"])]
    return {
        "mode": "curvature", "min_radius_threshold_mm": float(min_radius_mm),
        "global_min_radius_mm": min(finite) if finite else float("inf"),
        "min_hollow_radius_mm": min(hollow) if hollow else float("inf"),
        "counts": counts, "rows": rows, "mesh": mesh,
        "values": {"radius": np.abs(strongest), "gaussian": gauss, "mean": mean},
    }


def analyze_edge_curvature_comb(edges, samples: int = 24, scale: float = 10.0) -> dict:
    """Sample OCCT edges and return 3D curvature comb needles, envelope, and min radius."""
    edge_reports = []
    for idx, edge in enumerate(edges, start=1):
        u0, u1 = edge.ParameterRange
        pts_for_edge = []
        for i in range(max(2, int(samples))):
            u = u0 + (u1 - u0) * i / max(1, int(samples) - 1)
            pt = edge.valueAt(u)
            try:
                k = float(edge.curvatureAt(u))
            except Exception:
                k = 0.0
            try:
                n = edge.normalAt(u)
                nv = (float(n.x), float(n.y), float(n.z))
            except Exception:
                nv = (0.0, 0.0, 1.0)
            pts_for_edge.append(((float(pt.x), float(pt.y), float(pt.z)), nv, k))
        comb = core.curvature_comb_points(pts_for_edge, scale=scale, max_needle=float("inf"))
        edge_reports.append({"edge": f"Edge{idx}", **comb})
    max_k = max((r["max_curvature"] for r in edge_reports), default=0.0)
    return {
        "mode": "comb",
        "edges": edge_reports,
        "global_max_curvature": max_k,
        "global_min_radius_mm": (1.0 / max_k) if max_k > 1e-12 else float("inf"),
        "total_inflections": sum(r["inflections"] for r in edge_reports),
    }


def _curve(edge):
    """The kind of curve; "" for an edge shrunk to a point, as at the pole of a sphere."""
    try:
        return type(edge.Curve).__name__
    except Exception:
        return ""


def comb_of(shape, samples=48, height=0.15):
    """A comb on every curved edge, its longest needle a part of the body's size, all to one scale."""
    curved = [(i, e) for i, e in enumerate(shape.Edges, 1) if _curve(e) not in ("", "Line") and e.Length > 1e-6]
    if not curved:
        raise ValueError("Every edge of this body is straight: there is no curvature to show.")
    edges = [e for _i, e in curved]
    peak = analyze_edge_curvature_comb(edges, samples, 1.0)["global_max_curvature"]
    result = analyze_edge_curvature_comb(edges, samples, shape.BoundBox.DiagonalLength * height / max(peak, 1e-12))
    for (i, e), r in zip(curved, result["edges"]):
        r["edge"], r["curve"] = f"Edge{i}", _curve(e)
    return result


def _length(value):
    return "\N{INFINITY}" if not math.isfinite(value) else f"{value:.3f} mm"


class FaceAnalysisDialog(BodyDialog):
    NAME, TITLE, SOLIDS = "NXFaceAnalysisDialog", "Face Analysis", False
    HEAD = ("Place", "Lowest", "Highest", "Result", "Area or type")
    HEADS = {"draft": ("Face", "Lowest (\N{DEGREE SIGN})", "Highest (\N{DEGREE SIGN})", "Draft", "Area (mm\u00b2)"),
             "curvature": ("Face", "Tightest radius (mm)", "Side", "Verdict", "Surface"),
             "comb": ("Edge", "Tightest radius (mm)", "Inflections", "", "Curve"),
             "zebra": ("", "", "", "", "")}

    def settings(self, form):
        self.form_rows = {}
        self.mode = QtWidgets.QComboBox(self)
        self.mode.setObjectName("nxFaceAnalysisMode")
        for key, label in core.MODES:
            self.mode.addItem(label, key)
        form.addRow("Show", self.mode)
        self.pull = QtWidgets.QComboBox(self)
        for text, way in (("+Z", (0, 0, 1)), ("-Z", (0, 0, -1)), ("+X", (1, 0, 0)), ("-X", (-1, 0, 0)),
                          ("+Y", (0, 1, 0)), ("-Y", (0, -1, 0)), ("Along the face picked", None)):
            self.pull.addItem(text, way)
        self.pull.setToolTip("Which way the mould opens. For the last choice, click a flat or round face: its normal or axis is used.")
        self.face_way = None
        self._row("draft", "Pull direction", self.pull)
        self.angle = self._number(0.0, 45.0, 2.0, " \N{DEGREE SIGN}", 0.5)
        self._row("draft", "Least draft", self.angle)
        self.quantity = QtWidgets.QComboBox(self)
        for key, text in (("radius", "Tightest radius"), ("gaussian", "Gaussian curvature"), ("mean", "Mean curvature")):
            self.quantity.addItem(text, key)
        self._row("curvature", "Colour by", self.quantity)
        self.radius = self._number(0.01, 10000.0, 1.0, " mm", 0.5)
        self._row("curvature", "Least radius", self.radius)
        self.stripes = QtWidgets.QSpinBox(self)
        self.stripes.setRange(4, 64)
        self.stripes.setValue(16)
        self._row("zebra", "Stripes", self.stripes)
        self.turn = self._number(0.0, 180.0, 0.0, " \N{DEGREE SIGN}", 15.0)
        self._row("zebra", "Direction", self.turn)
        self.height = self._number(1.0, 100.0, 15.0, " % of the body", 5.0)
        self._row("comb", "Longest needle", self.height)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        for w in (self.pull, self.quantity):
            w.currentIndexChanged.connect(self.later)
        for w in (self.angle, self.radius, self.stripes, self.turn, self.height):
            w.valueChanged.connect(self.later)
        self._show_rows()

    def _number(self, low, high, value, suffix, step):
        w = QtWidgets.QDoubleSpinBox(self)
        w.setRange(low, high)
        w.setValue(value)
        w.setSuffix(suffix)
        w.setSingleStep(step)
        return w

    def _row(self, mode, text, widget):
        label = QtWidgets.QLabel(text, self)
        label.setBuddy(widget)
        self.form.addRow(label, widget)
        self.form_rows.setdefault(mode, []).append((label, widget))

    def _show_rows(self):
        now = self.mode.currentData()
        for mode, rows in self.form_rows.items():
            for pair in rows:
                for w in pair:
                    w.setVisible(mode == now)

    def _mode_changed(self):
        self._show_rows()
        self.run()

    def analyse(self, target):
        mode = self.mode.currentData()
        self.show_table(mode != "zebra")
        self.table.setHorizontalHeaderLabels(list(self.HEADS[mode]))
        if mode == "draft":
            way = self.pull.currentData() or self.face_way
            if way is None:
                raise ValueError("Click the face that faces the way the mould opens.")
            return analyze_draft(target.shape, way, self.angle.value())
        if mode == "curvature":
            return analyze_curvature(target.shape, self.radius.value())
        if mode == "comb":
            return comb_of(target.shape, height=self.height.value() / 100)
        from .body_mesh import Mesh
        return {"mode": "zebra", "mesh": Mesh(target.shape)}

    def rows(self, r):
        if r["mode"] == "draft":
            return [((x["face"], x["low_deg"], x["high_deg"], DRAFT_WORDS[x["status"]]
                      + ("" if x["share"] > 0.995 else f" ({x['share']:.0%} of it)"), x["area_mm2"]), x["face"])
                    for x in sorted(r["rows"], key=lambda x: -list(DRAFT_WORDS).index(x["status"]))]
        if r["mode"] == "curvature":
            return [((x["face"], x["min_radius_mm"], "" if x["status"] == "planar" else "hollow" if x["hollow"] else "bulging",
                      {"tight": "tighter than allowed", "moderate": "close to the limit"}.get(x["status"], x["status"]),
                      x["surface"]), x["face"]) for x in sorted(r["rows"], key=lambda x: x["min_radius_mm"])]
        if r["mode"] == "comb":
            return [((x["edge"], x["min_radius_mm"], x["inflections"], "", x["curve"]), x["edge"]) for x in r["edges"]]
        return []

    def summary(self, r):
        if r["mode"] == "draft":
            c = r["counts"]
            out = [f"{c['undercut']} undercut, {c['insufficient']} too steep (under {r['min_draft_deg']:g}\N{DEGREE SIGN}), "
                   f"{c['ok'] + c['away']} drafted, pulling along ({', '.join(f'{x:.3g}' for x in r['pull_dir'])})."]
            if c["undercut"]:
                out.append("An undercut needs a side action, or another pull direction.")
            return " ".join(out)
        if r["mode"] == "curvature":
            c = r["counts"]
            return (f"Tightest radius {_length(r['global_min_radius_mm'])}, tightest hollow "
                    f"{_length(r['min_hollow_radius_mm'])} (the largest cutter that fits). "
                    f"{c['tight']} faces are tighter than {r['min_radius_threshold_mm']:g} mm.")
        if r["mode"] == "comb":
            return (f"{len(r['edges'])} curved edges, tightest radius {_length(r['global_min_radius_mm'])}, "
                    f"{r['total_inflections']} inflections. A step in the comb is a jump in curvature.")
        return ("Follow the stripes across an edge: broken, the faces only meet; kinked, they are tangent; "
                "smooth, their curvature matches too. Turn the model to move them.")

    def paint(self, target, r):
        from . import view_overlay
        import numpy as np
        o = self.overlay
        if r["mode"] == "draft":
            points, triangles, colours = r["drawing"]
            o.faces(points, triangles, colours, each="triangle")
            self.legend.show_stops([(DRAFT_WORDS[k], DRAFT_COLOURS[k]) for k in ("ok", "away", "insufficient", "undercut")],
                                   blended=False)
            return
        if r["mode"] == "comb":
            self.legend.show_stops([])
            o.lines([n for e in r["edges"] for n in e["needles"]], (0.85, 0.35, 0.10), 1)
            o.lines([e["envelope"] for e in r["edges"]], (0.70, 0.05, 0.05), 2, keep=True)
            return
        mesh = r["mesh"]
        if r["mode"] == "zebra":
            self.legend.show_stops([])
            size = 512
            data = core.generate_zebra_rgba(size, size, self.stripes.value(), self.turn.value())
            o.faces(mesh.points, mesh.triangles, normals=mesh.normals, texture=(size, size, data))
            return
        what = self.quantity.currentData()
        values = r["values"][what]
        if what == "radius":
            least = r["min_radius_threshold_mm"]
            radius = np.minimum(1 / np.maximum(values, 1e-9), 1e6)
            stops = [(least * 0.98, SPREAD[4]), (least, SPREAD[3]), (least * 2, SPREAD[2]), (least * 20, SPREAD[1]),
                     (least * 200, FLAT)]
            colours = view_overlay.ramp(np.log(radius), [(math.log(a), c) for a, c in stops])
            self.legend.show_stops([(t, c) for t, (_a, c) in zip(
                (f"< {least:g} mm", f"{least:g}", f"{2 * least:g}", f"{20 * least:g}", "flat"), stops)])
        else:
            low, high = float(values.min()), float(values.max())
            if high - low < 1e-12:
                high = low + 1e-12
            at = [low + (high - low) * i / 4 for i in range(5)]
            colours = view_overlay.ramp(values, list(zip(at, SPREAD)))
            unit = "/mm\u00b2" if what == "gaussian" else "/mm"
            self.legend.show_stops([(f"{low:.3g} {unit}", SPREAD[0]), ("", SPREAD[1]), (f"{at[2]:.3g}", SPREAD[2]),
                                    ("", SPREAD[3]), (f"{high:.3g} {unit}", SPREAD[4])])
        o.faces(mesh.points, mesh.triangles, colours, mesh.normals)

    def read(self, target, element, point):
        face = target.element(element)
        if face is None or face.ShapeType != "Face" or point is None:
            return ""
        p = App.Vector(*point)
        try:
            u, v = face.Surface.parameter(p)
            mode = self.mode.currentData()
            if mode == "draft":
                if self.pull.currentData() is None:
                    from . import direct_shape
                    axis = getattr(face.Surface, "Axis", None)
                    n = direct_shape.outward(target.shape, face)[1] if type(face.Surface).__name__ != "Cylinder" else axis
                    self.face_way = tuple(n)
                    self.later()
                    return f"Pulling along {element}."
                n = _outward_normal(target.shape, face, u, v)
                return f"{element}: draft {core.draft_angle_deg(tuple(n), self.pull.currentData()):.2f}\N{DEGREE SIGN} here."
            if mode == "curvature":
                k = max(face.curvatureAt(u, v), key=abs)
                return f"{element}: tightest radius {_length(1 / abs(k) if abs(k) > 1e-9 else math.inf)} here."
        except Exception:
            pass
        return ""


COMMANDS = {
    "NXStyle_FaceAnalysis": Command(
        FaceAnalysisDialog, "Face Analysis",
        "Colour a body by draft angle and undercuts, by curvature, or with reflection stripes, and show curvature combs on its edges"),
}
