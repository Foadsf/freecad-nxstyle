# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Synchronous Modeling UI and OCCT B-rep operations.

Provides direct face editing that works on both history-based PartDesign bodies
and history-free imported solids (.prt / STEP):
- NXStyle_PullFace     (Pull Face)
- NXStyle_OffsetRegion (Offset Region)
- NXStyle_ReplaceFace  (Replace Face)
- NXStyle_ResizeHole   (Resize Face / Hole)
"""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import face_finder_core as ff_core
from . import sync_core as core
from .block_ui import BlockDialog, LengthField
from .qt import QtWidgets


def _outward_plane_normal(shape, face):
    """Return unit outward normal of a planar ``face`` on ``shape``."""
    u0, u1, v0, v1 = face.ParameterRange
    um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
    n = face.normalAt(um, vm)
    if n.Length < 1e-12:
        raise ValueError("Degenerate face normal")
    n.normalize()
    pt = face.valueAt(um, vm)
    eps = max(min(shape.BoundBox.DiagonalLength * 1e-4, 0.05), 1e-4)
    try:
        if shape.isInside(pt + n * eps, 1e-6, False):
            n = n * -1.0
    except Exception:
        pass
    return n


def apply_pull_face(shape, faces, distance: float):
    """Extend (+distance) or recede (-distance) planar face(s) along outward normal."""
    if not faces:
        raise ValueError("Select at least one planar face")
    dist = float(distance)
    problems = core.validate_pull_face(dist, len(faces))
    if problems:
        raise ValueError("; ".join(problems))

    res = shape.copy()
    eps = max(min(shape.BoundBox.DiagonalLength * 1e-4, 0.05), 1e-4)
    for face in faces:
        if face.Surface.__class__.__name__ != "Plane":
            raise ValueError("Pull Face requires planar face(s)")
        n = _outward_plane_normal(shape, face)
        if dist > 0.0:
            prism = face.extrude(n * dist)
            res = res.fuse(prism)
        else:
            start_face = face.copy()
            start_face.translate(n * eps)
            prism = start_face.extrude(n * (dist - eps))
            res = res.cut(prism)
    res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Pull Face produced an invalid solid")
    return res


def apply_offset_region(shape, faces, distance: float):
    """Offset selected face(s) along their outward normals (planar or curved)."""
    if not faces:
        raise ValueError("Select at least one face")
    dist = float(distance)
    problems = core.validate_offset_region(dist, len(faces))
    if problems:
        raise ValueError("; ".join(problems))

    planar = [f for f in faces if f.Surface.__class__.__name__ == "Plane"]
    curved = [f for f in faces if f.Surface.__class__.__name__ != "Plane"]
    res = shape.copy()
    if planar:
        res = apply_pull_face(res, planar, dist)
    for face in curved:
        # Curved faces: build a solid shell thickness via OCCT makeOffsetShape
        thick = face.makeOffsetShape(dist, 1e-3, fill=True)
        res = res.fuse(thick) if dist > 0.0 else res.cut(thick)
        res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Offset Region produced an invalid solid")
    return res


def apply_replace_face(shape, source_face, target_face, offset: float = 0.0):
    """Trim or extend ``shape`` cleanly from planar ``source_face`` to planar ``target_face``."""
    import Part

    problems = core.validate_replace_face(offset, source_face is not None, target_face is not None)
    if problems:
        raise ValueError("; ".join(problems))
    if source_face.Surface.__class__.__name__ != "Plane":
        raise ValueError("Replace Face source face must be planar")
    if target_face.Surface.__class__.__name__ != "Plane":
        raise ValueError("Replace Face target face must be planar")

    n_s = _outward_plane_normal(shape, source_face)
    tu0, tu1, tv0, tv1 = target_face.ParameterRange
    n_t = target_face.normalAt(0.5 * (tu0 + tu1), 0.5 * (tv0 + tv1))
    n_t.normalize()
    if n_t.dot(n_s) < 0.0:
        n_t = n_t * -1.0
    p_t = target_face.valueAt(0.5 * (tu0 + tu1), 0.5 * (tv0 + tv1)) + n_t * float(offset)

    # Signed distances of source_face vertices relative to the target plane:
    # < 0 means vertex is behind target plane (needs extension);
    # > 0 means vertex is ahead of target plane (needs trimming).
    dists = [(v.Point - p_t).dot(n_t) for v in source_face.Vertexes]
    s_min = min(dists)
    s_max = max(dists)

    diag = max(shape.BoundBox.DiagonalLength, 100.0)
    margin = diag * 0.5 + abs(s_min) + abs(s_max) + 10.0
    eps = max(min(diag * 1e-4, 0.05), 1e-4)

    # Large half-space box on the +n_t side of the target plane
    ref = App.Vector(1, 0, 0) if abs(n_t.x) < 0.9 else App.Vector(0, 1, 0)
    u_ax = n_t.cross(ref)
    u_ax.normalize()
    v_ax = n_t.cross(u_ax)
    v_ax.normalize()
    span = diag * 4.0 + abs(s_min) + abs(s_max) + 20.0
    corners = [
        p_t + u_ax * (-span) + v_ax * (-span),
        p_t + u_ax * (span) + v_ax * (-span),
        p_t + u_ax * (span) + v_ax * (span),
        p_t + u_ax * (-span) + v_ax * (span),
    ]
    plane_wire = Part.makePolygon(corners + [corners[0]])
    plane_face = Part.Face(plane_wire)
    pos_half = plane_face.extrude(n_t * span)

    res = shape.copy()
    if s_min < -1e-6:
        ext_len = (-s_min) + margin
        add_prism = source_face.extrude(n_s * ext_len)
        add_solid = add_prism.cut(pos_half)
        if not add_solid.isNull() and add_solid.Solids:
            res = res.fuse(add_solid)
    if s_max > 1e-6:
        trim_len = s_max + margin
        start_face = source_face.copy()
        start_face.translate(n_s * eps)
        sub_prism = start_face.extrude(n_s * -(trim_len + eps))
        trim_solid = sub_prism.common(pos_half)
        if not trim_solid.isNull() and trim_solid.Solids:
            res = res.cut(trim_solid)

    res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Replace Face produced an invalid solid")
    return res


def apply_resize_cylinder(shape, face, target_diameter: float):
    """Resize a cylindrical hole or boss directly on ``shape``."""
    import Part

    if face.Surface.__class__.__name__ != "Cylinder":
        raise ValueError("Resize Hole / Cylinder requires a cylindrical face")
    r_cur = float(face.Surface.Radius)
    cur_diam = 2.0 * r_cur
    problems = core.validate_resize_cylinder(cur_diam, float(target_diameter))
    if problems:
        raise ValueError("; ".join(problems))

    axis = App.Vector(face.Surface.Axis)
    axis.normalize()
    center = App.Vector(face.Surface.Center)

    # Determine whether this cylinder is a hole (normal points inward toward axis)
    u0, u1, v0, v1 = face.ParameterRange
    um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
    p_mid = face.valueAt(um, vm)
    n_out = face.normalAt(um, vm)
    n_out.normalize()
    eps = max(min(shape.BoundBox.DiagonalLength * 1e-4, 0.05), 1e-4)
    try:
        if shape.isInside(p_mid + n_out * eps, 1e-6, False):
            n_out = n_out * -1.0
    except Exception:
        pass
    rel = p_mid - center
    radial = rel - axis * rel.dot(axis)
    is_hole = n_out.dot(radial) < 0.0

    # Axial extent of the cylindrical face
    t_vals = [(v.Point - center).dot(axis) for v in face.Vertexes]
    if not t_vals:
        t_vals = [v0, v1]
    t_min, t_max = min(t_vals), max(t_vals)
    height = t_max - t_min
    if height <= 1e-6:
        raise ValueError("Cylindrical face has zero axial height")

    op, r_in, r_out = core.cylinder_resize_action(cur_diam, float(target_diameter), is_hole)
    pad = eps if op == "cut" else 0.0
    base = center + axis * (t_min - pad)
    h = height + 2.0 * pad
    tool = Part.makeCylinder(r_out, h, base, axis)
    if r_in > 1e-9:
        inner = Part.makeCylinder(r_in, h + 2.0 * eps, base - axis * eps, axis)
        tool = tool.cut(inner)

    res = shape.fuse(tool) if op == "fuse" else shape.cut(tool)
    res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Resize Hole / Cylinder produced an invalid solid")
    return res


def apply_resize_blend(shape, face, target_radius: float):
    """Resize a cylindrical edge blend (fillet) directly on ``shape`` (STEP / .prt / Body)."""
    if face.Surface.__class__.__name__ != "Cylinder":
        raise ValueError("Resize Blend requires a cylindrical fillet face")
    r_cur = float(face.Surface.Radius)
    problems = core.validate_resize_blend(r_cur, float(target_radius))
    if problems:
        raise ValueError("; ".join(problems))

    axis = App.Vector(face.Surface.Axis)
    axis.normalize()
    com = App.Vector(face.CenterOfMass)

    defeatured = shape.defeaturing([face])
    if defeatured.isNull() or not defeatured.Solids or not defeatured.isValid():
        raise ValueError("Could not strip existing blend face cleanly via OCCT defeaturing")

    # Locate the recreated sharp edge parallel to the original blend axis and closest to its midpoint
    best_edge = None
    best_dist = float("inf")
    for edge in defeatured.Edges:
        if edge.Curve.__class__.__name__ != "Line":
            continue
        p0 = edge.valueAt(edge.FirstParameter)
        p1 = edge.valueAt(edge.LastParameter)
        edir = p1 - p0
        if edir.Length < 1e-6:
            continue
        edir.normalize()
        if abs(edir.dot(axis)) < 0.995:
            continue
        emid = edge.CenterOfMass
        dist = (emid - com).Length
        if dist < best_dist:
            best_dist = dist
            best_edge = edge

    if best_edge is None:
        raise ValueError("Could not locate recreated sharp edge after stripping blend")

    res = defeatured.makeFillet(float(target_radius), [best_edge])
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError(f"Resize Blend to R={target_radius:g} mm produced an invalid solid")
    return res


def _selected_object_and_faces():
    sels = Gui.Selection.getSelectionEx("", 0)
    faces = []
    owner = None
    for sel in sels:
        for sub_name, sub in zip(sel.SubElementNames, sel.SubObjects):
            if getattr(sub, "ShapeType", "") == "Face":
                faces.append((sel.Object, sub, sub_name))
                if owner is None:
                    owner = sel.Object
    return owner, faces


class ParametricPullFaceProxy:
    """Live parametric Synchronous Pull Face / Offset Region feature (works on STEP/.prt solids)."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "Synchronous", "Source solid to direct-edit")
        if "FaceNames" not in obj.PropertiesList:
            obj.addProperty("App::PropertyStringList", "FaceNames", "Synchronous", "Sub-face names on Base")
        if "Distance" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "Distance", "Synchronous", "Signed normal pull/offset distance (mm)")
        if "Mode" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "Mode", "Synchronous", "'pull_face' or 'offset_region'")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or getattr(obj.Base, "Shape", None) is None or obj.Base.Shape.isNull():
            return
        faces = [obj.Base.Shape.getElement(nm) for nm in (obj.FaceNames or []) if nm]
        if not faces:
            return
        if obj.Mode == "offset_region":
            obj.Shape = apply_offset_region(obj.Base.Shape, faces, float(obj.Distance))
        else:
            obj.Shape = apply_pull_face(obj.Base.Shape, faces, float(obj.Distance))


class ParametricResizeHoleProxy:
    """Live parametric Synchronous Resize Hole / Cylinder feature (works on STEP/.prt solids)."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "Synchronous", "Source solid to direct-edit")
        if "FaceName" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "FaceName", "Synchronous", "Cylindrical sub-face name on Base")
        if "TargetDiameter" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "TargetDiameter", "Synchronous", "Target hole/boss diameter (mm)")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or getattr(obj.Base, "Shape", None) is None or obj.Base.Shape.isNull():
            return
        if not obj.FaceName:
            return
        face = obj.Base.Shape.getElement(obj.FaceName)
        obj.Shape = apply_resize_cylinder(obj.Base.Shape, face, float(obj.TargetDiameter))


class ParametricReplaceFaceProxy:
    """Live parametric Synchronous Replace Face feature (works on STEP/.prt solids)."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "Synchronous", "Source solid to direct-edit")
        if "SourceFace" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "SourceFace", "Synchronous", "Source face name on Base")
        if "TargetObject" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "TargetObject", "Synchronous", "Object owning replacement plane")
        if "TargetFace" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "TargetFace", "Synchronous", "Target face name on TargetObject")
        if "Offset" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "Offset", "Synchronous", "Offset from replacement plane (mm)")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or obj.TargetObject is None:
            return
        sface = obj.Base.Shape.getElement(obj.SourceFace)
        tface = obj.TargetObject.Shape.getElement(obj.TargetFace)
        obj.Shape = apply_replace_face(obj.Base.Shape, sface, tface, float(obj.Offset))


class ParametricResizeBlendProxy:
    """Live parametric Synchronous Resize Blend feature (works on STEP/.prt solids)."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "Synchronous", "Source solid to direct-edit")
        if "FaceName" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "FaceName", "Synchronous", "Blend face name on Base")
        if "TargetRadius" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "TargetRadius", "Synchronous", "Target blend radius (mm)")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or getattr(obj.Base, "Shape", None) is None or obj.Base.Shape.isNull():
            return
        if not obj.FaceName:
            return
        face = obj.Base.Shape.getElement(obj.FaceName)
        obj.Shape = apply_resize_blend(obj.Base.Shape, face, float(obj.TargetRadius))


def create_parametric_resize_blend(doc, base_obj, face_name: str, target_radius: float):
    """Create a live parametric Resize Blend feature over ``base_obj``."""
    doc.openTransaction("Resize Blend")
    try:
        obj = doc.addObject("Part::FeaturePython", "ResizeBlend")
        ParametricResizeBlendProxy(obj)
        obj.Label = "Resize Blend"
        obj.Base = base_obj
        obj.FaceName = str(face_name)
        obj.TargetRadius = float(target_radius)
        if getattr(base_obj, "ViewObject", None) is not None:
            base_obj.ViewObject.Visibility = False
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Solids or not obj.Shape.isValid():
            raise ValueError("Resize Blend produced an invalid solid")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


def create_parametric_pull_face(doc, base_obj, face_names: list[str], distance: float, mode: str = "pull_face"):
    """Create a live parametric Pull Face or Offset Region feature over ``base_obj``."""
    feat_name = "OffsetRegion" if mode == "offset_region" else "PullFace"
    label = "Offset Region" if mode == "offset_region" else "Pull Face"
    doc.openTransaction(label)
    try:
        obj = doc.addObject("Part::FeaturePython", feat_name)
        ParametricPullFaceProxy(obj)
        obj.Label = label
        obj.Base = base_obj
        obj.FaceNames = list(face_names)
        obj.Distance = float(distance)
        obj.Mode = mode
        if getattr(base_obj, "ViewObject", None) is not None:
            base_obj.ViewObject.Visibility = False
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Solids or not obj.Shape.isValid():
            raise ValueError(f"{label} produced an invalid solid")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


def create_parametric_resize_hole(doc, base_obj, face_name: str, target_diameter: float):
    """Create a live parametric Resize Hole / Cylinder feature over ``base_obj``."""
    doc.openTransaction("Resize Hole")
    try:
        obj = doc.addObject("Part::FeaturePython", "ResizeHole")
        ParametricResizeHoleProxy(obj)
        obj.Label = "Resize Hole"
        obj.Base = base_obj
        obj.FaceName = str(face_name)
        obj.TargetDiameter = float(target_diameter)
        if getattr(base_obj, "ViewObject", None) is not None:
            base_obj.ViewObject.Visibility = False
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Solids or not obj.Shape.isValid():
            raise ValueError("Resize Hole produced an invalid solid")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


def create_parametric_replace_face(doc, base_obj, source_face_name: str, target_obj, target_face_name: str, offset: float = 0.0):
    """Create a live parametric Replace Face feature over ``base_obj``."""
    doc.openTransaction("Replace Face")
    try:
        obj = doc.addObject("Part::FeaturePython", "ReplaceFace")
        ParametricReplaceFaceProxy(obj)
        obj.Label = "Replace Face"
        obj.Base = base_obj
        obj.SourceFace = str(source_face_name)
        obj.TargetObject = target_obj
        obj.TargetFace = str(target_face_name)
        obj.Offset = float(offset)
        if getattr(base_obj, "ViewObject", None) is not None:
            base_obj.ViewObject.Visibility = False
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Solids or not obj.Shape.isValid():
            raise ValueError("Replace Face produced an invalid solid")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


def apply_make_coplanar(shape, move_face, target_face, offset: float = 0.0):
    """Make ``move_face`` coplanar with ``target_face`` (plus optional normal ``offset``).

    If normals are parallel (within 0.5 deg), computes exact signed pull distance along
    the moving face's outward normal and delegates to ``apply_pull_face``; otherwise falls
    back to ``apply_replace_face`` so tilted planar faces also align seamlessly.
    """
    if move_face.Surface.__class__.__name__ != "Plane" or target_face.Surface.__class__.__name__ != "Plane":
        raise ValueError("Make Coplanar requires two planar faces")
    mn = _outward_plane_normal(shape, move_face)
    tn = _outward_plane_normal(shape, target_face)
    mo = move_face.CenterOfMass
    to = target_face.CenterOfMass
    is_par, dist = core.coplanar_shift_distance(
        (mo.x, mo.y, mo.z), (mn.x, mn.y, mn.z),
        (to.x, to.y, to.z), (tn.x, tn.y, tn.z),
        offset=offset,
    )
    if is_par:
        if abs(dist) < 1e-6:
            return shape.copy()
        return apply_pull_face(shape, [move_face], dist)
    return apply_replace_face(shape, move_face, target_face, offset=offset)


def apply_make_coaxial(shape, move_cyl_face, target_cyl_face):
    """Relocate a cylindrical hole or boss ``move_cyl_face`` so its axis is coaxial with ``target_cyl_face``."""
    import Part

    if move_cyl_face.Surface.__class__.__name__ != "Cylinder" or target_cyl_face.Surface.__class__.__name__ != "Cylinder":
        raise ValueError("Make Coaxial requires two cylindrical faces")
    mc = move_cyl_face.Surface.Center
    ma = move_cyl_face.Surface.Axis
    tc = target_cyl_face.Surface.Center
    ta = target_cyl_face.Surface.Axis
    shift_xyz = core.coaxial_radial_shift(
        (mc.x, mc.y, mc.z), (ma.x, ma.y, ma.z),
        (tc.x, tc.y, tc.z), (ta.x, ta.y, ta.z),
    )
    shift = App.Vector(*shift_xyz)
    if shift.Length < 1e-6:
        return shape.copy()

    # Determine whether moving cylinder is a hole (concave) or boss (convex)
    u0, u1, v0, v1 = move_cyl_face.ParameterRange
    pt = move_cyl_face.valueAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
    out_n = _outward_plane_normal(shape, move_cyl_face)
    axis_u = App.Vector(ma.x, ma.y, ma.z)
    axis_u.normalize()
    rad_vec = pt - mc
    rad_vec = rad_vec - axis_u * rad_vec.dot(axis_u)
    is_hole = out_n.dot(rad_vec) < 0.0
    radius = float(move_cyl_face.Surface.Radius)

    # Measure axial span of moving face along axis
    vs = [v.Point for v in move_cyl_face.Vertexes]
    t_vals = [(p - mc).dot(axis_u) for p in vs] if vs else [v0, v1]
    t_min, t_max = min(t_vals), max(t_vals)
    span = max(t_max - t_min, 1.0)

    # 1) Defeature original hole/boss (include circular end-cap face for blind holes/bosses)
    cyl_circles = {
        (round(e.CenterOfMass.x, 3), round(e.CenterOfMass.y, 3), round(e.CenterOfMass.z, 3))
        for e in move_cyl_face.Edges
        if e.Curve.__class__.__name__ == "Circle"
    }
    caps = []
    for f in shape.Faces:
        if (
            f.Surface.__class__.__name__ == "Plane"
            and len(f.Wires) == 1
            and len(f.Edges) == 1
            and f.Edges[0].Curve.__class__.__name__ == "Circle"
        ):
            ec = f.Edges[0].CenterOfMass
            if (round(ec.x, 3), round(ec.y, 3), round(ec.z, 3)) in cyl_circles:
                caps.append(f)
    cleaned = shape.defeaturing([move_cyl_face] + caps)
    if cleaned.isNull() or not cleaned.Solids:
        raise ValueError("Could not defeature original cylinder before Make Coaxial relocation")

    # 2) Re-create cylinder at shifted coaxial center
    pad = 0.5 if is_hole else 0.0
    new_base = mc + shift + axis_u * (t_min - pad)
    cyl = Part.makeCylinder(radius, span + 2.0 * pad, new_base, axis_u)
    result = cleaned.cut(cyl) if is_hole else cleaned.fuse(cyl)
    result = result.removeSplitter()
    if result.isNull() or not result.Solids or not result.isValid():
        raise ValueError("Make Coaxial produced an invalid solid")
    return result


class ParametricMakeCoplanarProxy:
    """Live parametric Synchronous Make Coplanar feature."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "Synchronous", "Source solid to direct-edit")
        if "MoveFace" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "MoveFace", "Synchronous", "Moving planar face name on Base")
        if "TargetObject" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "TargetObject", "Synchronous", "Object owning target reference plane")
        if "TargetFace" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "TargetFace", "Synchronous", "Target planar face name")
        if "Offset" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "Offset", "Synchronous", "Optional coplanar offset (mm)")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or obj.TargetObject is None:
            return
        mface = obj.Base.Shape.getElement(obj.MoveFace)
        tface = obj.TargetObject.Shape.getElement(obj.TargetFace)
        obj.Shape = apply_make_coplanar(obj.Base.Shape, mface, tface, float(obj.Offset))


class ParametricMakeCoaxialProxy:
    """Live parametric Synchronous Make Coaxial feature."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "Synchronous", "Source solid to direct-edit")
        if "MoveFace" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "MoveFace", "Synchronous", "Moving cylindrical face name on Base")
        if "TargetObject" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "TargetObject", "Synchronous", "Object owning target axis cylinder")
        if "TargetFace" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "TargetFace", "Synchronous", "Target cylindrical face name")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or obj.TargetObject is None:
            return
        mface = obj.Base.Shape.getElement(obj.MoveFace)
        tface = obj.TargetObject.Shape.getElement(obj.TargetFace)
        obj.Shape = apply_make_coaxial(obj.Base.Shape, mface, tface)


def create_parametric_make_coplanar(doc, base_obj, move_face_name: str, target_obj, target_face_name: str, offset: float = 0.0):
    """Create a live parametric Make Coplanar feature over ``base_obj``."""
    doc.openTransaction("Make Coplanar")
    try:
        obj = doc.addObject("Part::FeaturePython", "MakeCoplanar")
        ParametricMakeCoplanarProxy(obj)
        obj.Label = "Make Coplanar"
        obj.Base = base_obj
        obj.MoveFace = str(move_face_name)
        obj.TargetObject = target_obj
        obj.TargetFace = str(target_face_name)
        obj.Offset = float(offset)
        if getattr(base_obj, "ViewObject", None) is not None:
            base_obj.ViewObject.Visibility = False
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Solids or not obj.Shape.isValid():
            raise ValueError("Make Coplanar produced an invalid solid")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


def create_parametric_make_coaxial(doc, base_obj, move_face_name: str, target_obj, target_face_name: str):
    """Create a live parametric Make Coaxial feature over ``base_obj``."""
    doc.openTransaction("Make Coaxial")
    try:
        obj = doc.addObject("Part::FeaturePython", "MakeCoaxial")
        ParametricMakeCoaxialProxy(obj)
        obj.Label = "Make Coaxial"
        obj.Base = base_obj
        obj.MoveFace = str(move_face_name)
        obj.TargetObject = target_obj
        obj.TargetFace = str(target_face_name)
        if getattr(base_obj, "ViewObject", None) is not None:
            base_obj.ViewObject.Visibility = False
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Solids or not obj.Shape.isValid():
            raise ValueError("Make Coaxial produced an invalid solid")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


def find_similar_faces(shape, seed_face_name: str, mode: str = "equal_radius_holes") -> list[str]:
    """Use Analytical Face Finder on ``shape`` from ``seed_face_name``."""
    descs = ff_core.extract_face_descriptors_occt(shape)
    by_name = {d.name: d for d in descs}
    seed = by_name.get(seed_face_name)
    if seed is None:
        return []
    if mode == "equal_radius_holes":
        return ff_core.find_equal_radius_faces(seed, descs, match_concavity=True, holes_only=True)
    if mode == "equal_radius_blends":
        return ff_core.find_equal_radius_faces(seed, descs, match_concavity=True, holes_only=False)
    if mode == "coplanar":
        return ff_core.find_coplanar_faces(seed, descs)
    if mode == "parallel":
        return ff_core.find_parallel_faces(seed, descs)
    if mode == "coaxial":
        return ff_core.find_coaxial_faces(seed, descs)
    raise ValueError(f"Unknown Face Finder mode {mode!r}")


def apply_resize_equal_holes(shape, seed_face_name: str, target_diameter: float):
    """Find all equal-radius holes matching ``seed_face_name`` and resize every one to ``target_diameter``."""
    matches = find_similar_faces(shape, seed_face_name, mode="equal_radius_holes")
    if not matches:
        raise ValueError(f"No cylindrical holes matched {seed_face_name}")
    # Snapshot original hole descriptors before sequential edits alter face indices
    targets = []
    for name in matches:
        f = shape.getElement(name)
        c = f.Surface.Center
        ax = f.Surface.Axis
        targets.append((App.Vector(c.x, c.y, c.z), App.Vector(ax.x, ax.y, ax.z), float(f.Surface.Radius)))
    cur = shape
    for c_orig, ax_orig, r_orig in targets:
        best_f = None
        for f in cur.Faces:
            if f.Surface.__class__.__name__ != "Cylinder":
                continue
            if abs(float(f.Surface.Radius) - r_orig) > 1e-2:
                continue
            if (f.Surface.Center - c_orig).Length < 0.5 and abs(f.Surface.Axis.dot(ax_orig)) > 0.999:
                best_f = f
                break
        if best_f is not None:
            cur = apply_resize_cylinder(cur, best_f, float(target_diameter))
    return cur, len(targets)


class PullFacePanel:
    def __init__(self, owner, faces, face_names=None, mode: str = "pull_face"):
        self.doc = App.ActiveDocument
        self.owner = owner
        self.faces = list(faces)
        self.face_names = list(face_names or [])
        self.mode = mode
        title = "Offset Region" if mode == "offset_region" else "Pull Face"
        dlg = BlockDialog(title)
        self.form = dlg
        sec = dlg.add_section("Face")
        sec.add_widget(QtWidgets.QLabel(f"{owner.Label}: {len(self.faces)} face(s) selected"))
        sec_d = dlg.add_section("Distance (Parametric)")
        self.distance = LengthField("nxSyncDistance", minimum=-1e6, maximum=1e6)
        self.distance.set_value_mm(5.0)
        sec_d.add_row("Distance", self.distance)
        dlg.finish()

    def accept(self):
        dist = self.distance.value_mm()
        try:
            create_parametric_pull_face(self.doc, self.owner, self.face_names, dist, mode=self.mode)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Synchronous Modeling", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class ReplaceFacePanel:
    def __init__(self, owner, source_face, source_name, target_obj, target_face, target_name):
        self.doc = App.ActiveDocument
        self.owner = owner
        self.source_face = source_face
        self.source_name = source_name
        self.target_obj = target_obj
        self.target_face = target_face
        self.target_name = target_name
        dlg = BlockDialog("Replace Face")
        self.form = dlg
        sec = dlg.add_section("Faces")
        sec.add_widget(QtWidgets.QLabel(f"Source solid: {owner.Label} ({source_name})"))
        sec.add_widget(QtWidgets.QLabel(f"Target plane: {target_obj.Label} ({target_name})"))
        sec_o = dlg.add_section("Offset (Parametric)")
        self.offset = LengthField("nxReplaceOffset", minimum=-1e6, maximum=1e6)
        self.offset.set_value_mm(0.0)
        sec_o.add_row("Offset", self.offset)
        dlg.finish()

    def accept(self):
        try:
            create_parametric_replace_face(
                self.doc, self.owner, self.source_name, self.target_obj, self.target_name, self.offset.value_mm()
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Replace Face", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class ResizeHolePanel:
    def __init__(self, owner, face, face_name):
        self.doc = App.ActiveDocument
        self.owner = owner
        self.face = face
        self.face_name = face_name
        cur_d = 2.0 * float(face.Surface.Radius)
        dlg = BlockDialog("Resize Face / Hole")
        self.form = dlg
        sec = dlg.add_section("Cylinder (Parametric)")
        sec.add_row("Current Diameter", QtWidgets.QLabel(f"{cur_d:.4f} mm"))
        self.diameter = LengthField("nxResizeDiameter", minimum=0.01, maximum=1e6)
        self.diameter.set_value_mm(cur_d + 2.0)
        sec.add_row("Target Diameter", self.diameter)
        dlg.finish()

    def accept(self):
        try:
            create_parametric_resize_hole(self.doc, self.owner, self.face_name, self.diameter.value_mm())
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Resize Hole", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class PullFaceCommand:
    def GetResources(self):
        return {
            "MenuText": "Pull Face",
            "ToolTip": "Live parametric direct-edit of planar face(s) along their outward normal on any solid (STEP / .prt / Body)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        owner, triples = _selected_object_and_faces()
        picked = [(f, nm) for o, f, nm in triples if o is owner]
        if owner is None or not picked:
            Gui.getMainWindow().statusBar().showMessage("Pull Face: select one or more planar faces first", 4000)
            return None
        panel = PullFacePanel(owner, [f for f, _ in picked], [nm for _, nm in picked], mode="pull_face")
        Gui.Control.showDialog(panel)
        return panel


class OffsetRegionCommand:
    def GetResources(self):
        return {
            "MenuText": "Offset Region",
            "ToolTip": "Live parametric offset of selected face region(s) along outward normals (STEP / .prt / Body)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        owner, triples = _selected_object_and_faces()
        picked = [(f, nm) for o, f, nm in triples if o is owner]
        if owner is None or not picked:
            Gui.getMainWindow().statusBar().showMessage("Offset Region: select one or more faces first", 4000)
            return None
        panel = PullFacePanel(owner, [f for f, _ in picked], [nm for _, nm in picked], mode="offset_region")
        Gui.Control.showDialog(panel)
        return panel


class ReplaceFaceCommand:
    def GetResources(self):
        return {
            "MenuText": "Replace Face",
            "ToolTip": "Live parametric trim or extend of a solid face to a target replacement plane (STEP / .prt / Body)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        owner, triples = _selected_object_and_faces()
        if len(triples) < 2:
            Gui.getMainWindow().statusBar().showMessage(
                "Replace Face: select the source face first, then the target replacement face", 4000
            )
            return None
        panel = ReplaceFacePanel(
            triples[0][0], triples[0][1], triples[0][2],
            triples[1][0], triples[1][1], triples[1][2],
        )
        Gui.Control.showDialog(panel)
        return panel


class ResizeHoleCommand:
    def GetResources(self):
        return {
            "MenuText": "Resize Face / Hole",
            "ToolTip": "Live parametric diameter resize of a cylindrical hole or boss (STEP / .prt / Body)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        owner, triples = _selected_object_and_faces()
        cyl = [(o, f, nm) for o, f, nm in triples if f.Surface.__class__.__name__ == "Cylinder"]
        if not cyl:
            Gui.getMainWindow().statusBar().showMessage(
                "Resize Face / Hole: select a cylindrical hole or boss face first", 4000
            )
            return None
        panel = ResizeHolePanel(cyl[0][0], cyl[0][1], cyl[0][2])
        Gui.Control.showDialog(panel)
        return panel


class ResizeBlendPanel:
    def __init__(self, owner, face, face_name):
        self.doc = App.ActiveDocument
        self.owner = owner
        self.face = face
        self.face_name = face_name
        cur_r = float(face.Surface.Radius)
        dlg = BlockDialog("Resize Blend")
        self.form = dlg
        sec = dlg.add_section("Blend (Parametric)")
        sec.add_row("Current Radius", QtWidgets.QLabel(f"{cur_r:.4f} mm"))
        self.radius = LengthField("nxResizeBlendRadius", minimum=0.01, maximum=1e6)
        self.radius.set_value_mm(cur_r + 1.0)
        sec.add_row("Target Radius", self.radius)
        dlg.finish()

    def accept(self):
        try:
            create_parametric_resize_blend(self.doc, self.owner, self.face_name, self.radius.value_mm())
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Resize Blend", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class ResizeBlendCommand:
    def GetResources(self):
        return {
            "MenuText": "Resize Blend",
            "ToolTip": "Live parametric radius resize of an existing cylindrical edge blend on any solid (STEP / .prt / Body)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        owner, triples = _selected_object_and_faces()
        cyl = [(o, f, nm) for o, f, nm in triples if f.Surface.__class__.__name__ == "Cylinder"]
        if not cyl:
            Gui.getMainWindow().statusBar().showMessage(
                "Resize Blend: select a cylindrical fillet blend face first", 4000
            )
            return None
        panel = ResizeBlendPanel(cyl[0][0], cyl[0][1], cyl[0][2])
        Gui.Control.showDialog(panel)
        return panel


class MakeCoplanarPanel:
    def __init__(self, move_owner, move_face_name, target_owner, target_face_name):
        self.doc = App.ActiveDocument
        self.move_owner = move_owner
        self.move_face_name = move_face_name
        self.target_owner = target_owner
        self.target_face_name = target_face_name
        dlg = BlockDialog("Make Coplanar")
        self.form = dlg
        sec = dlg.add_section("Coplanar Relation (Parametric)")
        sec.add_row("Moving Face", QtWidgets.QLabel(f"{move_owner.Label}.{move_face_name}"))
        sec.add_row("Target Plane", QtWidgets.QLabel(f"{target_owner.Label}.{target_face_name}"))
        self.offset = LengthField("nxMakeCoplanarOffset", minimum=-1e6, maximum=1e6)
        self.offset.set_value_mm(0.0)
        sec.add_row("Offset", self.offset)
        dlg.finish()

    def accept(self):
        try:
            create_parametric_make_coplanar(
                self.doc, self.move_owner, self.move_face_name,
                self.target_owner, self.target_face_name, self.offset.value_mm(),
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Make Coplanar", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class MakeCoplanarCommand:
    def GetResources(self):
        return {
            "MenuText": "Make Coplanar",
            "ToolTip": "Live parametric Synchronous Modeling relation: align a moving planar face coplanar with a target reference face",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        _owner, triples = _selected_object_and_faces()
        planar = [(o, f, nm) for o, f, nm in triples if f.Surface.__class__.__name__ == "Plane"]
        if len(planar) < 2:
            Gui.getMainWindow().statusBar().showMessage(
                "Make Coplanar: select moving planar face first, then target planar face", 4000
            )
            return None
        panel = MakeCoplanarPanel(planar[0][0], planar[0][2], planar[1][0], planar[1][2])
        Gui.Control.showDialog(panel)
        return panel


class MakeCoaxialCommand:
    def GetResources(self):
        return {
            "MenuText": "Make Coaxial",
            "ToolTip": "Live parametric Synchronous Modeling relation: move a cylindrical hole or boss coaxial with a target cylinder",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        _owner, triples = _selected_object_and_faces()
        cyl = [(o, f, nm) for o, f, nm in triples if f.Surface.__class__.__name__ == "Cylinder"]
        if len(cyl) < 2:
            Gui.getMainWindow().statusBar().showMessage(
                "Make Coaxial: select moving cylindrical face first, then target cylinder face", 4000
            )
            return None
        try:
            create_parametric_make_coaxial(App.ActiveDocument, cyl[0][0], cyl[0][2], cyl[1][0], cyl[1][2])
        except Exception as exc:
            QtWidgets.QMessageBox.warning(Gui.getMainWindow(), "Make Coaxial", str(exc))
            return None
        return True


COMMANDS = {
    "NXStyle_PullFace": PullFaceCommand(),
    "NXStyle_OffsetRegion": OffsetRegionCommand(),
    "NXStyle_ReplaceFace": ReplaceFaceCommand(),
    "NXStyle_ResizeHole": ResizeHoleCommand(),
    "NXStyle_ResizeBlend": ResizeBlendCommand(),
    "NXStyle_MakeCoplanar": MakeCoplanarCommand(),
    "NXStyle_MakeCoaxial": MakeCoaxialCommand(),
}
