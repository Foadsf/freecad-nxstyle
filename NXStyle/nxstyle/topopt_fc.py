# SPDX-License-Identifier: LGPL-2.1-or-later
"""FreeCAD glue for topology optimization: plate rasterisation, BC mapping,
geometry extraction and verified STEP export.

The design domain is a constant-thickness plate whose thickness direction is
one of the global axes (the thinnest bounding-box dimension). The plate is
rasterised at cell centres on its mid-plane; through-bores (cylindrical faces
parallel to the thickness) are detected and given protected collars -- passive
solid annuli the optimizer may not remove -- so every load/support bore keeps
a manufacturable wall. Fixed and load collectors take faces or edges; grid
nodes within 0.75 cell of the picked geometry carry the lock or share the
force equally, which spreads a bore-rim load over the rim instead of a
singular point.

Extraction is volume-matched marching-squares contouring (topopt_core),
simplified, extruded prismatically, with the bore cylinders cut exactly.
STEP export is gated on reopening the file and re-checking validity, single
solid, volume drift against the density volume, and bore radius/centre
fidelity; a failed check raises instead of handing over a bad file.

Declared ceilings: axis-aligned plates only (no arbitrary workplane yet), the
extracted solid is a prismatic spline-free profile (straight contour segments,
not a parametric feature), and BC mapping is a staircase approximation of the
picked faces at grid resolution.
"""

from __future__ import annotations

import json
import math
import os

import FreeCAD as App
import Part

from . import topopt_core as core

TopoptError = core.TopoptError

DEFAULT_PARAMS = {
    "volfrac": 0.45,
    "filter_mm": 5.0,
    "penal": 3.0,
    "continuation": False,
    "iterations": 120,
    "cells": 72,                 # cells along the plate's longer in-plane axis
    "material": "Aluminium 7075 (nominal)",
    "force_u": 0.0,
    "force_v": -4000.0,
    "fixity": "XY",              # XY, X (u) or Y (v) locks on the fixed collector
    "collar_wall_mm": 5.0,
}


class PlateFrame:
    """Plate-local coordinates: u, v in-plane, w through the thickness."""

    def __init__(self, shape):
        bb = shape.BoundBox
        dims = [bb.XLength, bb.YLength, bb.ZLength]
        w = min(range(3), key=lambda i: dims[i])
        others = [i for i in range(3) if i != w]
        # u = longer in-plane axis, v = shorter
        others.sort(key=lambda i: -dims[i])
        self.w_axis, self.u_axis, self.v_axis = w, others[0], others[1]
        self.thickness = dims[w]
        self.length_u, self.length_v = dims[self.u_axis], dims[self.v_axis]
        mins = [bb.XMin, bb.YMin, bb.ZMin]
        self.origin = App.Vector(*mins)
        if self.thickness > 0.6 * self.length_v:
            raise TopoptError(
                f"the selected solid is not plate-like (thickness {self.thickness:g} mm vs "
                f"in-plane {self.length_u:g} x {self.length_v:g} mm); topology optimization "
                "here designs constant-thickness plates")
        if self.length_v <= 0 or self.thickness <= 0:
            raise TopoptError("the selected solid has a degenerate bounding box")

    def unit(self, axis):
        v = App.Vector(0, 0, 0)
        setattr(v, "xyz"[axis], 1.0)
        return v

    @property
    def u_vec(self):
        return self.unit(self.u_axis)

    @property
    def v_vec(self):
        return self.unit(self.v_axis)

    @property
    def w_vec(self):
        return self.unit(self.w_axis)

    def point(self, u, v, w=0.0):
        return self.origin + self.u_vec * u + self.v_vec * v + self.w_vec * w

    def to_plate(self, vec):
        d = vec - self.origin
        return (d.dot(self.u_vec), d.dot(self.v_vec), d.dot(self.w_vec))


def detect_bores(shape, frame):
    """Through-bores: cylindrical faces parallel to the thickness, spanning it."""
    bores = []
    for face in shape.Faces:
        surf = face.Surface
        if surf.__class__.__name__ != "Cylinder":
            continue
        if abs(surf.Axis.dot(frame.w_vec)) < 0.99:
            continue
        bb = face.BoundBox
        spans = [bb.XLength, bb.YLength, bb.ZLength][frame.w_axis]
        if spans < 0.9 * frame.thickness:
            continue
        u, v, _w = frame.to_plate(surf.Center)
        bore = {"u": u, "v": v, "radius": float(surf.Radius)}
        if not any(abs(b["u"] - u) < 1e-6 and abs(b["v"] - v) < 1e-6
                   and abs(b["radius"] - bore["radius"]) < 1e-6 for b in bores):
            bores.append(bore)
    return bores


def rasterize(shape, frame, cells):
    """(nelu, nelv, hu, hv, domain mask) by point-in-solid at mid-thickness."""
    nelu = max(8, int(cells))
    hu = frame.length_u / nelu
    nelv = max(8, int(round(frame.length_v / hu)))
    hv = frame.length_v / nelv
    if nelu * nelv > core.MAX_CELLS:
        raise TopoptError(f"grid {nelu}x{nelv} exceeds the {core.MAX_CELLS}-cell cap; "
                          "reduce the resolution")
    import numpy as np
    domain = np.zeros((nelv, nelu), dtype=bool)
    for j in range(nelv):
        for i in range(nelu):
            pt = frame.point((i + 0.5) * hu, (j + 0.5) * hv, frame.thickness / 2.0)
            domain[j, i] = shape.isInside(pt, 1e-6, True)
    if domain.sum() < 20:
        raise TopoptError("the rasterised design domain is nearly empty; "
                          "check the selected solid is a plate")
    return nelu, nelv, hu, hv, domain


def _resolve(doc, selections):
    """[(object name, subelement name)] -> list of shapes."""
    shapes = []
    for name, sub in selections:
        obj = doc.getObject(name)
        if obj is None or not hasattr(obj, "Shape"):
            raise TopoptError(f"selection {name} is no longer in the document")
        shapes.append(obj.Shape.getElement(sub) if sub else obj.Shape)
    return shapes


def _matched_nodes(frame, nelu, nelv, hu, hv, shapes, tol_cells=0.75):
    """Grid nodes within tol_cells of any picked face/edge (bbox prefiltered)."""
    import numpy as np
    tol = tol_cells * min(hu, hv)
    matched = set()
    for shape in shapes:
        bb = shape.BoundBox
        lo = frame.to_plate(App.Vector(bb.XMin, bb.YMin, bb.ZMin))
        hi = frame.to_plate(App.Vector(bb.XMax, bb.YMax, bb.ZMax))
        u_lo, u_hi = min(lo[0], hi[0]) - tol - hu, max(lo[0], hi[0]) + tol + hu
        v_lo, v_hi = min(lo[1], hi[1]) - tol - hv, max(lo[1], hi[1]) + tol + hv
        i0 = max(0, int(math.floor(u_lo / hu)))
        i1 = min(nelu, int(math.ceil(u_hi / hu)))
        j0 = max(0, int(math.floor(v_lo / hv)))
        j1 = min(nelv, int(math.ceil(v_hi / hv)))
        for j in range(j0, j1 + 1):
            for i in range(i0, i1 + 1):
                pt = frame.point(i * hu, j * hv, frame.thickness / 2.0)
                dist = shape.distToShape(Part.Vertex(pt))[0]
                if dist <= tol:
                    matched.add(core.node_id(nelu, i, j))
    return np.array(sorted(matched), dtype=int)


def build_problem(doc, domain_name, fixed_selections, load_selections, params):
    """Assemble a topopt_core.Problem from document selections.

    Returns (problem, frame, bores, info). Raises TopoptError with a
    user-readable reason for every refusal.
    """
    import numpy as np
    p = dict(DEFAULT_PARAMS)
    p.update(params or {})
    obj = doc.getObject(domain_name)
    if obj is None or not hasattr(obj, "Shape") or not obj.Shape.Solids:
        raise TopoptError("select a solid plate as the design domain")
    shape = obj.Shape
    frame = PlateFrame(shape)
    nelu, nelv, hu, hv, domain = rasterize(shape, frame, p["cells"])
    bores = detect_bores(shape, frame)

    passive_void = ~domain
    passive_solid = np.zeros_like(domain)
    collar = float(p["collar_wall_mm"])
    if collar > 0:
        us = (np.arange(nelu) + 0.5) * hu
        vs = (np.arange(nelv) + 0.5) * hv
        uu, vv = np.meshgrid(us, vs)
        for bore in bores:
            dist = np.hypot(uu - bore["u"], vv - bore["v"])
            passive_solid |= domain & (dist >= bore["radius"]) & \
                (dist <= bore["radius"] + collar)
    passive_solid &= domain

    if not fixed_selections:
        raise TopoptError("pick at least one face or edge to lock (Constraints collector)")
    if not load_selections:
        raise TopoptError("pick at least one face or edge to load (Loads collector)")
    fixed_nodes = _matched_nodes(frame, nelu, nelv, hu, hv, _resolve(doc, fixed_selections))
    load_nodes = _matched_nodes(frame, nelu, nelv, hu, hv, _resolve(doc, load_selections))
    nnode = (nelu + 1) * (nelv + 1)
    if len(fixed_nodes) == 0:
        raise TopoptError("the locked faces/edges touch no grid nodes; refine the grid")
    if len(load_nodes) == 0:
        raise TopoptError("the loaded faces/edges touch no grid nodes; refine the grid")
    if len(fixed_nodes) > 0.6 * nnode:
        raise TopoptError("the locked selection covers most of the plate; "
                          "pick the support faces/edges only")
    fixed = np.zeros(2 * nnode, dtype=bool)
    if "X" in p["fixity"]:
        fixed[2 * fixed_nodes] = True
    if "Y" in p["fixity"]:
        fixed[2 * fixed_nodes + 1] = True
    core._check_rigid_body(nelu, nelv, hu, hv, fixed)
    force = np.zeros(2 * nnode)
    force[2 * load_nodes] += float(p["force_u"]) / len(load_nodes)
    force[2 * load_nodes + 1] += float(p["force_v"]) / len(load_nodes)
    if p["force_u"] == 0 and p["force_v"] == 0:
        raise TopoptError("the applied force is zero")
    material = core.MATERIALS.get(p["material"])
    if material is None:
        raise TopoptError(f"unknown material {p['material']!r}")
    problem = core.Problem(
        nelx=nelu, nely=nelv, hx=hu, hy=hv, thickness=frame.thickness,
        material=material, volfrac=float(p["volfrac"]), penal=float(p["penal"]),
        penal_start=1.0 if p.get("continuation") else None,
        filter_radius_mm=float(p["filter_mm"]),
        passive_solid=passive_solid, passive_void=passive_void,
        fixed=fixed, load_cases=[(force, 1.0)],
        max_iterations=int(p["iterations"]))
    info = {"nelu": nelu, "nelv": nelv, "hu": hu, "hv": hv,
            "fixed_nodes": int(len(fixed_nodes)), "load_nodes": int(len(load_nodes)),
            "domain_cells": int(domain.sum()), "bores": bores,
            "thickness": frame.thickness}
    return problem, frame, bores, info


def extract_solid(result, frame, bores, info):
    """Prismatic solid from the density field; bore cylinders cut exactly.

    Returns (shape, report dict). Raises TopoptError if the contour splits
    into disconnected islands or the solid is invalid.
    """
    loops, threshold, area_cells = core.extract_contours(result.physical)
    hu, hv = info["hu"], info["hv"]
    outers = [(pts, d) for pts, d in loops if d % 2 == 0]
    holes = [(pts, d) for pts, d in loops if d % 2 == 1]
    if not outers:
        raise TopoptError("extraction produced no outer contour")

    def wire(pts):
        vecs = [frame.point((x + 0.5) * hu, (y + 0.5) * hv) for x, y in pts]
        vecs.append(vecs[0])
        return Part.makePolygon(vecs)

    solids = []
    for pts, _depth in outers:
        outer_wire = wire(pts)
        # holes whose first point lies inside this outer loop
        my_holes = []
        for hpts, _hd in holes:
            probe = frame.point((hpts[0][0] + 0.5) * hu, (hpts[0][1] + 0.5) * hv)
            face_probe = Part.Face(outer_wire)
            if face_probe.isInside(probe, 1e-6, True):
                my_holes.append(wire(hpts))
        face = Part.makeFace([outer_wire] + my_holes, "Part::FaceMakerBullseye")
        solids.append(face.extrude(frame.w_vec * frame.thickness))
    shape = solids[0]
    for extra in solids[1:]:
        shape = shape.fuse(extra)
    shape = shape.removeSplitter()
    for bore in bores:
        cyl = Part.makeCylinder(bore["radius"], frame.thickness + 2.0,
                                frame.point(bore["u"], bore["v"], -1.0), frame.w_vec)
        shape = shape.cut(cyl)
    shape = shape.removeSplitter()
    if shape.isNull() or not shape.Solids:
        raise TopoptError("extraction produced no solid")
    if len(shape.Solids) > 1:
        raise TopoptError(
            f"the extracted design splits into {len(shape.Solids)} disconnected islands; "
            "raise the volume fraction or the filter radius")
    if not shape.isValid():
        raise TopoptError("the extracted solid is not valid OCCT geometry")
    density_volume = float(result.physical.sum()) * hu * hv * frame.thickness
    report = {"threshold": threshold, "contour_area_cells": area_cells,
              "density_volume_mm3": density_volume,
              "solid_volume_mm3": float(shape.Volume),
              "volume_drift": float(shape.Volume / density_volume - 1.0)
              if density_volume else 0.0,
              "loops": len(loops), "holes": len(holes)}
    return shape, report


def verify_step(shape, path, frame, bores, expected_volume, drift_tol=0.03):
    """Export STEP, reopen it, and gate on validity / single solid / volume
    drift / bore fidelity. Returns the check report; raises TopoptError on
    any failed gate (the file is left on disk for inspection)."""
    shape.exportStep(path)
    reopened = Part.Shape()
    reopened.read(path)
    checks = {}
    checks["valid"] = bool(reopened.isValid())
    checks["solids"] = len(reopened.Solids)
    checks["volume_mm3"] = float(reopened.Volume)
    checks["expected_volume_mm3"] = float(expected_volume)
    checks["volume_drift"] = float(reopened.Volume / expected_volume - 1.0) \
        if expected_volume else 0.0
    bore_errors = []
    for bore in bores:
        best = None
        for face in reopened.Faces:
            surf = face.Surface
            if surf.__class__.__name__ != "Cylinder":
                continue
            if abs(surf.Axis.dot(frame.w_vec)) < 0.99:
                continue
            u, v, _w = frame.to_plate(surf.Center)
            err = math.hypot(u - bore["u"], v - bore["v"]) + \
                abs(float(surf.Radius) - bore["radius"])
            best = err if best is None else min(best, err)
        bore_errors.append(best)
    checks["bore_errors_mm"] = bore_errors
    problems = []
    if not checks["valid"]:
        problems.append("reopened STEP is not valid geometry")
    if checks["solids"] != 1:
        problems.append(f"reopened STEP has {checks['solids']} solids, expected 1")
    if abs(checks["volume_drift"]) > drift_tol:
        problems.append(f"volume drift {checks['volume_drift']:+.2%} exceeds "
                        f"the {drift_tol:.0%} gate")
    for i, err in enumerate(bore_errors):
        if err is None or err > 1e-4:
            problems.append(f"bore {i} not reproduced in STEP (error {err})")
    checks["passed"] = not problems
    checks["problems"] = problems
    checks["path"] = path
    if problems:
        raise TopoptError("STEP verification failed: " + "; ".join(problems))
    return checks


def preview_shape(physical, frame, info, threshold=0.5):
    """Thresholded voxel compound for the live 3D density preview."""
    hu, hv = info["hu"], info["hv"]
    boxes = []
    nelv, nelu = physical.shape
    for j in range(nelv):
        for i in range(nelu):
            if physical[j, i] < threshold:
                continue
            corner = frame.point(i * hu, j * hv)
            dims = [0.0, 0.0, 0.0]
            dims[frame.u_axis] = hu
            dims[frame.v_axis] = hv
            dims[frame.w_axis] = frame.thickness
            origin = [corner.x, corner.y, corner.z]
            boxes.append(Part.makeBox(dims[0], dims[1], dims[2],
                                      App.Vector(*origin)))
    if not boxes:
        return None
    return Part.makeCompound(boxes)


def make_example_plate(doc, name="TopoptExamplePlate"):
    """A 120x80x8 plate with three bores, for trying the command immediately."""
    shape = Part.makeBox(120.0, 80.0, 8.0)
    for x, y in ((16.0, 16.0), (16.0, 64.0), (104.0, 40.0)):
        shape = shape.cut(Part.makeCylinder(6.0, 10.0, App.Vector(x, y, -1.0),
                                            App.Vector(0, 0, 1)))
    obj = doc.addObject("Part::Feature", name)
    obj.Label = "Topology Optimization Example Plate"
    obj.Shape = shape.removeSplitter()
    doc.recompute()
    return obj


def bore_face_names(obj, frame):
    """Subelement names of the through-bore cylindrical faces, sorted by (u, v)."""
    found = []
    for i, face in enumerate(obj.Shape.Faces, start=1):
        surf = face.Surface
        if surf.__class__.__name__ != "Cylinder":
            continue
        if abs(surf.Axis.dot(frame.w_vec)) < 0.99:
            continue
        u, v, _w = frame.to_plate(surf.Center)
        found.append((u, v, f"Face{i}"))
    return [name for _u, _v, name in sorted(found)]


def store_result(doc, shape, params, domain_name, fixed_selections,
                 load_selections, result, report, existing=None):
    """Create (or update, for Edit Parameters) the result body with its
    parameters stored on it, so the dialog can reopen exactly."""
    obj = existing
    if obj is None:
        obj = doc.addObject("Part::Feature", "TopologyOptimization")
        obj.Label = "Topology Optimization Result"
    obj.Shape = shape
    stored = {"params": params, "domain": domain_name,
              "fixed": [list(s) for s in fixed_selections],
              "loads": [list(s) for s in load_selections]}
    for prop, kind, value in (
            ("TopoptParameters", "App::PropertyString", json.dumps(stored)),
            ("TopoptCompliance", "App::PropertyFloat", float(result.compliance)),
            ("TopoptVolumeFraction", "App::PropertyFloat", float(result.volfrac)),
            ("TopoptIterations", "App::PropertyInteger", int(result.iterations))):
        if prop not in obj.PropertiesList:
            obj.addProperty(kind, prop, "Topology Optimization", prop)
        setattr(obj, prop, value)
    doc.recompute()
    return obj


def stored_parameters(obj):
    """The stored dialog state of a result body, or None if it is not one."""
    if obj is None or "TopoptParameters" not in getattr(obj, "PropertiesList", []):
        return None
    try:
        return json.loads(obj.TopoptParameters)
    except (ValueError, TypeError):
        return None


def result_report(params, info, result, extract_report, step_report=None):
    """Human-readable Markdown summary, in the house report style."""
    p = dict(DEFAULT_PARAMS)
    p.update(params or {})
    material = core.MATERIALS[p["material"]]
    volume = extract_report["solid_volume_mm3"]
    mass_g = volume / 1000.0 * material.density_g_cm3
    lines = [
        "## Topology Optimization",
        "",
        f"- Grid: {info['nelu']} x {info['nelv']} cells "
        f"({info['hu']:.2f} x {info['hv']:.2f} mm), thickness {info['thickness']:g} mm",
        f"- Material: {p['material']} (E = {material.youngs_mpa:g} MPa, "
        f"nu = {material.poisson:g}; nominal values)",
        f"- Volume fraction: {result.volfrac:.3f} of active stock "
        f"(target {p['volfrac']:g}); filter radius {p['filter_mm']:g} mm, "
        f"penalization {p['penal']:g}",
        f"- Iterations: {result.iterations} ({result.reason})",
        f"- Compliance: {result.compliance:,.4g} N*mm; "
        f"max displacement {result.max_displacement:.4g} mm; "
        f"peak effective von Mises {float(result.von_mises.max()):,.4g} MPa "
        "(reported, not constrained; mesh-dependent)",
        f"- Extracted solid: {volume:,.1f} mm3, mass about {mass_g:,.1f} g; "
        f"volume drift vs density field {extract_report['volume_drift']:+.2%}; "
        f"threshold {extract_report['threshold']:.3f} (volume-matched)",
        f"- Grey fraction {result.grey_fraction:.1%}, "
        f"checkerboard metric {result.checkerboard:.4f}",
    ]
    if step_report:
        lines.append(
            f"- STEP verified on reopen: single valid solid, drift "
            f"{step_report['volume_drift']:+.2%}, bore errors "
            f"{[f'{e:.2g}' if e is not None else 'missing' for e in step_report['bore_errors_mm']]} mm "
            f"({os.path.basename(step_report['path'])})")
    lines += ["", "Not offered: " + "; ".join(core.NOT_OFFERED) + "."]
    return "\n".join(lines)
