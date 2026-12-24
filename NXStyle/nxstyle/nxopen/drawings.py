# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.Drawings: sheets are TechDraw pages, drafting views are TechDraw views.

Sheets, base views, projected views, the set of standard views and the PDF are here. Sections, details,
dimensions, notes and tables on a sheet are not; they raise NotSupported, and NX-Style's Drafting application
makes them.
"""

import os

import FreeCAD as App
import Part as OCC

from . import host
from .core import Child, NXEnum, NXException, NotSupported, Prop, SelectSingle, TaggedObject, TaggedObjectCollection
from .features import Builder
from .objects import NXObject
from .view import View

V = App.Vector
# view -> (towards the viewer, to the right on paper), as NX's model views look
LOOK = {
    "TOP": (V(0, 0, 1), V(1, 0, 0)), "BOTTOM": (V(0, 0, -1), V(1, 0, 0)), "FRONT": (V(0, -1, 0), V(1, 0, 0)),
    "BACK": (V(0, 1, 0), V(-1, 0, 0)), "RIGHT": (V(1, 0, 0), V(0, 1, 0)), "LEFT": (V(-1, 0, 0), V(0, -1, 0)),
    "ISOMETRIC": (V(1, -1, 1), V(1, 1, 0)), "TRIMETRIC": (V(0.5, -0.8, 0.4), V(0.8, 0.5, 0)),
}
SCALES = (20.0, 10.0, 5.0, 2.0, 1.0, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01, 0.005, 0.002, 0.001)


def _views(page):
    return [v for v in page.Views if v.isDerivedFrom("TechDraw::DrawViewPart")]


class DraftingView(View):
    """A view on a sheet. Its reference point is the middle of the view, in millimetres of paper."""

    def __init__(self, part, name):
        self._part, self._name_ = part, name

    def _host(self):
        o = self._part._doc.getObject(self._name_)
        if o is None:
            raise NXException("the view is no longer alive", 1010001)
        return o

    Name = property(lambda self: host.kept(self._host(), "NXName") or self._host().Label)
    JournalIdentifier = property(lambda self: self.Name)
    IsOutOfDate = property(lambda self: "Touched" in self._host().State)
    Scale = property(lambda self: float(self._host().Scale))

    def _view(self):
        return None

    def GetDrawingReferencePoint(self):
        o = self._host()
        return host.point(V(o.X.Value, o.Y.Value, 0))

    def SetDrawingReferencePoint(self, p):
        self._part._steps.edit("Move View")
        o = self._host()
        o.X, o.Y = p.X, p.Y

    MoveView = SetDrawingReferencePoint

    def Update(self):
        self._part._doc.recompute()

    Commit = Update

    def SetScale(self, scale):
        self._part._steps.edit("View Scale")
        o = self._host()
        o.ScaleType, o.Scale = "Custom", float(scale)

    def AskVisibleObjects(self):
        raise NotSupported("DraftingView.AskVisibleObjects", "the lines of a view have no NX objects here")


class DrawingSheet(NXObject):
    class Unit(NXEnum):
        Inches = 1
        Millimeters = 2

    class StandardSheetSize(NXEnum):
        A = 0
        B = 1
        C = 2
        D = 3
        E = 4
        F = 5
        H = 6
        J = 7
        A0 = 8
        A1 = 9
        A2 = 10
        A3 = 11
        A4 = 12

    class ProjectionAngleType(NXEnum):
        FirstAngle = 1
        ThirdAngle = 2

    def __init__(self, part, name):
        self._part, self._name_ = part, name

    def _host(self):
        o = self._part._doc.getObject(self._name_)
        if o is None:
            raise NXException("the drawing sheet is no longer alive", 1010001)
        return o

    Name = property(lambda self: host.kept(self._host(), "NXName") or self._host().Label)
    JournalIdentifier = property(lambda self: self.Name)
    Units = property(lambda self: self.Unit.Millimeters)
    Height = property(lambda self: float(self._host().Template.Height.Value))
    Length = property(lambda self: float(self._host().Template.Width.Value))
    IsOutOfDate = property(lambda self: any("Touched" in v.State for v in _views(self._host())))

    @property
    def ProjectionAngle(self):
        first = self._host().ProjectionType == "First angle"
        return self.ProjectionAngleType.FirstAngle if first else self.ProjectionAngleType.ThirdAngle

    def Open(self):
        self._part.DrawingSheets._current = self
        view = getattr(self._host(), "ViewObject", None)
        if hasattr(view, "doubleClicked"):
            view.doubleClicked()

    def GetDraftingViews(self):
        return [self._part.DraftingViews._of(v) for v in _views(self._host())]

    def GetScale(self):
        """(numerator, denominator)."""
        s = float(self._host().Scale)
        return (s, 1.0) if s >= 1 else (1.0, 1.0 / s)


class DrawingSheetCollection(TaggedObjectCollection):
    def __init__(self, part):
        super().__init__(part)
        self._current, self._known = None, {}
        part._steps.on_change.append(self._known.clear)

    def _of(self, page):
        if page.Name not in self._known:
            self._known[page.Name] = DrawingSheet(self._owner, page.Name)
        return self._known[page.Name]

    def _items(self):
        return [self._of(o) for o in self._owner._doc.Objects if o.TypeId == "TechDraw::DrawPage"]

    def FindObject(self, name):
        for s in self._items():
            if s.Name == name:
                return s
        raise NXException(f"No object found with this name: {name}", 3520016)

    @property
    def CurrentDrawingSheet(self):
        if self._current is not None and self._current._alive():
            return self._current
        found = self._items()
        return found[-1] if found else None

    def InsertSheet(self, name, *args):
        """(name, size, numerator, denominator, angle) or (name, unit, width, height, numerator, denominator,
        angle)."""
        size = DrawingSheet.StandardSheetSize
        if len(args) == 4:
            which, numerator, denominator, angle = args
            which = size.ValueOf(which).name
            if which in ("F", "H", "J", "C", "D", "E"):
                raise NotSupported(f"the sheet size {which}")
            file = f"ISO/{which}_Landscape_blank.svg" if which.startswith("A") and len(which) == 2 else \
                f"ASME/ANSI{which}_Landscape_blank.svg"
        elif len(args) == 6:
            unit, width, height, numerator, denominator, angle = args
            if int(unit) != 2:
                raise NotSupported("drawing sheets in inches")
            table = {(1189, 841): "A0", (841, 594): "A1", (594, 420): "A2", (420, 297): "A3", (297, 210): "A4"}
            which = table.get((round(width), round(height))) or table.get((round(height), round(width)))
            if which is None:
                raise NotSupported(f"a sheet of {width:g} x {height:g} mm", "use a standard size")
            file = f"ISO/{which}_Landscape_blank.svg"
        else:
            raise TypeError("DrawingSheets.InsertSheet: a sheet size or a width and height is needed")
        if any(s.Name == name for s in self._items()):
            raise NXException(f"the drawing sheet {name} exists already")
        template = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates", *file.split("/"))
        if not os.path.isfile(template):
            raise NXException(f"FreeCAD has no template {file}")
        part, doc = self._owner, self._owner._doc
        with part._steps.step("Drawing Sheet"):
            page = doc.addObject("TechDraw::DrawPage", "Page")
            paper = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
            paper.Template = template
            page.Template = paper
            page.Label = str(name)
            page.Scale = float(numerator) / float(denominator)
            page.ProjectionType = "First angle" if int(angle) == 1 else "Third angle"
            host.keep(page, "NXName", str(name))
            doc.recompute()
        sheet = self._of(page)
        sheet.Open()
        return sheet


# ---------------------------------------------------------------------------- views
class _ViewScale(TaggedObject):
    Numerator = Prop(1.0)
    Denominator = Prop(1.0)

    def __init__(self, owner=None):
        pass

    def _value(self, page):
        chosen = type(self).Numerator.is_set(self) or type(self).Denominator.is_set(self)
        return self.Numerator / self.Denominator if chosen else float(page.Scale)


class _PlacedAt(SelectSingle):
    """Placement.Placement.SetValue(None, view, point): the last argument is the place on the paper."""

    def SetValue(self, *args):
        self.Value = args[-1]


class ViewPlacementBuilder(TaggedObject):
    Placement = Child(_PlacedAt)
    Associative = Prop(True)
    AlignmentMethod = Prop(0)
    AlignmentOption = Prop(0)
    AlignmentView = Child(SelectSingle)
    Offset = Prop(0.0)
    LockOffset = Prop(False)

    def __init__(self, owner=None):
        pass


class SelectModelViewBuilder(TaggedObject):
    SelectedView = Prop(None)

    def __init__(self, owner=None):
        pass


class ParentViewBuilder(TaggedObject):
    View = Child(SelectSingle)

    def __init__(self, owner=None):
        pass


class _ViewBuilder(Builder):
    def _sources(self):
        out = []
        for b in self._part._body_wrappers():
            if b._host() not in out:
                out.append(b._host())
        out += [c._host() for c in self._part.ComponentAssembly._top()]
        if not out:
            raise NXException("there is nothing to draw: the part has no body")
        return out

    def _sheet(self):
        sheet = self._part.DrawingSheets.CurrentDrawingSheet
        if sheet is None:
            raise NXException("there is no drawing sheet: insert one first")
        return sheet

    def _make(self, name, towards, right, x, y, scale):
        part, doc = self._part, self._part._doc
        page = self._sheet()._host()
        o = doc.addObject("TechDraw::DrawViewPart", "View")
        page.addView(o)
        o.Source = self._sources()
        o.Direction, o.XDirection = towards.normalize(), right.normalize()
        o.ScaleType, o.Scale = "Custom", scale
        o.X, o.Y = x, y
        number = 1 + sum(1 for q in doc.Objects if q.TypeId == "TechDraw::DrawViewPart" and host.kept(q, "NXName"))
        host.keep(o, "NXName", f"{name}@{number}")
        o.Label = f"{name}@{number}"
        host.recompute(doc, [o])
        return part.DraftingViews._of(o)


class BaseViewBuilder(_ViewBuilder):
    SelectModelView = Child(SelectModelViewBuilder)
    Placement = Child(ViewPlacementBuilder)
    Scale = Child(_ViewScale)

    def _commit(self):
        view = self.SelectModelView.SelectedView
        name = view.Name.upper() if view is not None else "TOP"
        towards, right = (V(v) for v in LOOK[name])
        at = self.Placement.Placement.Value
        sheet = self._sheet()
        x, y = (at.X, at.Y) if at is not None else (sheet.Length / 2, sheet.Height / 2)
        with self._part._steps.step("Base View"):
            return self._make(name, towards, right, x, y, self.Scale._value(sheet._host()))


class ProjectedViewBuilder(_ViewBuilder):
    """A view projected from its parent towards the side it is placed on."""
    Parent = Child(ParentViewBuilder)
    Placement = Child(ViewPlacementBuilder)

    def _commit(self):
        parent, at = self.Parent.View.Value, self.Placement.Placement.Value
        if parent is None or at is None:
            raise NXException("a projected view needs its parent and a place")
        p = parent._host()
        dx, dy = at.X - p.X.Value, at.Y - p.Y.Value
        z, x = V(p.Direction), V(p.XDirection)
        up = z.cross(x)
        first = self._sheet().ProjectionAngle == DrawingSheet.ProjectionAngleType.FirstAngle
        side = (V(x) if dx > 0 else x.negative()) if abs(dx) >= abs(dy) else (V(up) if dy > 0 else up.negative())
        towards = side.negative() if first else side        # third angle: the view lies on the side it looks from
        if abs(dx) >= abs(dy):
            right, place = up.cross(towards), (at.X, p.Y.Value)
        else:
            right, place = x, (p.X.Value, at.Y)
        with self._part._steps.step("Projected View"):
            return self._make("ORTHO", towards, right, *place, float(p.Scale))


class StandardViewsBuilder(_ViewBuilder):
    class Type(NXEnum):
        FrontTop = 0
        FrontRight = 1
        FrontLeft = 2
        FrontTopRight = 3
        FrontTopLeft = 4
        FrontTopRightIso = 5
        FrontTopLeftIso = 6

    class View(NXEnum):
        Drawing = 0
        Base = 1

    class Placement(NXEnum):
        Center = 0
        Corner = 1

    LayoutType = Prop(Type.FrontTopRightIso, Type)
    ViewType = Prop(View.Base)
    PlacementType = Prop(Placement.Center)
    Autoscale = Prop(True)
    MarginBetweenViews = Prop(5.0)
    MarginToBorder = Prop(20.0)
    Part = Prop(None)
    Scale = Child(_ViewScale)

    def _commit(self):
        if self.PlacementType == self.Placement.Corner:
            raise NotSupported("StandardViewsBuilder.Placement.Corner")
        name = self.LayoutType.name
        names = [n for n in ("FRONT", "TOP", "RIGHT", "LEFT") if n.title() in name] + \
            (["ISOMETRIC"] if name.endswith("Iso") else [])
        sheet = self._sheet()
        page = sheet._host()
        first = sheet.ProjectionAngle == DrawingSheet.ProjectionAngleType.FirstAngle
        size = {n: self._extent(*LOOK[n]) for n in names}
        # columns left, middle, right and rows below, middle, above of the front view
        side = next((n for n in ("RIGHT", "LEFT") if n in names), None)
        column = {"FRONT": 0, "TOP": 0}
        if side:
            column[side] = (1 if side == "RIGHT" else -1) * (-1 if first else 1)
        row = {"FRONT": 0, side: 0, "TOP": -1 if first else 1}
        if "ISOMETRIC" in names:
            column["ISOMETRIC"], row["ISOMETRIC"] = column.get(side, 1), row["TOP"]
        gap = self.MarginBetweenViews
        columns, rows = sorted({column[n] for n in names}), sorted({row[n] for n in names})
        width = {c: max(size[n][0] for n in names if column[n] == c) for c in columns}
        height = {r: max(size[n][1] for n in names if row[n] == r) for r in rows}
        room = (sheet.Length - 2 * self.MarginToBorder - gap * (len(columns) - 1),
                sheet.Height - 2 * self.MarginToBorder - gap * (len(rows) - 1))
        scale = self.Scale._value(page)
        if self.Autoscale:
            fit = min(room[0] / max(sum(width.values()), 1e-9), room[1] / max(sum(height.values()), 1e-9))
            scale = next((s for s in SCALES if s <= fit * (1 + 1e-9)), fit)
        spare = ((sheet.Length - scale * sum(width.values())) / (len(columns) + 1),
                 (sheet.Height - scale * sum(height.values())) / (len(rows) + 1))
        x_of, y_of, x, y = {}, {}, 0.0, 0.0
        for c in columns:
            x += spare[0]
            x_of[c] = x + scale * width[c] / 2
            x += scale * width[c]
        for r in rows:
            y += spare[1]
            y_of[r] = y + scale * height[r] / 2
            y += scale * height[r]
        with self._part._steps.step("Standard Views"):
            page.Scale = scale
            made = [self._make(n, V(LOOK[n][0]), V(LOOK[n][1]), x_of[column[n]], y_of[row[n]], scale)
                    for n in names]
        return made[0]

    def _extent(self, towards, right):
        """(width, height) of the model as this view sees it."""
        frame = host.frame(V(), V(right), V(towards)).inverse()
        boxes = []
        for o in self._sources():
            shape = OCC.getShape(o).copy()
            shape.transformShape(frame.Matrix)
            boxes.append(host.exact_box(shape))
        return (max(b[3] for b in boxes) - min(b[0] for b in boxes),
                max(b[4] for b in boxes) - min(b[1] for b in boxes))


class DraftingViewCollection(TaggedObjectCollection):
    class ViewUpdateOption(NXEnum):
        All = 0
        OutOfDate = 1
        OutOfDateAutomatic = 2

    def __init__(self, part):
        super().__init__(part)
        self._known = {}
        part._steps.on_change.append(self._known.clear)

    def _of(self, o):
        if o.Name not in self._known:
            self._known[o.Name] = DraftingView(self._owner, o.Name)
        return self._known[o.Name]

    def _items(self):
        return [v for s in self._owner.DrawingSheets for v in s.GetDraftingViews()]

    def FindObject(self, name):
        for v in self._items():
            if v.Name == name:
                return v
        raise NXException(f"No object found with this name: {name}", 3520016)

    def UpdateViews(self, *_which):
        self._owner._doc.recompute()

    def CreateBaseViewBuilder(self, view=None):
        return self._new(BaseViewBuilder, view)

    def CreateProjectedViewBuilder(self, view=None):
        return self._new(ProjectedViewBuilder, view)

    def CreateStandardViewsBuilder(self):
        return StandardViewsBuilder(self._owner)

    def _new(self, cls, view):
        if view is not None:
            raise NotSupported(f"{cls.__name__} on an existing view", "SetScale and MoveView change it")
        return cls(self._owner)


# ---------------------------------------------------------------------------- paper
class PlotSourceBuilder(TaggedObject):
    def __init__(self, owner=None):
        self._sheets = []

    def SetSheets(self, sheets):
        self._sheets = list(sheets)


class PrintPDFBuilder(Builder):
    class ActionOption(NXEnum):
        New = 0
        Overwrite = 1
        Append = 2
        Native = 3

    class SizeOption(NXEnum):
        FullScale = 0
        ScaleFactor = 1
        Dimension = 2

    class UnitsOption(NXEnum):
        Metric = 0
        English = 1

    class Color(NXEnum):
        AsDisplayed = 0
        PartColors = 1
        CustomPalette = 2
        BlackOnWhite = 3
        LegacyColors = 4
        ColorsByWidth = 5

    class OutputTextOption(NXEnum):
        Text = 0
        Polylines = 1

    class ImageResolutionOption(NXEnum):
        Draft = 0
        Low = 1
        Medium = 2
        High = 3

    Action = Prop(ActionOption.New, ActionOption)
    Filename = Prop("")
    Append = Prop(False)
    Scale = Prop(1.0)
    Size = Prop(SizeOption.FullScale, SizeOption)
    Units = Prop(UnitsOption.Metric)
    Colors = Prop(Color.BlackOnWhite)
    XDimension = Prop(297.0)
    YDimension = Prop(210.0)
    OutputText = Prop(OutputTextOption.Polylines)
    ImageResolution = Prop(ImageResolutionOption.High)
    RasterImages = Prop(True)
    ShadedGeometry = Prop(True)
    AddWatermark = Prop(False)
    Watermark = Prop("")
    SourceBuilder = Child(PlotSourceBuilder)

    def _commit(self):
        sheets = self.SourceBuilder._sheets or \
            [s for s in (self._part.DrawingSheets.CurrentDrawingSheet,) if s is not None]
        if len(sheets) != 1:
            raise NXException("no drawing sheet to print") if not sheets else NotSupported("a PDF of several sheets")
        if self.Append or self.Action == self.ActionOption.Append or self.AddWatermark or \
                self.Size != self.SizeOption.FullScale:
            raise NotSupported("PDFs that are appended to, scaled or watermarked")
        path = os.path.abspath(str(self.Filename))
        if self.Action == self.ActionOption.New and os.path.exists(path):
            raise NXException("File already exists", 1020004)
        if not App.GuiUp:
            raise NotSupported("a PDF without a window", "FreeCAD draws pages only with its user interface: "
                                                         "play the journal in NX-Style")
        import TechDrawGui
        TechDrawGui.exportPageAsPdf(sheets[0]._host(), path)
        if not os.path.isfile(path):
            raise NXException(f"{path} was not written")


class PlotManager(TaggedObject):
    def __init__(self, part):
        self._part = part

    def CreatePrintPdfbuilder(self):
        return PrintPDFBuilder(self._part)