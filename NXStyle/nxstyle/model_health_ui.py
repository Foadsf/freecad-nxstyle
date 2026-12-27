# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Model Health & Performance Doctor: OCCT ISO 10303-42 manifold check, G0/G1/G2 continuity,
micro/sliver detection, BORN audit, rebuild-time profiler, and one-click FEA simplification."""

from __future__ import annotations

import time

import FreeCAD as App

from . import model_health_core as core
from . import surface_analysis_ui as saui
from .qt import QtWidgets


def _edge_key(edge) -> tuple:
    """Fast deterministic geometric key for an OCCT edge using midpoint + length."""
    try:
        u0, u1 = edge.ParameterRange
        mid = edge.valueAt(0.5 * (u0 + u1))
        length = float(edge.Length)
        return (round(mid.x, 4), round(mid.y, 4), round(mid.z, 4), round(length, 4))
    except Exception:
        bb = edge.BoundBox
        return (round(bb.Center.x, 4), round(bb.Center.y, 4), round(bb.Center.z, 4), round(bb.DiagonalLength, 4))


def analyze_shape_topology(shape) -> tuple[core.EulerReport, dict]:
    """Single-pass O(E) ISO 10303-42 Euler-Poincare + G0/G1/G2 edge continuity + micro/sliver check."""
    v_cnt = len(shape.Vertexes)
    e_cnt = len(shape.Edges)
    f_cnt = len(shape.Faces)
    s_cnt = len(shape.Shells)
    l_cnt = sum(len(f.Wires) for f in shape.Faces)

    # Single-pass O(E) edge-to-face incidence map (avoids O(F^2) pairwise scanning).
    # Periodic seam edges (cylinders/cones/spheres/tori) bound the same face twice
    # (Forward + Reversed), so ISO 10303-42 Eq. 9 counts them with multiplicity 2.
    edge_faces: dict[tuple, list[tuple[object, object]]] = {}
    for face in shape.Faces:
        for edge in face.Edges:
            if edge.Length < 1e-9:
                continue
            k = _edge_key(edge)
            lst = edge_faces.setdefault(k, [])
            lst.append((face, edge))
            try:
                if edge.isSeam(face):
                    lst.append((face, edge))
            except Exception:
                pass

    open_edges = 0
    non_manifold_edges = 0
    continuity = {"G2": 0, "G1": 0, "near-G1": 0, "G0": 0}
    near_g1_details = []

    for _k, pairs in edge_faces.items():
        # Filter seam edges (same face appears twice on cylinder/torus seam)
        unique_faces = []
        seen_ids = set()
        for f, ed in pairs:
            key_f = (round(f.CenterOfMass.x, 5), round(f.CenterOfMass.y, 5), round(f.CenterOfMass.z, 5), round(f.Area, 5))
            if key_f not in seen_ids:
                seen_ids.add(key_f)
                unique_faces.append((f, ed))
        deg = len(pairs)
        if deg == 1:
            open_edges += 1
        elif deg > 2:
            non_manifold_edges += 1
        elif len(unique_faces) == 2:
            (f1, ed1), (f2, _ed2) = unique_faces
            try:
                u0, u1 = ed1.ParameterRange
                pt = ed1.valueAt(0.5 * (u0 + u1))
                uv1 = f1.Surface.parameter(pt)
                uv2 = f2.Surface.parameter(pt)
                n1 = saui._outward_normal(shape, f1, uv1[0], uv1[1])
                n2 = saui._outward_normal(shape, f2, uv2[0], uv2[1])
                if n1 is not None and n2 is not None:
                    k1 = k2 = None
                    try:
                        c1a, c1b = f1.curvatureAt(uv1[0], uv1[1])
                        c2a, c2b = f2.curvatureAt(uv2[0], uv2[1])
                        k1 = max(abs(c1a), abs(c1b))
                        k2 = max(abs(c2a), abs(c2b))
                    except Exception:
                        pass
                    grade, ang, rel_k = core.classify_edge_continuity(
                        (n1.x, n1.y, n1.z), (n2.x, n2.y, n2.z), k1=k1, k2=k2
                    )
                    continuity[grade] += 1
                    if grade == "near-G1":
                        near_g1_details.append({"angle_deg": round(ang, 3), "pt": (round(pt.x, 2), round(pt.y, 2), round(pt.z, 2))})
            except Exception:
                continue

    vol = float(shape.Volume) if shape.Solids else None
    euler = core.evaluate_euler_poincare(
        vertices=v_cnt,
        edges=e_cnt,
        faces=f_cnt,
        loops=l_cnt,
        shells=s_cnt,
        open_edges=open_edges,
        non_manifold_edges=non_manifold_edges,
        volume=vol,
    )

    edge_lengths = [float(e.Length) for e in shape.Edges]
    face_metrics = [
        (f"Face{idx}", float(f.Area), float(sum(e.Length for e in f.Edges)))
        for idx, f in enumerate(shape.Faces, start=1)
    ]
    geom_issues = core.detect_micro_and_sliver_issues(
        shape.BoundBox.DiagonalLength, edge_lengths, face_metrics
    )

    nurbs_issues = []
    for idx, face in enumerate(shape.Faces, start=1):
        surf = face.Surface
        if surf.__class__.__name__ == "BSplineSurface":
            try:
                u_p = core.validate_nurbs_basis(
                    surf.UDegree, surf.NbUPoles, list(surf.getUKnots()),
                    list(surf.getUMultiplicities()), periodic=bool(surf.isUPeriodic()),
                )
                v_p = core.validate_nurbs_basis(
                    surf.VDegree, surf.NbVPoles, list(surf.getVKnots()),
                    list(surf.getVMultiplicities()), periodic=bool(surf.isVPeriodic()),
                )
                for msg in u_p + v_p:
                    nurbs_issues.append({"face": f"Face{idx}", "issue": msg})
            except Exception:
                continue

    return euler, {
        "continuity": continuity,
        "near_g1_details": near_g1_details,
        "micro_edges": geom_issues["micro_edges"],
        "sliver_faces": geom_issues["sliver_faces"],
        "micro_threshold_mm": geom_issues["micro_threshold_mm"],
        "nurbs_issues": nurbs_issues,
    }


def profile_document_rebuild(doc) -> list[dict]:
    """Measure per-object recompute durations (ms) in dependency order."""
    timings: list[dict] = []
    objs = list(getattr(doc, "TopologicalSortedObjects", None) or doc.Objects)
    # TopologicalSortedObjects is dependents-first in FreeCAD; reverse for build order
    objs = list(reversed(objs))
    for obj in objs:
        if obj.TypeId.startswith("App::Origin") or obj.TypeId.startswith("App::Plane") or obj.TypeId.startswith("App::Line"):
            continue
        t0 = time.perf_counter()
        try:
            obj.touch()
            obj.recompute()
        except Exception:
            pass
        dt_ms = (time.perf_counter() - t0) * 1000.0
        timings.append({"name": obj.Name, "label": obj.Label, "type": obj.TypeId, "ms": round(dt_ms, 3)})
    total = sum(t["ms"] for t in timings) or 1.0
    for t in timings:
        t["share_pct"] = round(100.0 * t["ms"] / total, 1)
    timings.sort(key=lambda r: r["ms"], reverse=True)
    return timings


def simplify_for_fea(doc, max_dressup_radius: float = 2.0, suppress: bool = True) -> list[str]:
    """Suppress (or restore) small PartDesign Fillet/Chamfer dress-ups for FEA/export simplification."""
    changed: list[str] = []
    for obj in doc.Objects:
        tid = obj.TypeId
        if tid not in ("PartDesign::Fillet", "PartDesign::Chamfer"):
            continue
        val = None
        for prop in ("Radius", "Size"):
            if hasattr(obj, prop):
                raw = getattr(obj, prop)
                val = float(raw.Value) if hasattr(raw, "Value") else float(raw)
                break
        if val is not None and val <= float(max_dressup_radius) + 1e-9:
            if hasattr(obj, "Suppressed"):
                if bool(obj.Suppressed) != bool(suppress):
                    obj.Suppressed = bool(suppress)
                    changed.append(obj.Name)
    if changed:
        doc.recompute()
    return changed


def run_model_health(doc, target_obj=None, run_profiler: bool = False) -> dict:
    """Run complete Model Health & Performance Doctor audit on ``target_obj`` or ``doc``."""
    invalid_objects = []
    unconstrained_sketches = []
    fragile_born_links = []

    for obj in doc.Objects:
        state = getattr(obj, "State", ())
        if "Invalid" in state or "Error" in state:
            invalid_objects.append(obj.Name)
        if obj.TypeId == "Sketcher::SketchObject":
            try:
                dof = int(getattr(obj, "DoF", 0))
            except Exception:
                dof = 0
            red = len(getattr(obj, "RedundantConstraints", ()) or ())
            conf = len(getattr(obj, "ConflictingConstraints", ()) or ())
            if dof != 0 or red > 0 or conf > 0:
                unconstrained_sketches.append({
                    "name": obj.Name, "label": obj.Label, "dof": dof,
                    "redundant": red, "conflicting": conf,
                })
        sup = getattr(obj, "AttachmentSupport", None)
        if sup:
            refs = []
            for item in sup:
                if isinstance(item, tuple) and len(item) >= 2:
                    ref_obj, subs = item[0], item[1]
                    ref_name = getattr(ref_obj, "Name", str(ref_obj))
                    if isinstance(subs, (list, tuple)):
                        for s in subs:
                            refs.append((ref_name, s))
                    else:
                        refs.append((ref_name, str(subs)))
            status, reason = core.classify_born_attachment(refs)
            if status == "fragile_brep":
                fragile_born_links.append({"name": obj.Name, "label": obj.Label, "reason": reason})

    shape_obj = target_obj
    if shape_obj is None:
        for obj in doc.Objects:
            if obj.TypeId == "PartDesign::Body" and getattr(obj, "Shape", None) and not obj.Shape.isNull():
                shape_obj = obj
                break
        if shape_obj is None:
            for obj in doc.Objects:
                sh = getattr(obj, "Shape", None)
                if sh is not None and not sh.isNull() and sh.Solids:
                    shape_obj = obj
                    break

    euler = None
    topo_extra = {"continuity": {}, "near_g1_details": [], "micro_edges": [], "sliver_faces": []}
    if shape_obj is not None and getattr(shape_obj, "Shape", None) and not shape_obj.Shape.isNull():
        euler, topo_extra = analyze_shape_topology(shape_obj.Shape)

    score, grade, findings = core.score_model_health(
        euler=euler,
        continuity_counts=topo_extra["continuity"],
        micro_edge_count=len(topo_extra["micro_edges"]),
        sliver_face_count=len(topo_extra["sliver_faces"]),
        unconstrained_sketches=unconstrained_sketches,
        invalid_objects=invalid_objects,
        fragile_born_links=fragile_born_links,
    )

    timings = profile_document_rebuild(doc) if run_profiler else []
    return {
        "target": shape_obj.Label if shape_obj is not None else doc.Label,
        "score": score,
        "grade": grade,
        "euler": euler.as_dict() if euler is not None else None,
        "continuity": topo_extra["continuity"],
        "near_g1_details": topo_extra["near_g1_details"],
        "micro_edges": topo_extra["micro_edges"],
        "sliver_faces": topo_extra["sliver_faces"],
        "unconstrained_sketches": unconstrained_sketches,
        "invalid_objects": invalid_objects,
        "fragile_born_links": fragile_born_links,
        "findings": findings,
        "rebuild_timings": timings,
    }


class ModelHealthDialog(QtWidgets.QDialog):
    """Interactive Model Health & Performance Doctor dialog."""

    def __init__(self, doc, target_obj=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXModelHealthDialog")
        self.setWindowTitle("Model Health & Performance Doctor (ISO 10303-42 / BORN / Profiler)")
        self.resize(620, 480)
        self._doc = doc
        self._target = target_obj
        self._last_report: dict | None = None

        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        self.chk_profile = QtWidgets.QCheckBox("Profile per-feature rebuild time (ms)")
        self.chk_profile.setChecked(True)
        top.addWidget(self.chk_profile)
        btn_run = QtWidgets.QPushButton("Run Audit")
        btn_run.clicked.connect(self._run)
        top.addWidget(btn_run)
        lay.addLayout(top)

        self.report_box = QtWidgets.QPlainTextEdit()
        self.report_box.setReadOnly(True)
        lay.addWidget(self.report_box, 1)

        fea_row = QtWidgets.QHBoxLayout()
        fea_row.addWidget(QtWidgets.QLabel("FEA Simplification max fillet/chamfer (mm):"))
        self.sp_fea = QtWidgets.QDoubleSpinBox()
        self.sp_fea.setRange(0.1, 50.0)
        self.sp_fea.setValue(2.0)
        fea_row.addWidget(self.sp_fea)
        btn_sup = QtWidgets.QPushButton("Suppress Small Dress-ups")
        btn_sup.clicked.connect(lambda: self._fea_toggle(True))
        fea_row.addWidget(btn_sup)
        btn_res = QtWidgets.QPushButton("Restore Dress-ups")
        btn_res.clicked.connect(lambda: self._fea_toggle(False))
        fea_row.addWidget(btn_res)
        lay.addLayout(fea_row)

        btns = QtWidgets.QHBoxLayout()
        btn_copy = QtWidgets.QPushButton("Copy Markdown")
        btn_copy.clicked.connect(self._copy_md)
        btns.addWidget(btn_copy)
        btn_close = QtWidgets.QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        lay.addLayout(btns)
        self._run()

    def _run(self):
        self._last_report = run_model_health(
            self._doc, target_obj=self._target, run_profiler=self.chk_profile.isChecked()
        )
        self.report_box.setPlainText(core.format_health_markdown(self._last_report))

    def _fea_toggle(self, suppress: bool):
        changed = simplify_for_fea(self._doc, self.sp_fea.value(), suppress=suppress)
        action = "Suppressed" if suppress else "Restored"
        App.Console.PrintMessage(f"Model Health FEA simplify: {action} {len(changed)} dress-up feature(s)\n")
        self._run()

    def _copy_md(self):
        if self._last_report is not None:
            QtWidgets.QApplication.clipboard().setText(core.format_health_markdown(self._last_report))


def open_model_health_dialog():
    doc = App.ActiveDocument
    if doc is None:
        return None
    target = None
    try:
        import FreeCADGui as Gui
        sel = Gui.Selection.getSelection()
        if sel:
            target = sel[0]
    except Exception:
        pass
    dlg = ModelHealthDialog(doc, target_obj=target)
    dlg.exec()
    return dlg


class ModelHealthCommand:
    def GetResources(self):
        return {
            "MenuText": "Model Health Doctor",
            "ToolTip": "Run ISO 10303-42 Euler-Poincare manifold, G0/G1/G2 continuity, micro-edge/sliver, BORN, and per-feature rebuild-time audit",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        return open_model_health_dialog()


COMMANDS = {
    "NXStyle_ModelHealth": ModelHealthCommand(),
}
