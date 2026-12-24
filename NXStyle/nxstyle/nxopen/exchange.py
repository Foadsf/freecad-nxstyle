# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.DexManager: STEP, IGES and STL files, written and read by Open CASCADE."""

import os

import FreeCAD as App
import Part as OCC

from . import host
from .core import Child, NXEnum, NXException, NotSupported, Prop, SelectList, TaggedObject
from .features import Builder
from .objects import Body


class ObjectTypeSelector(TaggedObject):
    Curves = Prop(False)
    Surfaces = Prop(False)
    Solids = Prop(True)
    Annotations = Prop(False)
    Structures = Prop(False)
    Csys = Prop(False)
    PmiData = Prop(False)
    Wireframe = Prop(False)
    ProductData = Prop(False)
    AnnotationsPmi = Prop(False)

    def __init__(self, owner=None):
        pass


class ObjectSelector(TaggedObject):
    class Scope(NXEnum):
        EntirePart = 0
        SelectedObjects = 1

    SelectionScope = Prop(Scope.EntirePart, Scope)
    SelectionComp = Child(SelectList)

    def __init__(self, owner=None):
        pass


class DexBuilder(Builder):
    InputFile = Prop("")
    OutputFile = Prop("")
    SettingsFile = Prop("")
    FileSaveFlag = Prop(False)
    FileOpenFlag = Prop(False)
    LayerMask = Prop("1-256")
    ProcessHoldFlag = Prop(False)
    ObjectTypes = Child(ObjectTypeSelector)
    Author = Prop("")
    Company = Prop("")
    Authorization = Prop("")
    Description = Prop("")

    def __init__(self, session):
        super().__init__(None)
        self._session = session

    def _out(self):
        if not self.OutputFile:
            raise NXException("the export needs an output file")
        path = os.path.abspath(str(self.OutputFile))
        if not os.path.isdir(os.path.dirname(path)):
            raise NXException(f"no such folder: {os.path.dirname(path)}")
        return path

    def _source(self):
        """The part to export: the displayed one, or the file ExistingPart names."""
        if getattr(self, "ExportFrom", 0) == 1 and self.InputFile:
            parts = self._session.Parts
            from .part import disk_name
            loaded = parts._loaded(disk_name(self.InputFile), str(self.InputFile))
            if loaded is None:
                loaded = parts.Open(self.InputFile)[0]
            return loaded
        part = self._session.Parts.Display
        if part is None:
            raise NXException("there is no part to export")
        return part

    def _export_objects(self):
        """The FreeCAD objects to write: the chosen bodies, or everything the part shows as a body or component."""
        chosen = self.ExportSelectionBlock.SelectionComp.GetArray() if \
            isinstance(self.ExportSelectionBlock, ObjectSelector) and \
            self.ExportSelectionBlock.SelectionScope == ObjectSelector.Scope.SelectedObjects else []
        if chosen:
            return _hosts(chosen)
        part = self._source()
        out = _hosts(part._body_wrappers()) + [c._host() for c in part.ComponentAssembly._top()]
        if not out:
            raise NXException("there is nothing to export")
        return out


def _hosts(objects):
    out = []
    for o in objects:
        h = o._host()
        if h is not None and h not in out:
            out.append(h)
    return out


def _done(path, before):
    if not os.path.isfile(path) or os.path.getsize(path) == 0 or os.stat(path).st_mtime_ns == before:
        raise NXException(f"{path} was not written")


def _stamp(path):
    return os.stat(path).st_mtime_ns if os.path.isfile(path) else None


class StepCreator(DexBuilder):
    class ExportAsOption(NXEnum):
        Ap203 = 0
        Ap214 = 1
        Ap242 = 2

    class ExportFromOption(NXEnum):
        DisplayPart = 0
        ExistingPart = 1

    class EntityNameOption(NXEnum):
        LongName = 0
        ShortName = 1

    class ExternalReferenceStructureOption(NXEnum):
        Basic = 0
        Nested = 1

    ExportAs = Prop(ExportAsOption.Ap214, ExportAsOption)
    ExportFrom = Prop(ExportFromOption.DisplayPart, ExportFromOption)
    EntityNames = Prop(EntityNameOption.LongName, EntityNameOption)
    ExportExtRefStructureAs = Prop(ExternalReferenceStructureOption.Basic, ExternalReferenceStructureOption)
    ExportExtRef = Prop(False)
    ExportSelectionBlock = Child(ObjectSelector)
    BsplineTol = Prop(0.0254)
    ColorAndLayers = Prop(False)
    ValidationProperties = Prop(False)
    _schemas = ("AP203", "AP214IS", "AP242DIS")

    def _commit(self):
        path = self._out()
        objects = self._export_objects()
        real = path if path.lower().endswith((".step", ".stp")) else path + ".stp"
        before = _stamp(real)
        OCC.setStaticValue("write.step.schema", self._schemas[int(self.ExportAs)])
        try:
            import Import
            Import.export(objects, real)
        finally:
            OCC.setStaticValue("write.step.schema", "AP214IS")
        _done(real, before)


class Step203Creator(StepCreator):
    ExportAs = Prop(StepCreator.ExportAsOption.Ap203, StepCreator.ExportAsOption)


class Step214Creator(StepCreator):
    pass


class IgesCreator(DexBuilder):
    class ExportFromOption(NXEnum):
        DisplayPart = 0
        ExistingPart = 1

    ExportFrom = Prop(ExportFromOption.DisplayPart, ExportFromOption)
    ExportModelData = Prop(True)
    ExportDrawings = Prop(False)
    ExportSelectionBlock = Child(ObjectSelector)
    MapTabCylToBSurf = Prop(True)
    BcurveTol = Prop(0.0508)
    IdenticalPointResolution = Prop(0.001)
    MaxThreeDMdlSpace = Prop(10000.0)
    FlattenAssembly = Prop(True)

    def _commit(self):
        path = self._out()
        if self.ExportDrawings:
            raise NotSupported("IGES files of drawings")
        real = path if path.lower().endswith((".igs", ".iges")) else path + ".igs"
        before = _stamp(real)
        OCC.export(self._export_objects(), real)
        _done(real, before)


class STLCreator(DexBuilder):
    class OutputTypeEnum(NXEnum):
        Binary = 0
        Text = 1

    class SheetBodyExportOptionEnum(NXEnum):
        IndividualSheets = 0
        JoinSheets = 1

    OutputType = Prop(OutputTypeEnum.Binary, OutputTypeEnum)
    ChordalTol = Prop(0.058)
    AdjacencyTol = Prop(0.058)
    AngularTol = Prop(18.0)
    AutoNormalGen = Prop(False)
    TriangleDisplay = Prop(False)
    NormalDisplay = Prop(False)
    ReverseNormalDirection = Prop(False)
    ErrorMessageDisplay = Prop(False)
    HeaderInfo = Prop("")
    SheetBodyExportOption = Prop(SheetBodyExportOptionEnum.IndividualSheets)
    ExportSelectionBlock = Child(SelectList)

    def _commit(self):
        import math

        import MeshPart
        path = self._out()
        chosen = self.ExportSelectionBlock.GetArray()
        shapes = []
        for o in chosen or self._source()._body_wrappers():
            if isinstance(o, Body):
                shapes.append(o._shape())
            else:
                shapes.append(o._shape() if callable(getattr(o, "_shape", None)) else o._host().Shape)
        if not shapes:
            raise NXException("there is nothing to export")
        mesh = MeshPart.meshFromShape(Shape=OCC.makeCompound(shapes), LinearDeflection=self.ChordalTol,
                                      AngularDeflection=math.radians(self.AngularTol), Relative=False)
        if self.ReverseNormalDirection:
            mesh.flipNormals()
        real = path if path.lower().endswith(".stl") else path + ".stl"
        before = _stamp(real)
        mesh.write(real, "STL" if self.OutputType == self.OutputTypeEnum.Binary else "AST")
        _done(real, before)


class _Importer(DexBuilder):
    class ImportToOption(NXEnum):
        WorkPart = 0
        NewPart = 1

    ImportTo = Prop(ImportToOption.WorkPart, ImportToOption)
    ImportToTeamcenter = Prop(False)
    LayerDefault = Prop(1)
    FlattenAssembly = Prop(False)
    Optimize = Prop(False)
    SewSurfaces = Prop(False)
    SimplifyGeometry = Prop(False)
    SmoothBSurfaces = Prop(True)
    SmoothBSurf = Prop(True)
    GeomFixupTol = Prop(0.0254)
    SurfTrimTol = Prop(0.0254)
    MapViewDep = Prop(False)
    Messages = Prop(0)

    def _commit(self):
        path = os.path.abspath(str(self.InputFile))
        if not os.path.isfile(path):
            raise NXException(f"File not found: {self.InputFile}")
        parts = self._session.Parts
        if self.ImportTo == self.ImportToOption.NewPart:
            from .part import BasePart
            part = parts._new(self.OutputFile or os.path.splitext(path)[0], BasePart.Units.Millimeters, "")
        else:
            part = parts.Work
            if part is None:
                raise NXException("there is no work part to import into")
        with part._steps.step("Import"):
            before = {o.Name for o in part._doc.Objects}
            self._read(path, part)
            part._doc.recompute()
            if {o.Name for o in part._doc.Objects} == before:
                raise NXException(f"nothing could be read from {path}")

    @staticmethod
    def _read(path, part):
        # Import (the STEP and IGES reader with names, colors and structure) works on documents by name
        import Import
        active = App.ActiveDocument
        Import.insert(path, part._docname)
        if active is not None and App.ActiveDocument is not active:
            App.setActiveDocument(active.Name)
        for o in part._doc.Objects:                 # one solid, one body: what NX makes of the file
            if o.TypeId == "Part::Feature" and len(host.solids_of(o)) > 1:
                o.Label = o.Label or "Import"


class Step203Importer(_Importer):
    pass


class Step214Importer(_Importer):
    pass


class Step242Importer(_Importer):
    pass


class IgesImporter(_Importer):
    ImportToEnum = _Importer.ImportToOption


class DexManager(TaggedObject):
    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        cls = _MAKERS.get(name)
        if cls is not None:
            session = self._session
            return lambda: cls(session)
        return super().__getattr__(name)


_MAKERS = {
    "CreateStepCreator": StepCreator, "CreateStep203Creator": Step203Creator, "CreateStep214Creator": Step214Creator,
    "CreateIgesCreator": IgesCreator, "CreateStlCreator": STLCreator, "CreateStep203Importer": Step203Importer,
    "CreateStep214Importer": Step214Importer, "CreateStep242Importer": Step242Importer,
    "CreateIgesImporter": IgesImporter,
}