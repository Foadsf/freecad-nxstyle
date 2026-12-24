# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.View: FreeCAD's 3D view of the part. Without a window the calls succeed and do nothing."""

import FreeCAD as App

from . import host
from .core import NXEnum, NXException, NotSupported, Prop, TaggedObjectCollection
from .objects import NXObject

_CANNED = ("Top", "Front", "Right", "Back", "Bottom", "Left", "Isometric", "Trimetric")


class View(NXObject):
    class Canned(NXEnum):
        Top = 0
        Front = 1
        Right = 2
        Back = 3
        Bottom = 4
        Left = 5
        Isometric = 6
        Trimetric = 7

    class ScaleAdjustment(NXEnum):
        Fit = 0
        Current = 1
        Saved = 2

    class ScaleFactor(NXEnum):
        HalfScale = 0
        DoubleScale = 1
        ReduceScale = 2
        IncreaseScale = 3

    class RenderingStyleType(NXEnum):
        ShadedWithEdges = 0
        ShadedWithBodyColorEdges = 1
        Shaded = 2
        WireframeWithDimEdges = 3
        WireframeWithHiddenEdges = 4
        WireframeWithDashedEdges = 5
        Studio = 6
        FaceAnalysis = 7
        PartiallyShaded = 8
        StaticWireframe = 9

    _style = RenderingStyleType.ShadedWithEdges
    TriadVisibility = Prop(True)
    WcsVisibility = Prop(True)

    def __init__(self, part, name):
        self._part, self._name = part, name

    Name = property(lambda self: self._name)
    JournalIdentifier = property(lambda self: self._name)

    def _view(self):
        if not App.GuiUp:
            return None
        import FreeCADGui as Gui
        views = Gui.getDocument(self._part._docname).mdiViewsOfType("Gui::View3DInventor")
        return views[0] if views else None

    def Fit(self):
        v = self._view()
        if v is not None:
            v.fitAll()

    def FitAfterShowOrHide(self, *_how):
        self.Fit()

    def FitToObjects(self, objects):
        self.Fit()

    def Orient(self, how, scale=None):
        v = self._view()
        if v is None:
            return
        if hasattr(how, "rows"):
            x, _y, z = how.rows
            v.setCameraOrientation(host.frame(host.V(), host.V(*x), host.V(*z)).Rotation)
        else:
            name = _CANNED[int(how)] if isinstance(how, int) else str(how).title()
            if name not in _CANNED:
                raise NXException(f"no such view: {how}")
            {"Back": v.viewRear, "Trimetric": v.viewTrimetric}.get(name, getattr(v, f"view{name}", None))()
        if scale is None or int(scale) == 0:
            v.fitAll()

    @property
    def Matrix(self):
        v = self._view()
        return host.matrix_of(App.Placement(host.V(), v.getCameraOrientation()) if v is not None else App.Placement())

    @property
    def RenderingStyle(self):
        return self._style

    @RenderingStyle.setter
    def RenderingStyle(self, style):
        self._style = self.RenderingStyleType.ValueOf(style)
        v = self._view()
        if v is None:
            return
        mode = {0: "Flat Lines", 1: "Flat Lines", 2: "Shaded", 6: "Shaded", 8: "Shaded", 9: "Wireframe",
                3: "Wireframe", 4: "Hidden Line", 5: "Hidden Line"}.get(int(style))
        if mode is None:
            raise NotSupported(f"the rendering style {self._style.name}")
        import FreeCADGui as Gui
        for o in self._part._doc.Objects:
            view = Gui.getDocument(self._part._docname).getObject(o.Name)
            if view is not None and "DisplayMode" in view.PropertiesList and mode in view.listDisplayModes():
                view.DisplayMode = mode

    def Zoom(self, factor):
        v = self._view()
        if v is not None:
            for _ in range(3 if int(factor) < 2 else 1):
                v.zoomOut() if int(factor) in (0, 2) else v.zoomIn()

    def Regenerate(self):
        if App.GuiUp:
            import FreeCADGui as Gui
            Gui.updateGui()

    UpdateDisplay = Regenerate

    def Restore(self):
        return True

    def MakeWork(self):
        pass

    def SetScale(self, scale):
        pass

    def SetOrigin(self, origin):
        pass

    def SetRotationTranslationScale(self, matrix, translation, scale):
        self.Orient(matrix, View.ScaleAdjustment.Current)


class ModelingView(View):
    pass


class ModelingViewCollection(TaggedObjectCollection):
    def __init__(self, part):
        super().__init__(part)
        self._views = [ModelingView(part, n) for n in _CANNED]

    def _items(self):
        return list(self._views)

    WorkView = property(lambda self: self._views[7])

    def FindObject(self, name):
        for v in self._views:
            if v.Name.lower() == str(name).lower():
                return v
        raise NXException(f"No object found with this name: {name}", 3520016)