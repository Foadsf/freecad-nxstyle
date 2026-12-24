# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.Part and its collections, on a FreeCAD document.

A part is a document. Names ending in .prt stay as they are in the journal; on disk the part is the .FCStd file of
the same name, because a FreeCAD file must not pretend to be an NX one. FullPath says where it really is.
"""

import os

import FreeCAD as App

from . import host, ident
from .core import (ERR_NOT_FOUND, ERR_OBJECT_NOT_ALIVE, Ignored, NXEnum, NXException, NotSupported, Prop,
                   TaggedObject, TaggedObjectCollection, notes)
from .expressions import ExpressionCollection, UnitCollection
from .features import Builder, DatumCsys, ExpressionCollectorSet, FeatureCollection
from .objects import (AxisCollection, Body, CartesianCoordinateSystem, CoordinateSystemCollection, CurveCollection,
                      DatumAxis, DatumPlane, DirectionCollection, Edge, Face, NXMatrixCollection, NXObject,
                      PlaneCollection, PointCollection, ScalarCollection, ScCollectorCollection, ScRuleFactory,
                      SectionCollection, XformCollection, curve_class)
from .sketch import SketchCollection

ERR_FILE_EXISTS = 1020004
ERR_FILE_NOT_FOUND = 1020038


# ---------------------------------------------------------------------------- files
def disk_name(path):
    """Where a part of this name is on disk: /parts/base.prt is /parts/base.FCStd."""
    path = os.path.abspath(os.path.expanduser(str(path)))
    stem, ext = os.path.splitext(path)
    return stem + ".FCStd" if ext.lower() == ".prt" else path if ext.lower() == ".fcstd" else path + ".FCStd"


def same_file(a, b):
    return bool(a and b) and os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def not_found(name):
    return NXException(f"No object found with this name: {name}", ERR_NOT_FOUND)


class _Status(TaggedObject):
    """PartLoadStatus and PartSaveStatus: everything here is loaded and saved, or raised an error."""
    NumberUnloadedParts = property(lambda self: 0)
    NumberUnsavedParts = property(lambda self: 0)
    NumberUnsavedObjects = property(lambda self: 0)

    def Dispose(self):
        pass


class PartLoadStatus(_Status):
    pass


class PartSaveStatus(_Status):
    pass


# ---------------------------------------------------------------------------- the part
class BasePart(NXObject):
    class Units(NXEnum):
        Inches = 0
        Millimeters = 1

    class SaveComponents(NXEnum):
        FalseValue = 0
        TrueValue = 1

    class CloseAfterSave(NXEnum):
        FalseValue = 0
        TrueValue = 1

    class CloseWholeTree(NXEnum):
        FalseValue = 0
        TrueValue = 1

    class CloseModified(NXEnum):
        UseResponses = 0
        CloseModified = 1
        DontCloseModified = 2

    def __init__(self, session, doc, name=None):
        self._session, self._docname, self._uid, self._name = session, doc.Name, doc.Uid, name
        self._steps = host.Steps(lambda: self._doc)
        self._steps.on_change.append(self._changed)
        self._topos, self._bodies, self._curve_wrappers, self._csets = {}, {}, {}, []
        self._made = {}

    @property
    def _part(self):
        return self

    @property
    def _doc(self):
        doc = App.listDocuments().get(self._docname)
        if doc is None or doc.Uid != self._uid:
            raise NXException("the part is closed", ERR_OBJECT_NOT_ALIVE)
        return doc

    def _host(self):
        self._doc
        return None

    def _alive(self):
        try:
            return self._doc is not None
        except NXException:
            return False

    # -- files
    @property
    def FullPath(self):
        file = self._doc.FileName
        return os.path.normpath(file) if file else self.__dict__.get("_name") or self._doc.Label

    @property
    def Leaf(self):
        return os.path.splitext(os.path.basename(self.FullPath))[0]

    Name = property(lambda self: self.Leaf)
    JournalIdentifier = property(lambda self: self.Leaf)
    PartUnits = property(lambda self: BasePart.Units.Millimeters)
    IsFullyLoaded = property(lambda self: True)
    IsReadOnly = property(lambda self: bool(self._doc.FileName) and not os.access(self._doc.FileName, os.W_OK))
    HasWriteAccess = property(lambda self: not self.IsReadOnly)
    IsModified = property(lambda self: self._modified())
    Displayed = property(lambda self: self._session.Parts.Display is self)

    def SetName(self, text):
        raise NotSupported("Part.SetName", "the name of a part is that of its file: SaveAs")

    def _modified(self):
        self._steps.flush()
        if App.GuiUp:
            import FreeCADGui as Gui
            return bool(Gui.getDocument(self._docname).Modified)
        return self._steps.count != self.__dict__.get("_saved_at", 0)

    def Save(self, save_components=None, close=None):
        path = self._doc.FileName or self.__dict__.get("_name")
        if not path:
            raise NXException("the part has no file name: use SaveAs")
        self._write(disk_name(path))
        if close is not None and int(close) == 1:
            self._close()
        return PartSaveStatus()

    def SaveAs(self, name):
        path = disk_name(name)
        if os.path.exists(path):
            raise NXException("File already exists", ERR_FILE_EXISTS)
        self._write(path)
        return PartSaveStatus()

    def _write(self, path):
        self._steps.flush()
        doc = self._doc
        folder = os.path.dirname(path)
        if not os.path.isdir(folder):
            raise NXException(f"no such folder: {folder}")
        label = os.path.splitext(os.path.basename(path))[0]
        try:
            if doc.FileName and same_file(doc.FileName, path):
                doc.save()
            else:
                doc.saveAs(path)
        except OSError as err:
            raise NXException(f"{path}: {err}") from None
        if doc.Label != label:
            doc.Label = label
        if not os.path.isfile(path):
            raise NXException(f"{path} was not written")
        self._saved_at = self._steps.count

    def Close(self, whole_tree=None, close_modified=None, responses=None):
        if close_modified is not None and int(close_modified) == 2 and self._modified():
            return
        self._close()

    def _close(self):
        self._steps.flush()
        App.closeDocument(self._docname)
        self._session._parts.pop(self._docname, None)

    def LoadFully(self):
        return PartLoadStatus()

    LoadThisPartFully = LoadFully

    def Undisplay(self):
        pass

    # -- attributes of the part itself
    def _attributes(self):
        return host.meta_json(self._doc, "NXAttributes", {})

    def _keep_attributes(self, table):
        host.keep_meta_json(self._doc, "NXAttributes", table)

    # -- what the document holds
    def _changed(self):
        """After an undo: a body that a feature had wrapped in a PartDesign body is itself again."""
        doc = self._doc
        for key, b in list(self._bodies.items()):
            was = b.__dict__.get("_was")
            if was and doc.getObject(b._name_) is None and doc.getObject(was):
                b._name_, b._was = was, None
                self._bodies[(was, b._index)] = self._bodies.pop(key)
        self._topos = {n: t for n, t in self._topos.items() if doc.getObject(n) is not None}

    def _topology(self, name):
        t = self._topos.get(name)
        if t is None:
            t = self._topos[name] = host.Topology(self, name, Face, Edge)
        return t

    def _taker(self, o):
        """The object that took this body into itself, or None."""
        for user in o.InList:
            if user.TypeId == "PartDesign::Boolean":
                if o in user.Group:
                    return user
            elif o.TypeId != "PartDesign::Body":
                if user.TypeId == "PartDesign::Body":
                    if user.BaseFeature == o:
                        return user
                elif user.isDerivedFrom("Part::Feature") and user.TypeId not in _LOOKS_ON and \
                        not user.isDerivedFrom("PartDesign::Feature"):
                    return user
        return None

    def _is_consumed(self, o):
        return self._taker(o) is not None

    def _consumer(self, o):
        user = self._taker(o)
        if user is not None and user.TypeId == "PartDesign::Boolean":
            return user.getParentGeoFeatureGroup()
        return user

    def _is_body(self, o):
        if o.TypeId == "PartDesign::Body":
            return bool(o.Shape.Faces) and not self._is_consumed(o)
        if not o.isDerivedFrom("Part::Feature") or o.TypeId in _NO_BODIES or \
                o.isDerivedFrom("Part::Part2DObject") or o.isDerivedFrom("PartDesign::Feature") or \
                o.isDerivedFrom("Part::Datum") or host.kept(o, "NXCurve"):
            return False
        parent = o.getParentGeoFeatureGroup()
        if parent is not None and parent.TypeId == "PartDesign::Body":
            return False
        return bool(o.Shape.Faces) and not self._is_consumed(o)

    def _body_wrappers(self):
        out = []
        for o in self._doc.Objects:
            if self._is_body(o):
                shape = o.Shape
                for i in range(len(shape.Solids) or len(shape.Shells) or 1):
                    out.append(self._bodies.setdefault((o.Name, i), None) or self._body(o.Name, i))
        return out

    def _body(self, name, index):
        b = self._bodies[(name, index)] = Body(self, name, index)
        return b

    def _working_body(self, body):
        """The PartDesign body of an NX body. A solid from elsewhere (STEP, Part workbench) gets one around it."""
        o = body._whole()
        if o.TypeId == "PartDesign::Body":
            return o
        doc = self._doc
        new = doc.addObject("PartDesign::Body", "Body")
        new.Label = o.Label
        new.BaseFeature = o
        o.Visibility = False
        doc.recompute()
        topo = self._topos.pop(o.Name, None)
        if topo is not None:
            topo.name = new.Name
            self._topos[new.Name] = topo
        self._bodies.pop((o.Name, body._index), None)
        self._bodies[(new.Name, 0)] = body
        body._was, body._name_, body._index = o.Name, new.Name, 0
        return new

    def _find_topology(self, identifier, bodies):
        """A face or an edge by the points in its journal identifier."""
        found = ident.topology(identifier)
        if found is None:
            raise not_found(identifier)
        kind, points, _owner = found
        kind = kind.title()
        if not points:
            raise not_found(identifier)
        import Part as OCC
        marks = [host.V(*p) for p in points]
        best, best_gap = None, 1e-3
        for b in bodies:
            for w in b._elements(kind):
                shape = w._shape()
                box = shape.BoundBox
                if any(not box.isInside(m) and _outside(box, m) > best_gap for m in marks):
                    continue
                gap = max(shape.distToShape(OCC.Vertex(m))[0] for m in marks)
                if gap < best_gap - 1e-9:
                    best, best_gap = w, gap
        if best is None:
            raise not_found(identifier)
        return best

    def _loose_curves(self):
        return [self._curve(o, None) for o in self._doc.Objects if host.kept(o, "NXCurve")]

    def _curve(self, o, edge):
        c = self._curve_wrappers.get(o.Name)
        if c is None or c._sketch is not None or not c._alive():      # a sketch took it: its name is free again
            edge = edge or o.Shape.Edges[0]
            c = self._curve_wrappers[o.Name] = curve_class(edge)(self, edge, o.Name)
        return c

    def _from_template(self):
        """NX's model template holds a datum coordinate system, DATUM_CSYS(0)."""
        return self._doc.Meta.get("NXTemplate", "") == "model"

    def _collection(self, name, make):
        if name not in self._made:
            self._made[name] = make()
        return self._made[name]

    def FindObject(self, name):
        """What a journal identifier names: a feature, a body, a face, a datum, a curve or an expression."""
        if str(name).startswith(("HANDLE", "ENTITY")):
            raise NotSupported(f"finding {name}", "handles exist only inside the NX file they were recorded in")
        for find in (self.Features.FindObject, self.Bodies.FindObject, self.Datums.FindObject,
                     self.Sketches.FindObject, self.Expressions.FindObject,
                     lambda n: self._find_topology(n, self._body_wrappers())):
            try:
                return find(name)
            except NXException:
                continue
        raise not_found(name)


_LOOKS_ON = {"Part::Mirroring", "PartDesign::SubShapeBinder", "PartDesign::ShapeBinder", "Sketcher::SketchObject",
             "PartDesign::Body"}
_NO_BODIES = {"Part::DatumPlane", "Part::DatumLine", "Part::DatumPoint", "Part::LocalCoordinateSystem",
              "PartDesign::SubShapeBinder", "PartDesign::ShapeBinder"}


def _outside(box, p):
    """How far a point is outside a box."""
    gaps = (max(box.XMin - p.x, p.x - box.XMax, 0), max(box.YMin - p.y, p.y - box.YMax, 0),
            max(box.ZMin - p.z, p.z - box.ZMax, 0))
    return max(gaps)


def _lazy(name, make):
    return property(lambda self: self._collection(name, lambda: make(self)))


class Part(BasePart):
    Features = _lazy("Features", FeatureCollection)
    Expressions = _lazy("Expressions", ExpressionCollection)
    UnitCollection = _lazy("UnitCollection", UnitCollection)
    Sketches = _lazy("Sketches", SketchCollection)
    Curves = _lazy("Curves", CurveCollection)
    Points = _lazy("Points", PointCollection)
    Scalars = _lazy("Scalars", ScalarCollection)
    Directions = _lazy("Directions", DirectionCollection)
    Axes = _lazy("Axes", AxisCollection)
    Planes = _lazy("Planes", PlaneCollection)
    Xforms = _lazy("Xforms", XformCollection)
    CoordinateSystems = _lazy("CoordinateSystems", CoordinateSystemCollection)
    NXMatrices = _lazy("NXMatrices", NXMatrixCollection)
    ScCollectors = _lazy("ScCollectors", ScCollectorCollection)
    Sections = _lazy("Sections", SectionCollection)
    ScRuleFactory = _lazy("ScRuleFactory", ScRuleFactory)
    Bodies = _lazy("Bodies", lambda p: BodyCollection(p))
    Datums = _lazy("Datums", lambda p: DatumCollection(p))
    Layers = _lazy("Layers", lambda p: LayerManager(p))
    LayerCategories = _lazy("LayerCategories", lambda p: CategoryCollection(p))
    WCS = _lazy("WCS", lambda p: WCS(p))
    Preferences = _lazy("Preferences", lambda p: Ignored(p, "Part.Preferences"))
    SaveOptions = _lazy("SaveOptions", lambda p: Ignored(p, "Part.SaveOptions"))

    @property
    def Lines(self):
        from .objects import Line
        return _Only(self, Line)

    @property
    def Arcs(self):
        from .objects import Arc
        return _Only(self, Arc)

    @property
    def MeasureManager(self):
        from .measure import MeasureManager
        return self._collection("MeasureManager", lambda: MeasureManager(self))

    @property
    def MaterialManager(self):
        from .measure import MaterialManager
        return self._collection("MaterialManager", lambda: MaterialManager(self))

    @property
    def ComponentAssembly(self):
        from .assemblies import ComponentAssembly
        return self._collection("ComponentAssembly", lambda: ComponentAssembly(self))

    @property
    def ModelingViews(self):
        from .view import ModelingViewCollection
        return self._collection("ModelingViews", lambda: ModelingViewCollection(self))

    Views = property(lambda self: self.ModelingViews)

    @property
    def DrawingSheets(self):
        from .drawings import DrawingSheetCollection
        return self._collection("DrawingSheets", lambda: DrawingSheetCollection(self))

    @property
    def DraftingViews(self):
        from .drawings import DraftingViewCollection
        return self._collection("DraftingViews", lambda: DraftingViewCollection(self))

    @property
    def PlotManager(self):
        from .drawings import PlotManager
        return self._collection("PlotManager", lambda: PlotManager(self))

    @property
    def CurrentFeature(self):
        found = self.Features._items()
        return found[-1] if found else None

    def CreateExpressionCollectorSet(self, collector, value, unit, index=0):
        kind = {"Degrees": "Angle", "Radian": "Angle"}.get(unit if isinstance(unit, str) else unit.Name, "Length")
        return ExpressionCollectorSet(self, collector, value, kind)


class _Only(TaggedObjectCollection):
    """The curves of one class: Part.Lines, Part.Arcs."""

    def __init__(self, part, cls):
        super().__init__(part)
        self._cls = cls

    def _items(self):
        return [c for c in self._owner.Curves if isinstance(c, self._cls)]


class BodyCollection(TaggedObjectCollection):
    def _items(self):
        return self._owner._body_wrappers()

    def FindObject(self, name):
        bodies = self._items()
        for b in bodies:
            if b.JournalIdentifier == name or (name and b.Name == name):
                return b
        wanted = ident.feature(name)                    # any feature of the body names it, as in NX
        if wanted:
            for b in bodies:
                if any((f._type.upper(), f._number) == (wanted[0].upper(), wanted[1]) for f in b.GetFeatures()):
                    return b
        raise not_found(name)


class DatumCollection(TaggedObjectCollection):
    def _items(self):
        out = []
        for f in self._owner.Features:
            if isinstance(f, DatumCsys):
                out += [d for d in f.GetEntities() if isinstance(d, (DatumPlane, DatumAxis))]
            elif f._type == "DATUM_PLANE":
                out.append(f.DatumPlane)
        return out

    def FindObject(self, name):
        for d in self._items():
            if d.JournalIdentifier == name or (name and d.Name == name):
                return d
        raise not_found(name)

    def CreateFixedDatumPlane(self, origin, matrix):
        from .features import DatumPlaneBuilder
        from .objects import Plane
        b = DatumPlaneBuilder(self._owner)
        b.SetPlane(Plane(self._owner, host.vec(origin), host.V(*matrix.rows[2])))
        return b.CommitFeature().DatumPlane


# ---------------------------------------------------------------------------- the work coordinate system
class WCS(TaggedObject):
    """The WCS of the session's part. Journals move it for the user's eye; features here are placed absolutely."""

    class Axis(NXEnum):
        XAxis = 1
        YAxis = 2
        ZAxis = 3

    Visibility = Prop(True)

    def __init__(self, part):
        self._part, self._placement = part, App.Placement()

    @property
    def Origin(self):
        return host.point(self._placement.Base)

    @Origin.setter
    def Origin(self, p):
        self._placement = App.Placement(host.vec(p), self._placement.Rotation)

    @property
    def CoordinateSystem(self):
        now = App.Placement(self._placement)
        return CartesianCoordinateSystem(self._part, lambda: now)

    def SetOriginAndMatrix(self, origin, matrix):
        self._placement = host.placement_of(origin, matrix)

    def SetCoordinateSystem(self, csys):
        was, self._placement = self.CoordinateSystem, App.Placement(csys._placement)
        return was

    SetCoordinateSystemCartesianAtCsys = SetCoordinateSystem

    def Rotate(self, axis, angle):
        direction = {1: host.V(1, 0, 0), 2: host.V(0, 1, 0), 3: host.V(0, 0, 1)}[int(axis)]
        self._placement = self._placement * App.Placement(host.V(), App.Rotation(direction, float(angle)))

    def Save(self):
        return self.CoordinateSystem


# ---------------------------------------------------------------------------- layers
class State(NXEnum):
    WorkLayer = 0
    Selectable = 1
    Visible = 2
    Hidden = 3


class StateInfo:
    def __init__(self, layer=0, state=State.Selectable):
        self.Layer, self.State = layer, state

    def __repr__(self):
        return f"[Layer={self.Layer},State={self.State}]"


class LayerManager(TaggedObject):
    """Layers 1 to 256. FreeCAD has none: each object keeps its number, and a hidden layer hides its objects."""

    def __init__(self, part):
        self._part = part

    def _states(self):
        return host.meta_json(self._part._doc, "NXLayers", {})

    @property
    def WorkLayer(self):
        return int(self._states().get("work", 1))

    @WorkLayer.setter
    def WorkLayer(self, number):
        self.SetState(int(number), State.WorkLayer)

    def _on(self, number):
        def its(o):
            return int(host.kept(o, "NXLayer", 1)) == number
        part = self._part
        hosts = {b._host().Name: b._host() for b in part._body_wrappers()}
        for o in part._doc.Objects:
            if host.kept(o, "NXCurve") or host.kept(o, "NXLayer", 0):
                hosts.setdefault(o.Name, o)
        return [o for o in hosts.values() if its(o)]

    def GetState(self, layer):
        self._check(layer)
        table = self._states()
        return State.WorkLayer if layer == table.get("work", 1) else State.ValueOf(table.get(str(layer), 1))

    @staticmethod
    def _check(layer):
        if not 1 <= int(layer) <= 256:
            raise NXException("Invalid layer number: layers go from 1 to 256")

    def SetState(self, layer, state, fit_all=False):
        self._check(layer)
        table = self._states()
        work = table.get("work", 1)
        if state == State.WorkLayer:
            table[str(work)] = int(State.Selectable)
            table["work"] = int(layer)
            table.pop(str(layer), None)
        elif layer == work:
            raise NXException("the work layer cannot change its state: make another layer the work layer first")
        else:
            table[str(int(layer))] = int(state)
        was_hidden = self.GetState(layer) == State.Hidden
        host.keep_meta_json(self._part._doc, "NXLayers", table)
        if (state == State.Hidden) != was_hidden:
            self._part._steps.edit("Layer Settings")
            for o in self._on(int(layer)):
                o.Visibility = state != State.Hidden

    def ChangeStates(self, states, fit_all=False):
        for s in sorted(states, key=lambda s: s.State != State.WorkLayer):
            if not (s.Layer == self.WorkLayer and s.State != State.WorkLayer):
                self.SetState(s.Layer, s.State)

    def GetAllObjectsOnLayer(self, layer):
        names = {o.Name for o in self._on(int(layer))}
        return [b for b in (*self._part._body_wrappers(), *self._part.Curves) if b._name_ in names]

    def MoveDisplayableObjects(self, layer, objects):
        for o in objects:
            o.Layer = layer

    def _show(self, o, number):
        if self.GetState(number) == State.Hidden:
            o.Visibility = False

    def _stamp(self, o):
        """A new object goes on the work layer."""
        if self.WorkLayer != 1:
            host.keep(o, "NXLayer", self.WorkLayer, "App::PropertyInteger")


class Category(NXObject):
    def __init__(self, part, name):
        self._part, self._name = part, name

    Name = property(lambda self: self._name)
    JournalIdentifier = property(lambda self: self._name)

    @property
    def Description(self):
        return self._part.LayerCategories._table()[self._name]["description"]

    def GetMemberLayers(self):
        return list(self._part.LayerCategories._table()[self._name]["layers"])

    def SetMemberLayers(self, layers):
        table = self._part.LayerCategories._table()
        table[self._name]["layers"] = sorted({int(n) for n in layers})
        host.keep_meta_json(self._part._doc, "NXLayerCategories", table)


class CategoryCollection(TaggedObjectCollection):
    def _table(self):
        return host.meta_json(self._owner._doc, "NXLayerCategories", {})

    def _items(self):
        return [self.FindObject(n) for n in self._table()]

    def CreateCategory(self, name, description, layers):
        table = self._table()
        name = str(name).upper()
        if name in table:
            raise NXException(f"the layer category {name} exists already")
        table[name] = {"description": str(description), "layers": sorted({int(n) for n in layers})}
        host.keep_meta_json(self._owner._doc, "NXLayerCategories", table)
        return self.FindObject(name)

    def FindObject(self, name):
        if str(name).upper() not in self._table():
            raise not_found(name)
        return self._owner._collection(f"Category {str(name).upper()}", lambda: Category(self._owner,
                                                                                         str(name).upper()))


# ---------------------------------------------------------------------------- the parts of the session
class FileNewApplication(NXEnum):
    Drafting = 0
    Modeling = 1
    Studio = 2
    Assemblies = 3
    Gateway = 4
    RoutingElectrical = 5
    RoutingMechanical = 6
    RoutingLogical = 7
    Nxsheetmetal = 8
    SheetTemplate = 9
    CaeFem = 10
    CaeSim = 11


class FileNewTemplateType(NXEnum):
    Workset = 0
    Item = 1
    DesignElement = 2
    DesignControlElement = 3
    DesignFeature = 4
    Generic = 5
    Sheet = 6
    DiagrammingSheetpart = 7
    Last = 8


class DisplayPartOption(NXEnum):
    ReplaceExisting = 0
    AllowAdditional = 1


class PartDisplayPartWorkPartOption(NXEnum):
    SameAsDisplay = 0
    UseLast = 1


class FileNew(Builder):
    """File > New: makes the part and its file."""
    Application = Prop(FileNewApplication.Modeling)
    ApplicationName = Prop("ModelTemplate")
    TemplateFileName = Prop("")
    TemplatePresentationName = Prop("")
    TemplateType = Prop(FileNewTemplateType.Item)
    Units = Prop(BasePart.Units.Millimeters, BasePart.Units)
    UseBlankTemplate = Prop(False)
    UsesMasterModel = Prop("No")
    MasterFileName = Prop("")
    NewFileName = Prop("")
    ItemType = Prop("")
    RelationType = Prop("")
    Specialization = Prop("")
    DesignElementState = Prop("")
    DesignElementType = Prop("")
    MakeDisplayedPart = Prop(True)
    DisplayPartOption = Prop(DisplayPartOption.AllowAdditional)

    def __init__(self, session):
        super().__init__(None)
        self._session = session

    def SetCanCreateAltrep(self, on):
        pass

    def GetCanCreateAltrep(self):
        return False

    def SetAddMasterFlag(self, on):
        pass

    def GetAddMasterFlag(self):
        return False

    def _commit(self):
        app = str(self.ApplicationName)
        if app.startswith(("Cae", "Simulation", "Fem")) or self.Application in (10, 11):
            raise NotSupported(f"a new part of the application {app}")
        template = "" if self.UseBlankTemplate else os.path.basename(self.TemplateFileName).lower()
        model = template.startswith("model") or not template and not self.UseBlankTemplate and "Model" in app
        part = self._session.Parts._new(self.NewFileName, self.Units, "model" if model else "",
                                        show=self.MakeDisplayedPart)
        part._write(disk_name(self.NewFileName))
        return part


class PartCollection(TaggedObjectCollection):
    class SdpsStatus(NXEnum):
        Ok = 0
        OutsideModelling = 1
        DrawingDisplayed = 2
        InPartsList = 3
        Gdt = 4
        UnitsMismatch = 5

    class RefsetOption(NXEnum):
        Entire = 0
        Current = 1
        PreserveRefset = 2

    class WorkComponentOption(NXEnum):
        Visible = 0
        Given = 1

    LoadOptions = property(lambda self: self._session._ignored("Parts.LoadOptions"))
    SaveOptions = property(lambda self: self._session._ignored("Parts.SaveOptions"))

    def __init__(self, session):
        super().__init__(session)
        self._session = session
        self._work = None                       # a component being edited in its assembly; else the shown part

    # -- which part
    def _of(self, doc, name=None):
        parts = self._session._parts
        p = parts.get(doc.Name)
        if p is None or p._uid != doc.Uid:
            p = parts[doc.Name] = Part(self._session, doc, name)
        return p

    def _items(self):
        return [self._of(d) for d in App.listDocuments().values() if not d.Temporary]

    @property
    def Display(self):
        doc = App.ActiveDocument
        return self._of(doc) if doc is not None else None

    @property
    def Work(self):
        if self._work is not None and self._work._alive():
            return self._work
        return self.Display

    BaseDisplay = property(lambda self: self.Display)
    BaseWork = property(lambda self: self.Work)
    WorkComponent = property(lambda self: None)

    def SetWork(self, part):
        if part is None:
            raise NXException("there is no part to make the work part")
        part._doc
        self._work = part

    def SetWorkComponent(self, component, *_options):
        self._work = component.Prototype if component is not None else None
        return PartLoadStatus()

    def SetWorkComponentOverride(self, component):
        return self.SetWorkComponent(component)

    def _show(self, part):
        part._doc
        self._work = None
        App.setActiveDocument(part._docname)

    def SetDisplay(self, part, maintain_work_part=False, set_entire_part=False):
        """(status of the display, load status)."""
        work = self.Work
        self._show(part)
        if maintain_work_part:
            self._work = work
        return self.SdpsStatus.Ok, PartLoadStatus()

    def SetActiveDisplay(self, part, display_option=None, work_option=None):
        return self.SetDisplay(part, work_option is not None and int(work_option) == 1)

    def GetDisplayedParts(self):
        return [self.Display] if self.Display else []

    # -- new and open
    def _new(self, name, units, template, show=True):
        if int(units) == 0:
            raise NotSupported("a part in inches", "FreeCAD's documents are in millimetres; expressions may use "
                                                   "inch units")
        if not name:
            raise NXException("the new part needs a file name")
        path = disk_name(name)
        if os.path.exists(path) or self._loaded(path, name) is not None:
            raise NXException("File already exists", ERR_FILE_EXISTS)
        was = App.ActiveDocument
        doc = App.newDocument(os.path.splitext(os.path.basename(path))[0])
        doc.UndoMode = 1
        if template:
            doc.Meta = {**doc.Meta, "NXTemplate": template}
        part = self._of(doc, str(name))
        if show or was is None:
            self._show(part)
        else:
            App.setActiveDocument(was.Name)
        return part

    def NewDisplay(self, name, units):
        return self._new(name, units, "")

    NewBaseDisplay = NewDisplay
    New = NewDisplay

    def FileNew(self):
        return FileNew(self._session)

    def _loaded(self, path, name=""):
        for p in self._items():
            file = p._doc.FileName
            if same_file(file, path) if file else p.__dict__.get("_name") == name and bool(name):
                return p
        return None

    def _load(self, name, show):
        path = disk_name(name)
        if self._loaded(path, str(name)) is not None:
            raise NXException("File already exists", ERR_FILE_EXISTS)       # NX's words for a part that is loaded
        if not os.path.isfile(path):
            original = os.path.abspath(str(name))
            if original.lower().endswith(".prt") and os.path.isfile(original):
                from .prtfile import convert
                path = convert(original)
            else:
                raise NXException(f"File not found: {name}", ERR_FILE_NOT_FOUND)
        was = App.ActiveDocument
        doc = App.openDocument(path)
        doc.UndoMode = 1
        part = self._of(doc)
        if show or was is None:
            self._show(part)
        else:
            App.setActiveDocument(was.Name)
        return part, PartLoadStatus()

    def Open(self, name):
        return self._load(name, False)

    def OpenDisplay(self, name):
        return self._load(name, True)

    OpenBase = Open
    OpenBaseDisplay = OpenDisplay

    def OpenActiveDisplay(self, name, option=None):
        return self._load(name, True)

    def FindObject(self, name):
        text = str(name)
        for p in self._items():
            if text in (p.FullPath, p.Leaf, p.__dict__.get("_name")) or same_file(p._doc.FileName, disk_name(text)):
                return p
        raise not_found(name)

    # -- save and close
    def SaveAll(self):
        for p in self._items():
            if p._doc.FileName or p.__dict__.get("_name"):
                p.Save()
        return PartSaveStatus()

    def CloseAll(self, close_modified=None, responses=None):
        for p in self._items():
            p.Close(None, close_modified, responses)

    def NewPartCloseResponses(self):
        notes.add("Parts.NewPartCloseResponses: parts are closed without questions")
        return self._session._ignored("PartCloseResponses")
