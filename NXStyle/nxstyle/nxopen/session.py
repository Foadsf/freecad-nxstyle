# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.Session and what hangs on it: undo marks, updates, the listing window, the log, message boxes."""

import itertools
import os
import sys

import FreeCAD as App

from . import host
from .core import Ignored, NXEnum, NXException, NotSupported, Prop, TaggedObject
from .expressions import Expression
from .features import Feature
from .objects import Body, Curve
from .part import PartCollection
from .sketch import Sketch


class ListingWindow(TaggedObject):
    """The Information window. With no window it writes to the standard output, as NX's batch mode does."""

    class DeviceType(NXEnum):
        Window = 0
        File = 1
        FileAndWindow = 2
        NotSet = 3

    def __init__(self):
        self._device, self._file, self._is_open = self.DeviceType.Window, None, False
        self._lines = []                        # what the running journal wrote (the tests and the player read it)
        self._collect = False                   # Play Journal shows it all at the end

    IsOpen = property(lambda self: self._is_open)

    @property
    def Device(self):
        return self._device

    @Device.setter
    def Device(self, device):
        self.SelectDevice(device, "")

    def Open(self):
        self._is_open = True
        if App.GuiUp and not self._collect:
            show_information()

    def Close(self):
        self._is_open = False

    CloseWindow = Close

    def SelectDevice(self, device, file=""):
        self._device = self.DeviceType.ValueOf(device)
        self._file = str(file) if file else None
        if self._device in (self.DeviceType.File, self.DeviceType.FileAndWindow) and not self._file:
            raise NXException("the listing device File needs a file name")

    def WriteLine(self, text):
        if not isinstance(text, str):
            raise TypeError(f"WriteLine expects a string, got {type(text).__name__} (NX refuses it too: use str())")
        self._lines.append(text)
        if self._device in (self.DeviceType.File, self.DeviceType.FileAndWindow):
            with open(self._file, "a", encoding="utf-8") as f:
                f.write(text + "\n")
        if self._device != self.DeviceType.File and not self._collect:
            emit(text)

    WriteFullline = WriteLine


def emit(text):
    if App.GuiUp:
        App.Console.PrintMessage(text + "\n")
    else:
        print(text, flush=True)


def show_information():
    """Bring up the Report view, which NX-Style calls Information."""
    import FreeCADGui as Gui
    try:
        from PySide import QtWidgets
    except ImportError:
        from PySide6 import QtWidgets
    dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "Report view")
    if dock is not None:
        dock.show()
        dock.raise_()


class LogFile(TaggedObject):
    @property
    def FileName(self):
        return os.path.join(App.getUserAppDataDir(), "FreeCAD.log")

    def Write(self, text):
        App.Console.PrintLog(str(text))

    def WriteLine(self, text):
        App.Console.PrintLog(str(text) + "\n")


class ErrorList(TaggedObject):
    Length = property(lambda self: 0)

    def GetErrorInfo(self, i):
        raise NXException("the error list is empty")

    def Clear(self):
        pass

    def Dispose(self):
        pass


class Update(TaggedObject):
    """The delete list, and the update that carries it out."""

    class Option(NXEnum):
        Now = 0
        Later = 1

    class FailureOption(NXEnum):
        NoOption = 0
        Undo = 1
        Suppress = 2
        SuppressAll = 3
        Accept = 4
        AcceptAll = 5
        Delete = 6
        DeleteDependents = 7
        Interrupt = 8

    InterpartDelay = Prop(False)
    AssemblyConstraintsDelay = Prop(False)
    IntrapartPartModuleDelay = Prop(False)
    ProductInterfaceDelay = Prop(False)

    def __init__(self, session):
        self._session, self._list, self._errors = session, [], ErrorList()

    ErrorList = property(lambda self: self._errors)

    def AddToDeleteList(self, objects):
        for o in objects if isinstance(objects, (list, tuple)) else [objects]:
            if o is not None and o not in self._list:
                self._list.append(o)
        return 0

    AddObjectsToDeleteList = AddToDeleteList

    def RemoveFromDeleteList(self, objects):
        self._list = [o for o in self._list if o not in objects]

    def GetDeleteList(self):
        return list(self._list)

    GetObjectsOnDeleteList = GetDeleteList

    def ClearDeleteList(self):
        self._list = []

    def ClearErrorList(self):
        pass

    def SetDefaultUpdateFailureAction(self, action):
        pass

    def DoUpdate(self, mark=None):
        """Delete what is on the list and recompute; the number of errors (failed features)."""
        todo, self._list = self._list, []
        by_part = {}
        for o in todo:
            part = o.OwningPart or getattr(o, "_owner_part", None)
            if part is None:
                raise NotSupported(f"deleting a {type(o).__name__}")
            by_part.setdefault(part, []).append(o)
        for part, objects in by_part.items():
            with part._steps.step("Delete"):
                for o in objects:
                    if o._alive():
                        self._delete(part, o)
                host.recompute(part._doc)
            part._changed()
        part = self._session.Parts.Work
        if part is None:
            return 0
        part._doc.recompute()
        return sum(1 for o in part._doc.Objects if not o.isValid())

    DoInterpartUpdate = DoUpdate

    def _delete(self, part, o):
        if isinstance(o, Feature):
            o._delete()
        elif isinstance(o, Sketch):
            o.Feature._delete()
        elif isinstance(o, Body):
            for f in reversed(o.GetFeatures()):
                f._delete()
            if part._doc.getObject(o._name_) is not None:
                part._doc.removeObject(o._name_)
        elif isinstance(o, Curve):
            if o._sketch is not None:
                o._sketch.DeleteObjects([o])
            else:
                part._doc.removeObject(o._host().Name)
        elif isinstance(o, Expression):
            part.Expressions.Delete(o)
        elif hasattr(o, "Feature"):
            o.Feature._delete()
        elif o._host() is not None:
            part._doc.removeObject(o._host().Name)
        else:
            raise NotSupported(f"deleting a {type(o).__name__}")


class SessionSketch(TaggedObject):
    class DimensionLabelType(NXEnum):
        Expression = 0
        Name = 1
        Value = 2

    ConstraintSymbolSize = Prop(3.0)
    ContinuousAutoDimensioning = Prop(False)
    ContinuousAutoDimensioningSetting = Prop(False)
    AutoDimensionsToArcCenter = Prop(True)
    CreateInferredConstraints = Prop(True)
    DimensionLabel = Prop(DimensionLabelType.Expression)
    DisplayObjectColor = Prop(False)
    DisplayObjectName = Prop(False)
    DisplayParenthesesOnReferenceDimensions = Prop(True)
    DisplayReferenceGeometry = Prop(True)
    DisplayVertices = Prop(False)
    FixedTextSize = Prop(3.0)
    SolvingTolerance = Prop(0.0254)
    TextSizeFixed = Prop(False)
    UseSolvingTolerance = Prop(False)


class SessionPreferences(Ignored):
    Sketch = property(lambda self: self._sketch)

    def __init__(self):
        super().__init__(None, "Session.Preferences")
        self._sketch = SessionSketch()


class Session(TaggedObject):
    class MarkVisibility(NXEnum):
        Visible = 0
        Invisible = 1
        AnyVisibility = 2

    class LibraryUnloadOption(NXEnum):
        Immediately = 1
        Explicitly = 2
        AtTermination = 3

    _one = None
    BaseWork = property(lambda self: self.Parts.Work)

    def __init__(self):
        self._parts = {}
        self._active_sketch = None
        self._marks = {}
        self._ids = itertools.count(1)
        self._journal = ""
        self._ignored_objects = {}
        self._parts_collection = PartCollection(self)
        self._window, self._log = ListingWindow(), LogFile()
        self._update = Update(self)
        self._preferences = SessionPreferences()
        self._dex = None

    @staticmethod
    def GetSession():
        if Session._one is None:
            Session._one = Session()
        return Session._one

    def _ignored(self, what):
        return self._ignored_objects.setdefault(what, Ignored(None, what))

    Parts = property(lambda self: self._parts_collection)
    ListingWindow = property(lambda self: self._window)
    LogFile = property(lambda self: self._log)
    UpdateManager = property(lambda self: self._update)
    Preferences = property(lambda self: self._preferences)
    ExecutingJournal = property(lambda self: self._journal)
    IsBatch = property(lambda self: not App.GuiUp)
    ApplicationName = property(lambda self: "UG_APP_MODELING")
    BuildNumber = property(lambda self: App.Version()[3])
    ReleaseNumber = property(lambda self: ".".join(App.Version()[:3]))
    DisplayManager = property(lambda self: DisplayManager())

    @property
    def DexManager(self):
        if self._dex is None:
            from .exchange import DexManager
            self._dex = DexManager(self)
        return self._dex

    @property
    def ActiveSketch(self):
        s = self._active_sketch
        return s if s is not None and s._part._alive() and s._alive() else None

    # -- undo
    def _open_parts(self):
        return [p for p in self.Parts._items()]

    def SetUndoMark(self, visibility, name):
        for p in self._open_parts():
            p._steps.flush()
        mark = next(self._ids)
        self._marks[mark] = [str(name or ""), self.MarkVisibility.ValueOf(visibility),
                             {(p._docname, p._uid): p._steps.count for p in self._open_parts()}]
        return mark

    def _mark(self, mark, name=None):
        if mark in self._marks:
            return mark
        for m in reversed(self._marks):
            if name and self._marks[m][0] == name:
                return m
        raise NXException(f"the undo mark {name or mark} does not exist", 3230001)

    def UndoToMark(self, mark, name=None):
        mark = self._mark(mark, name)
        counts = self._marks[mark][2]
        for p in self._open_parts():
            if (p._docname, p._uid) in counts:
                p._steps.back_to(counts[(p._docname, p._uid)])
        self._update.ClearDeleteList()
        self._marks = {m: v for m, v in self._marks.items() if m <= mark}

    UndoToMarkWithStatus = UndoToMark

    def UndoToLastVisibleMark(self):
        self.UndoLastNVisibleMarks(1)

    def UndoLastNVisibleMarks(self, n):
        visible = [m for m, v in self._marks.items() if v[1] == self.MarkVisibility.Visible]
        if len(visible) < n:
            raise NXException("there is no undo mark to go back to")
        self.UndoToMark(visible[-n])
        self._marks.pop(visible[-n], None)
        return bool(len(visible) > n), False

    def DeleteUndoMark(self, mark, name=None):
        self._marks.pop(mark, None)

    def DeleteUndoMarksUpToMark(self, mark, name=None, delete_all=False):
        self._marks = {m: v for m, v in self._marks.items() if m > mark}

    def DeleteAllUndoMarks(self):
        self._marks = {}

    def SetUndoMarkName(self, mark, name):
        if mark in self._marks:
            self._marks[mark][0] = str(name)

    def GetUndoMarkName(self, mark):
        return self._marks[self._mark(mark)][0]

    def SetUndoMarkVisibility(self, mark, name, visibility):
        self._marks[self._mark(mark, name)][1] = self.MarkVisibility.ValueOf(visibility)

    def GetUndoMarkVisibility(self, mark, name=None):
        return self._marks[self._mark(mark, name)][1]

    def DoesUndoMarkExist(self, mark, name=None):
        return mark in self._marks

    def GetNewestUndoMark(self, visibility):
        found = [m for m, v in self._marks.items() if int(visibility) in (2, int(v[1]))]
        return found[-1] if found else 0

    NewestVisibleUndoMark = property(lambda self: self.GetNewestUndoMark(self.MarkVisibility.Visible))

    # -- small things recorded journals call
    def BeginTaskEnvironment(self):
        pass

    EndTaskEnvironment = DeleteUndoMarksSetInTaskEnvironment = CleanUpFacetedFacesAndEdges = BeginTaskEnvironment

    def ApplicationSwitchImmediate(self, name):
        if str(name) not in ("UG_APP_MODELING", "UG_APP_GATEWAY", "UG_APP_NONE"):
            raise NotSupported(f"the application {name}")

    def NewErrorList(self):
        return ErrorList()

    def NewPartCleanup(self):
        return self._ignored("Session.NewPartCleanup")

    def GetEnvironmentVariableValue(self, name):
        return os.environ.get(str(name), "")

    def SetEnvironmentVariableValue(self, name, value):
        os.environ[str(name)] = str(value)


class DisplayManager(TaggedObject):
    def BlankObjects(self, objects):
        for o in objects:
            o.Blank()

    def UnblankObjects(self, objects):
        for o in objects:
            o.Unblank()

    ShowObjects = lambda self, objects, *_layers: self.UnblankObjects(objects)     # noqa: E731

    def ShowOnly(self, objects):
        part = Session.GetSession().Parts.Work
        for b in part.Bodies:
            b.Unblank() if b in objects else b.Blank()

    def NewDisplayModification(self):
        return DisplayModification()


class DisplayModification(TaggedObject):
    """Edit > Object Display."""
    ApplyToAllFaces = Prop(True)
    ApplyToOwningParts = Prop(False)
    NewColor = Prop(None)
    NewLayer = Prop(None)
    NewTranslucency = Prop(None)
    NewWidth = Prop(None)
    NewFont = Prop(None)

    def Apply(self, objects):
        for o in objects:
            if self.NewColor is not None:
                o.Color = self.NewColor
            if self.NewLayer is not None:
                o.Layer = self.NewLayer
            view = getattr(o._host(), "ViewObject", None)
            if self.NewTranslucency is not None and view is not None and hasattr(view, "Transparency"):
                view.Transparency = int(self.NewTranslucency)

    def Dispose(self):
        pass


# ---------------------------------------------------------------------------- the user interface
class NXMessageBox(TaggedObject):
    class DialogType(NXEnum):
        Error = 0
        Warning = 1
        Information = 2
        Question = 3

    def Show(self, title, kind, message):
        """1 for OK or Yes, 2 for No. Without a window the text is printed and the answer is 1."""
        text = "\n".join(message) if isinstance(message, (list, tuple)) else str(message)
        if not App.GuiUp:
            print(f"{title}: {text}", flush=True)
            return 1
        import FreeCADGui as Gui
        try:
            from PySide import QtWidgets
        except ImportError:
            from PySide6 import QtWidgets
        box, window = QtWidgets.QMessageBox, Gui.getMainWindow()
        if int(kind) == 3:
            yes = box.question(window, str(title), text, box.StandardButton.Yes | box.StandardButton.No)
            return 1 if yes == box.StandardButton.Yes else 2
        {0: box.critical, 1: box.warning, 2: box.information}[int(kind)](window, str(title), text)
        return 1


class Selection(TaggedObject):
    """UI.SelectionManager: what is selected now. Asking the user to pick something is not supported."""

    class Response(NXEnum):
        Back = 1
        Cancel = 2
        Ok = 3
        ObjectSelectedByName = 4
        ObjectSelected = 5

    def _objects(self):
        if not App.GuiUp:
            return []
        import FreeCADGui as Gui
        part = Session.GetSession().Parts.Display
        out = []
        for s in Gui.Selection.getSelectionEx(part._docname) if part is not None else ():
            for sub in s.SubElementNames or ("",):
                o = self._object(part, s.Object, sub)
                if o is not None and o not in out:
                    out.append(o)
        return out

    @staticmethod
    def _object(part, obj, sub):
        body = obj if obj.TypeId == "PartDesign::Body" else obj.getParentGeoFeatureGroup()
        body = body if body is not None and body.TypeId == "PartDesign::Body" else obj
        kind = next((k for k in ("Face", "Edge") if sub.split(".")[-1].startswith(k)), "")
        if kind and part._is_body(body):
            element = body.Shape.getElement(sub.split(".")[-1])
            return part._topology(body.Name).wrap(kind, element)
        if obj is body:
            return next((b for b in part.Bodies if b._name_ == obj.Name), None)
        return part.Features._of_object(obj.Name)

    def GetNumSelectedObjects(self):
        return len(self._objects())

    def GetSelectedTaggedObject(self, i):
        return self._objects()[int(i)]

    GetSelectedObject = GetSelectedTaggedObject


class UI(TaggedObject):
    class Status(NXEnum):
        Lock = 0
        Unlock = 1

    _one = None

    def __init__(self):
        self._box, self._selection = NXMessageBox(), Selection()

    @staticmethod
    def GetUI():
        if UI._one is None:
            UI._one = UI()
        return UI._one

    NXMessageBox = property(lambda self: self._box)
    SelectionManager = property(lambda self: self._selection)

    def LockAccess(self):
        pass

    UnlockAccess = JournalPause = LockAccess

    def CreateDialog(self, name):
        raise NotSupported("Block UI Styler dialogs", "FreeCAD has Qt (PySide) for dialogs")


def python_version():
    return sys.version.split()[0]