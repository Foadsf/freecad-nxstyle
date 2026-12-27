# SPDX-License-Identifier: LGPL-2.1-or-later
"""The features behind NX's Synchronous Modeling and design commands that FreeCAD has no feature for.

One base class for all of them. What a feature works on decides where it lives:

- on a PartDesign Body it is a PartDesign::FeaturePython after the Body's tip: in the timeline, with the rollback
  bar, suppression, and whatever follows built on it;
- on a history-free solid (imported STEP or .prt) it is a Part::FeaturePython beside it, and the solid is hidden.

Picked faces and edges are App::PropertyLinkSub, so FreeCAD follows them through changes of the part. When a Body puts
another feature in front (reorder, insert, delete), the picks are found again there by their geometry.

No window is needed: files open, recompute and export with freecadcmd. Only ViewProvider touches the GUI, and only
when there is one. Without a view provider object FreeCAD never draws a Python feature: attach_view() is not optional.
"""

import FreeCAD as App

from . import direct_shape as shapes
from .feature_core import num

V = App.Vector


# ------------------------------------------------------------------ where things are
def body_of(obj):
    if obj is None:
        return None
    if obj.isDerivedFrom("PartDesign::Body"):
        return obj
    group = obj.getParentGeoFeatureGroup()
    return group if group is not None and group.isDerivedFrom("PartDesign::Body") else None


def frame(obj):
    """The placement of the coordinates obj.Shape is given in (its Body or Part, in the world)."""
    group = obj.getParentGeoFeatureGroup()
    return group.getGlobalPlacement() if group is not None else App.Placement()


def into(obj, target):
    """The matrix that takes coordinates of target.Shape to those of obj.Shape."""
    return frame(obj).inverse().multiply(frame(target)).toMatrix()


def element(obj, target, sub):
    """The picked element of another object, in obj's coordinates. sub "" stands for the whole object."""
    shape = target.getSubObject(sub) if sub else getattr(target, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError(f"{sub or 'the shape'} of {target.Label} no longer exists")
    return shape.transformed(into(obj, target), True)


def plane(obj, target, sub):
    """(point, normal) of a picked datum plane or planar face, in obj's coordinates."""
    if sub:
        face = element(obj, target, sub)
        if face.ShapeType != "Face" or shapes.kind(face) != "Plane":
            raise ValueError(f"{sub} of {target.Label} is not planar")
        p, u, v = shapes.point_on(face)
        return p, face.normalAt(u, v).normalize()
    m = App.Placement(into(obj, target)).multiply(target.Placement)
    return m.Base, m.Rotation.multVec(V(0, 0, 1))


def direction(obj, target, sub):
    """The unit vector a picked straight edge, planar face, cylinder or datum stands for."""
    if not sub:
        rot = App.Placement(into(obj, target)).multiply(target.Placement).Rotation
        line = "Line" in target.TypeId
        x_line = target.TypeId == "App::Line"            # an origin axis runs along its own x before FreeCAD 1.1's z
        if x_line:
            role = getattr(target, "Role", "")
            named = {"X_Axis": V(1, 0, 0), "Y_Axis": V(0, 1, 0), "Z_Axis": V(0, 0, 1)}.get(role)
            if named is not None:
                return App.Placement(into(obj, target)).Rotation.multVec(named)
        return rot.multVec(V(0, 0, 1)) if line or "Plane" in target.TypeId else rot.multVec(V(0, 0, 1))
    e = element(obj, target, sub)
    if e.ShapeType == "Edge" and type(e.Curve).__name__ == "Line":
        return (e.Vertexes[-1].Point - e.Vertexes[0].Point).normalize()
    if e.ShapeType == "Edge" and type(e.Curve).__name__ == "Circle":
        return V(e.Curve.Axis).normalize()
    if e.ShapeType == "Face" and shapes.kind(e) == "Plane":
        _p, u, v = shapes.point_on(e)
        return e.normalAt(u, v).normalize()
    if e.ShapeType == "Face" and hasattr(e.Surface, "Axis"):
        return V(e.Surface.Axis).normalize()
    raise ValueError(f"{sub} of {target.Label} gives no direction")


def links(value):
    """[(object, sub-name)] of a LinkSub or LinkSubList property."""
    if not value:
        return []
    if isinstance(value, tuple):
        value = [value]
    out = []
    for obj, subs in value:
        for sub in ([subs] if isinstance(subs, str) else subs) or [""]:
            out.append((obj, sub))
    return out


def _bare(shape):
    """The shape with its placement worked into its geometry. While a feature is computed FreeCAD puts the feature's
    own Placement in the place of the shape's: the result is where it belongs, and can still be moved."""
    place = shape.Placement
    if place.isIdentity():
        return shape
    shape = shape.copy()
    shape.Placement = App.Placement()
    shape.transformShape(place.toMatrix(), True)
    return shape


# ------------------------------------------------------------------ the features
class Feature:
    """Proxy of one feature kind. Subclasses give the properties and the shape."""

    TITLE = ""
    NAME = ""
    ICON = ""                  # the command whose icon the feature shows
    ELEMENTS = None            # the LinkSub with the picks on the part it changes; None: makes something of its own
    REFS = ()                  # (name, tip): picks that may lie anywhere (LinkSubListGlobal)
    PROPS = ()                 # (type, name, tip, default)

    def __init__(self, obj):
        obj.Proxy = self
        self.ensure(obj)

    @classmethod
    def ensure(cls, obj):
        have = set(obj.PropertiesList)
        if cls.ELEMENTS and cls.ELEMENTS not in have:
            obj.addProperty("App::PropertyLinkSub", cls.ELEMENTS, cls.TITLE, "What the feature changes")
        for name, tip in cls.REFS:
            if name not in have:
                obj.addProperty("App::PropertyLinkSubListGlobal", name, cls.TITLE, tip)
        for kind, name, tip, default in cls.PROPS:
            if name not in have:
                obj.addProperty(kind, name, cls.TITLE, tip)
                if kind == "App::PropertyEnumeration":
                    setattr(obj, name, list(default))
                else:
                    setattr(obj, name, default)

    # --- document events
    def onChanged(self, obj, prop):
        if prop == "BaseFeature" and self.ELEMENTS:
            self._rebase(obj)

    def _rebase(self, obj):
        """The Body put another feature in front: the same faces and edges, on that one. A feature just inserted has no
        shape yet, so what was picked is kept and looked up when this one is computed (_settle)."""
        new = getattr(obj, "BaseFeature", None)
        picks = getattr(obj, self.ELEMENTS, None)
        if new is None or not picks or picks[0] is None or picks[0] is new or obj.Document.Restoring:
            return
        old, moved = picks[0], {}
        waiting = getattr(self, "_waiting", None)

        def shape_of(sub):
            if waiting is not None and waiting[0] is old:
                return waiting[1].get(sub)
            try:
                return old.Shape.getElement(sub).copy()
            except Exception:
                return None
        names = list(picks[1])
        for name, _tip in self.REFS:
            refs = links(getattr(obj, name, None))
            names += [s for o, s in refs if o is old and s]
            if any(o is old for o, _s in refs):
                setattr(obj, name, [(new if o is old else o, s) for o, s in refs])
        for sub in names:
            moved[sub] = shape_of(sub)
        self._waiting = new, moved
        setattr(obj, self.ELEMENTS, (new, list(picks[1])))
        self._settle(obj)

    def _settle(self, obj):
        """Give the picks taken over from another feature their names on this base, once it has a shape."""
        new, moved = getattr(self, "_waiting", None) or (None, None)
        picks = getattr(obj, self.ELEMENTS)
        if new is None or not picks or picks[0] is not new:
            self._waiting = None
            return
        if new.Shape.isNull() or "Touched" in new.State or not new.isValid():
            return
        self._waiting = None
        names = {s: (e is not None and shapes.find_again(e, new.Shape)) or s for s, e in moved.items()}
        setattr(obj, self.ELEMENTS, (new, [names.get(s, s) for s in picks[1]]))
        for name, _tip in self.REFS:
            refs = links(getattr(obj, name, None))
            if any(o is new for o, _s in refs):
                setattr(obj, name, [(o, names.get(s, s) if o is new else s) for o, s in refs])
    def onDocumentRestored(self, obj):
        self.ensure(obj)
        attach_view(obj)

    def dumps(self):
        return None

    def loads(self, _state):
        return None

    # --- reading
    @staticmethod
    def value(obj, name):
        v = getattr(obj, name)
        n = num(v)
        return v if n is None else n

    def base(self, obj):
        picks = getattr(obj, self.ELEMENTS) if self.ELEMENTS else None
        return picks[0] if picks else None

    def picked(self, obj):
        base, subs = getattr(obj, self.ELEMENTS) or (None, [])
        if base is None or not subs:
            raise ValueError(f"{self.TITLE}: nothing is selected")
        out = []
        for s in subs:
            try:
                out.append(base.Shape.getElement(s.rsplit(".", 1)[-1]))
            except Exception:
                raise ValueError(f"{self.TITLE}: {s} of {base.Label} no longer exists; edit the feature and select again")
        return out

    def refs(self, obj, name):
        return links(getattr(obj, name, None))

    # --- the work
    def execute(self, obj):
        if not self.ELEMENTS:
            obj.Shape = _bare(self.make(obj))
            return
        self._settle(obj)
        base = self.base(obj)
        if base is None:
            raise ValueError(f"{self.TITLE}: nothing is selected")
        solid = base.Shape
        if getattr(obj, "Suppressed", False):
            obj.Shape = _bare(solid)
            return
        if solid.isNull() or not solid.Solids:
            raise ValueError(f"{self.TITLE}: {base.Label} has no solid")
        obj.Shape = _bare(self.change(obj, solid, self.picked(obj)))

    def change(self, obj, solid, picked):
        raise NotImplementedError

    def make(self, obj):
        raise NotImplementedError


class PullFace(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Pull Face", "PullFace", "NXStyle_PullFace", "Faces"
    REFS = (("Vector", "The direction to pull in (empty: along each face's normal)"),)
    PROPS = (("App::PropertyDistance", "Distance", "How far (+ out of the part, - into it)", 5.0),)

    def change(self, obj, solid, picked):
        along = self.refs(obj, "Vector")
        return shapes.pull(solid, picked, self.value(obj, "Distance"),
                           direction(obj, *along[0]) if along else None)


class OffsetRegion(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Offset Region", "OffsetRegion", "NXStyle_OffsetRegion", "Faces"
    PROPS = (("App::PropertyDistance", "Distance", "How far along the normals (+ out of the part, - into it)", 5.0),)

    def change(self, obj, solid, picked):
        return shapes.offset_region(solid, picked, self.value(obj, "Distance"))


class MoveFace(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Move Face", "MoveFace", "NXStyle_MoveFace", "Faces"
    REFS = (("Vector", "The direction to move in (empty: the first face's normal)"),
            ("Axis", "The axis to turn about (empty: through the first face's middle)"))
    PROPS = (("App::PropertyDistance", "Distance", "How far along the vector", 5.0),
             ("App::PropertyAngle", "Angle", "How far about the axis", 0.0))

    def change(self, obj, solid, picked):
        return shapes.move_faces(solid, picked, self.placement(obj, solid, picked))

    def placement(self, obj, solid, picked):
        along, about = self.refs(obj, "Vector"), self.refs(obj, "Axis")
        distance, angle = self.value(obj, "Distance"), self.value(obj, "Angle")
        first = picked[0]
        if along:
            way = direction(obj, *along[0])
        elif shapes.kind(first) == "Plane":
            way = shapes.outward(solid, first)[1]
        elif abs(distance) > 1e-9:
            raise ValueError("Move Face: select a vector to move this face along")
        else:
            way = V(0, 0, 1)
        move = App.Placement(way * distance, App.Rotation())
        if abs(angle) < 1e-9:
            return move
        if not about:
            raise ValueError("Move Face: select the axis to turn about")
        target, sub = about[0]
        axis = direction(obj, target, sub)
        if sub:
            e = element(obj, target, sub)
            c = getattr(e, "Curve", None) or getattr(e, "Surface", None)
            centre = c.Center if hasattr(c, "Center") else e.CenterOfMass
        else:
            centre = App.Placement(into(obj, target)).multiply(target.Placement).Base
        return move.multiply(App.Placement(V(0, 0, 0), App.Rotation(axis, angle), centre))


class ReplaceFace(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Replace Face", "ReplaceFace", "NXStyle_ReplaceFace", "Faces"
    REFS = (("Replacement", "The planar face or datum plane they are replaced by"),)
    PROPS = (("App::PropertyDistance", "Offset", "Distance from the replacement (+ out of the part)", 0.0),)

    def change(self, obj, solid, picked):
        to = self.refs(obj, "Replacement")
        if not to:
            raise ValueError("Replace Face: select the replacement face")
        return shapes.replace_face(solid, picked, plane(obj, *to[0]), self.value(obj, "Offset"))


class MakeCoplanar(ReplaceFace):
    TITLE, NAME, ICON = "Make Coplanar", "MakeCoplanar", "NXStyle_MakeCoplanar"
    REFS = (("Replacement", "The stationary face or datum plane"),)

    def change(self, obj, solid, picked):
        to = self.refs(obj, "Replacement")
        if not to:
            raise ValueError("Make Coplanar: select the stationary face")
        return shapes.make_coplanar(solid, picked[0], plane(obj, *to[0]), self.value(obj, "Offset"))


class MakeCoaxial(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Make Coaxial", "MakeCoaxial", "NXStyle_MakeCoaxial", "Faces"
    REFS = (("Stationary", "The cylinder whose axis the moving one takes"),)

    def change(self, obj, solid, picked):
        to = self.refs(obj, "Stationary")
        if not to:
            raise ValueError("Make Coaxial: select the stationary cylinder")
        return shapes.make_coaxial(solid, picked[0], element(obj, *to[0]))


class ResizeFace(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Resize Face", "ResizeFace", "NXStyle_ResizeHole", "Faces"
    PROPS = (("App::PropertyLength", "Diameter", "The new diameter", 10.0),)

    def change(self, obj, solid, picked):
        result, done = solid, []
        for face in picked:
            if any(shapes.kind(face) == "Cylinder" and shapes._same_surface(face, d) for d in done):
                continue                                  # the other half of a wall already resized
            done.append(face)
            current = face if result is solid else shapes._again(result, face, self.TITLE)
            result = shapes.resize_cylinder(result, current, self.value(obj, "Diameter"))
        return result


class ResizeBlend(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Resize Blend", "ResizeBlend", "NXStyle_ResizeBlend", "Faces"
    PROPS = (("App::PropertyLength", "Radius", "The new radius", 5.0),)

    def change(self, obj, solid, picked):
        result = solid
        for face in picked:
            if result is solid:
                current = face
            else:
                found = shapes.find_again(face, result)
                if found is None:                         # it was in the chain of one already resized
                    continue
                current = result.getElement(found)
            result = shapes.resize_blend(result, current, self.value(obj, "Radius"))
        return result


class DeleteFace(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Delete Face", "DeleteFace", "NXStyle_DeleteFace", "Faces"

    def change(self, obj, solid, picked):
        return shapes.delete_faces(solid, picked)


class DivideFace(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Divide Face", "DivideFace", "NXStyle_DivideFace", "Faces"
    REFS = (("Dividers", "The curves, sketches, datum planes or faces that divide them"),)

    def change(self, obj, solid, picked):
        from . import design_shape
        cutters = []
        for target, sub in self.refs(obj, "Dividers"):
            whole = "" if sub else getattr(target, "TypeId", "")
            if "Plane" in whole or (sub.startswith("Face") and shapes.kind(element(obj, target, sub)) == "Plane"):
                cutters.append(plane(obj, target, sub))
            else:
                cutters.append(element(obj, target, sub))
        if not cutters:
            raise ValueError("Divide Face: select what divides the face")
        return design_shape.divide(solid, picked, cutters)


class Emboss(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Emboss", "Emboss", "NXStyle_Emboss", "Faces"
    REFS = (("Section", "The closed outline: a sketch, or edges"),)
    PROPS = (("App::PropertyDistance", "Height", "How far (+ raised, - recessed)", 2.0),
             ("App::PropertyAngle", "Draft", "Draft of the side walls (planar faces only)", 0.0))

    def change(self, obj, solid, picked):
        from . import design_shape
        section = [element(obj, t, s) for t, s in self.refs(obj, "Section")]
        if not section:
            raise ValueError("Emboss: select the section")
        return design_shape.emboss(solid, picked[0], section, self.value(obj, "Height"), self.value(obj, "Draft"))


class VariableBlend(Feature):
    TITLE, NAME, ICON, ELEMENTS = "Variable Radius Blend", "VariableBlend", "NXStyle_VariableBlend", "Edges"
    PROPS = (("App::PropertyLength", "StartRadius", "Radius where the edge starts", 1.0),
             ("App::PropertyLength", "EndRadius", "Radius where the edge ends", 4.0),
             ("App::PropertyBool", "Reversed", "Start at the other end", False))

    def change(self, obj, solid, picked):
        from . import design_shape
        ends = self.value(obj, "StartRadius"), self.value(obj, "EndRadius")
        return design_shape.variable_blend(solid, picked, *(reversed(ends) if obj.Reversed else ends))


class TubeInBody(Feature):
    """Tube with Boolean Unite or Subtract: a feature of the target."""
    TITLE, NAME, ICON, ELEMENTS = "Tube", "Tube", "NXStyle_Tube", "Target"
    REFS = (("Path", "The curves the tube follows"),)
    PROPS = (("App::PropertyLength", "OuterDiameter", "Outer diameter", 10.0),
             ("App::PropertyLength", "InnerDiameter", "Inner diameter (0: a solid rod)", 0.0),
             ("App::PropertyEnumeration", "Boolean", "What the tube does to the target", ("Unite", "Subtract")))

    def picked(self, _obj):
        return []

    def tube(self, obj):
        from . import design_shape
        path = [element(obj, t, s) for t, s in self.refs(obj, "Path")]
        return design_shape.tube(path, self.value(obj, "OuterDiameter"), self.value(obj, "InnerDiameter"))

    def change(self, obj, solid, picked):
        tool = self.tube(obj)
        result = solid.fuse(tool) if obj.Boolean == "Unite" else solid.cut(tool)
        result = shapes.checked(result, "Tube")
        if obj.Boolean == "Unite" and len(result.Solids) > len(solid.Solids):
            raise ValueError("Tube: the tube does not touch the target")
        if abs(result.Volume - solid.Volume) < 1e-9 * solid.Volume:
            raise ValueError("Tube: the tube does not meet the target")
        return result


class Tube(TubeInBody):
    """Tube with Boolean None: a solid of its own."""
    ELEMENTS = None
    PROPS = TubeInBody.PROPS[:2]

    def make(self, obj):
        return self.tube(obj)


class LawExtension(Feature):
    TITLE, NAME, ICON = "Law Extension", "LawExtension", "NXStyle_LawExtension"
    REFS = (("Curve", "The edge to extend from"), ("Face", "The reference face the angle is measured from"))
    PROPS = (("App::PropertyLength", "StartLength", "Length where the edge starts", 15.0),
             ("App::PropertyLength", "EndLength", "Length where the edge ends", 15.0),
             ("App::PropertyAngle", "Angle", "Angle from the face (0: tangent, 90: along its normal)", 0.0),
             ("App::PropertyLength", "Thickness", "Thickness (0: a sheet)", 0.0))

    def make(self, obj):
        from . import design_shape
        curve, face = self.refs(obj, "Curve"), self.refs(obj, "Face")
        if not curve or not face:
            raise ValueError("Law Extension: select an edge and its reference face")
        return design_shape.law_extension(
            element(obj, *face[0]), element(obj, *curve[0]), self.value(obj, "StartLength"),
            self.value(obj, "EndLength"), self.value(obj, "Angle"), self.value(obj, "Thickness"))


class OppositeHand(Feature):
    """Associative Mirror: a component of the opposite hand, which follows the original and the plane."""
    TITLE, NAME, ICON = "Associative Mirror", "OppositeHand", "NXStyle_MirrorAssembly"
    REFS = (("Source", "The component it is the mirror image of"), ("Plane", "The mirror plane"))
    PROPS = (("App::PropertyVector", "Point", "A point of the mirror plane, when none is selected", V(0, 0, 0)),
             ("App::PropertyVector", "Normal", "Its normal", V(1, 0, 0)))

    def make(self, obj):
        source, on = self.refs(obj, "Source"), self.refs(obj, "Plane")
        if not source:
            raise ValueError("Associative Mirror: the original is gone")
        point, normal = plane(obj, *on[0]) if on else (obj.Point, obj.Normal)
        return element(obj, *source[0]).mirror(point, normal)


class IsoparametricCurve(Feature):
    TITLE, NAME, ICON = "Isoparametric Curve", "IsoparametricCurve", "NXStyle_DerivedCurves"
    REFS = (("Faces", "The faces the curves lie on"),)
    PROPS = (("App::PropertyEnumeration", "Direction", "Which parameter stays constant along the curves",
              ("U", "V", "U and V")),
             ("App::PropertyIntegerConstraint", "Number", "Curves in each direction", (5, 1, 200, 1)))

    def make(self, obj):
        from . import design_shape
        faces = [element(obj, t, s) for t, s in self.refs(obj, "Faces")]
        if not faces:
            raise ValueError("Isoparametric Curve: select a face")
        return design_shape.iso_curves(faces, obj.Direction, obj.Number)


class SectionCurve(Feature):
    TITLE, NAME, ICON = "Section Curve", "SectionCurve", "NXStyle_DerivedCurves"
    REFS = (("Objects", "What is cut"), ("Planes", "The cutting planes (empty: parallel planes)"))
    PROPS = (("App::PropertyVector", "Normal", "Normal of the parallel planes", V(0, 0, 1)),
             ("App::PropertyIntegerConstraint", "Number", "How many parallel planes", (5, 1, 200, 1)))

    def make(self, obj):
        from . import design_shape
        targets = [element(obj, t, s) for t, s in self.refs(obj, "Objects")]
        if not targets:
            raise ValueError("Section Curve: select the object to cut")
        planes = [plane(obj, t, s) for t, s in self.refs(obj, "Planes")]
        return design_shape.section_curves(targets, planes, obj.Normal, obj.Number)


class ProjectCurve(Feature):
    TITLE, NAME, ICON = "Project Curve", "ProjectCurve", "NXStyle_DerivedCurves"
    REFS = (("Curves", "The curves to project"), ("Faces", "The faces they are projected on"),
            ("Vector", "The direction (empty: along the faces' normals)"))
    PROPS = (("App::PropertyVector", "Along", "A direction without an object (files of version 0.2.0)", V(0, 0, 0)),)

    def make(self, obj):
        from . import design_shape
        curves = [element(obj, t, s) for t, s in self.refs(obj, "Curves")]
        faces = [element(obj, t, s) for t, s in self.refs(obj, "Faces")]
        if not curves or not faces:
            raise ValueError("Project Curve: select curves and the faces to project them on")
        along = self.refs(obj, "Vector")
        way = direction(obj, *along[0]) if along else obj.Along if obj.Along.Length > 1e-9 else None
        return design_shape.project_curves(curves, faces, way)


class Clothoid(Feature):
    TITLE, NAME, ICON = "Clothoid", "Clothoid", "NXStyle_ClothoidCurve"
    REFS = (("Plane", "The plane it lies in (empty: its Placement)"),)
    PROPS = (("App::PropertyLength", "Constant", "Clothoid constant A: curvature = arc length / A²", 30.0),
             ("App::PropertyDistance", "ArcLength", "Arc length from the straight end (negative: the other branch)", 40.0),
             ("App::PropertyDistance", "Offset", "A parallel curve at this distance (0: none)", 0.0))

    def make(self, obj):
        from . import design_shape
        shape = design_shape.clothoid(*(self.value(obj, n) for n in ("Constant", "ArcLength", "Offset")))
        on = self.refs(obj, "Plane")
        if on:
            target, sub = on[0]
            if sub:
                p, n = plane(obj, target, sub)
                shape.Placement = App.Placement(p, App.Rotation(V(0, 0, 1), n))
            else:
                shape.Placement = App.Placement(into(obj, target)).multiply(target.Placement)
        return shape


FEATURES = {c.__name__: c for c in (
    PullFace, OffsetRegion, MoveFace, ReplaceFace, MakeCoplanar, MakeCoaxial, ResizeFace, ResizeBlend, DeleteFace,
    DivideFace, Emboss, VariableBlend, TubeInBody, Tube, LawExtension, OppositeHand, IsoparametricCurve, SectionCurve, ProjectCurve,
    Clothoid)}


def is_direct(obj):
    return isinstance(getattr(obj, "Proxy", None), Feature)


# ------------------------------------------------------------------ making one
def new(cls, doc, base=None):
    """An empty feature where it belongs: after the tip of base's Body, or beside base, or in the document."""
    body = body_of(base) if cls.ELEMENTS else None
    if body is not None:
        if base is not body.Tip and base is not body:
            raise ValueError(f"{cls.TITLE}: {base.Label} is not the last feature of {body.Label}; "
                             "select on the part as it is now")
        obj = body.newObject("PartDesign::FeaturePython", cls.NAME)
        if body.Tip is not obj:
            body.Tip = obj
    else:
        obj = doc.addObject("Part::FeaturePython", cls.NAME)
        group = base.getParentGeoFeatureGroup() if base is not None else None
        while group is not None and group.isDerivedFrom("PartDesign::Body"):
            group = group.getParentGeoFeatureGroup()
        if group is not None:
            group.addObject(obj)
    cls(obj)
    obj.Label = cls.TITLE if not doc.getObjectsByLabel(cls.TITLE) else obj.Label
    attach_view(obj, base if cls.ELEMENTS else None)
    return obj


def create(cls, doc, base=None, elements=(), refs=None, **values):
    """A finished feature in one undo step, or ValueError and nothing left behind (journals, tests, other modules).
    base: the solid it changes (a Body stands for its last feature); refs: {name: [(object, sub-name)]}."""
    if base is not None and base.isDerivedFrom("PartDesign::Body") and cls.ELEMENTS:
        base = base.Tip
    body = body_of(base) if cls.ELEMENTS else None
    tip, obj = body.Tip if body is not None else None, None
    doc.openTransaction(cls.TITLE)
    shown = [(base, base.ViewObject.Visibility)] if base is not None and App.GuiUp else []
    try:
        obj = new(cls, doc, base)
        if cls.ELEMENTS:
            setattr(obj, cls.ELEMENTS, (base, list(elements)))
        for name, picks in (refs or {}).items():
            setattr(obj, name, list(picks))
        for name, value in values.items():
            setattr(obj, name, value)
        doc.recompute()
        if not obj.isValid():
            raise ValueError(obj.getStatusString())
        if cls.ELEMENTS:
            for o, _was in shown:
                o.ViewObject.Visibility = False
        doc.commitTransaction()
        return obj
    except Exception:
        name = obj.Name if obj is not None else None
        doc.abortTransaction()
        if name is not None and doc.getObject(name) is not None:      # a document that keeps no undo
            doc.removeObject(name)
            if body is not None:
                body.Tip = tip
        for o, was in shown:
            o.ViewObject.Visibility = was
        doc.recompute()
        raise


# ------------------------------------------------------------------ the window's side
class ViewProvider:
    """Draws the feature, gives it its command's icon, and opens its dialog on a double click."""

    def __init__(self, vobj):
        vobj.Proxy = self

    def attach(self, vobj):
        self.Object = vobj.Object

    def getIcon(self):
        from . import icon_theme
        proxy = getattr(getattr(self, "Object", None), "Proxy", None)
        path = icon_theme.asset_path(getattr(proxy, "ICON", ""))
        return str(path) if path else ":/icons/PartDesign_Feature.svg"

    def claimChildren(self):
        obj = getattr(self, "Object", None)
        if obj is None or body_of(obj) is not None or not is_direct(obj) or not obj.Proxy.ELEMENTS:
            return []
        base = obj.Proxy.base(obj)
        return [base] if base is not None and body_of(base) is None else []

    def doubleClicked(self, vobj):
        from . import direct_ui
        return direct_ui.edit(vobj.Object) is not None

    def setEdit(self, vobj, mode=0):
        if mode != 0:
            return None                                    # FreeCAD's own (Transform)
        from .qt import QtCore
        from . import direct_ui
        QtCore.QTimer.singleShot(0, lambda: direct_ui.edit(vobj.Object))
        return False

    def onDelete(self, vobj, _subs):
        obj = vobj.Object
        base = obj.Proxy.base(obj) if is_direct(obj) and obj.Proxy.ELEMENTS else None
        body, shown = body_of(obj), vobj.Visibility
        if body is not None:
            body.removeObject(obj)                        # the Body closes the gap: its tip, and what follows
        if base is not None and getattr(base, "ViewObject", None) is not None and (shown or body is None):
            base.ViewObject.Visibility = True
        return True

    def dumps(self):
        return None

    def loads(self, _state):
        return None


def attach_view(obj, like=None):
    view = getattr(obj, "ViewObject", None) if App.GuiUp else None
    if view is None:
        return
    if getattr(view, "Proxy", None) is None:
        ViewProvider(view)
    source = getattr(like, "ViewObject", None)
    for name in ("ShapeAppearance", "LineColor", "PointColor", "LineWidth", "Transparency"):
        if source is not None and hasattr(source, name) and hasattr(view, name):
            try:
                value = getattr(source, name)
                setattr(view, name, value[:1] if name == "ShapeAppearance" else value)
            except Exception:
                pass
    if source is None and obj.TypeId == "Part::FeaturePython" and not obj.Proxy.ELEMENTS and hasattr(view, "LineWidth"):
        view.LineWidth = max(view.LineWidth, 2.0)


# ------------------------------------------------------------------ files saved by NX-Style 0.2.0
class Legacy:
    """A stand-in for a proxy class of 0.2.0, under its old module and name: opening the file turns the object into
    today's feature. Those features were computed but never drawn, and named their faces in plain strings."""

    ELEMENTS, REFS, VALUES = (), {}, {}
    GROUPS = ("Synchronous", "DivideFace", "Emboss", "VariableBlend", "LawExtension", "DerivedCurves", "Clothoid")

    def dumps(self):
        return None

    def loads(self, _state):
        return None

    def choose(self, _obj):
        raise NotImplementedError

    def guess(self, _base, _old):
        """The elements of a feature that named none."""
        return []

    def convert(self, _obj, _old):
        """What no table can say."""

    def onDocumentRestored(self, obj):
        cls = self.choose(obj)
        old = {n: getattr(obj, n) for n in obj.PropertiesList if obj.getGroupOfProperty(n) in self.GROUPS}
        formulas = dict(obj.ExpressionEngine)
        base = old.get("Base")
        for name in old:
            obj.setExpression(name, None)
            obj.removeProperty(name)
        obj.Proxy = cls.__new__(cls)
        cls.ensure(obj)
        if cls.ELEMENTS and base is not None:
            subs = []
            for name in self.ELEMENTS:
                v = old.get(name)
                subs += [v] if isinstance(v, str) and v else [] if isinstance(v, str) else list(v or [])
            setattr(obj, cls.ELEMENTS, (base, subs or self.guess(base, old)))
        for name, (target, sub) in self.REFS.items():
            if name in obj.PropertiesList and old.get(target) is not None:
                setattr(obj, name, [(old[target], old.get(sub, "") if sub else "")])
        for name, was in self.VALUES.items():
            if name in obj.PropertiesList and was in old:
                setattr(obj, name, old[was])
                if was in formulas:
                    obj.setExpression(name, formulas[was])
        self.convert(obj, old)
        attach_view(obj, base if cls.ELEMENTS else None)
        obj.touch()


def legacy(choose, elements=(), refs=None, values=None, guess=None):
    """A Legacy class from its tables: the strings that named faces or edges, {reference: (object, name)} and
    {value: its old property}."""
    body = {"ELEMENTS": tuple(elements), "REFS": refs or {}, "VALUES": values or {},
            "choose": lambda _self, obj: choose(obj)}
    if guess is not None:
        body["guess"] = lambda _self, base, old: guess(base, old)
    return type("LegacyFeature", (Legacy,), body)
