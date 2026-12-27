# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Model Health & Performance Doctor: OCCT ISO 10303-42 manifold check, G0/G1/G2 continuity,
micro/sliver detection, BORN audit, rebuild-time profiler, and one-click FEA simplification."""

from __future__ import annotations

import time

import FreeCAD as App

from . import model_health_core as core
from . import surface_analysis_ui as saui
from .body_dialog import PLACE, BodyDialog, Command
from .body_mesh import edge_faces
from .qt import QtWidgets


def analyze_shape_topology(shape) -> tuple[core.EulerReport, dict]:
    """Single-pass O(E) ISO 10303-42 Euler-Poincare + G0/G1/G2 edge continuity + micro/sliver check."""
    v_cnt = len(shape.Vertexes)
    e_cnt = sum(e.Length > 1e-9 for e in shape.Edges)      # not the point a sphere has for an edge at its pole
    f_cnt = len(shape.Faces)
    s_cnt = len(shape.Shells)
    l_cnt = sum(len(f.Wires) for f in shape.Faces)

    open_edges = 0
    non_manifold_edges = 0
    continuity = {"G2": 0, "G1": 0, "near-G1": 0, "G0": 0}
    near_g1_details = []
    broken = []
    faces, edges = shape.Faces, shape.Edges
    # which faces share an edge is read from the topology: faces that only touch are not joined
    for i, own in edge_faces(shape).items():
        edge = edges[i]
        if edge.Length < 1e-9:
            continue
        if len(own) == 1:
            if not edge.isSeam(faces[own[0]]):
                open_edges += 1
                broken.append(f"Edge{i + 1}")
            continue
        if len(own) != 2:
            non_manifold_edges += len(own) > 2
            broken += [f"Edge{i + 1}"] if len(own) > 2 else []
            continue
        f1, f2 = (faces[k] for k in own)
        try:
            u0, u1 = edge.ParameterRange
            pt = edge.valueAt(0.5 * (u0 + u1))
            uv1, uv2 = f1.Surface.parameter(pt), f2.Surface.parameter(pt)
            n1 = saui._outward_normal(shape, f1, *uv1)
            n2 = saui._outward_normal(shape, f2, *uv2)
            if n1 is None or n2 is None:
                continue
            k1 = k2 = None
            try:
                k1 = max(map(abs, f1.curvatureAt(*uv1)))
                k2 = max(map(abs, f2.curvatureAt(*uv2)))
            except Exception:
                pass
            grade, ang, _rel = core.classify_edge_continuity(tuple(n1), tuple(n2), k1=k1, k2=k2)
            continuity[grade] += 1
            if grade == "near-G1":
                near_g1_details.append({"edge": f"Edge{i + 1}", "angle_deg": round(ang, 3),
                                        "pt": (round(pt.x, 2), round(pt.y, 2), round(pt.z, 2))})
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

    edge_lengths = [length if length > 1e-9 else 0.0 for length in (float(e.Length) for e in shape.Edges)]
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
        "broken_edges": broken,
        "micro_edges": geom_issues["micro_edges"],
        "sliver_faces": geom_issues["sliver_faces"],
        "micro_threshold_mm": geom_issues["micro_threshold_mm"],
        "nurbs_issues": nurbs_issues,
    }


def kernel_faults(shape) -> str:
    """What the kernel's own checker says is wrong with the shape, or ""."""
    if shape.isValid():
        return ""
    try:
        shape.check(False)
    except Exception as e:
        return "; ".join(line.strip() for line in str(e).splitlines() if line.strip())[:300]
    return "no reason given"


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
    doc.recompute()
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
                    if not changed:
                        doc.openTransaction("Suppress Small Blends" if suppress else "Restore Small Blends")
                    obj.Suppressed = bool(suppress)
                    changed.append(obj.Name)
    if changed:
        doc.recompute()
        doc.commitTransaction()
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

    shape = getattr(shape_obj, "shape", None) or getattr(shape_obj, "Shape", None)
    label = getattr(shape_obj, "label", None) or getattr(shape_obj, "Label", None) or doc.Label
    euler = None
    topo_extra = {"continuity": {}, "near_g1_details": [], "micro_edges": [], "sliver_faces": [],
                  "broken_edges": [], "nurbs_issues": []}
    faults = ""
    if shape is not None and not shape.isNull():
        euler, topo_extra = analyze_shape_topology(shape)
        faults = kernel_faults(shape)

    score, grade, findings = core.score_model_health(
        euler=euler,
        continuity_counts=topo_extra["continuity"],
        micro_edge_count=len(topo_extra["micro_edges"]),
        sliver_face_count=len(topo_extra["sliver_faces"]),
        unconstrained_sketches=unconstrained_sketches,
        invalid_objects=invalid_objects,
        fragile_born_links=fragile_born_links,
    )

    if faults:
        score, grade = min(score, 40), "D (Critical Issues)"
        findings.insert(0, f"ERROR: the kernel finds the geometry invalid: {faults}")
    timings = profile_document_rebuild(doc) if run_profiler else []
    return {
        "target": label,
        "score": score,
        "grade": grade,
        "euler": euler.as_dict() if euler is not None else None,
        "continuity": topo_extra["continuity"],
        "near_g1_details": topo_extra["near_g1_details"],
        "kernel_faults": faults,
        "broken_edges": topo_extra["broken_edges"],
        "nurbs_issues": topo_extra["nurbs_issues"],
        "micro_edges": topo_extra["micro_edges"],
        "sliver_faces": topo_extra["sliver_faces"],
        "unconstrained_sketches": unconstrained_sketches,
        "invalid_objects": invalid_objects,
        "fragile_born_links": fragile_born_links,
        "findings": findings,
        "rebuild_timings": timings,
    }


class ModelHealthDialog(BodyDialog):
    """What is wrong with the part and what it costs to rebuild. A row about a feature selects it in the tree; one
    about an edge or a face outlines it in the model."""

    NAME, TITLE = "NXModelHealthDialog", "Model Health"
    HEAD = ("Kind", "Finding", "Where")
    TIMES = ("Feature", "Time (ms)", "Share (%)")

    def settings(self, form):
        self.show_as = QtWidgets.QComboBox(self)
        self.show_as.addItem("Findings", "findings")
        self.show_as.addItem("Rebuild time of every feature", "times")
        self.show_as.currentIndexChanged.connect(self.later)
        form.addRow("Show", self.show_as)
        row = QtWidgets.QHBoxLayout()
        self.largest = QtWidgets.QDoubleSpinBox(self)
        self.largest.setRange(0.01, 100.0)
        self.largest.setValue(2.0)
        self.largest.setSuffix(" mm")
        row.addWidget(self.largest)
        self.button(row, "Suppress", lambda: self._simplify(True))
        self.button(row, "Restore", lambda: self._simplify(False))
        row.addStretch(1)
        form.addRow("Blends and chamfers up to", row)

    def analyse(self, target):
        doc = App.getDocument(target.document)
        times = self.show_as.currentData() == "times"
        self.table.setHorizontalHeaderLabels(list(self.TIMES if times else self.HEAD))
        r = run_model_health(doc, target_obj=target, run_profiler=times)
        self.target = target.again() or target             # timing it rebuilt it
        return r

    def rows(self, r):
        if r["rebuild_timings"]:
            return [((t["label"], float(t["ms"]), float(t["share_pct"])), "object:" + t["name"]) for t in r["rebuild_timings"]]
        out = []
        if r["kernel_faults"]:
            out.append((("Error", "the kernel finds the geometry invalid", r["kernel_faults"]), None))
        out += [(("Error", "the feature failed", n), "object:" + n) for n in r["invalid_objects"]]
        out += [(("Error", "edge not shared by exactly two faces", e), e) for e in r["broken_edges"]]
        out += [(("Error", x["issue"], x["face"]), x["face"]) for x in r["nurbs_issues"]]
        out += [(("Warning", f"nearly tangent: {x['angle_deg']:g}\N{DEGREE SIGN} short of it, which breaks blends and shells",
                  x["edge"]), x["edge"]) for x in r["near_g1_details"]]
        out += [(("Warning", f"tiny edge, {x['length_mm']:.4g} mm", f"Edge{x['edge_index']}"), f"Edge{x['edge_index']}")
                for x in r["micro_edges"]]
        out += [(("Warning", "sliver face", x["face"]), x["face"]) for x in r["sliver_faces"]]
        for s in r["unconstrained_sketches"]:
            what = [f"{s['dof']} degrees of freedom left"] if s["dof"] else []
            what += [f"{s[k]} {k} constraints" for k in ("redundant", "conflicting") if s[k]]
            out.append((("Warning", ", ".join(what), s["label"]), "object:" + s["name"]))
        out += [(("Note", x["reason"], x["label"]), "object:" + x["name"]) for x in r["fragile_born_links"]]
        return out

    def summary(self, r):
        e, c = r["euler"], r["continuity"]
        out = [f"{r['score']} of 100, {r['grade']}."]
        if e:
            out.append(f"{'A closed solid' if e['manifold_solid_ok'] else 'Not a proper solid'}: {e['faces']} faces, {e['edges']} edges, "
                       f"{e['vertices']} vertices, genus {e['genus']:g}. {c.get('G2', 0)} edges are curvature-continuous, "
                       f"{c.get('G1', 0)} tangent, {c.get('G0', 0)} sharp.")
        return " ".join(out)

    def _row_chosen(self):
        rows = self.table.selectionModel().selectedRows()
        places = [self.table.item(i.row(), 0).data(PLACE) for i in rows]
        names = [p[7:] for p in places if p and p.startswith("object:")]
        if not names:
            super()._row_chosen()
            return
        import FreeCADGui as Gui
        if self.overlay is not None:
            self.overlay.clear("mark")
        Gui.Selection.clearSelection()
        for n in names:
            Gui.Selection.addSelection(self.document, n)

    def _simplify(self, suppress):
        changed = simplify_for_fea(App.getDocument(self.document), self.largest.value(), suppress=suppress)
        self.run()
        self.message.setText(f"{len(changed) or 'No'} blends and chamfers {'suppressed' if suppress else 'restored'}.")

    def report(self):
        return core.format_health_markdown(self.result)


COMMANDS = {
    "NXStyle_ModelHealth": Command(
        ModelHealthDialog, "Model Health Doctor",
        "Check a body for invalid geometry, open edges, near-tangent seams, slivers, loose sketches and fragile references, and time the rebuild of every feature"),
}
