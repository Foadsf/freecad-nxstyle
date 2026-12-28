# SPDX-License-Identifier: LGPL-2.1-or-later
"""FreeCAD glue for topology optimization: plate rasterisation, BC mapping,
geometry extraction and verified STEP export.

The design domain is a constant-thickness plate whose thickness direction is
one of the global axes (the thinnest bounding-box dimension). The plate is
rasterised at cell centres on its mid-plane, and refused when that section
does not speak for the whole solid (steps, pockets, a tilted plate);
through-bores (hollow cylinders all the way round, parallel to the thickness)
are detected and given protected collars -- passive solid annuli the optimizer
may not remove -- so every load/support bore keeps a manufacturable wall.
Fixed and load collectors take faces or edges of the plate; grid nodes with
material within 0.75 cell of the picked geometry carry the lock or share the
force equally, which spreads a bore-rim load over the rim instead of a
singular point.

Extraction is volume-matched marching-squares contouring (topopt_core),
simplified, extruded prismatically and cut to the plate itself, so nothing
sticks out of it and its bores are exact. STEP export is gated on reopening
the file and re-checking validity, single solid, volume drift against the
density volume, and bore radius/centre fidelity; a failed check raises and
leaves no file behind.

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


def _bore_faces(shape, frame):
    """The through-bores and the faces that make each: [{"u", "v", "radius", "faces": [index from 1]}].

    A hole goes all the way round and is hollow: rounded corners and the rim of a disc are neither."""
    found = []
    for i, face in enumerate(shape.Faces, start=1):
        surf = face.Surface
        if surf.__class__.__name__ != "Cylinder" or abs(surf.Axis.dot(frame.w_vec)) < 0.9999:
            continue
        bb = face.BoundBox
        if [bb.XLength, bb.YLength, bb.ZLength][frame.w_axis] < 0.9 * frame.thickness:
            continue
        u0, u1, v0, v1 = face.ParameterRange
        um, vm = (u0 + u1) / 2.0, (v0 + v1) / 2.0
        point = face.valueAt(um, vm)
        to_axis = surf.Center - point
        to_axis = to_axis - frame.w_vec * to_axis.dot(frame.w_vec)
        if face.normalAt(um, vm).dot(to_axis) <= 0:            # bulges outward: no hole
            continue
        u, v, _w = frame.to_plate(surf.Center)
        r = float(surf.Radius)
        for bore in found:
            if max(abs(bore["u"] - u), abs(bore["v"] - v), abs(bore["radius"] - r)) < 1e-6:
                break
        else:
            bore = {"u": u, "v": v, "radius": r, "faces": [], "turn": 0.0}
            found.append(bore)
        bore["faces"].append(i)
        bore["turn"] += abs(u1 - u0)
    return [b for b in found if b["turn"] > 2.0 * math.pi - 1e-3]


def detect_bores(shape, frame):
    """Through-bores parallel to the thickness, as {"u", "v", "radius"} in plate coordinates."""
    return [{k: b[k] for k in ("u", "v", "radius")} for b in _bore_faces(shape, frame)]


def section(shape, frame):
    """The edges of the plate cut at half its thickness; TopoptError when it is no flat plate of even thickness.

    The solver sees this outline only, so a solid that is something else over its thickness must be refused."""
    if len(shape.Solids) != 1:
        raise TopoptError(f"the design domain has {len(shape.Solids)} solids; select one plate")
    middle = frame.point(0.0, 0.0, frame.thickness / 2.0)
    wires = shape.slice(frame.w_vec, middle.dot(frame.w_vec))
    if not wires:
        raise TopoptError("the plate has no section at half its thickness")
    area = Part.makeFace(wires, "Part::FaceMakerBullseye").Area
    if abs(area * frame.thickness / shape.Volume - 1.0) > 0.05:
        raise TopoptError(
            "the selected solid is not a flat plate of one thickness lying along the X, Y and Z axes "
            f"(it holds {shape.Volume:,.0f} mm3, its middle section over {frame.thickness:g} mm "
            f"{area * frame.thickness:,.0f} mm3); steps, pockets and tilted plates cannot be optimized here")
    return [e for w in wires for e in w.Edges]


def rasterize(shape, frame, cells):
    """(nelu, nelv, hu, hv, domain mask): the cells whose centre is inside the plate's middle section."""
    import numpy as np
    nelu = max(8, int(cells))
    hu = frame.length_u / nelu
    nelv = max(8, int(round(frame.length_v / hu)))
    hv = frame.length_v / nelv
    if nelu * nelv > core.MAX_CELLS:
        raise TopoptError(f"grid {nelu}x{nelv} exceeds the {core.MAX_CELLS}-cell cap; "
                          "reduce the resolution")
    us, vs = (np.arange(nelu) + 0.5) * hu, (np.arange(nelv) + 0.5) * hv
    domain = np.zeros((nelv, nelu), dtype=bool)
    for edge in section(shape, frame):
        points = [frame.to_plate(p)[:2] for p in edge.discretize(Deflection=0.02 * min(hu, hv))]
        for (u1, v1), (u2, v2) in zip(points, points[1:]):
            rows = np.nonzero((v1 > vs) != (v2 > vs))[0]       # crossed an odd number of times: inside
            if len(rows):
                cross = u1 + (vs[rows] - v1) * (u2 - u1) / (v2 - v1)
                domain[rows] ^= us[None, :] < cross[:, None]
    if domain.sum() < 20:
        raise TopoptError("the rasterised design domain is nearly empty; "
                          "check the selected solid is a plate")
    return nelu, nelv, hu, hv, domain


def plate(doc, domain):
    """The design domain as it stands in the model: a name, or (name of the top object, path below it)."""
    from . import body_dialog
    name, path = (domain, "") if isinstance(domain, str) else domain
    root = doc.getObject(name or "")
    target = body_dialog.at(root, path) if root is not None else None
    if target is None or not target.shape.Solids:
        raise TopoptError("select a solid plate as the design domain")
    return target


def _resolve(target, frame, selections):
    """[(object name, element)] -> the faces and edges of the plate, those that can take a force in its plane."""
    shapes = []
    for _name, sub in selections:
        element = target.element(sub)
        if element is None:
            raise TopoptError(f"{sub or 'the whole plate'} is no face or edge of {target.label}; "
                              "pick the faces and edges to lock or load")
        bb = element.BoundBox
        if element.ShapeType == "Face" and [bb.XLength, bb.YLength, bb.ZLength][frame.w_axis] < 1e-6:
            raise TopoptError(f"{sub} is a flat side of the plate: forces and locks act in its plane, "
                              "so pick bores, edges or the narrow faces around it")
        shapes.append(element)
    return shapes


def _matched_nodes(frame, active, hu, hv, shapes, tol_cells=0.75):
    """Nodes of active cells within tol_cells of any picked face or edge, seen along the thickness.

    Faces that can be picked stand on the plate, so seen that way they are the lines their edges make."""
    import numpy as np
    nelv, nelu = active.shape
    tol = tol_cells * min(hu, hv)
    around = np.pad(active, 1)
    carries = (around[1:, 1:] | around[1:, :-1] | around[:-1, 1:] | around[:-1, :-1]).ravel()
    nodes = np.nonzero(carries)[0]                             # one without material carries nothing
    at = np.stack([nodes % (nelu + 1) * hu, nodes // (nelu + 1) * hv], axis=1)
    near = np.full(len(nodes), np.inf)
    for shape in shapes:
        for edge in shape.Edges:
            line = np.array([frame.to_plate(p)[:2] for p in edge.discretize(Deflection=0.02 * tol)])
            for start, end in zip(line, line[1:]):
                along = end - start
                part = np.clip((at - start) @ along / max(float(along @ along), 1e-30), 0.0, 1.0)
                near = np.minimum(near, np.hypot(*(at - start - part[:, None] * along).T))
    return nodes[near <= tol]


def build_problem(doc, domain, fixed_selections, load_selections, params):
    """Assemble a topopt_core.Problem from document selections.

    Returns (problem, frame, bores, info). Raises TopoptError with a
    user-readable reason for every refusal.
    """
    import numpy as np
    p = dict(DEFAULT_PARAMS)
    p.update(params or {})
    target = plate(doc, domain)               # from here on, domain is the mask of cells
    shape = target.shape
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
    fixed_nodes = _matched_nodes(frame, domain, hu, hv, _resolve(target, frame, fixed_selections))
    load_nodes = _matched_nodes(frame, domain, hu, hv, _resolve(target, frame, load_selections))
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
    if p["force_u"] == 0 and p["force_v"] == 0:
        raise TopoptError("the applied force is zero")
    for component, total in ((0, float(p["force_u"])), (1, float(p["force_v"]))):
        dofs = 2 * load_nodes + component
        dofs = dofs[~fixed[dofs]]                              # what lands on a lock would do nothing
        if total and not len(dofs):
            raise TopoptError("the loaded faces/edges are locked in the direction of the force")
        if total:
            force[dofs] = total / len(dofs)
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
            "thickness": frame.thickness, "stock": shape, "collar": collar, "domain": domain}
    return problem, frame, bores, info


def extract_solid(result, frame, bores, info, contours=None):
    """Prismatic solid from the density field, never beyond the plate; collars and bores exact.

    ``contours`` is core.extract_contours(result.physical) when that was done already. Returns
    (shape, report dict). Raises TopoptError if the contour splits into disconnected islands or
    the solid is invalid.
    """
    loops, threshold, area_cells = contours or core.extract_contours(result.physical)
    hu, hv = info["hu"], info["hv"]
    outers = [(pts, d) for pts, d in loops if d % 2 == 0]
    holes = [(pts, d) for pts, d in loops if d % 2 == 1]
    if not outers:
        raise TopoptError("extraction produced no outer contour")

    def wire(pts):
        vecs = [frame.point((x + 0.5) * hu, (y + 0.5) * hv) for x, y in pts]
        vecs.append(vecs[0])
        return Part.makePolygon(vecs)

    face = Part.makeFace([wire(pts) for pts, _depth in loops], "Part::FaceMakerBullseye")
    shape = face.extrude(frame.w_vec * frame.thickness)
    # The contour blurs the rim of a bore: half the collar makes it whole, and the plate itself cuts it out.
    rims = [Part.makeCylinder(bore["radius"] + info["collar"] / 2.0, frame.thickness,
                              frame.point(bore["u"], bore["v"]), frame.w_vec)
            for bore in bores if info["collar"] > 0]
    if rims:
        shape = shape.fuse(rims)
    shape = shape.common(info["stock"]).removeSplitter()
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
    any failed gate, and then a file that was at ``path`` is as it was."""
    folder, name = os.path.split(os.path.abspath(path))
    trial = os.path.join(folder, f"{os.path.splitext(name)[0]}.unverified.step")
    try:
        try:
            shape.exportStep(trial)
            reopened = Part.Shape()
            reopened.read(trial)
        except Exception as exc:
            raise TopoptError(f"STEP export failed: {exc}") from exc
        checks = _check_step(reopened, frame, bores, expected_volume, drift_tol)
        checks["path"] = path
        os.replace(trial, path)
        return checks
    finally:
        if os.path.exists(trial):
            os.remove(trial)


def _check_step(reopened, frame, bores, expected_volume, drift_tol):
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
    if problems:
        raise TopoptError("STEP verification failed: " + "; ".join(problems))
    return checks


def preview_mesh(frame, info):
    """(points, triangles) of both flat sides of the plate, four triangles for every cell, row by row."""
    import numpy as np
    nelu, nelv = info["nelu"], info["nelv"]
    origin, uv, vv, wv = (np.array(tuple(v)) for v in (frame.origin, frame.u_vec, frame.v_vec, frame.w_vec))
    grid = (origin + np.arange(nelv + 1)[:, None, None] * info["hv"] * vv
            + np.arange(nelu + 1)[None, :, None] * info["hu"] * uv).reshape(-1, 3)
    row, col = np.mgrid[0:nelv, 0:nelu]
    a = (row * (nelu + 1) + col).ravel()
    b, c, d = a + 1, a + nelu + 2, a + nelu + 1
    side = np.stack([a, b, c, a, c, d], axis=1).reshape(-1, 2, 3)
    if np.dot(np.cross(uv, vv), wv) < 0:
        side = side[:, :, ::-1]                                # counterclockwise seen from outside
    both = np.concatenate([side[:, :, ::-1], side + len(grid)], axis=1)
    return np.concatenate([grid, grid + wv * frame.thickness]), both.reshape(-1, 3)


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
    return [f"Face{i}" for b in sorted(_bore_faces(obj.Shape, frame), key=lambda b: (b["u"], b["v"]))
            for i in b["faces"]]


def store_result(doc, shape, params, domain, fixed_selections,
                 load_selections, result, report, existing=None):
    """Create (or update, for Edit Parameters) the result body with its
    parameters stored on it, so the dialog can reopen exactly."""
    obj = existing
    if obj is None:
        obj = doc.addObject("Part::Feature", "TopologyOptimization")
        obj.Label = "Topology Optimization Result"
    obj.Shape = shape
    stored = {"params": params, "domain": domain,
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
