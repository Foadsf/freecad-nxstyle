# SPDX-License-Identifier: LGPL-2.1-or-later
"""OCCT B-rep feature extraction and parametric PartDesign Body reconstruction.

Extracts exact analytical surface descriptors from any OCCT solid (imported from
STEP, Siemens NX .prt, Parasolid .x_b/.x_t, or Part::Feature), plans recognized
features via ``feature_rec_core``, rebuilds a fully constrained DoF-0
``PartDesign::Body`` driven by the ``Expressions`` spreadsheet, and verifies the
rebuilt solid against the original B-rep before accepting the result.
"""

from __future__ import annotations

import math

import FreeCAD as App
import Part

from . import expressions_host, feature_rec_core as core, geomcheck, parametric_fc


def _outward_normal_at(shape, face, u: float, v: float):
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


def extract_face_summaries(shape) -> tuple[list[core.FaceSummary], tuple[float, float, float, float, float, float]]:
    """Extract exact analytical face descriptors and exact bounding box from an OCCT shape."""
    sbb = geomcheck.exact_box(shape)
    solid_bbox = (
        float(sbb.XMin), float(sbb.YMin), float(sbb.ZMin),
        float(sbb.XMax), float(sbb.YMax), float(sbb.ZMax),
    )
    summaries: list[core.FaceSummary] = []
    for idx, face in enumerate(shape.Faces, start=1):
        surf = face.Surface
        stype = surf.__class__.__name__
        fbb = geomcheck.exact_box(face)
        bbox = (
            float(fbb.XMin), float(fbb.YMin), float(fbb.ZMin),
            float(fbb.XMax), float(fbb.YMax), float(fbb.ZMax),
        )
        com = face.CenterOfMass
        center = (float(com.x), float(com.y), float(com.z))
        u0, u1, v0, v1 = face.ParameterRange
        um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)

        normal = None
        axis = None
        axis_point = None
        radius = None
        is_internal = False
        angle_span = 360.0

        if stype == "Plane":
            n = _outward_normal_at(shape, face, um, vm)
            if n is not None:
                normal = (float(n.x), float(n.y), float(n.z))
        elif stype == "Cylinder":
            ax = App.Vector(surf.Axis)
            ax.normalize()
            ctr = App.Vector(surf.Center)
            axis = (float(ax.x), float(ax.y), float(ax.z))
            axis_point = (float(ctr.x), float(ctr.y), float(ctr.z))
            radius = float(surf.Radius)
            angle_span = abs(math.degrees(u1 - u0))
            p_mid = face.valueAt(um, vm)
            n = _outward_normal_at(shape, face, um, vm)
            if n is not None:
                rel = p_mid - ctr
                radial = rel - ax * rel.dot(ax)
                is_internal = n.dot(radial) < 0.0
        elif stype == "Cone":
            ax = App.Vector(surf.Axis)
            ax.normalize()
            ctr = App.Vector(surf.Center)
            axis = (float(ax.x), float(ax.y), float(ax.z))
            axis_point = (float(ctr.x), float(ctr.y), float(ctr.z))
            radius = float(surf.Radius)
        elif stype == "Torus":
            radius = float(surf.MinorRadius)

        summaries.append(core.FaceSummary(
            index=idx,
            surface_type=stype,
            area=float(face.Area),
            bbox=bbox,
            center=center,
            normal=normal,
            axis=axis,
            axis_point=axis_point,
            radius=radius,
            is_internal=is_internal,
            angle_span_deg=angle_span,
        ))
    return summaries, solid_bbox


def analyze_shape(shape) -> core.RecognitionPlan:
    """Run read-only analytical B-rep feature recognition on ``shape``."""
    summaries, bbox = extract_face_summaries(shape)
    return core.recognize_faces(summaries, bbox)


def _set_sheet_param(sheet, row_num: int, alias: str, value_mm: float) -> str:
    """Write one aliased length parameter into ``Expressions`` and return ``SheetName.alias``."""
    sheet.set(f"A{row_num}", alias)
    sheet.set(f"B{row_num}", f"{float(value_mm):.6f} mm")
    sheet.setAlias(f"B{row_num}", alias)
    return f"{sheet.Name}.{alias}"


def _next_free_row(sheet) -> int:
    used = sheet.getUsedCells()
    max_r = 1
    for cell in used:
        digits = "".join(ch for ch in cell if ch.isdigit())
        if digits:
            max_r = max(max_r, int(digits))
    return max_r + 1


def _origin_plane(body, role: str):
    return next(f for f in body.Origin.OriginFeatures if f.Role == role)


def _add_rect_sketch(
    body,
    name: str,
    plane,
    z_offset: float,
    x0: float,
    y0: float,
    length: float,
    width: float,
    expr_x0: str | None,
    expr_y0: str | None,
    expr_len: str,
    expr_wid: str,
):
    import Sketcher

    sk = body.newObject("Sketcher::SketchObject", name)
    sk.AttachmentSupport = [(plane, "")]
    sk.MapMode = "FlatFace"
    if abs(z_offset) > 1e-9:
        sk.AttachmentOffset = App.Placement(App.Vector(0, 0, z_offset), App.Rotation())

    p0 = App.Vector(x0, y0, 0)
    p1 = App.Vector(x0 + length, y0, 0)
    p2 = App.Vector(x0 + length, y0 + width, 0)
    p3 = App.Vector(x0, y0 + width, 0)
    sk.addGeometry([
        Part.LineSegment(p0, p1),
        Part.LineSegment(p1, p2),
        Part.LineSegment(p2, p3),
        Part.LineSegment(p3, p0),
    ], False)
    sk.addConstraint([
        Sketcher.Constraint("Coincident", 0, 2, 1, 1),
        Sketcher.Constraint("Coincident", 1, 2, 2, 1),
        Sketcher.Constraint("Coincident", 2, 2, 3, 1),
        Sketcher.Constraint("Coincident", 3, 2, 0, 1),
        Sketcher.Constraint("Horizontal", 0),
        Sketcher.Constraint("Horizontal", 2),
        Sketcher.Constraint("Vertical", 1),
        Sketcher.Constraint("Vertical", 3),
    ])
    c_len = sk.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, length))
    c_wid = sk.addConstraint(Sketcher.Constraint("DistanceY", 1, 1, 1, 2, width))
    sk.setExpression(f"Constraints[{c_len}]", expr_len)
    sk.setExpression(f"Constraints[{c_wid}]", expr_wid)

    if abs(x0) < 1e-7 and abs(y0) < 1e-7 and expr_x0 is None and expr_y0 is None:
        sk.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
    else:
        cx = sk.addConstraint(Sketcher.Constraint("DistanceX", -1, 1, 0, 1, x0))
        cy = sk.addConstraint(Sketcher.Constraint("DistanceY", -1, 1, 0, 1, y0))
        if expr_x0:
            sk.setExpression(f"Constraints[{cx}]", expr_x0)
        if expr_y0:
            sk.setExpression(f"Constraints[{cy}]", expr_y0)

    rc = sk.solve()
    if rc != 0 or sk.DoF != 0 or not sk.FullyConstrained:
        raise ValueError(f"Sketch {name} did not reach DoF 0 (solve={rc}, DoF={sk.DoF})")
    return sk


def _add_circle_sketch(
    body,
    name: str,
    plane,
    z_offset: float,
    cx: float,
    cy: float,
    diameter: float,
    expr_cx: str | None,
    expr_cy: str | None,
    expr_dia: str,
):
    import Sketcher

    sk = body.newObject("Sketcher::SketchObject", name)
    sk.AttachmentSupport = [(plane, "")]
    sk.MapMode = "FlatFace"
    if abs(z_offset) > 1e-9:
        sk.AttachmentOffset = App.Placement(App.Vector(0, 0, z_offset), App.Rotation())

    sk.addGeometry(Part.Circle(App.Vector(cx, cy, 0), App.Vector(0, 0, 1), 0.5 * diameter), False)
    c_dia = sk.addConstraint(Sketcher.Constraint("Diameter", 0, diameter))
    sk.setExpression(f"Constraints[{c_dia}]", expr_dia)
    if abs(cx) < 1e-7 and abs(cy) < 1e-7 and expr_cx is None and expr_cy is None:
        sk.addConstraint(Sketcher.Constraint("Coincident", 0, 3, -1, 1))
    else:
        c_x = sk.addConstraint(Sketcher.Constraint("DistanceX", -1, 1, 0, 3, cx))
        c_y = sk.addConstraint(Sketcher.Constraint("DistanceY", -1, 1, 0, 3, cy))
        if expr_cx:
            sk.setExpression(f"Constraints[{c_x}]", expr_cx)
        if expr_cy:
            sk.setExpression(f"Constraints[{c_y}]", expr_cy)

    rc = sk.solve()
    if rc != 0 or sk.DoF != 0 or not sk.FullyConstrained:
        raise ValueError(f"Sketch {name} did not reach DoF 0 (solve={rc}, DoF={sk.DoF})")
    return sk


def rebuild_parametric_body(
    doc,
    source_obj,
    plan: core.RecognitionPlan | None = None,
    rel_tol: float = 1e-3,
) -> dict:
    """Rebuild ``source_obj`` as a fully constrained parametric ``PartDesign::Body`` + ``Expressions``.

    Verifies every sketch reaches DoF 0 and checks geometric equivalence against
    ``source_obj.Shape`` via ``parametric_fc.compare_solids``; aborts cleanly if
    the solid contains unmodeled geometry exceeding ``rel_tol``.
    """
    orig_shape = getattr(source_obj, "Shape", None)
    if orig_shape is None or orig_shape.isNull() or not orig_shape.Solids:
        raise ValueError(f"{source_obj.Label}: has no valid solid shape")

    plan = plan or analyze_shape(orig_shape)
    if not plan.can_rebuild_parametric:
        raise ValueError(
            f"{source_obj.Label}: cannot rebuild full parametric tree ({plan.summary_line()}); "
            "use lossless BaseFeature + Parametric Synchronous Modeling."
        )
    # Only Z-axis holes/pockets are currently reconstructed onto XY datum planes;
    # keep guard explicit so off-axis holes are never silently dropped.
    if any(h.axis != (0.0, 0.0, 1.0) for h in plan.holes):
        raise ValueError(
            f"{source_obj.Label}: contains non-Z hole axes; use BaseFeature + Parametric Synchronous Modeling."
        )

    sheet = expressions_host.ensure_sheet(doc)
    row = _next_free_row(sheet)
    created_params: list[str] = []

    def add_param(alias: str, val: float) -> str:
        nonlocal row
        # Ensure unique alias when recognizing multiple bodies in one document
        unique = alias
        existing = {r["name"] for r in expressions_host.read_rows(sheet)}
        suffix = 2
        while unique in existing:
            unique = f"{alias}_{suffix}"
            suffix += 1
        expr = _set_sheet_param(sheet, row, unique, val)
        row += 1
        created_params.append(unique)
        return expr

    doc.openTransaction("Recognize Parametric Features")
    try:
        body = doc.addObject("PartDesign::Body", f"Parametric_{source_obj.Name}")
        body.Label = f"{source_obj.Label} (Parametric)"
        xy = _origin_plane(body, "XY_Plane")
        sketches = []

        st = plan.stock
        z_bottom = st.bbox[2]
        z_top = st.bbox[5]

        # 1. Base stock
        if st.kind == "box":
            e_len = add_param("Base_Length", st.length)
            e_wid = add_param("Base_Width", st.width)
            e_ht = add_param("Base_Height", st.height)
            e_x0 = add_param("Base_X0", st.origin[0]) if abs(st.origin[0]) > 1e-6 else None
            e_y0 = add_param("Base_Y0", st.origin[1]) if abs(st.origin[1]) > 1e-6 else None
            sk_base = _add_rect_sketch(
                body, "BaseStockSketch", xy, z_bottom,
                st.origin[0], st.origin[1], st.length, st.width,
                e_x0, e_y0, e_len, e_wid,
            )
            sketches.append(sk_base)
            pad = body.newObject("PartDesign::Pad", "BaseStock")
            pad.Profile = sk_base
            pad.Length = st.height
            pad.setExpression("Length", e_ht)
        elif st.kind == "cylinder":
            e_dia = add_param("Base_Diameter", st.diameter)
            e_ht = add_param("Base_Height", st.height)
            e_cx = add_param("Base_CX", st.origin[0]) if abs(st.origin[0]) > 1e-6 else None
            e_cy = add_param("Base_CY", st.origin[1]) if abs(st.origin[1]) > 1e-6 else None
            sk_base = _add_circle_sketch(
                body, "BaseStockSketch", xy, z_bottom,
                st.origin[0], st.origin[1], st.diameter,
                e_cx, e_cy, e_dia,
            )
            sketches.append(sk_base)
            pad = body.newObject("PartDesign::Pad", "BaseStock")
            pad.Profile = sk_base
            pad.Length = st.height
            pad.setExpression("Length", e_ht)

        doc.recompute()

        # 2. Subtractive Holes (Through, Blind, Counterbore)
        e_z_top = e_ht if abs(z_bottom) < 1e-7 else f"{z_bottom:.6f} mm + {e_ht}"
        for h in plan.holes:
            prefix = f"Hole{h.index}"
            e_dia = add_param(f"{prefix}_Dia", h.diameter)
            e_x = add_param(f"{prefix}_X", h.center[0])
            e_y = add_param(f"{prefix}_Y", h.center[1])
            from_top = h.entry_side == "+Z"
            z_entry = z_top if from_top else z_bottom

            if h.kind == "counterbore":
                # Counterbore recess first from entry face (tracks Base_Height on +Z)
                e_cbd = add_param(f"{prefix}_CBDia", h.cb_diameter)
                e_cbz = add_param(f"{prefix}_CBDepth", h.cb_depth)
                sk_cb = _add_circle_sketch(
                    body, f"{prefix}_CBSketch", xy, z_entry,
                    h.center[0], h.center[1], h.cb_diameter, e_x, e_y, e_cbd,
                )
                if from_top:
                    sk_cb.setExpression("AttachmentOffset.Base.z", e_z_top)
                sketches.append(sk_cb)
                pk_cb = body.newObject("PartDesign::Pocket", f"{prefix}_Counterbore")
                pk_cb.Profile = sk_cb
                pk_cb.Type = "Length"
                pk_cb.Length = h.cb_depth
                pk_cb.Reversed = not from_top
                pk_cb.setExpression("Length", e_cbz)
                doc.recompute()

            sk_h = _add_circle_sketch(
                body, f"{prefix}_Sketch", xy, z_entry,
                h.center[0], h.center[1], h.diameter, e_x, e_y, e_dia,
            )
            if from_top:
                sk_h.setExpression("AttachmentOffset.Base.z", e_z_top)
            sketches.append(sk_h)
            pk = body.newObject("PartDesign::Pocket", f"{prefix}")
            pk.Profile = sk_h
            if h.kind == "through" or (h.kind == "counterbore" and abs(h.depth - st.height) < 0.05):
                pk.Type = "ThroughAll"
                pk.Reversed = not from_top
            else:
                e_dep = add_param(f"{prefix}_Depth", h.depth)
                pk.Type = "Length"
                pk.Length = h.depth
                pk.Reversed = not from_top
                pk.setExpression("Length", e_dep)
            doc.recompute()

        # 3. Subtractive Rectangular Pockets (track Base_Height on +Z)
        for pk_info in plan.pockets:
            prefix = f"Pocket{pk_info.index}"
            e_x = add_param(f"{prefix}_X", pk_info.x_min)
            e_y = add_param(f"{prefix}_Y", pk_info.y_min)
            e_l = add_param(f"{prefix}_Length", pk_info.length)
            e_w = add_param(f"{prefix}_Width", pk_info.width)
            e_d = add_param(f"{prefix}_Depth", pk_info.depth)
            sk_p = _add_rect_sketch(
                body, f"{prefix}_Sketch", xy, z_top,
                pk_info.x_min, pk_info.y_min, pk_info.length, pk_info.width,
                e_x, e_y, e_l, e_w,
            )
            sk_p.setExpression("AttachmentOffset.Base.z", e_z_top)
            sketches.append(sk_p)
            pk_feat = body.newObject("PartDesign::Pocket", prefix)
            pk_feat.Profile = sk_p
            pk_feat.Type = "Length"
            pk_feat.Length = pk_info.depth
            pk_feat.setExpression("Length", e_d)
            doc.recompute()

        # Hide sketches in GUI so the part looks clean immediately
        for sk in sketches:
            if getattr(sk, "ViewObject", None) is not None:
                sk.ViewObject.Visibility = False

        # Hard geometric verification gate against original B-rep
        rebuilt_shape = body.Shape
        if rebuilt_shape.isNull() or not rebuilt_shape.Solids or not rebuilt_shape.isValid():
            raise ValueError("Rebuilt parametric Body failed OCCT validity check")
        diff, how = parametric_fc.compare_solids(rebuilt_shape, orig_shape)
        orig_vol = max(float(orig_shape.Volume), 1e-12)
        rel_err = float(diff) / orig_vol
        if rel_err > rel_tol:
            raise ValueError(
                f"Geometric verification failed: original={orig_vol:.4f} mm^3, "
                f"rebuilt={rebuilt_shape.Volume:.4f} mm^3, diff={diff:.4f} mm^3 ({100.0 * rel_err:.3f}%)"
            )

        if getattr(source_obj, "ViewObject", None) is not None:
            source_obj.ViewObject.Visibility = False
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise

    return {
        "ok": True,
        "body": body,
        "sheet": sheet,
        "plan": plan,
        "parameters": created_params,
        "sketches_dof": {sk.Name: sk.DoF for sk in sketches},
        "original_volume_mm3": float(orig_shape.Volume),
        "rebuilt_volume_mm3": float(rebuilt_shape.Volume),
        "diff_mm3": float(diff),
        "rel_err": float(rel_err),
        "compare_method": how,
    }
