# SPDX-License-Identifier: LGPL-2.1-or-later
"""FreeCAD commands that NX has and FreeCAD does not: Snap View, Invert Shown
and Hidden, Show and Hide, Expressions, Repeat Command, background presets."""

import FreeCAD as App
import FreeCADGui as Gui

from . import config, prefs

last_command = {"name": None}

# Commands that should not become the "Repeat Command" target
NOT_REPEATABLE_PREFIXES = (
    "Std_View", "Std_DrawStyle", "Std_Undo", "Std_Redo", "Std_Workbench", "Std_Toggle",
    "Std_Show", "Std_Hide", "Std_Select", "Std_Sel", "Std_Tree", "Std_Save", "Std_Open",
    "Std_New", "Std_Close", "Std_Quit", "Std_Cut", "Std_Copy", "Std_Paste", "Std_Delete",
    "Std_Activate", "Std_Main", "Std_Tile", "Std_Cascade", "Std_Refresh", "Std_Recent",
    "Std_Dlg", "Std_Python", "Std_Report", "Sketcher_LeaveSketch",
    "Std_Measure", "Std_Window", "Std_Edit", "Std_Panel", "Std_Dock", "Std_Bookmark",
)

# NXStyle's own modelling commands are repeatable (F4 repeats the last one, as in NX);
# its UI toggles, application switches and view commands are not, so they never
# replace the modelling command F4 would run.
REPEATABLE_NXSTYLE = frozenset(
    "NXStyle_" + name for name in (
        "Extrude", "ExtrudeSubtract", "Revolve", "RevolveSubtract", "Hole",
        "Block", "Cylinder", "Cone", "Sphere", "MoveObject", "EdgeBlend", "Thread",
        "Chamfer", "Draft", "Shell", "Rib", "PatternFeature", "PatternCircular",
        "MirrorFeature", "ToggleSuppress"))


def remember(name):
    if not name:
        return
    if name.startswith("NXStyle_"):
        if name in REPEATABLE_NXSTYLE:
            last_command["name"] = name
    elif not name.startswith(NOT_REPEATABLE_PREFIXES):
        last_command["name"] = name


def _pixmap(*candidates):
    for c in candidates:
        try:
            pix = Gui.Command.get(c).getInfo().get("pixmap")
            if pix:
                return pix
        except Exception:
            continue
    return ""


def _has_doc():
    return App.ActiveDocument is not None


def _view3d():
    try:
        v = Gui.ActiveDocument.ActiveView
        return v if hasattr(v, "getCameraOrientation") else None
    except Exception:
        return None


# --------------------------------------------------------------------------
# Snap View (NX: F8) - rotate to the closest standard view, or look normal to a
# selected planar face.
# --------------------------------------------------------------------------
AXES = [App.Vector(1, 0, 0), App.Vector(-1, 0, 0), App.Vector(0, 1, 0),
        App.Vector(0, -1, 0), App.Vector(0, 0, 1), App.Vector(0, 0, -1)]


def nearest_standard_rotation(rot):
    """Camera rotation -> rotation of the nearest axis-aligned view."""
    d = rot.multVec(App.Vector(0, 0, -1))
    u = rot.multVec(App.Vector(0, 1, 0))
    dn = max(AXES, key=lambda a: a.dot(d))
    un = max((a for a in AXES if abs(a.dot(dn)) < 1e-9), key=lambda a: a.dot(u))
    z = dn * -1
    y = un
    x = y.cross(z)
    m = App.Matrix(x.x, y.x, z.x, 0,
                   x.y, y.y, z.y, 0,
                   x.z, y.z, z.z, 0,
                   0, 0, 0, 1)
    return App.Placement(m).Rotation


def _selected_planar_face():
    for sel in Gui.Selection.getSelectionEx("", 0):
        for sub in sel.SubObjects:
            try:
                if sub.ShapeType == "Face" and sub.Surface.__class__.__name__ == "Plane":
                    return True
            except Exception:
                continue
    return False


class SnapView:
    def GetResources(self):
        return {"MenuText": "Snap View",
                "ToolTip": "Rotate to the nearest standard view, or normal to a selected planar face (NX: F8)",
                "Pixmap": _pixmap("Std_ViewIsometric")}

    def IsActive(self):
        return _view3d() is not None

    def Activated(self):
        view = _view3d()
        if view is None:
            return
        if _selected_planar_face() and "Std_AlignToSelection" in Gui.listCommands():
            Gui.runCommand("Std_AlignToSelection")
            return
        target = nearest_standard_rotation(view.getCameraOrientation())
        view.setCameraOrientation(target.Q)


# --------------------------------------------------------------------------
# Visibility helpers shared by Invert and the Show and Hide dialog
# --------------------------------------------------------------------------
def _is_origin_child(o):
    return any(p.TypeId == "App::Origin" for p in getattr(o, "InList", []))


def display_objects(doc):
    """Objects the user thinks of as separate things in the graphics window."""
    out = []
    for o in doc.Objects:
        vo = getattr(o, "ViewObject", None)
        if vo is None or _is_origin_child(o):
            continue
        if not (o.isDerivedFrom("App::GeoFeature") or o.TypeId == "App::Origin"):
            continue
        # Features inside a PartDesign Body are steps of one solid, not objects
        if o.isDerivedFrom("PartDesign::Feature") and not o.isDerivedFrom("PartDesign::Body"):
            continue
        out.append(o)
    return out


def category(o):
    tid = o.TypeId
    if o.isDerivedFrom("Sketcher::SketchObject"):
        return "Sketches"
    if tid == "App::Origin" or o.isDerivedFrom("Part::Datum") or tid in ("App::Plane", "App::Line", "App::Point"):
        return "Datums"
    if o.isDerivedFrom("PartDesign::Body"):
        return "Solid Bodies"
    if o.isDerivedFrom("App::Part") or tid == "App::Link":
        return "Components"
    shape = getattr(o, "Shape", None)
    if shape is not None and not shape.isNull():
        if shape.Solids:
            return "Solid Bodies"
        if shape.Faces:
            return "Sheet Bodies"
        if shape.Edges:
            return "Curves"
        if shape.Vertexes:
            return "Points"
    return "Other"


CATEGORIES = ["Solid Bodies", "Sheet Bodies", "Curves", "Points", "Sketches", "Datums", "Components", "Other"]


def hidden_objects(doc):
    """The display objects that are hidden, by category and label: what NX's Show offers with nothing selected.
    A Body's origin is left out: FreeCAD keeps every one hidden (the Show and Hide panel's Datums row has them)."""
    hidden = [o for o in display_objects(doc) if not o.ViewObject.Visibility and o.TypeId != "App::Origin"]
    return sorted(hidden, key=lambda o: (CATEGORIES.index(category(o)), o.Label))


class InvertVisibility:
    def GetResources(self):
        return {"MenuText": "Invert Shown and Hidden",
                "ToolTip": "Hide what is shown and show what is hidden (NX: Ctrl+Shift+B)",
                "Pixmap": _pixmap("Std_ToggleVisibility")}

    def IsActive(self):
        return _has_doc()

    def Activated(self):
        doc = App.ActiveDocument
        doc.openTransaction("Invert Shown and Hidden")
        for o in display_objects(doc):
            o.ViewObject.Visibility = not o.ViewObject.Visibility
        doc.commitTransaction()


class ShowHide:
    def GetResources(self):
        return {"MenuText": "Show and Hide",
                "ToolTip": "Show or hide objects by type (NX: Ctrl+W)",
                "Pixmap": _pixmap("Std_ShowObjects", "Std_ToggleVisibility")}

    def IsActive(self):
        return _has_doc()

    def Activated(self):
        from . import showhide
        showhide.show_dialog()


class Expressions:
    def GetResources(self):
        return {"MenuText": "Expressions",
                "ToolTip": "Open this part's expression sheet; create it if needed (NX: Ctrl+E)",
                "Pixmap": _pixmap("Spreadsheet_CreateSheet")}

    def IsActive(self):
        return _has_doc()

    def Activated(self):
        doc = App.ActiveDocument
        sheet = doc.getObject("Expressions")
        if sheet is not None and sheet.TypeId != "Spreadsheet::Sheet":
            # the name belongs to something else (a Part, say): it is not the sheet
            App.Console.PrintWarning(
                f"NXStyle: '{sheet.Label}' already uses the name Expressions and is not a "
                "spreadsheet; the expression sheet is ExpressionSheet\n")
            sheet = doc.getObject("ExpressionSheet")
            if sheet is not None and sheet.TypeId != "Spreadsheet::Sheet":
                sheet = None
        if sheet is None:
            import Spreadsheet  # noqa: F401  (registers the type)
            name = "Expressions" if doc.getObject("Expressions") is None else "ExpressionSheet"
            doc.openTransaction("Create expression sheet")
            try:
                sheet = doc.addObject("Spreadsheet::Sheet", name)
                sheet.set("A1", "Name")
                sheet.set("B1", "Value")
            except Exception:
                doc.abortTransaction()
                raise
            doc.commitTransaction()
            doc.recompute()
        try:
            import SpreadsheetGui  # noqa: F401
        except ImportError:
            pass
        if getattr(sheet, "ViewObject", None) is not None:
            sheet.ViewObject.doubleClicked()


class RepeatCommand:
    def GetResources(self):
        return {"MenuText": "Repeat Command",
                "ToolTip": "Run the last modelling command again (NX: F4)",
                "Pixmap": _pixmap("Std_Redo")}

    def IsActive(self):
        name = last_command["name"]
        if not name:
            return False
        try:
            return Gui.Command.get(name).isActive()
        except Exception:
            return False

    def Activated(self):
        if last_command["name"]:
            Gui.runCommand(last_command["name"])


class Background:
    def __init__(self, key):
        self.key = key

    def GetResources(self):
        label = config.BACKGROUNDS[self.key][0]
        return {"MenuText": label, "ToolTip": f"Set the graphics window to {label}"}

    def IsActive(self):
        return True

    def Activated(self):
        prefs.set_background(self.key)
        cfg = config.get()
        cfg["background"] = self.key


class ViewCube:
    """View › Visualization › View Cube: FreeCAD's view cube on or off. NX has none (its triad is NX-Style's), so
    a new profile starts without it; this is the visible switch for FreeCAD's own preference."""

    def GetResources(self):
        return {"MenuText": "View Cube", "Checkable": prefs.view_cube_shown(),
                "ToolTip": "Show or hide FreeCAD's view cube in the graphics window (kept for the next start; "
                           "also Preferences › Display › Navigation)",
                "Pixmap": _pixmap("Std_ViewIsometric")}

    def IsActive(self):
        return True

    def Activated(self, checked=None):
        prefs.show_view_cube(not prefs.view_cube_shown() if checked is None else bool(checked))

    @staticmethod
    def sync():
        """The button's tick follows FreeCAD's preference, also when Preferences changes it."""
        for act in Gui.Command.get("NXStyle_ViewCube").getAction() or []:
            if act.isCheckable() and act.isChecked() != prefs.view_cube_shown():
                blocked = act.blockSignals(True)        # toggled would run the command again
                act.setChecked(prefs.view_cube_shown())
                act.blockSignals(blocked)
                act.changed.emit()                      # the ribbon button follows the action's changed signal

    def onChange(self, group, name):
        """FreeCAD's parameter observer (ParameterGrp.Attach), on the View preferences."""
        if name == "ShowNaviCube":
            self.sync()


class ToggleNativeUI:
    def GetResources(self):
        return {"MenuText": "FreeCAD Menus and Toolbars",
                "ToolTip": "Show or hide FreeCAD's own menu bar and toolbars",
                "Pixmap": _pixmap("Std_DlgCustomize")}

    def IsActive(self):
        return True

    def Activated(self):
        from . import shell
        shell.toggle_native_ui()


class SwitchApplication:
    def __init__(self, app):
        self.app = app

    def GetResources(self):
        return {"MenuText": self.app["title"], "ToolTip": f"Switch to the {self.app['title']} application"}

    def IsActive(self):
        # not mid-dialog or mid-sketch-edit: switching rebuilds the ribbon and
        # reactivates a workbench under the session in progress
        try:
            if Gui.Control.activeDialog():
                return False
            vp = Gui.ActiveDocument.getInEdit() if Gui.ActiveDocument else None
            return not (vp is not None and vp.Object.isDerivedFrom("Sketcher::SketchObject"))
        except Exception:
            return True

    def Activated(self):
        from . import shell
        shell.switch_application(self.app["id"])


class RotateMode:
    def GetResources(self):
        return {"MenuText": "Rotate", "ToolTip": "Drag with MB1 to rotate the view; Esc, MB2 or MB3 ends (NX: F7)",
                "Pixmap": _pixmap("Std_ViewRotateRight", "Std_ViewIsometric")}

    def IsActive(self):
        return _view3d() is not None

    def Activated(self):
        from . import shell
        sh = shell.instance()
        if sh is not None:
            nav = sh.navigation
            nav.set_mode(None if nav.mode == "rotate" else "rotate")


class Refresh:
    def GetResources(self):
        return {"MenuText": "Refresh", "ToolTip": "Redraw the graphics window (NX: F5)",
                "Pixmap": _pixmap("Std_Refresh")}

    def IsActive(self):
        return _view3d() is not None

    def Activated(self):
        Gui.Selection.clearPreselection()
        view = _view3d()
        if view is not None:
            view.redraw()


class ToggleSuppress:
    """NX's Suppress / Unsuppress for the selected features. FreeCAD 1.1 has a feature's Suppressed
    property but no command for it (Std_ToggleFreeze only stops an object's recompute)."""

    @staticmethod
    def _features():
        return [s.Object for s in Gui.Selection.getSelectionEx() if "Suppressed" in s.Object.PropertiesList]

    def GetResources(self):
        return {"MenuText": "Suppress", "ToolTip": "Suppress the selected features (again: unsuppress). "
                "A suppressed feature keeps its settings and can be switched back on",
                "Pixmap": config.resource("icons", "suppress.svg")}

    def IsActive(self):
        return bool(self._features())

    def Activated(self):
        feats = list(dict.fromkeys(self._features()))
        if not feats:
            return
        # one transaction and one recompute per document: features picked in two
        # documents must not leave the second document's change untransacted
        by_doc = {}
        for f in feats:
            by_doc.setdefault(f.Document, []).append(f)
        for doc, group in by_doc.items():
            doc.openTransaction("Suppress")
            try:
                for f in group:
                    f.Suppressed = not f.Suppressed
            except Exception:
                doc.abortTransaction()
                raise
            doc.commitTransaction()
            doc.recompute()


class ImmediateHideObserver:
    def __init__(self):
        self.active = False
        self.doc = None          # the document the mode was started in; picks elsewhere end it

    def addSelection(self, doc, obj, sub, _pnt=None):
        if self.doc is not None and doc != self.doc:
            stop_immediate_hide()   # switched document/application: do not hide there
            return
        try:
            d = App.getDocument(doc)
            o = d.getObject(obj)
        except Exception:
            return
        target = o
        # a feature inside a Body is one step of the solid: hide the Body
        if o is not None and o.isDerivedFrom("PartDesign::Feature") and not o.isDerivedFrom("PartDesign::Body"):
            body = o.getParentGeoFeatureGroup()
            target = body or o
        if target is not None and getattr(target, "ViewObject", None) is not None:
            d.openTransaction("Immediate Hide")
            target.ViewObject.Visibility = False
            d.commitTransaction()
        from .qt import QtCore
        QtCore.QTimer.singleShot(0, Gui.Selection.clearSelection)


immediate_hide = ImmediateHideObserver()


def stop_immediate_hide():
    if immediate_hide.active:
        Gui.Selection.removeObserver(immediate_hide)
        immediate_hide.active = False
    immediate_hide.doc = None


class ImmediateHide:
    def GetResources(self):
        return {"MenuText": "Immediate Hide", "ToolTip": "Pick objects to hide them at once; Esc finishes (NX: Ctrl+Shift+I)",
                "Pixmap": _pixmap("Std_HideSelection")}

    def IsActive(self):
        return _has_doc()

    def Activated(self):
        if immediate_hide.active:
            stop_immediate_hide()
            return
        immediate_hide.doc = App.ActiveDocument.Name if App.ActiveDocument is not None else None
        sel = Gui.Selection.getSelectionEx("", 0)
        if sel:   # objects already selected: hide those and stay in the mode
            for s in sel:
                immediate_hide.addSelection(s.DocumentName, s.ObjectName, "")
        Gui.Selection.clearSelection()
        Gui.Selection.addObserver(immediate_hide)
        immediate_hide.active = True


def object_information():
    """Text for NX's Information window about the current selection."""
    lines = []
    for s in Gui.Selection.getSelectionEx("", 0):
        o = s.Object
        lines.append(f"{o.Label}  ({o.Name})")
        lines.append(f"  Type            {o.TypeId}")
        vo = getattr(o, "ViewObject", None)
        if vo is not None:
            lines.append(f"  Shown           {'yes' if vo.Visibility else 'no'}")
        pl = getattr(o, "Placement", None)
        if pl is not None:
            p, (yaw, pitch, roll) = pl.Base, pl.Rotation.toEuler()
            lines.append(f"  Position        {p.x:.4f}, {p.y:.4f}, {p.z:.4f} mm")
            lines.append(f"  Rotation (YPR)  {yaw:.3f}, {pitch:.3f}, {roll:.3f} deg")
        shape = getattr(o, "Shape", None)
        if shape is not None and not shape.isNull():
            bb = shape.BoundBox
            lines.append(f"  Shape           {shape.ShapeType}: {len(shape.Solids)} solids, {len(shape.Faces)} faces, "
                         f"{len(shape.Edges)} edges, {len(shape.Vertexes)} vertices")
            if shape.Solids:
                lines.append(f"  Volume          {shape.Volume:.4f} mm^3")
            if shape.Faces:
                lines.append(f"  Area            {shape.Area:.4f} mm^2")
            lines.append(f"  Bounding box    {bb.XLength:.4f} x {bb.YLength:.4f} x {bb.ZLength:.4f} mm")
        for name, sub in zip(s.SubElementNames, s.SubObjects):
            if sub.ShapeType == "Face":
                lines.append(f"  {name:<15} area {sub.Area:.4f} mm^2")
            elif sub.ShapeType == "Edge":
                lines.append(f"  {name:<15} length {sub.Length:.4f} mm")
            elif sub.ShapeType == "Vertex":
                pt = sub.Point
                lines.append(f"  {name:<15} at {pt.x:.4f}, {pt.y:.4f}, {pt.z:.4f} mm")
        lines.append("")
    return "\n".join(lines).rstrip()


class ObjectInfo:
    def GetResources(self):
        return {"MenuText": "Object Information", "ToolTip": "Information about the selected objects (NX: Ctrl+I)",
                "Pixmap": _pixmap("Std_WhatsThis", "Std_DlgParameter")}

    def IsActive(self):
        return bool(Gui.Selection.getSelection())

    def Activated(self):
        show_information(object_information())


def show_information(text):
    """NX's Information window: a non-modal text window (also echoed to the Report view)."""
    from .qt import QtCore, QtGui, QtWidgets
    global _info_dialog
    App.Console.PrintMessage("Information\n" + text + "\n")
    if _info_dialog is not None:
        try:
            _info_dialog.close()
        except RuntimeError:
            pass
    dlg = QtWidgets.QDialog(Gui.getMainWindow())
    # deleted when closed: closed-but-kept windows piled up, and the next lookup by name could find a stale
    # one while the live one stayed active and kept NX keys (Ctrl+Shift+D ...) from the main window
    dlg.setAttribute(QtCore.Qt.WA_DeleteOnClose)
    dlg.setObjectName("NXInformation")
    dlg.setWindowTitle("Information")
    dlg.resize(560, 360)
    lay = QtWidgets.QVBoxLayout(dlg)
    box = QtWidgets.QPlainTextEdit(text)
    box.setReadOnly(True)
    box.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
    lay.addWidget(box)
    dlg.show()
    _info_dialog = dlg
    return dlg


_info_dialog = None


def density_of(obj):
    """(material name, density in kg/m^3) assigned to obj or its Body, or (None, None). A new part has FreeCAD's
    placeholder material "Default" (1 kg/m^3), which is none assigned."""
    for o in [obj] + [p for p in getattr(obj, "InList", []) if p.isDerivedFrom("PartDesign::Body")]:
        mat = getattr(o, "ShapeMaterial", None)
        if mat is None or getattr(mat, "Name", "") in ("", "Default"):
            continue
        rho = None
        try:
            rho = mat.getPhysicalValue("Density")
        except Exception:
            props = getattr(mat, "PhysicalProperties", {}) or {}
            rho = props.get("Density")
        if rho in (None, ""):
            continue
        try:
            q = App.Units.Quantity(rho) if isinstance(rho, str) else rho
            return getattr(mat, "Name", "?"), float(q.getValueAs("kg/m^3"))
        except Exception:
            continue
    return None, None


def measure_bodies(objs):
    """NX Measure Bodies: volume, area, mass (from the assigned material), centre of mass.

    Returns (text, rows); each row is a dict of the numbers for one solid object."""
    rows, lines = [], []
    U = App.Units
    from . import prefs
    names = prefs.unit_schemas()
    current = App.ParamGet(prefs.UNITS).GetInt("UserSchema", 0)
    metric = not (0 <= current < len(names) and prefs.is_imperial(names[current]))
    # values arrive in FreeCAD's internal units: mm³, mm², mm, kg
    kinds = {"volume": (U.Volume, "mm³", 1), "area": (U.Area, "mm²", 1), "length": (U.Length, "mm", 2),
             "mass": (U.Mass, "kg", 4)}

    def q(value, kind):
        unit, label, digits = kinds[kind]
        if metric:   # NX reports a millimetre part in mm³, mm² and kg; FreeCAD would pick ml, cm² or g by size
            return f"{value:,.{digits}f} {label}"
        return U.Quantity(value, unit).UserString

    for o in objs:
        shape = getattr(o, "Shape", None)
        if shape is None or shape.isNull() or not shape.Solids:
            continue
        name, rho = density_of(o)
        vol = shape.Volume                         # mm^3
        mass = vol * 1e-9 * rho if rho else None   # kg
        com = shape.Solids[0].CenterOfMass if len(shape.Solids) == 1 else shape.CenterOfGravity
        rows.append({"object": o.Name, "volume_mm3": vol, "area_mm2": shape.Area, "material": name,
                     "density_kg_m3": rho, "mass_kg": mass, "com": (com.x, com.y, com.z)})
        lines += [f"{o.Label}  ({o.Name})",
                  f"  Volume          {q(vol, 'volume')}",
                  f"  Surface area    {q(shape.Area, 'area')}",
                  f"  Material        {name or 'none assigned (Tools > Assign Material)'}"]
        if rho:
            lines += [f"  Density         {rho:g} kg/m³",
                      f"  Mass            {q(mass, 'mass')}"]
        lines += [f"  Centre of mass  {q(com.x, 'length')}, {q(com.y, 'length')}, {q(com.z, 'length')}", ""]
    return "\n".join(lines).rstrip() or "Select a solid body to measure.", rows


last_measure = []


class MeasureBodies:
    def GetResources(self):
        return {"MenuText": "Measure Bodies",
                "ToolTip": "Volume, area, mass and centre of mass of the selected bodies (NX: Analysis > Measure)",
                "Pixmap": _pixmap("Part_CheckGeometry", "Std_MeasureDistance")}

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        global last_measure
        objs = Gui.Selection.getSelection()
        if not objs:
            body = None
            try:
                body = Gui.ActiveDocument.ActiveView.getActiveObject("pdbody")
            except Exception:
                pass
            objs = [body] if body is not None else [o for o in App.ActiveDocument.Objects
                                                    if o.isDerivedFrom("PartDesign::Body")]
        text, last_measure = measure_bodies(objs)
        show_information(text)


class TouchMode:
    def GetResources(self):
        return {"MenuText": "Touch Mode", "ToolTip": "Larger ribbon and bar icons for touch screens",
                "Pixmap": _pixmap("Std_ViewFitAll")}

    def IsActive(self):
        return True

    def Activated(self):
        from . import shell
        sh = shell.instance()
        if sh is not None:
            sh.set_touch_mode(not sh.touch_mode)


# --------------------------------------------------------------------------
# NX feature workflow: Extrude / Revolve first, sketch inside the command
# --------------------------------------------------------------------------
pending_feature = {"command": None, "sketch": None, "support": None}


def _selected_sketch():
    for s in Gui.Selection.getSelectionEx("", 0):
        o = s.Object
        if o.isDerivedFrom("Sketcher::SketchObject"):
            return o
        for name in s.SubElementNames:   # Body + "Sketch.Edge1"
            leaf = o.getSubObject(name, 1) if "." in name else None
            if leaf is not None and leaf.isDerivedFrom("Sketcher::SketchObject"):
                return leaf
    return None


class SketchFirstFeature:
    """NX Extrude/Revolve: with a sketch selected the FreeCAD feature starts at
    once; otherwise a sketch is started on the selected face or plane (or
    FreeCAD asks for one), and Finish Sketch carries straight on into the
    feature dialog, as in NX."""

    def __init__(self, target, title, tip, pixmap_from):
        self.target, self.title, self.tip, self.pixmap_from = target, title, tip, pixmap_from

    def GetResources(self):
        return {"MenuText": self.title, "ToolTip": self.tip, "Pixmap": _pixmap(self.pixmap_from)}

    def IsActive(self):
        return _has_doc() and not Gui.Control.activeDialog()

    def Activated(self):
        if _selected_sketch() is not None:
            Gui.runCommand(self.target)
            return
        pending_feature["command"] = self.target
        pending_feature["sketch"] = None
        pending_feature["support"] = None
        Gui.runCommand("PartDesign_NewSketch")


# --------------------------------------------------------------------------
# Hole (issue #78): FreeCAD's Hole derives its axes from the sketch's
# non-construction circles/arcs (BaseProfileType bits: point 1, circle 2,
# arc 4; the stock default takes circles and arcs, see
# parametric_fc._hole_positions). A point/line/profile sketch therefore ends
# in FreeCAD's "Finding axis failed", and on FreeCAD 26.3 the attachment-first
# New Sketch can lose the picked face, leaving the sketch unattached or in the
# wrong Body. Validate and guide instead of handing that sketch over, and
# mirror Extrude/Revolve (controller._ensure_work_body): the picked face's
# Body is made active before the sketch is started.
HOLE_CENTRES = ("Part::GeomCircle", "Part::GeomArcOfCircle")


def _body_of(obj):
    if obj is None:
        return None
    if obj.isDerivedFrom("PartDesign::Body"):
        return obj
    try:
        group = obj.getParentGeoFeatureGroup()
    except Exception:
        return None
    return group if group is not None and group.isDerivedFrom("PartDesign::Body") else None


def _picked_support():
    """(document, object, subname) of the picked face/plane Hole was started from, or None."""
    for s in Gui.Selection.getSelectionEx("", 0):
        for sub in s.SubElementNames or ("",):
            leaf = sub.split(".")[-1]
            if leaf.startswith("Face") or (not sub and s.Object.isDerivedFrom("Part::Datum")):
                return s.DocumentName, s.ObjectName, sub
    return None


def _support_refs(sketch):
    """{(object name, subname)} the sketch is attached to (AttachmentSupport, older: Support)."""
    sup = getattr(sketch, "AttachmentSupport", None)
    if sup is None:
        sup = getattr(sketch, "Support", None) or []
    refs = set()
    for entry in sup or []:
        try:
            obj, subs = entry
        except (TypeError, ValueError):
            continue
        if obj is None:
            continue
        if isinstance(subs, str):
            subs = (subs,)
        for sub in subs or ("",):
            refs.add((obj.Name, sub or ""))
    return refs


def hole_problem(sketch, support=None):
    """Why this sketch cannot go to PartDesign_Hole, or None when it can.

    support is the (document, object, subname) picked before the sketch was started:
    a sketch that came back unattached lost that face in the attachment-first flow.
    A placed (unattached) sketch picked directly is left alone: FreeCAD drills those.
    """
    centres = 0
    for i, geo in enumerate(getattr(sketch, "Geometry", []) or []):
        try:
            construction = bool(sketch.getConstruction(i))
        except Exception:
            construction = False
        if not construction and geo.TypeId in HOLE_CENTRES:
            centres += 1
    if not centres:
        return ("Hole needs a circle or arc at each hole centre: draw circles (their centres "
                "are the hole positions; points and profile lines give Hole no axis), "
                "then Finish Sketch again")
    if support is not None:
        refs = _support_refs(sketch)
        mode = getattr(sketch, "MapMode", None)
        if not refs or mode == "Deactivated":
            return ("the hole sketch is not attached to the face that was picked: attach it to "
                    "that face (or pick the face again) before Hole, so the hole axis meets the part")
        picked = (support[1], support[2].split(".")[-1])
        if picked not in refs and all(name != picked[0] for name, _sub in refs):
            # attached, but to something else entirely: the user re-picked in the
            # Attachment panel, which is their choice; only a lost attachment is refused
            pass
    elif getattr(sketch, "MapMode", None) not in (None, "Deactivated") and not _support_refs(sketch):
        return "the hole sketch claims an attachment but has no support: re-attach it before Hole"
    return None


def _hole_status(message):
    App.Console.PrintWarning(f"NXStyle: {message}\n")
    try:
        Gui.getMainWindow().statusBar().showMessage(message, 8000)
    except Exception:
        pass


def _activate_body(body):
    """Make body the active Body (the sketch and the Hole then land in it)."""
    if body is None:
        return
    try:
        view = Gui.getDocument(body.Document.Name).ActiveView
        if view.getActiveObject("pdbody") is not body:
            view.setActiveObject("pdbody", body)
    except Exception:
        pass


class HoleFeature(SketchFirstFeature):
    """Hole: validate the sketch (centres, attachment, Body), then the NX Hole dialog
    (hole_ui, Block UI kit) over PartDesign::Hole — not the stock dialog."""

    def Activated(self):
        sketch = _selected_sketch()
        if sketch is not None:
            problem = hole_problem(sketch)
            if problem:
                _hole_status(problem)
                return
            _activate_body(_body_of(sketch))
            from . import hole_ui
            hole_ui.start(sketch=sketch)
            return
        support = _picked_support()
        body = None
        if support is not None:
            doc = App.getDocument(support[0]) if support[0] in App.listDocuments() else App.ActiveDocument
            body = _body_of(doc.getObject(support[1])) if doc is not None else None
        if body is not None:
            _activate_body(body)
        else:
            # mirror controller._ensure_work_body: with several Bodies and none active,
            # PartDesign_NewSketch stops at "Active Body Required"
            doc = App.ActiveDocument
            bodies = [o for o in doc.Objects if o.isDerivedFrom("PartDesign::Body")] if doc else []
            try:
                active = Gui.ActiveDocument.ActiveView.getActiveObject("pdbody")
            except Exception:
                active = None
            if active is None and len(bodies) > 1:
                _activate_body(bodies[0])
        pending_feature["command"] = self.target
        pending_feature["sketch"] = None
        pending_feature["support"] = support
        Gui.runCommand("PartDesign_NewSketch")


class RibFeature(SketchFirstFeature):
    """Rib: sketch first (or a selected sketch), then the NX Rib dialog (rib_ui)."""

    def Activated(self):
        sketch = _selected_sketch()
        if sketch is not None:
            from . import rib_ui
            problem = rib_ui.profile_problem(sketch)
            if _body_of(sketch) is None:
                problem = problem or "Rib needs its sketch in a Body: move the sketch into one first"
            if problem:
                _hole_status(f"Rib: {problem}")
                return
            _activate_body(_body_of(sketch))
            rib_ui.start(sketch=sketch)
            return
        pending_feature["command"] = "NXStyle_Rib"
        pending_feature["sketch"] = None
        pending_feature["support"] = _picked_support()
        Gui.runCommand("PartDesign_NewSketch")


class ControlledFeature(SketchFirstFeature):
    """A feature run by the command controller (controller.py): the same sketch-first start, then the NX
    command panel with the Boolean, one undo step, and Cancel that leaves nothing behind."""

    def __init__(self, adapter, boolean, title, tip, pixmap_from):
        super().__init__(None, title, tip, pixmap_from)
        self.adapter, self.boolean = adapter, boolean

    # IsActive as SketchFirstFeature: the open panel already blocks a second command. Asking the controller
    # too left X greyed out: FreeCAD refreshes the actions when the panel closes, a moment before the
    # controller notices the close.

    def Activated(self):
        from . import controller
        controller.CONTROLLER.begin(controller.ADAPTERS[self.adapter], self.boolean)


class EditParameters:
    """NX Edit Parameters: a feature the controller has an adapter for opens in its command panel, a primitive
    (Block, Cylinder, Cone, Sphere), a Thread, a Hole or a modelling interior (Edge Blend, Chamfer, Draft,
    Shell, Rib, Pattern, Mirror) in its NX dialog; any other feature opens FreeCAD's own dialog (Std_Edit)."""

    @staticmethod
    def _feature():
        from . import controller
        sel = Gui.Selection.getSelection()
        return sel[0] if len(sel) == 1 and controller.adapter_for(sel[0]) is not None else None

    @staticmethod
    def _primitive():
        from . import primitive_ui
        sel = Gui.Selection.getSelection()
        return primitive_ui.editable(sel[0]) if len(sel) == 1 else None

    @staticmethod
    def _thread():
        from . import thread_ui
        sel = Gui.Selection.getSelection()
        return thread_ui.editable(sel[0]) if len(sel) == 1 else None

    @staticmethod
    def _hole():
        from . import hole_ui
        sel = Gui.Selection.getSelection()
        return hole_ui.editable(sel[0]) if len(sel) == 1 else None

    @staticmethod
    def _modelling():
        """A dress-up (Edge Blend, Chamfer, Draft, Shell), Pattern, Mirror or Rib feature:
        (module, feature) for its NX dialog. Rib is checked before the controller, whose
        Extrude adapter would otherwise claim its Pad."""
        from . import dressup_ui, pattern_ui, rib_ui
        sel = Gui.Selection.getSelection()
        if len(sel) != 1:
            return None
        if rib_ui.editable(sel[0]) is not None:
            return "rib", sel[0]
        if dressup_ui.editable(sel[0]) is not None:
            return "dressup", sel[0]
        if pattern_ui.editable(sel[0]) is not None:
            return "pattern", sel[0]
        if pattern_ui.mirror_editable(sel[0]) is not None:
            return "mirror", sel[0]
        return None

    @staticmethod
    def _open_modelling(kind, feature):
        from . import dressup_ui, pattern_ui, rib_ui
        if kind == "rib":
            return rib_ui.start(feature=feature)
        if kind == "dressup":
            return dressup_ui.edit(feature)
        if kind == "pattern":
            return pattern_ui.start_pattern(feature=feature)
        return pattern_ui.start_mirror(feature=feature)

    def GetResources(self):
        return {"MenuText": "Edit Parameters",
                "ToolTip": "Reopen the selected feature's dialog; an Extrude or a Revolve opens in the NX command "
                           "panel, a Block, Cylinder, Cone, Sphere, Thread, Hole, Edge Blend, Chamfer, Draft, "
                           "Shell, Rib, Pattern or Mirror in its NX dialog",
                "Pixmap": _pixmap("Std_Edit", "Std_DlgParameter")}

    def IsActive(self):
        return _has_doc() and not Gui.Control.activeDialog() and bool(Gui.Selection.getSelection())

    def Activated(self):
        from . import controller, hole_ui, primitive_ui, thread_ui
        prim = self._primitive()
        if prim is not None:
            Gui.Selection.clearSelection()
            primitive_ui.start(prim[0], prim[1])
            return
        thread = self._thread()
        if thread is not None:
            Gui.Selection.clearSelection()
            thread_ui.start(thread)
            return
        hole = self._hole()
        if hole is not None:
            Gui.Selection.clearSelection()
            hole_ui.start(feature=hole)
            return
        modelling = self._modelling()
        if modelling is not None:
            kind, feature = modelling
            Gui.Selection.clearSelection()
            self._open_modelling(kind, feature)
            return
        feat = self._feature()
        if feat is None:
            Gui.runCommand("Std_Edit")
            return
        controller.CONTROLLER.edit(controller.adapter_for(feat), feat)


def continue_pending_feature(sketch):
    """Called by the shell when a sketch leaves edit mode. A pending command that is a callable (the
    command controller) is told the sketch, or None when it was cancelled or left empty."""
    cmd = pending_feature["command"]
    support = pending_feature.get("support")
    pending_feature["command"] = None
    pending_feature["support"] = None
    if not cmd:
        return False
    if sketch is None or sketch.Document is None or not sketch.Geometry:   # sketch cancelled or left empty
        if callable(cmd):
            cmd(None)
        return False
    if callable(cmd):
        return cmd(sketch)
    if cmd == "NXStyle_Rib":
        from . import rib_ui
        problem = rib_ui.profile_problem(sketch)
        if _body_of(sketch) is None:
            problem = problem or "Rib needs its sketch in a Body: move the sketch into one first"
        if problem:
            _hole_status(f"Rib: {problem}")
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(sketch)   # left selected, so it can be edited and retried
            return False
        _activate_body(_body_of(sketch))
        Gui.Selection.clearSelection()
        return rib_ui.start(sketch=sketch) is not None
    if cmd == "PartDesign_Hole":
        problem = hole_problem(sketch, support)
        if problem:
            _hole_status(problem)
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(sketch)   # left selected, so it can be edited and retried
            return False
        _activate_body(_body_of(sketch))
        Gui.Selection.clearSelection()
        from . import hole_ui
        return hole_ui.start(sketch=sketch) is not None
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(sketch)
    Gui.runCommand(cmd)
    return True


GLOBAL_TOOLBAR = "User parameter:BaseApp/Workbench/Global/Toolbar/Custom_NXStyle"
GLOBAL_TOOLBAR_NAME = "NXStyle Commands"      # its title, as Workbench.getToolbarItems() lists it
_watched = {}                    # parameter groups with an observer attached (see register)


def register(apps):
    """Register the commands; returns their names."""
    table = {
        "NXStyle_SnapView": SnapView(),
        "NXStyle_InvertVisibility": InvertVisibility(),
        "NXStyle_ShowHide": ShowHide(),
        "NXStyle_Expressions": Expressions(),
        "NXStyle_RepeatCommand": RepeatCommand(),
        "NXStyle_ToggleNativeUI": ToggleNativeUI(),
        "NXStyle_ViewCube": ViewCube(),
        "NXStyle_RotateMode": RotateMode(),
        "NXStyle_Refresh": Refresh(),
        "NXStyle_ToggleSuppress": ToggleSuppress(),
        "NXStyle_ImmediateHide": ImmediateHide(),
        "NXStyle_ObjectInfo": ObjectInfo(),
        "NXStyle_MeasureBodies": MeasureBodies(),
        "NXStyle_TouchMode": TouchMode(),
        "NXStyle_Extrude": ControlledFeature("Extrude", None, "Extrude",
                                             "Extrude a section (a sketch, or curves picked with the Curve Rule): Boolean "
                                             "None (a new body), Unite or Subtract; with nothing selected, sketch first "
                                             "or pick curves (NX: X)", "PartDesign_Pad"),
        "NXStyle_ExtrudeSubtract": ControlledFeature("Extrude", "subtract", "Extrude (Subtract)",
                                                     "Extrude a sketch with Boolean Subtract", "PartDesign_Pocket"),
        "NXStyle_EditParameters": EditParameters(),
        "NXStyle_Revolve": ControlledFeature("Revolve", None, "Revolve",
                                             "Revolve a section (a sketch, or curves picked with the Curve Rule) about "
                                             "an axis: Boolean None, Unite or Subtract; with nothing selected, sketch "
                                             "first or pick curves", "PartDesign_Revolution"),
        "NXStyle_RevolveSubtract": ControlledFeature("Revolve", "subtract", "Revolve (Subtract)",
                                                     "Revolve a section with Boolean Subtract", "PartDesign_Groove"),
        "NXStyle_Hole": HoleFeature("PartDesign_Hole", "Hole",
                                           "Hole: pick a face or plane, place the hole centres (circles), "
                                           "Finish Sketch continues into the Hole dialog", "PartDesign_Hole"),
        "NXStyle_Rib": RibFeature(None, "Rib",
                                  "Rib: sketch a closed profile, Finish Sketch continues into the Rib dialog "
                                  "(thickness, draft)", "PartDesign_Pad"),
    }
    from . import (alignment_ui, carbon_ui, claims, clearance, collector_ui, drafting_ui, dressup_ui, gdt_ui,
                   motion_ui, move_ui, msa_ui, parametric_ui, pattern_ui, pmi_ui, package_ui, position_ui, primitive_ui,
                   sheetmetal_ui, sketch_ui, stackup_ui, thread_ui, titleblock_ui)
    table.update(collector_ui.COMMANDS)
    # tranche 2 modelling interiors: the single NX Edge Blend dialog supersedes the
    # collector-then-stock route; Chamfer/Draft/Shell/Pattern/Mirror replace stock dialogs
    table.update(dressup_ui.COMMANDS)
    table.update(pattern_ui.COMMANDS)
    table.update(drafting_ui.COMMANDS)
    table.update(primitive_ui.COMMANDS)
    table.update(thread_ui.COMMANDS)
    table.update(move_ui.COMMANDS)
    table.update(sketch_ui.COMMANDS)
    from . import keyboard_ui
    table.update(keyboard_ui.COMMANDS)
    table.update(alignment_ui.COMMANDS)
    table.update(position_ui.COMMANDS)
    table.update(msa_ui.COMMANDS)
    table.update(titleblock_ui.COMMANDS)
    table.update(claims.COMMANDS)
    table.update(clearance.COMMANDS)
    table.update(sheetmetal_ui.COMMANDS)
    from . import journal_ui
    table.update(journal_ui.COMMANDS)
    table["NXStyle_FeatureControlFrame"] = gdt_ui.FeatureControlFrame()
    table["NXStyle_DatumFeatureSymbol"] = gdt_ui.DatumFeatureSymbol()
    table["NXStyle_ToleranceStackup"] = stackup_ui.ToleranceStackup()
    table.update(pmi_ui.COMMANDS)
    table.update(parametric_ui.COMMANDS)
    table["NXStyle_PublishPackage"] = package_ui.PublishPackage()
    table.update(carbon_ui.commands())
    table.update(motion_ui.commands())
    for key in config.BACKGROUNDS:
        table[f"NXStyle_Background_{key}"] = Background(key)
    for app in apps:
        table[f"NXStyle_App_{app['id']}"] = SwitchApplication(app)
    for name, cmd in table.items():
        Gui.addCommand(name, cmd)
    # the group object must live on: FreeCAD drops a Python observer with the group object it was attached to
    _watched["view"] = App.ParamGet(prefs.VIEW)
    _watched["view"].Attach(table["NXStyle_ViewCube"])
    from . import controller
    controller.install_context_menu()
    sketch_ui.install_context_menu()
    sketch_ui.install_trim_guard()
    from . import sketch_profile, sketch_typed
    sketch_typed.install()
    sketch_profile.install()
    # FreeCAD 1.0 creates a Python command's QAction only when the command is
    # placed in a toolbar or menu. A global custom toolbar (hidden by the shell)
    # makes FreeCAD create the actions, so shortcuts and ribbon buttons work.
    p = App.ParamGet(GLOBAL_TOOLBAR)
    p.SetString("Name", GLOBAL_TOOLBAR_NAME)
    p.SetBool("Active", True)
    for name in table:
        p.SetString(name, "FreeCAD")
    # FreeCAD commands a ribbon names that none of FreeCAD's own toolbars hold (Sketcher_ConstrainPointOnObject in
    # 1.1) get their actions from ribbon.provide_actions
    return list(table)
