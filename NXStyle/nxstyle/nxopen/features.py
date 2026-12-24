# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.Features on FreeCAD's PartDesign: every builder makes native, editable features.

An NX body is a PartDesign Body here. A feature that creates a body starts a new one; a feature that unites with or
subtracts from a target goes into the target's; Intersect and the Boolean features combine bodies with PartDesign's
Boolean. The dimensions of a feature are its NX expressions (p6, p7, ...), and one that names another expression
becomes a live FreeCAD expression.
"""


import FreeCAD as App
import Part as OCC
import Sketcher

from . import formula, host, ident
from .core import (ERR_NOT_FOUND, ERR_OBJECT_NOT_ALIVE, Child, NotSupported, NXEnum, NXException, ObjectList, Prop, SelectList, SelectSingle, TaggedObject, TaggedObjectCollection, notes)
from .geomutil import (BooleanOperation, Extend, FeatureOffsetType, Limits, MultiDraft, FeatureOffset, PatternDefinition,
                       PatternSpacing, ProjectionOptions, SimpleDraft, SmartVolumeProfileBuilder)
from .objects import (Arc, Axis, Body, CartesianCoordinateSystem, Curve, DatumAxis, DatumPlane, Edge, Face, NXObject,
                      Plane, Point, plane_of)
from .host import V, unit, vec, vector

OUTSIDE = "Tool body completely outside target body."


# ---------------------------------------------------------------------------- features
class Feature(NXObject):
    class BooleanType(NXEnum):
        Create = 0
        Unite = 1
        Subtract = 2
        Intersect = 3

    def __init__(self, part, name, type_, number):
        self._part, self._name_, self._type, self._number = part, name, type_, number

    def _host(self):
        o = self._part._doc.getObject(self._name_)
        if o is None:
            raise NXException("the feature is no longer alive", ERR_OBJECT_NOT_ALIVE)
        return o

    FeatureType = property(lambda self: self._type)
    Timestamp = property(lambda self: self._number)
    JournalIdentifier = property(lambda self: f"{self._type}({self._number})")

    def GetFeatureName(self):
        title = self._type.replace("_", " ").title()
        return f"{self.Name or title}({self._number})"

    # -- the FreeCAD objects behind it
    def _members(self):
        doc = self._part._doc
        objs = [doc.getObject(n) for n in host.kept_json(self._host(), "NXMembers", [])]
        return [o for o in objs if o is not None] + [self._host()]

    def _body_objects(self):
        out = []
        for o in self._members():
            b = o if o.TypeId == "PartDesign::Body" else o.getParentGeoFeatureGroup()
            if b is not None and b.TypeId == "PartDesign::Body" and b not in out:
                out.append(b)
        return out or ([self._host()] if host.solids_of(self._host()) else [])

    def _bodies_of(self):
        """The bodies this feature is part of now: a tool's features go on in the body that took it."""
        out = []
        for b in self._body_objects():
            seen = set()
            while self._part._is_consumed(b) and b.Name not in seen:
                seen.add(b.Name)
                b = self._part._consumer(b)
            if b not in out:
                out.append(b)
        return out

    def _result_shape(self):
        return getattr(self._host(), "Shape", None)

    def GetBodies(self):
        if isinstance(self, (DatumPlaneFeature, DatumCsys)) or self._type == "SKETCH":
            return []
        names = {b.Name for b in self._bodies_of()}
        return [b for b in self._part.Bodies if b._name_ in names]

    def _made_keys(self, kind):
        """The surfaces (curves) that are in the model since this feature."""
        key = host.surface_key if kind == "Face" else host.curve_key
        solids = [o for o in self._members() if hasattr(o, "Shape") and o.isDerivedFrom("PartDesign::Feature")]
        if not solids:
            shape = self._result_shape()
            return {key(e) for e in getattr(shape, kind + "s")} if shape is not None else set()
        made = {key(e) for o in solids for e in getattr(o.Shape, kind + "s") if kind == "Face" or not e.Degenerated}
        base = getattr(solids[0], "BaseFeature", None)
        if base is not None:
            made -= {key(e) for e in getattr(base.Shape, kind + "s") if kind == "Face" or not e.Degenerated}
        return made

    def _elements(self, kind):
        made, out = self._made_keys(kind), []
        for b in self._bodies_of():
            topo = self._part._topology(b.Name)
            out += [e for e in (topo.faces() if kind == "Face" else topo.edges()) if e._key in made]
        return out

    def GetFaces(self):
        return self._elements("Face")

    def GetEdges(self):
        return self._elements("Edge")

    def GetEntities(self):
        return self.GetBodies()

    def _section_curves(self):
        raise NXException(f"{self.JournalIdentifier} has no curves")

    def FindObject(self, name):
        return self._part._find_topology(name, self.GetBodies())

    # -- its dimensions
    def GetExpressions(self):
        table = host.kept_json(self._host(), "NXParameters", {}).get("expressions", {})
        return [self._part.Expressions._find(n) for n in table]

    def _expression(self, label):
        for name, r in host.kept_json(self._host(), "NXParameters", {}).get("expressions", {}).items():
            if r.get("label") == label:
                return self._part.Expressions._find(name)
        return None

    # -- its place in the model
    def GetParents(self):
        mine = set(self._members())
        out = {f for o in mine for p in o.OutList for f in [self._part.Features._of_object(p.Name)] if f}
        return sorted(out - {self}, key=lambda f: f._number)

    def GetChildren(self):
        mine = set(self._members())
        out = {f for o in mine for p in o.InList if p.TypeId != "PartDesign::Body"
               for f in [self._part.Features._of_object(p.Name)] if f}
        return sorted(out - {self}, key=lambda f: f._number)

    @property
    def Suppressed(self):
        return bool(getattr(self._host(), "Suppressed", False))

    def _suppress(self, on):
        members = [o for o in self._members() if "Suppressed" in o.PropertiesList]
        if not members:
            raise NotSupported(f"suppressing {self.JournalIdentifier}")
        with self._part._steps.step("Suppress" if on else "Unsuppress"):
            for o in members:
                o.Suppressed = on
            host.recompute(self._part._doc)

    def Suppress(self):
        self._suppress(True)

    def Unsuppress(self):
        self._suppress(False)

    def MakeCurrentFeature(self):
        for b in self._body_objects():
            if b.TypeId == "PartDesign::Body" and self._host() in b.Group:
                self._part._steps.edit("Make Current Feature")
                b.Tip = self._host()
                self._part._doc.recompute()

    def Highlight(self):
        for b in self.GetBodies():
            b.Highlight()

    def Unhighlight(self):
        for b in self.GetBodies():
            b.Unhighlight()

    def ShowBody(self, *_args):
        for b in self.GetBodies():
            b.Unblank()

    def HideBody(self):
        for b in self.GetBodies():
            b.Blank()

    def GetFeatureErrorMessages(self):
        return [o.getStatusString() for o in self._members() if not o.isValid()]

    def GetFeatureWarningMessages(self):
        return []

    GetFeatureInformationalMessages = GetFeatureClueMessages = GetFeatureWarningMessages

    def _delete(self):
        doc = self._part._doc
        bodies = [b for b in self._body_objects() if b.TypeId == "PartDesign::Body"]
        for o in reversed(self._members()):
            body = o.getParentGeoFeatureGroup()
            if body is not None and body.TypeId == "PartDesign::Body" and o.isDerivedFrom("PartDesign::Feature"):
                body.removeObject(o)                # PartDesign joins its neighbours, and moves the Tip
            doc.removeObject(o.Name)
        for b in bodies:
            if not any(o.isDerivedFrom("PartDesign::Feature") for o in b.Group):
                b.removeObjectsFromDocument()
                doc.removeObject(b.Name)

    def __repr__(self):
        return f"<{type(self).__name__} {self.JournalIdentifier}>"


class BodyFeature(Feature):
    pass


class CombineBodyFeature(BodyFeature):
    pass


class BooleanFeature(CombineBodyFeature):
    pass


class DatumFeature(Feature):
    pass


def _named(*names, base=BodyFeature):
    return {n: type(n, (base,), {"__doc__": f"The feature a {n}Builder makes."}) for n in names}


_CLASSES = _named("Block", "Cylinder", "Cone", "Sphere", "Extrude", "Revolve", "EdgeBlend", "Chamfer", "Shell",
                  "HolePackage", "Hole", "PatternFeature", "Mirror", "MirrorBody", "Brep", "Draft", "Swept", "Tube")
globals().update(_CLASSES)


class DatumPlaneFeature(DatumFeature):
    """The feature DATUM_PLANE(n); its DatumPlane is what other features refer to."""

    def _plane(self):
        p = self._host().getGlobalPlacement()
        return p.Base, p.Rotation.multVec(V(0, 0, 1))

    @property
    def DatumPlane(self):
        d = self.__dict__.get("_datum")
        if d is None:
            d = self._datum = DatumPlane(self._part, self, self._plane, self.JournalIdentifier)
        return d

    def GetEntities(self):
        return [self.DatumPlane]


class DatumCsys(DatumFeature):
    """DATUM_CSYS(n). Number 0 is the one of NX's model template: it is the origin, and needs no object."""

    def _host(self):
        return None if self._name_ is None else super()._host()

    def _placement(self):
        return App.Placement() if self._name_ is None else self._host().getGlobalPlacement()

    def _members(self):
        return [] if self._name_ is None else super()._members()

    def _axis_of(self, d):
        return lambda: (self._placement().Base, self._placement().Rotation.multVec(V(*d)))

    @property
    def _datums(self):
        d = self.__dict__.get("_all_datums")
        if d is None:
            d, own = {}, self.JournalIdentifier
            for name, z in (("XY plane", (0, 0, 1)), ("YZ plane", (1, 0, 0)), ("XZ plane", (0, 1, 0))):
                d[name] = DatumPlane(self._part, self, self._axis_of(z), f"{own} {name}")
            for name, z in (("X axis", (1, 0, 0)), ("Y axis", (0, 1, 0)), ("Z axis", (0, 0, 1))):
                d[name] = DatumAxis(self._part, self, self._axis_of(z), f"{own} {name}")
            self._all_datums = d
        return d

    def GetEntities(self):
        origin = Point(self._part, lambda: self._placement().Base)
        csys = CartesianCoordinateSystem(self._part, self._placement)
        return [csys, *self._datums.values(), origin]

    def FindObject(self, name):
        if name == "POINT 1":
            return Point(self._part, lambda: self._placement().Base)
        what = ident.datum(name)
        if what and what[1] in self._datums:
            return self._datums[what[1]]
        raise NXException(f"No object found with this name: {name}", ERR_NOT_FOUND)

    def _section_curves(self):
        raise NXException("a datum has no curves")


# type of feature -> its class, and FreeCAD's types -> the NX feature they are (a part made by hand has names too)
CLASS_OF = {
    "BLOCK": _CLASSES["Block"], "CYLINDER": _CLASSES["Cylinder"], "CONE": _CLASSES["Cone"],
    "SPHERE": _CLASSES["Sphere"], "EXTRUDE": _CLASSES["Extrude"], "REVOLVED": _CLASSES["Revolve"],
    "BLEND": _CLASSES["EdgeBlend"], "CHAMFER": _CLASSES["Chamfer"], "SHELL": _CLASSES["Shell"],
    "DRAFT": _CLASSES["Draft"], "HOLE PACKAGE": _CLASSES["HolePackage"], "SIMPLE HOLE": _CLASSES["Hole"],
    "CBORE_HOLE": _CLASSES["Hole"], "CSUNK_HOLE": _CLASSES["Hole"],
    "Pattern Feature": _CLASSES["PatternFeature"], "Mirror Feature": _CLASSES["Mirror"],
    "MIRROR": _CLASSES["MirrorBody"], "BREP": _CLASSES["Brep"], "SWEPT": _CLASSES["Swept"], "TUBE": _CLASSES["Tube"],
    "UNITE": BooleanFeature, "SUBTRACT": BooleanFeature, "INTERSECT": BooleanFeature,
    "DATUM_PLANE": DatumPlaneFeature, "DATUM_CSYS": DatumCsys,
}
NATIVE = {
    "Sketcher::SketchObject": "SKETCH",
    "PartDesign::Pad": "EXTRUDE", "PartDesign::Pocket": "EXTRUDE", "Part::Extrusion": "EXTRUDE",
    "PartDesign::Revolution": "REVOLVED", "PartDesign::Groove": "REVOLVED", "Part::Revolution": "REVOLVED",
    "PartDesign::Fillet": "BLEND", "Part::Fillet": "BLEND", "PartDesign::Chamfer": "CHAMFER",
    "Part::Chamfer": "CHAMFER", "PartDesign::Thickness": "SHELL", "PartDesign::Draft": "DRAFT",
    "PartDesign::Hole": "HOLE PACKAGE", "PartDesign::LinearPattern": "Pattern Feature",
    "PartDesign::PolarPattern": "Pattern Feature", "PartDesign::MultiTransform": "Pattern Feature",
    "PartDesign::Mirrored": "Mirror Feature", "PartDesign::Plane": "DATUM_PLANE", "Part::DatumPlane": "DATUM_PLANE",
    "PartDesign::CoordinateSystem": "DATUM_CSYS", "Part::LocalCoordinateSystem": "DATUM_CSYS",
    "PartDesign::AdditivePipe": "SWEPT", "PartDesign::SubtractivePipe": "SWEPT",
    "Part::Box": "BLOCK", "Part::Cylinder": "CYLINDER", "Part::Cone": "CONE", "Part::Sphere": "SPHERE",
    "Part::Mirroring": "MIRROR", "PartDesign::FeatureBase": None,
}
for _kind, _type in (("Box", "BLOCK"), ("Cylinder", "CYLINDER"), ("Cone", "CONE"), ("Sphere", "SPHERE")):
    NATIVE[f"PartDesign::Additive{_kind}"] = NATIVE[f"PartDesign::Subtractive{_kind}"] = _type
_BOOLEANS = {"Fuse": "UNITE", "Cut": "SUBTRACT", "Common": "INTERSECT"}


def native_type(o):
    if o.TypeId == "PartDesign::Boolean":
        return _BOOLEANS.get(o.Type)
    if o.TypeId == "Part::Feature" and not host.kept(o, "NXCurve") and host.solids_of(o):
        return "BREP"
    if o.TypeId not in NATIVE and o.isDerivedFrom("PartDesign::Feature"):      # made by hand, unknown to NX
        return o.TypeId.split("::")[1].upper()
    return NATIVE.get(o.TypeId)


# ---------------------------------------------------------------------------- builders
class Builder(TaggedObject):
    _part = None

    def __init__(self, part):
        self._part, self._made, self._gone = part, None, False

    def _commit(self):
        raise NotSupported(f"{type(self).__name__}.Commit")

    def Commit(self):
        if self._gone:
            raise NXException("the builder was destroyed")
        self._made = self._commit()
        return self._made

    def Validate(self):
        return True

    def GetCommittedObjects(self):
        return [] if self._made is None else [self._made]

    def GetObject(self):
        return self._made

    def Destroy(self):
        self._gone = True


class Dim:
    """A dimension of a builder: ``Diameter = Dim("50", "Length")`` gives an Expression to write to."""

    def __init__(self, default="0", kind="Length"):
        self.default, self.kind = default, kind

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return obj._dim(self.name, self.default, self.kind)

    def __set__(self, obj, value):
        raise AttributeError(f"{type(obj).__name__}.{self.name} is read-only: set its RightHandSide")


class FeatureBuilder(Builder):
    """Commit makes the feature in one undo step, or raises and leaves the part as it was."""
    ParentFeatureInternal = Prop(False)
    _title = "Feature"

    def __init__(self, part, feature=None):
        super().__init__(part)
        self._feature = feature
        self._dims = {}             # path -> Expression
        self._bindings = []         # [object, property, kind, template, {placeholder: Expression}]
        self._extra = []            # FreeCAD objects that belong to the feature besides the main one

    def SetParentFeatureInternal(self, *_args):
        pass

    # -- dimensions
    def _dim(self, path, default, kind):
        if path not in self._dims:
            text, owned = default, None
            if self._feature is not None:
                owned = self._feature._expression(path)
                text = owned.RightHandSide if owned is not None else default
            e = self._part.Expressions._loose(text, kind, path)
            e._owned, e._was = owned, text
            self._dims[path] = e
        return self._dims[path]

    def _is_set(self, path):
        e = self._dims.get(path)
        return e is not None and e._text != e._was

    def _bind(self, obj, prop, kind, template, **table):
        """prop = template, whose names are Expressions of this builder: _bind(box, 'Length', 'Length', 'v', v=e)."""
        self._bindings.append((obj, prop, kind, template, table))
        self._part.Expressions._drive(obj, prop, kind, template, {k: self._text(e) for k, e in table.items()})

    @staticmethod
    def _text(e):
        return e._text if e._home is None else e.Name

    def _number(self, e):
        return float(self._part.Expressions._evaluate(e))

    # -- commit
    def CommitFeature(self):
        return self.Commit()

    def GetFeature(self):
        return self._made or self._feature

    def _commit(self):
        part = self._part
        if self._feature is not None:
            return self._edit()
        self.Validate()
        self._bindings, self._extra = [], []
        with part._steps.step(self._title):
            type_, main = self._build()
            host.recompute(part._doc, [*self._extra, main])
            self._after(main)
            feature = part.Features._register(main, type_, self._extra, self._bindings)
            main.Label = f"{type_.title().replace('_', ' ')} ({feature.Timestamp})"
            host.recompute(part._doc, [main])
        return feature

    def _edit(self):
        """A builder on an existing feature changes its dimensions; what it was made from stays."""
        part, feature = self._part, self._feature
        if self._structure():
            raise NotSupported(f"{type(self).__name__} on an existing feature with a new {self._structure()}",
                               "its dimensions can be edited; for the rest, delete the feature and make it anew")
        with part._steps.step(f"Edit {self._title}"):
            for path, e in self._dims.items():
                if e._text != e._was:
                    if e._owned is None:
                        raise NotSupported(f"editing {path} of {feature.JournalIdentifier}")
                    part.Expressions._set(e._owned, e._text)
            self._replace(feature)
            host.recompute(part._doc, feature._members())
        return feature

    def _structure(self):
        """The name of a changed input the edit cannot follow, or ''."""
        return ""

    def _replace(self, feature):
        pass

    def _build(self):
        raise NotSupported(f"{type(self).__name__}.Commit")

    def _after(self, main):
        pass

    # -- making PartDesign features
    def _new_body(self, label="Body"):
        body = self._part._doc.addObject("PartDesign::Body", "Body")
        body.Label = label
        self._part.Layers._stamp(body)
        return body

    def _add(self, body, type_, name):
        o = body.newObject(type_, name)
        if o.isDerivedFrom("PartDesign::Feature"):
            body.Tip = o                    # patterns and mirrors do not become the tip by themselves
        return o

    def _reference_line(self, body, origin, direction):
        """An axis for a pattern or a revolution: the body's own X, Y or Z where it is one, else a datum line."""
        inverse = body.getGlobalPlacement().inverse()
        o, d = inverse.multVec(origin), inverse.Rotation.multVec(unit(direction))
        line = self._add(body, "PartDesign::Line", "Axis")
        line.Placement = host.frame(o, host.any_normal_to(d), d)
        line.Visibility = False
        self._extra.append(line)
        return line, [""]

    def _reference_plane(self, body, origin, normal):
        inverse = body.getGlobalPlacement().inverse()
        n = inverse.Rotation.multVec(unit(normal))
        plane = self._add(body, "PartDesign::Plane", "Plane")
        plane.Placement = host.frame(inverse.multVec(origin), host.any_normal_to(n), n)
        plane.Visibility = False
        self._extra.append(plane)
        return plane, [""]


def _volume(o):
    return sum(s.Volume for s in host.solids_of(o))


class SolidBuilder(FeatureBuilder):
    """Builders with a Boolean: Create, Unite, Subtract, Intersect."""

    def _boolean(self):
        """(type, target Body or None)."""
        op = getattr(self, self._boolean_name)
        return op.Type, next(iter(op._targets), None)

    _boolean_name = "BooleanOption"

    def _place_solid(self, make):
        """make(body, subtract) -> the PartDesign feature. Puts it where the Boolean says, and checks the result."""
        op, target = self._boolean()
        t = BooleanOperation.BooleanType
        op = int(op)
        if op == int(t.Create):
            body = self._new_body()
            main = make(body, False)
            host.recompute(self._part._doc, [*self._extra, main])
            if not host.solids_of(main):
                raise NXException(f"{self._title}: no solid came out")
            return main
        if op not in (1, 2, 3):
            raise NotSupported(f"the Boolean {t.ValueOf(op).name} of {type(self).__name__}")
        if target is None:
            raise NXException("Missing target body.")
        body = self._part._working_body(target)
        before, solids = _volume(body), len(host.solids_of(body))
        if op == int(t.Intersect):
            tool = self._new_body("Tool")
            first = make(tool, False)
            host.recompute(self._part._doc, [*self._extra, first])
            self._extra.append(first)
            main = self._add(body, "PartDesign::Boolean", "Boolean")
            main.Type = "Common"
            main.Group = [tool]
        else:
            main = make(body, op == int(t.Subtract))
        host.recompute(self._part._doc, [*self._extra, main])
        check_boolean(op, before, solids, main)
        return main


def check_boolean(op, before, solids, main):
    after = _volume(main)
    scale = max(before, 1e-9)
    if op == 1 and len(host.solids_of(main)) > solids:
        raise NXException(OUTSIDE)
    if op == 2 and (before - after) / scale < 1e-12 or op == 3 and after / scale < 1e-12:
        raise NXException(OUTSIDE)


# ---------------------------------------------------------------------------- primitives
class _PrimitiveBuilder(SolidBuilder):
    BooleanOption = Child(BooleanOperation)
    ParentAssociativity = Prop(False)
    _shape = ""
    _nx_type = ""

    def _frame(self):
        """The Placement of the primitive in absolute coordinates."""
        raise NotImplementedError

    def _dimensions(self, o):
        raise NotImplementedError

    def _build(self):
        placement = self._frame()

        def make(body, subtract):
            o = self._add(body, f"PartDesign::{'Subtractive' if subtract else 'Additive'}{self._shape}", self._shape)
            o.Placement = body.getGlobalPlacement().inverse().multiply(placement)
            self._dimensions(o)
            return o
        return self._nx_type, self._place_solid(make)

    def _moved(self):
        return False

    def _replace(self, feature):
        if self._moved():
            o = next(m for m in feature._members() if self._shape in m.TypeId)
            body = o.getParentGeoFeatureGroup()
            o.Placement = body.getGlobalPlacement().inverse().multiply(self._frame())


class BlockFeatureBuilder(_PrimitiveBuilder):
    class Types(NXEnum):
        OriginAndEdgeLengths = 0
        TwoPointsAndHeight = 1
        DiagonalPoints = 2

    Type = Prop(Types.OriginAndEdgeLengths, Types)
    Length = Dim("100")
    Width = Dim("100")
    Height = Dim("100")
    OriginPoint = Prop(None)
    PointFromOrigin = Prop(None)
    _title, _shape, _nx_type = "Block", "Box", "BLOCK"

    def __init__(self, part, feature=None):
        super().__init__(part, feature)
        self._origin, self._corner, self._axes = None, None, (V(1, 0, 0), V(0, 1, 0))

    @property
    def Origin(self):
        return host.point(self._where())

    @Origin.setter
    def Origin(self, p):
        self._origin = vec(p)

    def _where(self):
        return self.OriginPoint._v if self.OriginPoint is not None else self._origin or V()

    @property
    def BooleanType(self):
        return Feature.BooleanType.ValueOf(int(self.BooleanOption.Type))

    @property
    def Target(self):
        return next(iter(self.BooleanOption._targets), None)

    def SetLength(self, text):
        self.Length.SetFormula(text)

    def SetWidth(self, text):
        self.Width.SetFormula(text)

    def SetHeight(self, text):
        self.Height.SetFormula(text)

    def SetOrientation(self, x, y):
        self._axes = (unit(vec(x)), unit(vec(y)))

    def GetOrientation(self):
        return vector(self._axes[0]), vector(self._axes[1])

    def SetOriginAndLengths(self, origin, length, width, height):
        self.Type = self.Types.OriginAndEdgeLengths
        self._origin = vec(origin)
        self.Length.SetFormula(length)
        self.Width.SetFormula(width)
        self.Height.SetFormula(height)

    def SetTwoPointsAndHeight(self, origin, corner, height):
        self.Type = self.Types.TwoPointsAndHeight
        self._origin, self._corner = vec(origin), vec(corner)
        self.Height.SetFormula(height)

    def SetTwoDiagonalPoints(self, origin, corner):
        self.Type = self.Types.DiagonalPoints
        self._origin, self._corner = vec(origin), vec(corner)

    def SetBooleanOperationAndTarget(self, op, target):
        self.BooleanOption.Type = BooleanOperation.BooleanType.ValueOf(int(op))
        self.BooleanOption.SetTargetBodies([target])

    def _moved(self):
        return self._origin is not None or self.OriginPoint is not None

    def _frame(self):
        x, y = self._axes
        frame = host.frame(self._where(), x, x.cross(y))
        if self.Type == self.Types.OriginAndEdgeLengths:
            return frame
        far = self.PointFromOrigin._v if self.PointFromOrigin is not None else self._corner
        if far is None:
            raise NXException("the block needs its second point")
        d = frame.inverse().multVec(far)
        for dim, size in ((self.Length, d.x), (self.Width, d.y), (self.Height, d.z))[
                :3 if self.Type == self.Types.DiagonalPoints else 2]:
            dim.SetFormula(formula.number(abs(size)))
        low = V(min(d.x, 0), min(d.y, 0), min(d.z, 0) if self.Type == self.Types.DiagonalPoints else 0)
        return frame.multiply(App.Placement(low, App.Rotation()))

    def _dimensions(self, o):
        self._bind(o, "Length", "Length", "v", v=self.Length)
        self._bind(o, "Width", "Length", "v", v=self.Width)
        self._bind(o, "Height", "Length", "v", v=self.Height)


class _AxisPrimitive(_PrimitiveBuilder):
    """Cylinder and cone: a point, an axis vector."""

    def __init__(self, part, feature=None):
        super().__init__(part, feature)
        self._axis_object, self._origin, self._direction = None, V(), V(0, 0, 1)
        self._touched = False

    @property
    def Axis(self):
        if self._axis_object is None:
            o, d = V(self._origin), V(self._direction)
            self._axis_object = Axis(self._part, lambda: o, lambda: d)
        return self._axis_object

    @Axis.setter
    def Axis(self, axis):
        self._axis_object, self._touched = axis, True

    Origin = property(lambda self: host.point(self._axis_frame()[0]), lambda self, p: self._set(p, None))
    Direction = property(lambda self: vector(self._axis_frame()[1]), lambda self, d: self._set(None, d))

    def _set(self, p, d):
        o, z = self._axis_frame()
        self._origin, self._direction = vec(p) if p is not None else o, unit(vec(d)) if d is not None else z
        self._axis_object, self._touched = None, True

    def _axis_frame(self):
        if self._axis_object is not None:
            return self._axis_object._frame
        return self._origin, self._direction

    def _moved(self):
        return self._touched

    ReverseDirection = Prop(False)

    def _frame(self):
        o, z = self._axis_frame()
        z = z.negative() if self.ReverseDirection else z
        return host.frame(o, host.any_normal_to(z), z)


class CylinderBuilder(_AxisPrimitive):
    class Types(NXEnum):
        AxisDiameterAndHeight = 0
        ArcAndHeight = 1

    Type = Prop(Types.AxisDiameterAndHeight, Types)
    Diameter = Dim("50")
    Height = Dim("100")
    Arc = Child(SelectSingle)
    _title, _shape, _nx_type = "Cylinder", "Cylinder", "CYLINDER"

    def _frame(self):
        if self.Type == self.Types.ArcAndHeight:
            arc = self.Arc.Value
            if arc is None:
                raise NXException("the cylinder needs an arc")
            c = arc._edge().Curve
            self.Diameter.SetFormula(formula.number(2 * c.Radius))
            z = c.Axis.negative() if self.ReverseDirection else c.Axis
            return host.frame(c.Center, host.any_normal_to(z), z)
        return super()._frame()

    def _dimensions(self, o):
        self._bind(o, "Radius", "Length", "d / 2", d=self.Diameter)
        self._bind(o, "Height", "Length", "h", h=self.Height)


class ConeBuilder(_AxisPrimitive):
    class Types(NXEnum):
        DiametersAndHeight = 0
        DiametersAndHalfAngle = 1
        BaseDiameterHeightAndHalfAngle = 2
        TopDiameterHeightAndHalfAngle = 3
        TwoCoaxialArcs = 4

    Type = Prop(Types.DiametersAndHeight, Types)
    BaseDiameter = Dim("50")
    TopDiameter = Dim("0")
    Height = Dim("25")
    HalfAngle = Dim("45", "Angle")
    _title, _shape, _nx_type = "Cone", "Cone", "CONE"

    def _dimensions(self, o):
        t, b, d, h, a = self.Types, self.BaseDiameter, self.TopDiameter, self.Height, self.HalfAngle
        if self.Type == t.TwoCoaxialArcs:
            raise NotSupported("ConeBuilder.Types.TwoCoaxialArcs")
        if self.Type == t.TopDiameterHeightAndHalfAngle:
            self._bind(o, "Radius1", "Length", "d / 2 + h * tan(a)", d=d, h=h, a=a)
        else:
            self._bind(o, "Radius1", "Length", "b / 2", b=b)
        if self.Type == t.BaseDiameterHeightAndHalfAngle:
            self._bind(o, "Radius2", "Length", "b / 2 - h * tan(a)", b=b, h=h, a=a)
        else:
            self._bind(o, "Radius2", "Length", "d / 2", d=d)
        if self.Type == t.DiametersAndHalfAngle:
            self._bind(o, "Height", "Length", "abs(b - d) / 2 / tan(a)", b=b, d=d, a=a)
        else:
            self._bind(o, "Height", "Length", "h", h=h)


class SphereBuilder(_PrimitiveBuilder):
    class Types(NXEnum):
        CenterPointAndDiameter = 0
        Arc = 1

    Type = Prop(Types.CenterPointAndDiameter, Types)
    Diameter = Dim("100")
    CenterPoint = Prop(None)
    Arc = Child(SelectSingle)
    _title, _shape, _nx_type = "Sphere", "Sphere", "SPHERE"

    def _moved(self):
        return self.CenterPoint is not None

    def _frame(self):
        if int(self.Type) == 1:
            c = self.Arc.Value._edge().Curve
            self.Diameter.SetFormula(formula.number(2 * c.Radius))
            return App.Placement(c.Center, App.Rotation())
        return App.Placement(self.CenterPoint._v if self.CenterPoint is not None else V(), App.Rotation())

    def _dimensions(self, o):
        self._bind(o, "Radius", "Length", "d / 2", d=self.Diameter)



# ---------------------------------------------------------------------------- section features
class _SectionBuilder(SolidBuilder):
    Section = Prop(None)
    SmartVolumeProfile = Child(SmartVolumeProfileBuilder)
    FeatureOptions = Prop(None)
    _boolean_name = "BooleanOperation"

    def _structure(self):
        return "Section" if self.Section is not None else ""

    def _curves(self):
        if self.Section is None:
            raise NXException("the section is empty")
        curves = [c for c in self.Section._objects() if not isinstance(c, Point)]
        if not curves:
            raise NXException("the section is empty")
        return curves

    def _whole_sketch(self, curves):
        """The sketch, when the section is all of one sketch."""
        sketch = getattr(curves[0], "_sketch", None)
        if sketch is None or any(getattr(c, "_sketch", None) is not sketch for c in curves):
            return None
        wanted = {c._geo for c in curves}
        sk = sketch._host()
        there = {g.Tag for i, g in enumerate(sk.Geometry) if not sk.getConstruction(i) and not isinstance(g, OCC.Point)}
        return sk if there == wanted else None

    def _profile(self, body, curves):
        """(the FreeCAD profile, its normal or None): the sketch itself where the body can hold it, else a binder."""
        sk = self._whole_sketch(curves)
        if sk is not None:
            owner = sk.getParentGeoFeatureGroup()
            if owner is None:
                body.addObject(sk)
                owner = body
            if owner.Name == body.Name:
                sk.Visibility = False
                p = sk.getGlobalPlacement()
                return sk, p.Rotation.multVec(V(0, 0, 1))
            support = [(sk, ("",))]
        else:
            support = {}
            for c in curves:
                if isinstance(c, Edge):
                    o = c._topo.obj()
                    o = o.Tip if o.TypeId == "PartDesign::Body" else o
                    support.setdefault(o.Name, (o, []))[1].append(c._sub())
                elif c._sketch is not None:
                    o = c._sketch._host()
                    support.setdefault(o.Name, (o, []))[1].append(f"Edge{self._sketch_edge(o, c)}")
                else:
                    o = c._host()
                    support[o.Name] = (o, [""])
            support = [(o, tuple(subs)) for o, subs in support.values()]
        binder = self._add(body, "PartDesign::SubShapeBinder", "Section")
        binder.Support = support
        binder.MakeFace = True
        binder.Visibility = False
        self._extra.append(binder)
        self._part._doc.recompute()
        if binder.Shape.isNull() or not binder.Shape.Faces:
            raise NotSupported("a section that is not closed (NX makes a sheet body of it)")
        for c in curves:
            if isinstance(c, Curve) and c._sketch is None:
                c._host().Visibility = False
        return host.regions(binder), None

    @staticmethod
    def _sketch_edge(sk, curve):
        """The number of a sketch curve among the edges of the sketch's shape."""
        n = 0
        for i, g in enumerate(sk.Geometry):
            if sk.getConstruction(i) or isinstance(g, OCC.Point):
                continue
            n += 1
            if g.Tag == curve._geo:
                return n
        raise NXException("the section has a reference curve")


class ExtrudeBuilder(_SectionBuilder):
    BooleanOperation = Child(BooleanOperation)
    Limits = Child(Limits, "25")
    Draft = Child(MultiDraft)
    Offset = Child(FeatureOffset)
    Direction = Prop(None)
    DistanceTolerance = Prop(0.01)
    ChainingTolerance = Prop(0.0095)
    PlanarTolerance = Prop(0.01)
    AngularTolerance = Prop(0.5)
    _title = "Extrude"

    def AllowSelfIntersectingSection(self, allow):
        pass

    def SetToleranceValues(self, distance, chaining, planar, angular):
        pass

    def _structure(self):
        return "Section" if self.Section is not None and self.Section._rules else ""

    def _build(self):
        if self.Offset.Option != FeatureOffsetType.NoOffset:
            raise NotSupported("ExtrudeBuilder.Offset (a thin-walled extrude)", "shell it, or offset the section")
        curves = self._curves()

        def make(body, subtract):
            profile, normal = self._profile(body, curves)
            o = self._add(body, "PartDesign::Pocket" if subtract else "PartDesign::Pad", "Extrude")
            o.Profile = profile
            inverse = body.getGlobalPlacement().inverse()
            if self.Direction is not None:
                d = self.Direction._v
            elif normal is not None:
                d = V(normal)
            else:
                d = host.face_normal(host.regions_shape(profile).Faces[0])
            along = d.dot(normal) if normal is not None else 0.0
            if abs(abs(along) - 1) < 1e-9:
                o.Reversed = (along > 0) if subtract else (along < 0)       # a Pocket goes against the normal
            else:
                o.UseCustomVector = True
                o.Direction = inverse.Rotation.multVec(d)
                o.AlongSketchNormal = False
            self._limits(o, subtract)
            self._draft(o)
            return o
        return "EXTRUDE", self._place_solid(make)

    def _limits(self, o, subtract):
        t, limits = Extend.ExtendType, self.Limits
        start, end = limits.StartExtend, limits.EndExtend
        s, e = start.Value, end.Value
        if limits.SymmetricOption or end.TrimType == t.Symmetric or start.TrimType == t.Symmetric:
            o.SideType = "Two sides"
            self._bind(o, "Length", "Length", "e", e=e)
            self._bind(o, "Length2", "Length", "e", e=e)
            return
        if end.TrimType == t.Value:
            if start.TrimType != t.Value:
                raise NotSupported(f"the start limit {start.TrimType.name} with a value at the end")
            a, b = self._number(s), self._number(e)
            if abs(b - a) < 1e-9:
                raise NXException("Zero thickness body: the extrude starts and ends at the same place")
            if b > a:
                far, near, sign = "e", "-s", 1
            else:                                               # the end lies before the start: the other way round
                far, near, sign = "s", "-e", -1
            if s._text.strip() in ("0", "0.0") and sign > 0:
                self._dims_seen(s)
                self._bind(o, "Length", "Length", "e", e=e)
                return
            o.SideType = "Two sides"
            self._bind(o, "Length", "Length", far, s=s, e=e)
            self._bind(o, "Length2", "Length", near, s=s, e=e)
            return
        if start.TrimType == t.ThroughAll and end.TrimType == t.ThroughAll and subtract:
            o.SideType = "Two sides"
            o.Type = o.Type2 = "ThroughAll"
            return
        if start.TrimType != t.Value or abs(self._number(s)) > 1e-9:
            raise NotSupported("a start limit other than 0 with an end limit that is not a value")
        if end.TrimType == t.ThroughAll:
            if not subtract:
                raise NotSupported("Through All for an extrude that adds material")
            o.Type = "ThroughAll"
        elif end.TrimType == t.UntilNext:
            o.Type = "UpToFirst"
        elif end.TrimType in (t.UntilSelected, t.UntilExtended):
            target = end.Target
            if isinstance(target, Face):
                owner = target._topo.obj()
                o.UpToFace = (owner.Tip if owner.TypeId == "PartDesign::Body" else owner, [target._sub()])
            elif isinstance(target, DatumPlane) and target._host() is not None:
                o.UpToFace = (target._host(), [""])
            else:
                raise NXException("Until Selected needs a face or a datum plane")
            o.Type = "UpToFace"
        else:
            raise NotSupported(f"the end limit {end.TrimType.name}")

    def _dims_seen(self, e):
        """An unused start limit of 0 is still an expression of the feature, so that it can be edited."""
        self._bindings.append((None, None, None, None, {"v": e}))

    def _draft(self, o):
        option, t = self.Draft.DraftOption, SimpleDraft.SimpleDraftType
        if option == t.NoDraft:
            return
        if option not in (t.SimpleFromStart, t.SimpleFromProfile):
            raise NotSupported(f"the draft option {option.name}")
        if option == t.SimpleFromStart and abs(self._number(self.Limits.StartExtend.Value)) > 1e-9:
            raise NotSupported("a draft from a start limit other than 0")
        self._bind(o, "TaperAngle", "Angle", "-a", a=self.Draft.FrontDraftAngle)
        if o.SideType == "Two sides":
            self._bind(o, "TaperAngle2", "Angle", "-a", a=self.Draft.FrontDraftAngle)


class RevolveBuilder(_SectionBuilder):
    BooleanOperation = Child(BooleanOperation)
    Limits = Child(Limits, "360", "Angle")
    Offset = Child(FeatureOffset)
    Axis = Prop(None)
    Tolerance = Prop(0.01)
    _title = "Revolve"

    def _build(self):
        if self.Offset.Option != FeatureOffsetType.NoOffset:
            raise NotSupported("RevolveBuilder.Offset")
        if self.Axis is None:
            raise NXException("the revolution needs an axis")
        curves = self._curves()
        origin, direction = self.Axis._frame
        t = Extend.ExtendType
        s, e = self.Limits.StartExtend, self.Limits.EndExtend
        if s.TrimType != t.Value or e.TrimType != t.Value:
            raise NotSupported("revolve limits other than values")

        def make(body, subtract):
            profile, _normal = self._profile(body, curves)
            a, b = self._number(s.Value), self._number(e.Value)
            if abs(b - a) < 1e-9 or b - a > 360 + 1e-9:
                raise NXException("the revolve angles do not make a solid")
            if a != 0:
                profile = self._turned(body, profile, origin, direction, s.Value)
            line = self._reference_line(body, origin, direction)
            o = self._add(body, "PartDesign::Groove" if subtract else "PartDesign::Revolution", "Revolve")
            o.Profile = profile
            o.ReferenceAxis = line
            o.Type = "Angle"
            self._bind(o, "Angle", "Angle", "e - s", e=e.Value, s=s.Value)
            return o
        return "REVOLVED", self._place_solid(make)

    def _turned(self, body, profile, origin, direction, start):
        """The profile turned to the start angle: FreeCAD's revolutions always start at their profile."""
        doc = self._part._doc
        source = profile[0] if isinstance(profile, tuple) else profile
        doc.recompute()
        link = doc.addObject("App::Link", "Start")
        link.LinkedObject = source
        link.Visibility = False
        self._extra.append(link)
        numbers = ",".join(formula.number(float(v)) for v in (*direction, *origin))
        self._bind(link, "Placement", f"Turn {numbers}", "s", s=start)
        doc.recompute()
        binder = self._add(body, "PartDesign::SubShapeBinder", "Profile")
        binder.Support = [(link, "")]
        binder.Relative = False
        binder.MakeFace = True
        binder.Visibility = False
        self._extra.append(binder)
        doc.recompute()
        return host.regions(binder)


# ---------------------------------------------------------------------------- features on edges and faces
class _DressBuilder(FeatureBuilder):
    def _groups(self, elements):
        """{FreeCAD body: [Face or Edge, ...]}, the body ready to take features."""
        out = {}
        for e in elements:
            body = self._part._working_body(e.GetBody())
            out.setdefault(body.Name, (body, []))[1].append(e)
        return list(out.values())

    def _one_body(self, elements, what):
        if not elements:
            raise NXException(f"no {what} selected")
        groups = self._groups(elements)
        if len(groups) != 1:
            raise NotSupported(f"{self._title} on more than one body in one feature")
        return groups[0]

    @staticmethod
    def _base(body, elements):
        return body.Tip, [e._sub() for e in elements]


class EdgeBlendBuilder(_DressBuilder):
    class Section(NXEnum):
        Circular = 0
        Conic = 1

    class Conic(NXEnum):
        BoundaryPlusCenter = 0
        BoundaryPlusRho = 1
        CenterPlusRho = 2

    class Rhotype(NXEnum):
        Relative = 0
        Absolute = 1

    class Overlap(NXEnum):
        MaintainAndIntersect = 0
        DifferentConvexityRollOver = 1
        AnyConvexityRollOver = 2

    class OrderOfBlending(NXEnum):
        ConvexFirst = 0
        ConcaveFirst = 1

    class Setback(NXEnum):
        IncludeWithCorner = 0
        SeparateFromCorner = 1

    class FaceContinuity(NXEnum):
        Tangent = 0
        Curvature = 1

    # how NX treats corners, overlaps and tolerances; OCCT has its own way and no such switches
    Tolerance = Prop(0.01)
    AllInstancesOption = Prop(False)
    RemoveSelfIntersection = Prop(True)
    PatchComplexGeometryAreas = Prop(True)
    LimitFailingAreas = Prop(True)
    ConvexConcaveY = Prop(False)
    RollOverSmoothEdge = Prop(True)
    RollOntoEdge = Prop(True)
    MoveSharpEdge = Prop(True)
    TrimmingOption = Prop(False)
    SegmentBlendFaces = Prop(False)
    OverlapOption = Prop(Overlap.AnyConvexityRollOver)
    BlendOrder = Prop(OrderOfBlending.ConvexFirst)
    SetbackOption = Prop(Setback.SeparateFromCorner)
    BlendFaceContinuity = Prop(FaceContinuity.Tangent)
    LimitsListData = Prop(None)
    _title = "Edge Blend"

    def __init__(self, part, feature=None):
        super().__init__(part, feature)
        self._sets = []
        if feature is not None:
            for i, m in enumerate(x for x in feature._members() if x.TypeId == "PartDesign::Fillet"):
                self._sets.append((None, self._dim(f"Radius {i + 1}", "5", "Length")))

    def AddChainset(self, collector, *args):
        if len(args) == 1:
            radius = args[0]
        else:
            section, _method, _rho_type, radius, _center, _rho = args
            if section != self.Section.Circular:
                raise NotSupported("conic edge blends")
        if self._feature is not None:
            raise NotSupported("adding edges to an existing edge blend")
        e = self._dim(f"Radius {len(self._sets) + 1}", "5", "Length")
        e.SetFormula(str(radius))
        self._sets.append((collector, e))
        return len(self._sets) - 1

    def GetNumberOfValidChainsets(self):
        return len(self._sets)

    def GetChainset(self, index):
        return self._sets[index]

    def GetChainsetAndStatus(self, index):
        return (*self._sets[index], True)

    def RemoveChainset(self, index):
        del self._sets[index]

    def _build(self):
        if not self._sets:
            raise NXException("no edges selected")
        made = []
        for collector, radius in self._sets:
            edges = [e for e in collector.GetObjects() if isinstance(e, Edge)]
            body, edges = self._one_body(edges, "edges")
            if self._number(radius) <= 0:
                raise NXException("the blend radius must be larger than 0")
            base = self._base(body, edges)
            o = self._add(body, "PartDesign::Fillet", "EdgeBlend")
            o.Base = base
            self._bind(o, "Radius", "Length", "r", r=radius)
            host.recompute(self._part._doc, [o])
            made.append(o)
        self._extra.extend(made[:-1])
        return "BLEND", made[-1]


class ChamferBuilder(_DressBuilder):
    class ChamferOption(NXEnum):
        SymmetricOffsets = 0
        TwoOffsets = 1
        OffsetAndAngle = 2

    class OffsetMethod(NXEnum):
        EdgesAlongFaces = 0
        FacesAndTrim = 1

    Option = Prop(ChamferOption.SymmetricOffsets, ChamferOption)
    Method = Prop(OffsetMethod.EdgesAlongFaces, OffsetMethod)
    SmartCollector = Prop(None)
    ReverseOffsets = Prop(False)
    AllInstances = Prop(False)
    Tolerance = Prop(0.01)
    FirstOffsetExp = Dim("10")
    SecondOffsetExp = Dim("10")
    AngleExp = Dim("45", "Angle")
    _title = "Chamfer"

    FirstOffset = property(lambda self: self.FirstOffsetExp.RightHandSide,
                           lambda self, text: self.FirstOffsetExp.SetFormula(text))
    SecondOffset = property(lambda self: self.SecondOffsetExp.RightHandSide,
                            lambda self, text: self.SecondOffsetExp.SetFormula(text))
    Angle = property(lambda self: self.AngleExp.RightHandSide, lambda self, text: self.AngleExp.SetFormula(text))

    def _structure(self):
        return "SmartCollector" if self.SmartCollector is not None else ""

    def _build(self):
        edges = [] if self.SmartCollector is None else \
            [e for e in self.SmartCollector.GetObjects() if isinstance(e, Edge)]
        body, edges = self._one_body(edges, "edges")
        base = self._base(body, edges)
        o = self._add(body, "PartDesign::Chamfer", "Chamfer")
        o.Base = base
        option = self.ChamferOption
        o.ChamferType = {0: "Equal distance", 1: "Two distances", 2: "Distance and Angle"}[int(self.Option)]
        self._bind(o, "Size", "Length", "a", a=self.FirstOffsetExp)
        if self.Option == option.TwoOffsets:
            self._bind(o, "Size2", "Length", "b", b=self.SecondOffsetExp)
        elif self.Option == option.OffsetAndAngle:
            self._bind(o, "Angle", "Angle", "a", a=self.AngleExp)
        o.FlipDirection = bool(self.ReverseOffsets)
        return "CHAMFER", o


class ShellBuilder(_DressBuilder):
    """NX refuses a shell whose Tolerance is not set, so this one does too."""
    Tolerance = Prop(0.0)
    Body = Prop(None)
    DefaultThickness = Dim("5")
    DefaultThicknessFlip = Prop(False)
    RemovedFacesCollector = Prop(None)
    TgtPierceOption = Prop(False)
    UseSurfaceApproximation = Prop(False)
    FaceThicknesses = Child(ObjectList)
    FaceThicknessList = Child(ObjectList)
    _title = "Shell"

    def SetDefaultThickness(self, text):
        self.DefaultThickness.SetFormula(text)

    def _structure(self):
        return "RemovedFacesCollector" if self.RemovedFacesCollector is not None else ""

    def _build(self):
        if self.Tolerance <= 0:
            raise NXException("Tolerance error: set ShellBuilder.Tolerance (0.01)")
        if self.FaceThicknesses.Length or self.FaceThicknessList.Length:
            raise NotSupported("a shell with several thicknesses")
        faces = self.RemovedFacesCollector.GetObjects() if self.RemovedFacesCollector is not None else []
        if not faces:
            raise NotSupported("a closed shell (no removed faces)")
        body, faces = self._one_body(faces, "faces")
        base = self._base(body, faces)
        o = self._add(body, "PartDesign::Thickness", "Shell")
        o.Base = base
        o.Join = "Intersection"
        o.Reversed = not self.DefaultThicknessFlip              # FreeCAD's own default grows outward
        self._bind(o, "Value", "Length", "t", t=self.DefaultThickness)
        return "SHELL", o


class ExpressionCollectorSet(NXObject):
    """A collector and the expression that goes with it (Draft's faces and their angle)."""
    ItemFlipFlag = Prop(False)

    def __init__(self, part, collector, value, kind):
        self._part, self._collector = part, collector
        self._value = part.Expressions._loose(value, kind)

    Collector = property(lambda self: self._collector)
    ItemValue = property(lambda self: self._value)


class DraftBuilder(_DressBuilder):
    class Method(NXEnum):
        Isocline = 0
        TrueDraft = 1

    class Type(NXEnum):
        Face = 0
        Edge = 1
        Tangent = 2
        PartingEdge = 3

    class DraftReferencesMethods(NXEnum):
        StationaryFace = 0
        PartingFace = 1
        StationaryAndPartingFace = 2

    TypeOfDraft = Prop(Type.Face)
    DraftIsoclineOrTruedraft = Prop(Method.Isocline)
    DraftReferencesMethod = Prop(DraftReferencesMethods.StationaryFace)
    AngleTolerance = Prop(0.0)
    DistanceTolerance = Prop(0.0)
    Direction = Prop(None)
    StationaryEntity = Prop(None)
    StationaryReference = Prop(None)
    DraftBothSides = Prop(False)
    SymmetricAngle = Prop(False)
    DraftAllInstances = Prop(False)
    FaceSetAngleExpressionList = Child(ObjectList)
    EdgeSetAngleExpressionList = Child(ObjectList)
    TwoDimensionFaceSetsData = Child(ObjectList)
    _title = "Draft"

    def _build(self):
        if self.AngleTolerance <= 0:
            raise NXException("Angle tolerance is too small: set DraftBuilder.AngleTolerance (0.5)")
        if self.TypeOfDraft != self.Type.Face or self.DraftBothSides:
            raise NotSupported("drafts from edges, tangent drafts and drafts on both sides")
        neutral = self.StationaryEntity
        if neutral is None and self.StationaryReference is not None:
            neutral = next(iter(self.StationaryReference.GetObjects()), None)
        if neutral is None:
            raise NXException("Draft reference is missing")
        if self.Direction is None:
            raise NXException("the draft needs a direction")
        sets, made = self.FaceSetAngleExpressionList.GetContents() + self.TwoDimensionFaceSetsData.GetContents(), []
        if not sets:
            raise NXException("no faces to draft")
        for i, item in enumerate(sets):
            body, faces = self._one_body(item.Collector.GetObjects(), "faces")
            if isinstance(neutral, Point):
                o, n = neutral._v, self.Direction._v
            else:
                o, n = plane_of(neutral)
            base = self._base(body, faces)
            plane = (body.Tip, [neutral._sub()]) if isinstance(neutral, Face) and \
                neutral._topo.name == body.Name else self._reference_plane(body, o, n)
            line = self._reference_line(body, o, self.Direction._v)
            angle = self._dim(f"Angle {i + 1}", "0", "Angle")
            angle._text = self._text(item.ItemValue)
            d = self._add(body, "PartDesign::Draft", "Draft")
            d.Base = base
            d.NeutralPlane = plane
            d.PullDirection = line
            value = self._number(angle)
            d.Reversed = value < 0
            self._bind(d, "Angle", "Angle", "a" if value >= 0 else "-a", a=angle)
            host.recompute(self._part._doc, [d])
            made.append(d)
        self._extra.extend(made[:-1])
        return "DRAFT", made[-1]


# ---------------------------------------------------------------------------- Boolean features
class BooleanBuilder(FeatureBuilder):
    Operation = Prop(Feature.BooleanType.Unite, Feature.BooleanType)
    Target = Prop(None)
    Tool = Prop(None)
    Targets = Child(SelectList)
    Tools = Child(SelectList)
    ToolBodyCollector = Prop(None)
    TargetBodyCollector = Prop(None)
    RetainTarget = Prop(False)
    RetainTool = Prop(False)
    CopyTargets = Prop(False)
    CopyTools = Prop(False)
    ConvertToSew = Prop(False)
    Tolerance = Prop(0.01)
    _title = "Boolean"

    def _collect(self, one, many, collector):
        out = [one] if one is not None else []
        out += many.GetArray() + (collector.GetObjects() if collector is not None else [])
        return list(dict.fromkeys(out))

    def _build(self):
        targets = self._collect(self.Target, self.Targets, self.TargetBodyCollector)
        tools = self._collect(self.Tool, self.Tools, self.ToolBodyCollector)
        if len(targets) != 1:
            raise NXException("Missing target body.") if not targets else NotSupported("a Boolean on several targets")
        if not tools:
            raise NXException("Missing tool body.")
        if any(not isinstance(b, Body) for b in tools):
            raise NotSupported("a Boolean with a tool that is not a body")
        if targets[0] in tools:
            raise NXException("the target is also a tool")
        op = int(self.Operation)
        if op not in (1, 2, 3):
            raise NXException("the Boolean needs an operation: Unite, Subtract or Intersect")
        return boolean(self, op, targets[0], tools, self.RetainTarget or self.CopyTargets,
                       self.RetainTool or self.CopyTools)


def boolean(builder, op, target, tools, keep_target=False, keep_tools=False):
    part, doc = builder._part, builder._part._doc
    body = part._working_body(target)
    tool_objects = [part._working_body(t) for t in tools]

    def copy(b):
        """A second body on the same solid, which follows it."""
        new = builder._new_body(b.Label)
        new.BaseFeature = b
        builder._extra.append(new)
        return new
    if keep_tools:
        tool_objects = [copy(b) for b in tool_objects]
    if keep_target:
        body = copy(body)
    doc.recompute()
    before, solids = _volume(body), len(host.solids_of(body))
    if op == 2:                                     # a tool that misses the target is an error in NX
        for t in tool_objects:
            if body.Shape.common(t.Shape).Volume <= 1e-9 * max(before, 1e-9):
                raise NXException(OUTSIDE)
    o = builder._add(body, "PartDesign::Boolean", "Boolean")
    o.Type = {1: "Fuse", 2: "Cut", 3: "Common"}[op]
    o.Group = tool_objects
    host.recompute(doc, [o])
    check_boolean(op, before, solids, o)
    for t in tool_objects:
        t.Visibility = False
    return {1: "UNITE", 2: "SUBTRACT", 3: "INTERSECT"}[op], o


# ---------------------------------------------------------------------------- holes
# ISO 273 clearance holes: size -> (fine H12, medium H13, coarse H14)
ISO_273 = {
    "M1.6": (1.7, 1.8, 2.0), "M2": (2.2, 2.4, 2.6), "M2.5": (2.7, 2.9, 3.1), "M3": (3.2, 3.4, 3.6),
    "M4": (4.3, 4.5, 4.8), "M5": (5.3, 5.5, 5.8), "M6": (6.4, 6.6, 7.0), "M8": (8.4, 9.0, 10.0),
    "M10": (10.5, 11.0, 12.0), "M12": (13.0, 13.5, 14.5), "M14": (15.0, 15.5, 16.5), "M16": (17.0, 17.5, 18.5),
    "M18": (19.0, 20.0, 21.0), "M20": (21.0, 22.0, 24.0), "M22": (23.0, 24.0, 26.0), "M24": (25.0, 26.0, 28.0),
    "M27": (28.0, 30.0, 32.0), "M30": (31.0, 33.0, 35.0), "M33": (34.0, 36.0, 38.0), "M36": (37.0, 39.0, 42.0),
}


class _HoleMaker(FeatureBuilder):
    _title = "Hole"

    def _hole(self, body, points, direction):
        """A PartDesign Hole at these points, along the direction, with nothing but its sketch set."""
        d = unit(direction)
        z = d.negative()
        x = host.any_normal_to(z)
        for p in points[1:]:
            if abs((p - points[0]).dot(d)) > 1e-6:
                raise NotSupported("holes of one feature that start at different heights")
        placement = host.frame(points[0], x, z)
        sk = self._add(body, "Sketcher::SketchObject", "HoleSketch")
        host.keep(sk, "NXPart", "1")
        sk.Placement = body.getGlobalPlacement().inverse().multiply(placement)
        inverse = placement.inverse()
        for p in points:
            q = inverse.multVec(p)
            sk.addGeometry(OCC.Circle(V(q.x, q.y, 0), V(0, 0, 1), 1.0), False)
        sk.Visibility = False
        self._extra.append(sk)
        self._part._doc.recompute()
        o = self._add(body, "PartDesign::Hole", "Hole")
        o.Profile = sk
        o.Threaded = False
        o.ThreadType = "None"
        return o

    def _bottom(self, o, tip_angle):
        if self._number(tip_angle) in (0.0, 180.0):
            o.DrillPoint = "Flat"
        else:
            o.DrillPoint = "Angled"
            self._bind(o, "DrillPointAngle", "Angle", "a", a=tip_angle)

    def _cut(self, o, kind, diameter, other):
        o.HoleCutType = kind
        o.HoleCutCustomValues = True
        self._bind(o, "HoleCutDiameter", "Length", "d", d=diameter)
        if kind == "Counterbore":
            self._bind(o, "HoleCutDepth", "Length", "h", h=other)
        else:
            self._bind(o, "HoleCutCountersinkAngle", "Angle", "a", a=other)

    def _check(self, before, o):
        host.recompute(self._part._doc, [o])
        if (before - _volume(o)) / max(before, 1e-9) < 1e-12:
            raise NXException("the hole does not cut the target body")


class HoleFeatureBuilder(_HoleMaker):
    """The older hole: a point on a placement face, through to a thru face or to a depth."""

    class HoleSubtype(NXEnum):
        Simple = 0
        Counterbore = 1
        Countersink = 2

    Subtype = Prop(HoleSubtype.Simple, HoleSubtype)
    HoleLocation = Prop(None)
    PlacementFace = Prop(None)
    ReverseDirection = Prop(False)
    Diameter = Dim("10")
    Depth = Dim("20")
    TipAngle = Dim("118", "Angle")
    CounterboreDiameter = Dim("15")
    CounterboreDepth = Dim("5")
    CountersinkDiameter = Dim("15")
    CountersinkAngle = Dim("90", "Angle")

    def __init__(self, part, feature=None):
        super().__init__(part, feature)
        self._thru = self._target = None

    def SetThruFace(self, face):
        self._thru = face

    def GetThruFace(self):
        return self._thru

    def SetTargetBody(self, body):
        self._target = body

    def GetTargetBody(self):
        return self._target

    def SetDiameter(self, text):
        self.Diameter.SetFormula(text)

    def SetDepth(self, text):
        self.Depth.SetFormula(text)

    def SetTipAngle(self, text):
        self.TipAngle.SetFormula(text)

    def SetDepthAndTipAngle(self, depth, angle):
        self.Depth.SetFormula(depth)
        self.TipAngle.SetFormula(angle)

    def SetSimpleHole(self, p, reverse, face, diameter):
        self.Subtype = self.HoleSubtype.Simple
        self.HoleLocation, self.ReverseDirection, self.PlacementFace = p, bool(reverse), face
        self.Diameter.SetFormula(diameter)

    def SetCounterboreHole(self, p, reverse, face, diameter, cbore_diameter, cbore_depth):
        self.SetSimpleHole(p, reverse, face, diameter)
        self.Subtype = self.HoleSubtype.Counterbore
        self.CounterboreDiameter.SetFormula(cbore_diameter)
        self.CounterboreDepth.SetFormula(cbore_depth)

    def SetCountersinkHole(self, p, reverse, face, diameter, csink_diameter, csink_angle):
        self.SetSimpleHole(p, reverse, face, diameter)
        self.Subtype = self.HoleSubtype.Countersink
        self.CountersinkDiameter.SetFormula(csink_diameter)
        self.CountersinkAngle.SetFormula(csink_angle)

    def CreateHole(self):
        self.Commit()

    def _build(self):
        if self.PlacementFace is None or self.HoleLocation is None:
            raise NXException("the hole needs a location and a placement face")
        o, n = plane_of(self.PlacementFace)
        p = vec(self.HoleLocation)
        p = p - n * (p - o).dot(n)
        target = self._target or self.PlacementFace.GetBody()
        body = self._part._working_body(target)
        before = _volume(body)
        h = self._hole(body, [p], n if self.ReverseDirection else n.negative())
        self._bind(h, "Diameter", "Length", "d", d=self.Diameter)
        if self._thru is not None:
            h.DepthType = "ThroughAll"
        else:
            h.DepthType = "Dimension"
            self._bind(h, "Depth", "Length", "h", h=self.Depth)
            self._bottom(h, self.TipAngle)
        if self.Subtype == self.HoleSubtype.Counterbore:
            self._cut(h, "Counterbore", self.CounterboreDiameter, self.CounterboreDepth)
        elif self.Subtype == self.HoleSubtype.Countersink:
            self._cut(h, "Countersink", self.CountersinkDiameter, self.CountersinkAngle)
        self._check(before, h)
        return {0: "SIMPLE HOLE", 1: "CBORE_HOLE", 2: "CSUNK_HOLE"}[int(self.Subtype)], h


class HolePackageBuilder(_HoleMaker):
    class Types(NXEnum):
        GeneralHole = 0
        DrillSizeHole = 1
        ScrewClearanceHole = 2
        ThreadedHole = 3
        HoleSeries = 4

    class HoleForms(NXEnum):
        Simple = 0
        Counterbored = 1
        Countersink = 2
        Tapered = 3

    class HoleDepthLimitOptions(NXEnum):
        Value = 0
        UntilSelected = 1
        UntilNext = 2
        ThroughBody = 3

    class HoleDepthTos(NXEnum):
        ToCylinderBottom = 0
        ToConeTip = 1

    class ThreadLengthOptions(NXEnum):
        Custom = 0
        Standard = 1
        Full = 2

    Type = Prop(Types.GeneralHole, Types)
    GeneralHoleForm = Prop(HoleForms.Simple, HoleForms)
    ScrewClearanceHoleForm = Prop(HoleForms.Simple, HoleForms)
    HoleDepthLimitOption = Prop(HoleDepthLimitOptions.Value, HoleDepthLimitOptions)
    DepthOption = Prop(HoleDepthTos.ToCylinderBottom, HoleDepthTos)
    ThreadLengthOption = Prop(ThreadLengthOptions.Standard)
    ThreadRotation = Prop(None)
    RadialEngageOption = Prop("0.75")
    Tolerance = Prop(0.0)
    HolePosition = Child(lambda b: b._part.Sections.CreateSection(), settable=True)
    BooleanOperation = Child(BooleanOperation, 2)
    ProjectionDirection = Child(ProjectionOptions)
    UntilSelectedTarget = Prop(None)
    GeneralSimpleHoleDiameter = Dim("25")
    GeneralSimpleHoleDepth = Dim("50")
    GeneralTipAngle = Dim("118", "Angle")
    GeneralCounterboreDiameter = Dim("38")
    GeneralCounterboreDepth = Dim("25")
    GeneralCounterboreHoleDiameter = Dim("25")
    GeneralCounterboreHoleDepth = Dim("50")
    GeneralCountersinkDiameter = Dim("50")
    GeneralCountersinkAngle = Dim("90", "Angle")
    GeneralCountersinkHoleDiameter = Dim("25")
    GeneralCountersinkHoleDepth = Dim("50")
    DrillSize = Prop("")
    DrillSizeStandard = Prop("ISO")
    DrillSizeFitOption = Prop("Exact")
    DrillSizeHoleDiameter = Dim("11")
    DrillSizeHoleDepth = Dim("50")
    DrillSizeTipAngle = Dim("118", "Angle")
    ScrewStandard = Prop("ISO")
    ScrewType = Prop("General Screw Clearance")
    ScrewSize = Prop("M10")
    ScrewFitOption = Prop("Normal (H13)")
    ScrewClearanceHoleDiameter = Dim("0")
    ScrewClearanceHoleDepth = Dim("50")
    ScrewClearanceTipAngle = Dim("118", "Angle")
    ScrewClearanceCounterboreDiameter = Dim("18")
    ScrewClearanceCounterboreDepth = Dim("10")
    ScrewClearanceCountersinkDiameter = Dim("20")
    ScrewClearanceCountersinkAngle = Dim("90", "Angle")
    ThreadStandard = Prop("Metric Coarse")
    ThreadSize = Prop("M10 x 1.5")
    TapDrillDiameter = Dim("8.5")
    ThreadDepth = Dim("15")
    ThreadedHoleDepth = Dim("50")
    ThreadedTipAngle = Dim("118", "Angle")

    def Validate(self):
        if self._feature is None and self.Tolerance <= 0:       # what NX 12 and NX 2506 both answer
            raise NXException("The Tolerance Specification requires three numbers: set HolePackageBuilder.Tolerance")
        return True

    def _direction(self, points, body):
        chosen = self.ProjectionDirection.ProjectVector
        if chosen is not None:
            return chosen._v
        for f in body.GetFaces():                               # NX's default is normal to the face
            shape = f._shape()
            if isinstance(shape.Surface, OCC.Plane) and shape.distToShape(OCC.Vertex(points[0]))[0] < 1e-6:
                return shape.normalAt(0, 0).negative()
        raise NXException("the hole's point lies on no planar face: give ProjectionDirection.ProjectVector")

    def _form(self):
        """(form, diameter, depth, tip angle) for the type."""
        t, f = self.Types, self.HoleForms
        if self.Type == t.GeneralHole:
            form = self.GeneralHoleForm
            stem = {f.Simple: "Simple", f.Counterbored: "Counterbore", f.Countersink: "Countersink"}.get(form)
            if stem is None:
                raise NotSupported("tapered holes")
            return form, getattr(self, f"General{stem}HoleDiameter"), getattr(self, f"General{stem}HoleDepth"), \
                self.GeneralTipAngle, "General"
        if self.Type == t.DrillSizeHole:
            if self.DrillSize and not self._is_set("DrillSizeHoleDiameter"):
                self.DrillSizeHoleDiameter.SetFormula(self.DrillSize)
            return f.Simple, self.DrillSizeHoleDiameter, self.DrillSizeHoleDepth, self.DrillSizeTipAngle, ""
        if self.Type == t.ScrewClearanceHole:
            if not self._is_set("ScrewClearanceHoleDiameter"):
                if self.ScrewSize not in ISO_273:
                    raise NXException(f"Standard data not found: {self.ScrewSize}")
                fit = str(self.ScrewFitOption)
                i = 0 if fit.startswith("Close") else 2 if fit.startswith("Loose") else 1
                self.ScrewClearanceHoleDiameter.SetFormula(formula.number(ISO_273[self.ScrewSize][i]))
            return self.ScrewClearanceHoleForm, self.ScrewClearanceHoleDiameter, self.ScrewClearanceHoleDepth, \
                self.ScrewClearanceTipAngle, "ScrewClearance"
        if self.Type == t.ThreadedHole:
            return f.Simple, self.TapDrillDiameter, self.ThreadedHoleDepth, self.ThreadedTipAngle, ""
        raise NotSupported("hole series")

    def _build(self):
        points = []
        for p in self.HolePosition._objects():
            if isinstance(p, Point):
                points.append(p._v)
            elif isinstance(p, Arc):
                points.append(p._edge().Curve.Center)
        if not points:
            raise NXException("the hole has no position")
        target = next(iter(self.BooleanOperation._targets), None)
        if target is None:
            bodies = self._part.Bodies.ToArray()
            if len(bodies) != 1:
                raise NXException("Missing target body.")
            target = bodies[0]
        if self.BooleanOperation.Type != BooleanOperation.BooleanType.Subtract:
            raise NotSupported("a hole that does not subtract")
        direction = self._direction(points, target)
        body = self._part._working_body(target)
        before = _volume(body)
        form, diameter, depth, tip, stem = self._form()
        h = self._hole(body, points, direction)
        if self.Type == self.Types.ThreadedHole:
            self._thread(h)
        self._bind(h, "Diameter", "Length", "d", d=diameter)
        limit = self.HoleDepthLimitOptions
        if self.HoleDepthLimitOption == limit.ThroughBody:
            h.DepthType = "ThroughAll"
        elif self.HoleDepthLimitOption == limit.Value:
            h.DepthType = "Dimension"
            self._bind(h, "Depth", "Length", "h", h=depth)
            self._bottom(h, tip)
            h.DrillForDepth = self.DepthOption == self.HoleDepthTos.ToConeTip
        else:
            raise NotSupported(f"the hole depth limit {self.HoleDepthLimitOption.name}")
        if form == self.HoleForms.Counterbored:
            self._cut(h, "Counterbore", getattr(self, stem + "CounterboreDiameter"),
                      getattr(self, stem + "CounterboreDepth"))
        elif form == self.HoleForms.Countersink:
            self._cut(h, "Countersink", getattr(self, stem + "CountersinkDiameter"),
                      getattr(self, stem + "CountersinkAngle"))
        self._check(before, h)
        return "HOLE PACKAGE", h

    def _thread(self, h):
        """The thread is a designation on the hole, as in NX: the solid gets the tap drill hole."""
        size = str(self.ThreadSize).replace(" ", "")
        host.keep(h, "NXThread", f"{self.ThreadStandard}; {self.ThreadSize}; depth {self.ThreadDepth.RightHandSide}")
        notes.add(f"threaded hole {size}: modelled as its tap drill hole, the designation is kept on the feature")


# ---------------------------------------------------------------------------- patterns and mirrors
class PatternFeatureBuilder(FeatureBuilder):
    class PatternMethodOptions(NXEnum):
        Variational = 1
        Simple = 2

    class OutputOptions(NXEnum):
        PatternFeature = 0
        CopiesOfInputFeatures = 1
        CopiesOfInputFeaturesInGroup = 2

    class ExpressionTransferOptions(NXEnum):
        CreateNew = 0
        LinkToOriginal = 1
        OriginalInstance = 2

    FeatureList = Child(SelectList)
    PatternService = Child(PatternDefinition)
    PatternMethod = Prop(PatternMethodOptions.Variational, PatternMethodOptions)
    OutputOption = Prop(OutputOptions.PatternFeature, OutputOptions)
    ExpressionOption = Prop(ExpressionTransferOptions.CreateNew)
    CreateReferencePattern = Prop(True)
    UseInferredReferencePoint = Prop(True)
    ReferencePoint = Prop(None)
    _title = "Pattern Feature"

    def _structure(self):
        return "FeatureList" if self.FeatureList.Size else ""

    def _originals(self):
        features = self.FeatureList.GetArray()
        if not features:
            raise NXException("no features to pattern")
        return originals(self._part, features, self._title)

    def _count(self, o, prop, copies):
        if self._number(copies) < 1:
            raise NXException("a pattern needs at least one instance")
        self._bind(o, prop, "Number", "n", n=copies)

    def _spacing(self, o, prop, count, spacing, kind, pitch, span):
        t = PatternSpacing.SpacingType
        if spacing.SpaceType in (t.Offset, t.Pitch):
            self._bind(o, prop, kind, "p * max(n - 1, 1)", p=pitch, n=spacing.NCopies)
            self._count(o, count, spacing.NCopies)
        elif spacing.SpaceType == t.Span:
            self._bind(o, prop, kind, "s", s=span)
            self._count(o, count, spacing.NCopies)
        elif spacing.SpaceType == t.PitchAndSpan:
            self._bind(o, prop, kind, "floor(s / p + 1e-9) * p", s=span, p=pitch)
            self._bind(o, count, "Number", "floor(s / p + 1e-9) + 1", s=span, p=pitch)
        else:
            raise NotSupported(f"the pattern spacing {spacing.SpaceType.name}")

    def _build(self):
        body, objects = self._originals()
        service, kinds = self.PatternService, PatternDefinition.PatternEnum
        if service.PatternType == kinds.Linear:
            d = service.RectangularDefinition
            if d.XDirection is None:
                raise NXException("the pattern needs a direction")
            if d.XSymmetryToggle or d.UseYDirectionToggle and d.YSymmetryToggle:
                raise NotSupported("symmetric patterns")
            x = self._reference_line(body, V(), d.XDirection._v * (-1 if d.XFlip else 1))
            y = None
            if d.UseYDirectionToggle:
                if d.YDirection is None:
                    raise NXException("the pattern needs a second direction")
                y = self._reference_line(body, V(), d.YDirection._v * (-1 if d.YFlip else 1))
            o = self._add(body, "PartDesign::LinearPattern", "Pattern")
            o.Originals = objects
            o.Direction, o.Mode = x, "Extent"               # with Spacing, FreeCAD drops the second direction
            self._spacing(o, "Length", "Occurrences", d.XSpacing, "Length", d.XSpacing.PitchDistance,
                          d.XSpacing.SpanDistance)
            if y is not None:
                o.Direction2, o.Mode2 = y, "Extent"
                self._spacing(o, "Length2", "Occurrences2", d.YSpacing, "Length", d.YSpacing.PitchDistance,
                              d.YSpacing.SpanDistance)
        elif service.PatternType == kinds.Circular:
            d = service.CircularDefinition
            if d.RotationAxis is None:
                raise NXException("the pattern needs an axis")
            if d.UseRadialDirectionToggle:
                raise NotSupported("circular patterns with a radial direction")
            origin, axis = d.RotationAxis._frame
            line = self._reference_line(body, origin, axis * (-1 if d.Flip else 1))
            o = self._add(body, "PartDesign::PolarPattern", "Pattern")
            o.Originals = objects
            o.Axis, o.Mode = line, "Extent"
            self._spacing(o, "Angle", "Occurrences", d.AngularSpacing, "Angle", d.AngularSpacing.PitchAngle,
                          d.AngularSpacing.SpanAngle)
        else:
            raise NotSupported(f"the pattern layout {service.PatternType.name}")
        return "Pattern Feature", o


def originals(part, features, title):
    """(body, the PartDesign features a pattern or a mirror repeats)."""
    bodies, objects = {}, []
    for f in features:
        for o in f._members():
            if o.isDerivedFrom("PartDesign::Feature") and "PartDesign::Boolean" != o.TypeId:
                b = o.getParentGeoFeatureGroup()
                if part._is_consumed(b):
                    raise NotSupported(f"{title} of a feature in a tool body", "repeat the Boolean's target")
                bodies[b.Name] = b
                objects.append(o)
            elif o.TypeId == "PartDesign::Boolean":
                raise NotSupported(f"{title} of a Boolean feature")
    if not objects:
        raise NXException(f"{title}: these features cannot be repeated")
    if len(bodies) != 1:
        raise NotSupported(f"{title} of features in several bodies")
    return next(iter(bodies.values())), objects


class MirrorFeatureBuilder(FeatureBuilder):
    class PlaneOptions(NXEnum):
        Existing = 0
        New = 1

    FeatureSet = Child(SelectList)
    FeatureList = property(lambda self: self.FeatureSet)
    PlaneOption = Prop(PlaneOptions.Existing, PlaneOptions)
    PlaneConstructor = Prop(None)
    Plane = Child(SelectSingle)
    _title = "Mirror Feature"

    def _build(self):
        plane = self.PlaneConstructor if self.PlaneOption == self.PlaneOptions.New else self.Plane.Value
        plane = plane or self.PlaneConstructor or self.Plane.Value
        if plane is None:
            raise NXException("the mirror needs a plane")
        body, objects = originals(self._part, self.FeatureSet.GetArray(), self._title)
        reference = self._reference_plane(body, *plane_of(plane))
        o = self._add(body, "PartDesign::Mirrored", "Mirror")
        o.Originals = objects
        o.MirrorPlane = reference
        return "Mirror Feature", o


class MirrorBodyBuilder(FeatureBuilder):
    Associative = Prop(True)
    FixAtCurrentTimestamp = Prop(True)
    CopyThreads = Prop(True)
    InheritDisplayProperties = Prop(False)
    MakePositionIndependent = Prop(False)
    MirrorBodyList = Child(SelectList)
    MirrorBodyCollector = Prop(None)
    Plane = Child(SelectSingle)
    _title = "Mirror Body"

    def _build(self):
        bodies = self.MirrorBodyList.GetArray()
        if self.MirrorBodyCollector is not None:
            bodies += self.MirrorBodyCollector.GetObjects()
        if len(bodies) != 1:
            raise NXException("no body to mirror") if not bodies else NotSupported("mirroring several bodies at once")
        if self.Plane.Value is None:
            raise NXException("the mirror needs a plane")
        origin, normal = plane_of(self.Plane.Value)
        source = bodies[0]._whole()
        m = self._part._doc.addObject("Part::Mirroring", "MirrorBody")
        m.Source, m.Base, m.Normal = source, origin, normal
        self._extra.append(m)
        self._part._doc.recompute()
        source.Visibility = True
        m.Visibility = False
        body = self._new_body()
        body.BaseFeature = m
        self._part._doc.recompute()
        return "MIRROR", body.Group[0]


# ---------------------------------------------------------------------------- datums
class DatumPlaneBuilder(FeatureBuilder):
    class FixedType(NXEnum):
        All = 0
        Xy = 1
        Yz = 2
        Zx = 3

    class UseArcLength(NXEnum):
        NoPoint = 0

    ResizeDuringUpdate = Prop(True)
    OffsetInstance = Prop(False)
    _title = "Datum Plane"

    def __init__(self, part, feature=None):
        super().__init__(part, feature)
        self._plane = Plane(part)

    def GetPlane(self):
        return self._plane

    def SetPlane(self, plane):
        self._plane = plane

    def GetDatum(self):
        f = self.GetFeature()
        return f.DatumPlane if f is not None else None

    def SetPointAndDirection(self, p, direction):
        self._plane = Plane(self._part, p._v, direction._v)

    def SetFaceAndOffset(self, face, offset, expression):
        from .objects import PlaneTypes
        self._plane = Plane(self._part)
        self._plane.SetMethod(PlaneTypes.MethodType.Distance)
        self._plane.SetGeometry([face])
        self._plane.SetExpression(expression or formula.number(float(offset)))

    def SetThreePoints(self, a, b, c, use=None):
        self._plane = Plane(self._part, a._v, (b._v - a._v).cross(c._v - a._v))

    def SetFixedDatumPlane(self, which):
        normal = {1: V(0, 0, 1), 2: V(1, 0, 0), 3: V(0, 1, 0)}.get(int(which))
        if normal is None:
            raise NotSupported("DatumPlaneBuilder.FixedType.All")
        self._plane = Plane(self._part, V(), normal)

    def SetCornerPoints(self, *corners):
        pass

    def _build(self):
        origin, normal = self._plane._origin_normal
        o = self._part._doc.addObject("Part::DatumPlane", "DatumPlane")
        o.Placement = host.frame(origin, host.any_normal_to(normal), normal)
        return "DATUM_PLANE", o


class DatumCsysBuilder(FeatureBuilder):
    Csys = Prop(None)
    DisplayScaleFactor = Prop(1.25)
    FixedSizeDatum = Prop(False)
    ComponentsCreation = Prop(True)
    _title = "Datum CSYS"

    def _build(self):
        if self.Csys is None:
            raise NXException("Reference coordinate system undefined")
        o = self._part._doc.addObject("Part::LocalCoordinateSystem", "DatumCsys")
        o.Placement = self.Csys._placement
        return "DATUM_CSYS", o


# ---------------------------------------------------------------------------- along a guide
class _GuideBuilder(SolidBuilder):
    Tolerance = Prop(0.01)

    def _spine(self, body, section, what):
        """A binder on the guide's curves, and its edges in the order they join."""
        curves = [c for c in section._objects() if not isinstance(c, Point)] if section is not None else []
        if not curves:
            raise NXException(f"{what} is empty")
        support = {}
        for c in curves:
            if isinstance(c, Edge):
                o = c._topo.obj()
                support.setdefault(o.Name, (o.Tip if o.TypeId == "PartDesign::Body" else o, []))[1].append(c._sub())
            elif c._sketch is not None:
                o = c._sketch._host()
                support.setdefault(o.Name, (o, []))[1].append(f"Edge{_SectionBuilder._sketch_edge(o, c)}")
            else:
                support[c._host().Name] = (c._host(), [""])
        binder = self._add(body, "PartDesign::SubShapeBinder", "Guide")
        binder.Support = [(o, tuple(subs)) for o, subs in support.values()]
        binder.MakeFace = False
        binder.Visibility = False
        self._extra.append(binder)
        self._part._doc.recompute()
        chains = OCC.sortEdges(binder.Shape.Edges)
        if len(chains) != 1:
            raise NXException(f"{what} is not one chain of curves")
        for c in curves:
            if isinstance(c, Curve) and c._sketch is None:
                c._host().Visibility = False
        names = []
        for e in chains[0]:
            names.append(next(f"Edge{i}" for i, x in enumerate(binder.Shape.Edges, 1) if x.isSame(e) or
                              x.CenterOfMass.distanceToPoint(e.CenterOfMass) < 1e-7))
        return binder, names, chains[0]

    def _pipe(self, body, subtract, profile, spine):
        o = self._add(body, "PartDesign::SubtractivePipe" if subtract else "PartDesign::AdditivePipe", "Sweep")
        o.Profile = profile
        o.Spine = spine
        o.Transition = "Right corner"                       # as NX extends the faces at a corner of the guide
        return o


class SweepAlongGuideBuilder(_GuideBuilder):
    Section = Prop(None)
    Guide = Prop(None)
    FirstOffset = Dim("0")
    SecondOffset = Dim("0")
    ChainingTolerance = Prop(0.0095)
    DistanceTolerance = Prop(0.01)
    BooleanOperation = Child(BooleanOperation)
    _boolean_name = "BooleanOperation"
    _title = "Sweep along Guide"

    def _build(self):
        if self._number(self.FirstOffset) or self._number(self.SecondOffset):
            raise NotSupported("SweepAlongGuideBuilder with offsets")
        helper = ExtrudeBuilder(self._part)
        helper._extra, helper._bindings = self._extra, self._bindings
        helper.Section = self.Section

        def make(body, subtract):
            profile, _normal = helper._profile(body, helper._curves())
            if isinstance(profile, tuple) or profile.TypeId == "PartDesign::SubShapeBinder":
                # FreeCAD sweeps a named face, not a binder
                if not isinstance(profile, tuple):
                    profile = (profile, [f"Face{i + 1}" for i in range(len(profile.Shape.Faces))])
                if len(profile[1]) != 1:
                    raise NotSupported("a swept section of several regions")
            binder, names, _edges = self._spine(body, self.Guide, "the guide")
            return self._pipe(body, subtract, profile, (binder, names))
        return "SWEPT", self._place_solid(make)


class TubeBuilder(_GuideBuilder):
    class Output(NXEnum):
        MultipleSegments = 0
        SingleSegment = 1

    PathSection = Child(lambda b: b._part.Sections.CreateSection(), settable=True)
    OuterDiameter = Dim("1")
    InnerDiameter = Dim("0")
    OutputOption = Prop(Output.MultipleSegments, Output)
    BooleanOption = Child(BooleanOperation)
    _title = "Tube"

    def _build(self):
        outer, inner = self._number(self.OuterDiameter), self._number(self.InnerDiameter)
        if outer <= 0 or inner < 0 or inner >= outer:
            raise NXException("the inner diameter of a tube is smaller than the outer one")

        def make(body, subtract):
            binder, names, chain = self._spine(body, self.PathSection, "the path")
            e = chain[0]
            t = e.FirstParameter if e.Orientation != "Reversed" else e.LastParameter
            start, along = e.valueAt(t), e.tangentAt(t)
            sk = self._add(body, "Sketcher::SketchObject", "Ring")
            host.keep(sk, "NXPart", "1")
            inverse = body.getGlobalPlacement().inverse()
            sk.Placement = inverse.multiply(host.frame(start, host.any_normal_to(along), along))
            for name, size, number in (("Outer", self.OuterDiameter, outer), ("Inner", self.InnerDiameter, inner)):
                if number > 0:
                    i = sk.addGeometry(OCC.Circle(V(), V(0, 0, 1), number / 2), False)
                    sk.addConstraint(Sketcher.Constraint("Coincident", i, 3, -1, 1))
                    sk.renameConstraint(sk.addConstraint(Sketcher.Constraint("Diameter", i, number)), name)
                    self._bind(sk, f"Constraints.{name}", "Length", "d", d=size)
                else:
                    self._bindings.append((None, None, None, None, {"v": size}))
            sk.Visibility = False
            self._extra.append(sk)
            self._part._doc.recompute()
            return self._pipe(body, subtract, sk, (binder, names))
        return "TUBE", self._place_solid(make)


# ---------------------------------------------------------------------------- the collection
class FeatureCollection(TaggedObjectCollection):
    def __init__(self, part):
        super().__init__(part)
        self._known = {}
        self._csys0 = None
        part._steps.on_change.append(self._known.clear)

    # -- registration
    def _register(self, main, type_, members, bindings=()):
        """Keep on the FreeCAD object what NX knows about the feature; returns the Feature."""
        part = self._owner
        mine = {main.Name, *(o.Name for o in members)}
        number = max([f._number for f in self._tagged()], default=0) + 1
        for o in self._untagged(self._tagged_names() | mine):       # made by hand before: they get their names now
            host.keep(o, "NXIdentifier", f"{native_type(o)}({number})")
            number += 1
        host.keep(main, "NXIdentifier", f"{type_}({number})")
        self._known.clear()
        host.keep_json(main, "NXMembers", [o.Name for o in members])
        table = host.kept_json(main, "NXParameters", {"expressions": {}, "bindings": []})
        names = {}
        for obj, prop, kind, template, used in bindings:
            keys = {}
            for ph, e in used.items():
                if id(e) not in names:
                    name = part.Expressions._next_name() if e._key is None or e._home is not None else e._key
                    names[id(e)] = name
                    table["expressions"][name] = {"rhs": FeatureBuilder._text(e), "kind": e._kind, "label": e._label}
                    host.keep_json(main, "NXParameters", table)
                    if e._home is None:
                        part.Expressions._memory.pop(name, None)
                        e._key, e._home = name, main.Name
                keys[ph] = names[id(e)]
            if obj is not None:
                table["bindings"].append([obj.Name, prop, kind, template, keys])
        host.keep_json(main, "NXParameters", table)
        return self._of(main)

    def _tagged_objects(self):
        return [o for o in self._owner._doc.Objects if host.kept(o, "NXIdentifier")]

    def _tagged_names(self):
        return {n for o in self._tagged_objects() for n in (o.Name, *host.kept_json(o, "NXMembers", []))}

    def _tagged(self):
        return [self._of(o) for o in self._tagged_objects()]

    def _untagged(self, taken):
        """Features made by hand, in the order they were made."""
        doc = self._owner._doc
        return [o for o in doc.Objects if o.Name not in taken and native_type(o) and not host.kept(o, "NXPart")]

    def _of(self, o, number=None):
        if o.Name in self._known:
            return self._known[o.Name]
        text = host.kept(o, "NXIdentifier")
        if text:
            type_, number, _inner = ident.feature(text)
        else:
            type_ = native_type(o)
        if type_ == "SKETCH":
            from .sketch import SketchFeature as cls
        else:
            cls = CLASS_OF.get(type_, Feature)
        f = self._known[o.Name] = cls(self._owner, o.Name, type_, number)
        return f

    def _of_object(self, name):
        """The feature a FreeCAD object belongs to, or None."""
        for f in self:
            if f._name_ == name or (f._name_ and name in host.kept_json(f._host(), "NXMembers", [])):
                return f
        return None

    def _items(self):
        out = []
        if self._owner._from_template():
            if self._csys0 is None:
                self._csys0 = DatumCsys(self._owner, None, "DATUM_CSYS", 0)
            out.append(self._csys0)
        tagged = sorted(self._tagged(), key=lambda f: f._number)
        last = max([f._number for f in tagged], default=0)
        return out + tagged + [self._of(o, last + i + 1) for i, o in
                               enumerate(self._untagged(self._tagged_names()))]

    # -- NXOpen
    def GetFeatures(self):
        return self._items()

    def FindObject(self, name):
        wanted = ident.feature(name)
        for f in self:
            if wanted and (f._type.upper(), f._number) == (wanted[0].upper(), wanted[1]):
                if wanted[2] and f._type == "SKETCH":
                    from .sketch import SketchDatumCsys
                    return SketchDatumCsys(f.Sketch)
                return f
            if f.Name == name and name:
                return f
        raise NXException(f"No object found with this name: {name}", ERR_NOT_FOUND)

    def GetAssociatedFeature(self, obj):
        if isinstance(obj, (DatumPlane, DatumAxis)):
            return obj.Feature
        if hasattr(obj, "_made_by"):
            return self.FindObject(obj._made_by())
        if isinstance(obj, Body):
            return obj.GetFeatures()[0]
        if isinstance(obj, Curve) and obj._sketch is not None:
            return obj._sketch.Feature
        return self._of_object(obj._host().Name)

    def GetParentFeatureOfBody(self, body):
        return body.GetFeatures()[0]

    def SuppressFeatures(self, features):
        for f in features:
            f.Suppress()

    def UnsuppressFeatures(self, features):
        for f in features:
            f.Unsuppress()

    # -- features without a builder
    def CreateUniteFeature(self, target, retain_target, tools, retain_tools, allow_non_associative=False):
        return self._combine(1, target, retain_target, tools, retain_tools)

    def CreateSubtractFeature(self, target, retain_target, tools, retain_tools, allow_non_associative=False):
        return self._combine(2, target, retain_target, tools, retain_tools)

    def CreateIntersectFeature(self, target, retain_target, tools, retain_tools, allow_non_associative=False):
        return self._combine(3, target, retain_target, tools, retain_tools)

    def _combine(self, op, target, retain_target, tools, retain_tools):
        b = BooleanBuilder(self._owner)
        b.Operation = Feature.BooleanType.ValueOf(op)
        b.Target = target
        b.Tools.SetArray(tools)
        b.RetainTarget, b.RetainTool = bool(retain_target), bool(retain_tools)
        return b.CommitFeature()

    def __getattr__(self, name):
        if name in _BUILDERS:
            cls, part = _BUILDERS[name], self._owner
            return lambda feature=None, *_rest: cls(part, feature)
        return super().__getattr__(name)


_BUILDERS = {
    "CreateBlockFeatureBuilder": BlockFeatureBuilder, "CreateCylinderBuilder": CylinderBuilder,
    "CreateConeBuilder": ConeBuilder, "CreateSphereBuilder": SphereBuilder, "CreateExtrudeBuilder": ExtrudeBuilder,
    "CreateRevolveBuilder": RevolveBuilder, "CreateEdgeBlendBuilder": EdgeBlendBuilder,
    "CreateChamferBuilder": ChamferBuilder, "CreateShellBuilder": ShellBuilder, "CreateDraftBuilder": DraftBuilder,
    "CreateBooleanBuilder": BooleanBuilder, "CreateBooleanBuilderUsingCollector": BooleanBuilder,
    "CreateHoleFeatureBuilder": HoleFeatureBuilder,
    "CreateHolePackageBuilder": HolePackageBuilder, "CreatePatternFeatureBuilder": PatternFeatureBuilder,
    "CreateMirrorFeatureBuilder": MirrorFeatureBuilder, "CreateMirrorBodyBuilder": MirrorBodyBuilder,
    "CreateSweepAlongGuideBuilder": SweepAlongGuideBuilder, "CreateTubeBuilder": TubeBuilder,
    "CreateDatumPlaneBuilder": DatumPlaneBuilder, "CreateDatumCsysBuilder": DatumCsysBuilder,
}
