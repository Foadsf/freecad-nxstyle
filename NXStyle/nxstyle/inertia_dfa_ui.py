# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Principal Inertia Tensor, FEA Element Advisor & DFA Poka-Yoke Symmetry Auditor (OCCT + Qt)."""

from __future__ import annotations

import FreeCAD as App

from . import geomcheck
from . import inertia_dfa_core as core
from .body_dialog import BodyDialog, Command
from .qt import QtWidgets


def _unit_inertia_tensor(shape, cog) -> list[list[float]]:
    """Return unit-density 3x3 inertia tensor (mm^5) about ``cog``, handling both Solid and Compound."""
    if hasattr(shape, "MatrixOfInertia"):
        m = shape.MatrixOfInertia
        return [
            [float(m.A11), float(m.A12), float(m.A13)],
            [float(m.A21), float(m.A22), float(m.A23)],
            [float(m.A31), float(m.A32), float(m.A33)],
        ]
    # FreeCAD 1.1.4 Part.Compound has no MatrixOfInertia: compose via parallel-axis theorem
    solids = list(shape.Solids)
    if len(solids) == 1 and hasattr(solids[0], "MatrixOfInertia"):
        m = solids[0].MatrixOfInertia
        return [
            [float(m.A11), float(m.A12), float(m.A13)],
            [float(m.A21), float(m.A22), float(m.A23)],
            [float(m.A31), float(m.A32), float(m.A33)],
        ]
    tot = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    for s in solids:
        sv = float(s.Volume)
        sm = s.MatrixOfInertia
        smat = [
            [float(sm.A11), float(sm.A12), float(sm.A13)],
            [float(sm.A21), float(sm.A22), float(sm.A23)],
            [float(sm.A31), float(sm.A32), float(sm.A33)],
        ]
        sc = s.CenterOfMass
        dx, dy, dz = float(sc.x - cog.x), float(sc.y - cog.y), float(sc.z - cog.z)
        d2 = dx * dx + dy * dy + dz * dz
        dvec = (dx, dy, dz)
        for i in range(3):
            for j in range(3):
                shift = sv * ((d2 if i == j else 0.0) - dvec[i] * dvec[j])
                tot[i][j] += smat[i][j] + shift
    return tot


def _asymmetry(shape, centre, axis, volume) -> float:
    """The part of the body that falls outside itself when it is turned half way round the axis."""
    turned = shape.copy()
    turned.rotate(centre, App.Vector(*axis), 180.0)
    try:
        left = shape.cut(turned)
        return max(0.0, min(1.0, float(left.Volume) / volume if left.Solids else 0.0))
    except Exception:
        return 1.0


def _symmetry_axes(shape, centre, volume, moments, axes):
    """The principal axes. Where moments are equal, as for a square plate, every direction between them is one:
    then the direction the shape itself is laid out along is taken, not an arbitrary one."""
    vectors = [App.Vector(*a).normalize() for a in axes]
    scale = max(moments[-1], 1e-12)
    same = [abs(moments[i + 1] - moments[i]) < 1e-4 * scale for i in range(2)]
    if not any(same):
        return axes
    own = []
    for f in shape.Faces:
        way = getattr(f.Surface, "Axis", None)
        if way is not None and all(abs(way.dot(w)) < 0.9999 for w in own):
            own.append(App.Vector(way).normalize())
    if all(same):
        first = min(own[:12] or vectors[:1], key=lambda w: _asymmetry(shape, centre, w, volume))
        keep = 0
    else:
        keep = 0 if same[1] else 2                         # the one axis that is certain
        first = vectors[keep]
    across = [w for w in own if abs(w.dot(first)) < 1e-4][:12] or [
        next(v for i, v in enumerate(vectors) if i != keep and abs(v.dot(first)) < 0.9)]
    across += [w + first.cross(w) for w in across[:4]]      # corner to corner
    second = App.Vector(min(across, key=lambda w: _asymmetry(shape, centre, w, volume))).normalize()
    second = (second - first * second.dot(first)).normalize()
    third = first.cross(second).normalize()
    out = [second, third]
    out.insert(keep, first)
    return [tuple(v) for v in out]


def analyze_inertia_fea_dfa(shape, density_kg_m3: float = 7850.0, run_dfa_symmetry: bool = True) -> dict:
    """Compute exact OCCT mass/principal inertia, FEA element recommendation, and 3-axis 180-deg DFA symmetry."""
    if shape is None or shape.isNull() or not shape.Solids:
        raise ValueError("Inertia & DFA Analyzer requires a valid solid")

    vol = float(shape.Volume)
    cog = shape.Solids[0].CenterOfMass if len(shape.Solids) == 1 else shape.CenterOfGravity
    mat3 = _unit_inertia_tensor(shape, cog)
    inert = core.inertia_summary(vol, mat3, (float(cog.x), float(cog.y), float(cog.z)), density_kg_m3=density_kg_m3)

    bb = geomcheck.exact_box(shape)
    min_r = None
    for f in shape.Faces:
        if f.Surface.__class__.__name__ == "Cylinder":
            r = float(f.Surface.Radius)
            if r > 1e-4 and (min_r is None or r < min_r):
                min_r = r
    fea = core.recommend_fea_element((bb.XLength, bb.YLength, bb.ZLength), vol, min_feature_mm=min_r)

    asym: dict[str, float] = {}
    if run_dfa_symmetry and vol > 1e-6:
        axes = _symmetry_axes(shape, cog, vol, inert["principal_moments_kg_mm2"], inert["principal_axes"])
        inert["principal_axes"] = [tuple(round(c, 6) for c in a) for a in axes]
        for idx, axis in enumerate(axes, start=1):
            asym[f"P{idx}"] = _asymmetry(shape, cog, axis, vol)
    dfa = core.classify_dfa_symmetry(asym)

    return {
        "area_mm2": float(shape.Area),
        "inertia": inert,
        "fea_advisor": fea,
        "dfa_symmetry": dfa,
    }


class InertiaDFADialog(BodyDialog):
    NAME, TITLE = "NXInertiaDFADialog", "Mass Properties and Handling"
    HEAD = ("Axis", "Moment (kg\u00b7mm\u00b2)", "Gyration radius (mm)", "Turned half way round")
    WORDS = {"symmetric_180": "fits either way", "poka_yoke_hazard": "looks the same but is not",
             "clearly_asymmetric": "plainly different"}

    def settings(self, form):
        self.material = QtWidgets.QComboBox(self)
        for name, rho in core.MATERIAL_DENSITIES_KG_M3.items():
            self.material.addItem(name, rho)
        self.material.addItem("Other", None)
        form.addRow("Material", self.material)
        self.density = QtWidgets.QDoubleSpinBox(self)
        self.density.setRange(1.0, 30000.0)
        self.density.setDecimals(1)
        self.density.setSuffix(" kg/m\u00b3")
        self.density.setValue(self.material.currentData())
        form.addRow("Density", self.density)
        self.material.currentIndexChanged.connect(self._material)
        self.density.valueChanged.connect(self._density)

    def _material(self):
        if self.material.currentData() is not None:
            self.density.blockSignals(True)
            self.density.setValue(self.material.currentData())
            self.density.blockSignals(False)
            self.later()

    def _density(self, value):
        self.material.blockSignals(True)
        self.material.setCurrentIndex(max(self.material.findData(value), 0) if self.material.findData(value) >= 0
                                      else self.material.count() - 1)
        self.material.blockSignals(False)
        self.later()

    def analyse(self, target):
        return analyze_inertia_fea_dfa(target.shape, density_kg_m3=self.density.value())

    def rows(self, r):
        m = r["inertia"]
        return [((f"{i + 1}  ({', '.join(f'{x:.3g}' for x in m['principal_axes'][i])})", float(m["principal_moments_kg_mm2"][i]),
                  float(m["radii_of_gyration_mm"][i]),
                  f"{self.WORDS[a['status']]} ({a['asymmetry_pct']:.2f} % differs)"), None)
                for i, a in enumerate(r["dfa_symmetry"]["axes"].values())]

    def summary(self, r):
        m, fea, dfa = r["inertia"], r["fea_advisor"], r["dfa_symmetry"]
        out = [f"Mass {m['mass_g']:.3f} g, volume {m['volume_mm3']:.3f} mm\u00b3, area {r['area_mm2']:.3f} mm\u00b2, "
               f"centre ({', '.join(f'{x:.3f}' for x in m['cog_mm'])}).",
               f"For analysis: {fea['recommended_element']}, elements of about {fea['target_mesh_size_mm']:g} mm. {fea['reason']}."]
        if dfa["poka_yoke_hazards"]:
            out.append("Easy to fit the wrong way round: make it symmetric, or plainly not.")
        return "\n".join(out)

    def paint(self, target, r):
        m = r["inertia"]
        at = App.Vector(*m["cog_mm"])
        size = target.shape.BoundBox.DiagonalLength * 0.45
        for way, colour in zip(m["principal_axes"], ((0.85, 0.15, 0.15), (0.15, 0.65, 0.20), (0.15, 0.35, 0.90))):
            way = App.Vector(*way)
            self.overlay.lines([[at - way * size, at + way * size]], colour, 3, in_front=True, keep=True)

    def report(self):
        return core.format_inertia_dfa_markdown({**self.result, "target": self.target.label})


COMMANDS = {
    "NXStyle_InertiaDFA": Command(
        InertiaDFADialog, "Principal Inertia, FEA & DFA",
        "Mass, centre and principal axes of a body, whether it can be fitted the wrong way round, and which elements suit an analysis"),
}
