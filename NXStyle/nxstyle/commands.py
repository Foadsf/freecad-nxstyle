# SPDX-License-Identifier: LGPL-2.1-or-later
"""FreeCAD commands that NX has and FreeCAD does not: Snap View, Invert Shown
and Hidden, Show and Hide, Expressions, Repeat Command, background presets."""

import re

import FreeCAD as App
import FreeCADGui as Gui

from . import config, prefs

last_command = {"name": None, "history": []}


def remember(name):
    """Track the last repeatable command (F4). The policy — everything except view/file/
    shell work — is customize_core.repeatable, so NXStyle and host commands alike repeat
    and reopen their dialog with remembered values."""
    from . import customize_core
    if customize_core.repeatable(name):
        last_command["name"] = name
        history = last_command["history"]
        if not history or history[-1] != name:
            history.append(name)
            del history[:-20]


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
    """NX's Expressions dialog (Ctrl+E, Tools > Expressions): name/formula/value/unit
    over the Spreadsheet named Expressions, so =Expressions.name keeps working."""

    def GetResources(self):
        return {"MenuText": "Expressions",
                "ToolTip": "This part's expressions: create, edit, rename and link them "
                           "(NX: Ctrl+E)",
                "Pixmap": _pixmap("Spreadsheet_CreateSheet")}

    def IsActive(self):
        return _has_doc() and not Gui.Control.activeDialog()

    def Activated(self):
        from . import expressions_host, expressions_ui
        doc = App.ActiveDocument
        sheet = expressions_host.ensure_sheet(doc)
        expressions_ui.start(doc, sheet)


class RepeatCommand:
    def GetResources(self):
        return {"MenuText": "Repeat Command",
                "ToolTip": "Run the last command again, with its remembered values (NX: F4)",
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
        name = last_command["name"]
        if name:
            try:
                Gui.getMainWindow().statusBar().showMessage(f"Repeat: {name}", 2500)
            except Exception:
                pass
            Gui.runCommand(name)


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


PROSE_WIDTH = 900           # px: a sentence longer than this wraps; about 120 characters are as many as one reads in a line


def is_table_row(text):
    """Whether a line has columns: a wide gap inside it."""
    return re.search(r"\S {3,}\S", text) is not None


def information_size(widths, line, extra, main, tables=()):
    """(width, height) of the Information window: as wide as its widest table row, so a table keeps its columns; sentences
    wrap at PROSE_WIDTH; all within the main window. widths: of the lines; line: the height of one; extra: what surrounds
    the text; tables: the indices of the lines that are table rows."""
    tables = set(tables)
    need = max(w if i in tables else min(w, PROSE_WIDTH) for i, w in enumerate(widths))
    wide = min(max(560, need + extra[0]), max(560, int(0.85 * main[0])))
    room = wide - extra[0]
    word = min(80, room // 4)            # a wrapped line ends up to a word short of the edge
    rows = sum(1 if w <= room else -(-w // (room - word)) for w in widths)
    return wide, min(max(150, rows * line + extra[1]), max(360, int(0.75 * main[1])))


def information_line(box):
    """The height (px) a line of the text box takes, as Qt lays it out."""
    from .qt import QtWidgets
    page, wrap = box.document(), box.lineWrapMode()
    box.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)      # a first line wrapped in a box not shown yet counts as one
    tall = page.documentLayout().blockBoundingRect(page.firstBlock()).height()
    box.setLineWrapMode(wrap)
    return int(-(-tall // 1))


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
    lay = QtWidgets.QVBoxLayout(dlg)
    box = QtWidgets.QPlainTextEdit(text)
    box.setReadOnly(True)
    font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont)
    crisp = QtGui.QFont("Consolas", font.pointSize())         # reads better than Windows' Courier New
    if QtGui.QFontInfo(crisp).family() == "Consolas":
        font = crisp
    box.setFont(font)
    lay.addWidget(box)
    metrics, edge = QtGui.QFontMetrics(font), lay.contentsMargins()
    # the height a line really takes: the font's own line spacing is a pixel short, so the last line of a report was cut
    line = information_line(box)
    lines = text.splitlines() or [""]
    main = Gui.getMainWindow().size()
    # room for the document's margins, the frame and a scroll bar
    dlg.resize(*information_size([metrics.horizontalAdvance(s) for s in lines], line,
                                 (edge.left() + edge.right() + 44, edge.top() + edge.bottom() + 24),
                                 (main.width(), main.height()),
                                 [i for i, s in enumerate(lines) if is_table_row(s)]))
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
            name, density = getattr(mat, "Name", "?"), float(q.getValueAs("kg/m^3"))
            if name == "Default" and density == 1.0:
                # FreeCAD's placeholder material (1 kg/m^3) is not an assigned material:
                # NX reports unit-density properties instead of a meaningless mass
                continue
            return name, density
        except Exception:
            continue
    return None, None


def _is_holder(o):
    """A container of parts (assembly, part, folder), as opposed to a solid of its own."""
    return o.isDerivedFrom("App::Part") or o.isDerivedFrom("App::DocumentObjectGroup")


def _expand_bodies(objs):
    """Solid objects to measure: an assembly/part container expands to the solid
    components under it (the assembly roll-up), a solid object stands for itself."""
    out, seen = [], set()

    def visit(o, depth=0):
        key = (o.Document.Name, o.Name)      # a folder's member is in its container's Group too
        if key in seen or depth > 8:
            return
        seen.add(key)
        shape = getattr(o, "Shape", None)
        if shape is not None and not shape.isNull() and shape.Solids and not _is_holder(o):
            out.append(o)
            return
        for child in getattr(o, "Group", None) or []:
            visit(child, depth + 1)

    for o in objs:
        visit(o)
    return out


def _tensor_of(shape, com=None):
    """Inertia tensor about the centre of mass at unit density. A solid's
    MatrixOfInertia is exactly that (host-verified against analytic values); a
    compound has no MatrixOfInertia in FreeCAD 1.1.4, so compose it from its solids
    by the parallel-axis theorem."""
    from . import measure_core
    if hasattr(shape, "MatrixOfInertia"):
        m = shape.MatrixOfInertia
        return tuple(tuple(getattr(m, f"A{i + 1}{j + 1}") for j in range(3)) for i in range(3))
    centre = com or shape.CenterOfGravity
    tensor = [[0.0] * 3 for _ in range(3)]
    for solid in shape.Solids:
        own = solid.CenterOfMass
        offset = (centre.x - own.x, centre.y - own.y, centre.z - own.z)
        shifted = measure_core.shift_tensor(_tensor_of(solid), solid.Volume, offset)
        for i in range(3):
            for j in range(3):
                tensor[i][j] += shifted[i][j]
    return tuple(tuple(row) for row in tensor)


def measure_bodies(objs):
    """NX Measure Bodies: volume, area, mass (from the assigned material), centre of mass,
    inertia tensor, principal moments/axes and radii of gyration per body, plus the
    assembly roll-up when more than one body (or an assembly) is measured.

    Returns (text, rows); each row is a dict of the numbers for one solid object, and
    ``last_measure_rollup`` holds the roll-up dict (or None)."""
    from . import measure_core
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

    def inertia_lines(props, indent="  "):
        unit = props["inertia_unit"]
        factor = 1e-6 if unit == "kg·mm²" else 1.0    # report kg·m² (NX) when a density is known
        shown = "kg·m²" if factor != 1.0 else unit
        out = [f"{indent}Inertia tensor about centre of mass ({shown}):"]
        for row in props["inertia"]:
            out.append(indent + "  " + "  ".join(f"{v * factor:,.6g}" for v in row))
        out.append(f"{indent}Principal moments ({shown}): "
                   + ", ".join(f"{v * factor:,.6g}" for v in props["principal_moments"]))
        for i, axis in enumerate(props["principal_axes"], 1):
            out.append(f"{indent}Principal axis {i}: "
                       + ", ".join(f"{c:+.4f}" for c in axis))
        out.append(f"{indent}Radii of gyration: "
                   + ", ".join(q(v, "length") for v in props["radii_of_gyration_mm"]))
        return out

    from . import claims
    for o in _expand_bodies(objs):
        shape = claims.global_shape(o)             # through the placements of what holds it
        name, rho = density_of(o)
        vol = shape.Volume                         # mm^3
        com = shape.Solids[0].CenterOfMass if len(shape.Solids) == 1 else shape.CenterOfGravity
        props = measure_core.mass_properties(vol, (com.x, com.y, com.z), _tensor_of(shape, com), rho)
        row = {"object": o.Name, "volume_mm3": vol, "area_mm2": shape.Area, "material": name,
               "density_kg_m3": rho, "mass_kg": props["mass_kg"], "com": props["com"],
               "inertia": props["inertia"], "inertia_unit": props["inertia_unit"],
               "principal_moments": props["principal_moments"],
               "principal_axes": props["principal_axes"],
               "radii_of_gyration_mm": props["radii_of_gyration_mm"]}
        rows.append(row)
        lines += [f"{o.Label}  ({o.Name})",
                  f"  Volume          {q(vol, 'volume')}",
                  f"  Surface area    {q(shape.Area, 'area')}",
                  f"  Material        {name or 'none assigned (Tools > Assign Material)'}"]
        if rho:
            lines += [f"  Density         {rho:g} kg/m³",
                      f"  Mass            {q(props['mass_kg'], 'mass')}"]
        lines.append(f"  Centre of mass  {q(com.x, 'length')}, {q(com.y, 'length')}, {q(com.z, 'length')}")
        lines += inertia_lines(props)
        lines.append("")
    global last_measure_rollup
    last_measure_rollup = measure_core.roll_up(rows) if len(rows) > 1 else None
    if last_measure_rollup:
        r = last_measure_rollup
        lines += [f"Assembly roll-up ({r['bodies']} bodies)",
                  f"  Volume          {q(r['volume_mm3'], 'volume')}",
                  f"  Surface area    {q(r['area_mm2'], 'area')}"]
        if r["mass_kg"] is not None:
            lines.append(f"  Mass            {q(r['mass_kg'], 'mass')}")
        if r["without_density"]:
            lines.append(f"  Note            {r['without_density']} body(ies) without a material "
                         "are left out of mass, centre and inertia")
        if r["unit_density"]:
            lines.append("  Note            no material assigned: centre and inertia are "
                         "volume-weighted at unit density")
        lines.append("  Centre of mass  " + ", ".join(q(c, "length") for c in r["com"]))
        lines += inertia_lines(r)
        lines.append("")
    return "\n".join(lines).rstrip() or "Select a solid body to measure.", rows


last_measure = []
last_measure_rollup = None


class MeasureBodies:
    def GetResources(self):
        return {"MenuText": "Measure Bodies",
                "ToolTip": "Volume, area, mass, centre of mass, inertia and principal axes of "
                           "the selected bodies, with an assembly roll-up (NX: Analysis > Measure)",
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


# ---------------------------------------------------------------- NX Measure dialog
def _descriptor(shape):
    """One picked sub-shape as measure_core's plain descriptor (or None)."""
    kind = shape.ShapeType
    if kind == "Vertex":
        p = shape.Point
        return {"kind": "vertex", "point": (p.x, p.y, p.z)}
    if kind == "Edge":
        curve = shape.Curve
        name = curve.__class__.__name__
        ends = tuple((v.Point.x, v.Point.y, v.Point.z) for v in shape.Vertexes[:2])
        if name == "Circle":
            c, axis = curve.Center, curve.Axis
            return {"kind": "edge", "curve": "circle" if shape.isClosed() else "arc",
                    "length": shape.Length, "radius": curve.Radius,
                    "centre": (c.x, c.y, c.z), "axis": (axis.x, axis.y, axis.z), "ends": ends}
        if name == "Line" and len(ends) == 2:
            d = tuple(b - a for a, b in zip(ends[0], ends[1]))
            return {"kind": "edge", "curve": "line", "length": shape.Length,
                    "direction": d, "ends": ends}
        com = shape.CenterOfMass
        return {"kind": "edge", "curve": name.lower(), "length": shape.Length,
                "centre": (com.x, com.y, com.z), "ends": ends}
    if kind == "Face":
        surf = shape.Surface
        name = surf.__class__.__name__
        com = shape.CenterOfMass
        out = {"kind": "face", "surface": name.lower(), "area": shape.Area,
               "centre": (com.x, com.y, com.z)}
        if name == "Plane":
            u0, u1, v0, v1 = shape.ParameterRange
            n = shape.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            out["normal"] = (n.x, n.y, n.z)
        elif name == "Cylinder":
            axis, centre = surf.Axis, surf.Center
            out.update(radius=surf.Radius, axis_dir=(axis.x, axis.y, axis.z),
                       axis_point=(centre.x, centre.y, centre.z))
        return out
    if kind in ("Solid", "Compound", "Shell"):
        com = shape.CenterOfGravity if shape.Solids else shape.CenterOfMass
        return {"kind": "solid", "volume": shape.Volume, "area": shape.Area,
                "centre": (com.x, com.y, com.z)}
    return None


def measure_selection():
    """[(label, value, unit)] inferred from the current selection (NX Measure)."""
    from . import measure_core
    descriptors = []
    for sel in Gui.Selection.getSelectionEx("", 0):
        if sel.SubObjects:
            descriptors += [d for d in (_descriptor(s) for s in sel.SubObjects) if d]
        else:
            shape = getattr(sel.Object, "Shape", None)
            if shape is not None and not shape.isNull():
                d = _descriptor(shape)
                if d:
                    descriptors.append(d)
    return measure_core.infer(descriptors)


_measure_dialog = None


class Measure:
    def GetResources(self):
        return {"MenuText": "Measure",
                "ToolTip": "Measure distance, angle, radius, area or volume inferred from the "
                           "selection; keep measurements and switch units (NX: Analysis > Measure)",
                "Pixmap": _pixmap("Std_MeasureDistance", "Part_CheckGeometry")}

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        global _measure_dialog
        from . import measure_ui
        if _measure_dialog is None:
            _measure_dialog = measure_ui.MeasureDialog(
                on_measure=measure_selection, parent=Gui.getMainWindow())
        _measure_dialog.show()
        _measure_dialog.raise_()
        _measure_dialog.activateWindow()
        return _measure_dialog


# ---------------------------------------------------------------- view styles / clip section
class ViewStyle:
    """One NX view style, mapped to the closest host draw style (view_core names the
    difference where Coin cannot draw the NX style)."""

    def __init__(self, style):
        self.style = style

    def GetResources(self):
        tip = f"View style: {self.style['label']}"
        if self.style["difference"]:
            tip += f" (host difference: {self.style['difference']})"
        return {"MenuText": self.style["label"], "ToolTip": tip,
                "Pixmap": _pixmap("Std_ViewIsometric")}

    def IsActive(self):
        return _view3d() is not None

    def Activated(self):
        from .ribbon import trigger
        trigger(self.style["host"])


_clip_dialog = None
_clip_view = None                        # the view our clipping plane is in
_section_node = None                     # (view, Coin node) of the cap and curves being shown
section_geometry = (None, None)          # their shapes: (cap faces, section wires)


def _section_shapes(point, normal):
    """(cap faces compound, section wires compound) over the shown solids, or (None, None)."""
    import Part
    from . import claims, view_core
    doc = App.ActiveDocument
    caps, wires = [], []
    n = App.Vector(*normal)
    x_axis = App.Vector(*view_core.plane_basis(normal)[0])
    for o in display_objects(doc):
        if _is_holder(o):
            continue                    # its parts are in the list themselves
        shown = [o] + [p for p in o.InListRecursive if p.isDerivedFrom("App::Part")]
        if any(p.ViewObject is not None and not p.ViewObject.Visibility for p in shown):
            continue
        try:
            shape = claims.global_shape(o)
        except Exception:
            continue
        if shape.isNull() or not shape.Solids:
            continue
        # a plane face through point, big enough to span the body: common() is the cap
        box = shape.BoundBox
        at = App.Vector(*point)
        at = box.Center - n * n.dot(box.Center - at)
        size = box.DiagonalLength * 2 + 10
        plane = Part.makePlane(size, size, at - x_axis * (size / 2) - n.cross(x_axis) * (size / 2), n)
        try:
            caps += shape.common(plane).Faces
        except Exception:
            pass
        try:
            wires += shape.slice(n, n.dot(App.Vector(*point)))
        except Exception:
            pass
    return (Part.makeCompound(caps) if caps else None,
            Part.makeCompound(wires) if wires else None)


def _coin_section(cap, curves):
    """A Coin node drawing the cap faces and section curves. It is only in the view: nothing is added to
    the document, so there is no undo step, no lost redo and nothing saved with the part."""
    from pivy import coin
    root = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    root.addChild(pick)
    hints = coin.SoShapeHints()
    hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE       # with an open shape: lit on both sides
    root.addChild(hints)
    if cap is not None:
        points, index = [], []
        for face in cap.Faces:
            vertices, triangles = face.tessellate(max(face.BoundBox.DiagonalLength / 500, 0.001))
            base = len(points)
            points += [(v.x, v.y, v.z) for v in vertices]
            for t in triangles:
                index += [base + t[0], base + t[1], base + t[2], -1]
        part = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor = (0.85, 0.55, 0.20)
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), points)
        faces = coin.SoIndexedFaceSet()
        faces.coordIndex.setValues(0, len(index), index)
        for node in (material, coords, faces):
            part.addChild(node)
        root.addChild(part)
    if curves is not None:
        points, counts = [], []
        for edge in curves.Edges:
            line = edge.discretize(64)
            points += [(v.x, v.y, v.z) for v in line]
            counts.append(len(line))
        part = coin.SoSeparator()
        colour = coin.SoBaseColor()
        colour.rgb = (0.75, 0.10, 0.10)
        flat = coin.SoLightModel()
        flat.model = coin.SoLightModel.BASE_COLOR
        style = coin.SoDrawStyle()
        style.lineWidth = 2
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), points)
        lines = coin.SoLineSet()
        lines.numVertices.setValues(0, len(counts), counts)
        for node in (colour, flat, style, coords, lines):
            part.addChild(node)
        root.addChild(part)
    return root


def _remove_section_node():
    global _section_node, _clip_nodes, section_geometry
    if _section_node is not None:
        view, node = _section_node
        try:
            view.getSceneGraph().removeChild(node)
        except Exception:
            pass                         # its document was closed
    for view, node in list(_clip_nodes):
        try:
            view.getSceneGraph().removeChild(node)
        except Exception:
            pass
    _clip_nodes = []
    _section_node = None
    section_geometry = (None, None)


_clip_nodes = []


def apply_clip_section(point, normal, cap=True, curves=True):
    """Clip the active view at the plane; cap/curves are computed section geometry drawn
    in the view so the cut does not look hollow. Returns True when clipped."""
    global _clip_view, _section_node, section_geometry
    from . import view_core
    view = _view3d()
    if view is None:
        return False
    x_axis, y_axis = view_core.plane_basis(normal)
    m = App.Matrix(x_axis[0], y_axis[0], normal[0], point[0],
                   x_axis[1], y_axis[1], normal[1], point[1],
                   x_axis[2], y_axis[2], normal[2], point[2],
                   0, 0, 0, 1)
    # toggle 1 leaves an existing plane where it is (View3DInventorViewer), so drop it first
    view.toggleClippingPlane(0, False, True)
    view.toggleClippingPlane(1, False, True, App.Placement(m))
    _clip_view = view
    _remove_section_node()
    if cap or curves:
        cap_shape, wire_shape = _section_shapes(point, normal)
        section_geometry = (cap_shape if cap else None, wire_shape if curves else None)
        if section_geometry != (None, None):
            node = _coin_section(*section_geometry)
            view.getSceneGraph().addChild(node)
            _section_node = (view, node)
    return True


def apply_clip_planes(planes, cap=True, curves=True):
    """Clip the active view against multiple Coin3D SoClipPlane nodes (Two Planes or Box)."""
    global _clip_view, _section_node, _clip_nodes, section_geometry
    if not planes:
        return False
    if len(planes) == 1:
        return apply_clip_section(planes[0][0], planes[0][1], cap=cap, curves=curves)
    view = _view3d()
    if view is None:
        return False
    clear_clip_section()
    from pivy import coin
    sg = view.getSceneGraph()
    for point, normal in planes:
        cp = coin.SoClipPlane()
        n = (-float(normal[0]), -float(normal[1]), -float(normal[2]))
        dist = n[0] * float(point[0]) + n[1] * float(point[1]) + n[2] * float(point[2])
        cp.plane.setValue(coin.SbPlane(coin.SbVec3f(*n), dist))
        cp.on.setValue(True)
        sg.insertChild(cp, 0)
        _clip_nodes.append((view, cp))
    _clip_view = view
    if cap or curves:
        root = coin.SoSeparator()
        any_geom = False
        for point, normal in planes:
            cap_shape, wire_shape = _section_shapes(point, normal)
            geom = (cap_shape if cap else None, wire_shape if curves else None)
            if geom != (None, None):
                root.addChild(_coin_section(*geom))
                any_geom = True
        if any_geom:
            sg.addChild(root)
            _section_node = (view, root)
    return True


def clear_clip_section():
    global _clip_view
    for view in (_clip_view, _view3d()):
        try:
            if view is not None and view.hasClippingPlane():
                view.toggleClippingPlane(0, False, True)
        except Exception:
            pass                         # its document was closed
    _clip_view = None
    _remove_section_node()


def _selected_face_plane():
    for sel in Gui.Selection.getSelectionEx("", 0):
        for sub in sel.SubObjects:
            d = _descriptor(sub)
            if d and d.get("kind") == "face" and d.get("normal"):
                return d["centre"], d["normal"]
    return None


class ClipSection:
    def GetResources(self):
        return {"MenuText": "Clip Section",
                "ToolTip": "Section the view at a datum plane or selected face, with cap and "
                           "section curves (NX: View > Clip Section)",
                "Pixmap": _pixmap("Std_ToggleClipPlane", "Part_SectionCut")}

    def IsActive(self):
        return _view3d() is not None

    def Activated(self):
        global _clip_dialog
        from . import clip_ui
        if _clip_dialog is None:
            _clip_dialog = clip_ui.ClipSectionDialog(
                on_apply=apply_clip_section, on_apply_planes=apply_clip_planes,
                on_clear=clear_clip_section,
                face_plane=_selected_face_plane, parent=Gui.getMainWindow())
        _clip_dialog.show()
        _clip_dialog.raise_()
        _clip_dialog.activateWindow()
        return _clip_dialog


# ---------------------------------------------------------------- sew / shell customisation
class Sew:
    """NX Sew: join selected sheet bodies/faces into one shell. The host has no Sew
    command (checked on 1.1.4); the kernel operation is shape.sewShape()."""

    def GetResources(self):
        return {"MenuText": "Sew",
                "ToolTip": "Sew the selected sheet bodies or faces into one shell (NX: Surface > Sew)",
                "Pixmap": _pixmap("Part_Thickness", "Surface_Filling")}

    def IsActive(self):
        return bool(Gui.Selection.getSelection())

    def Activated(self):
        import Part
        faces = []
        for sel in Gui.Selection.getSelectionEx("", 0):
            shapes = sel.SubObjects or [getattr(sel.Object, "Shape", None)]
            for shape in shapes:
                if shape is not None and not shape.isNull():
                    faces += shape.Faces
        if len(faces) < 2:
            Gui.getMainWindow().statusBar().showMessage(
                "Sew: select at least two faces or sheet bodies", 4000)
            return None
        compound = Part.makeCompound(faces)
        compound.sewShape()
        shells = compound.Shells
        doc = App.ActiveDocument
        doc.openTransaction("Sew")
        obj = doc.addObject("Part::Feature", "SewnShell")
        obj.Label = "Sewn Shell"
        obj.Shape = Part.makeCompound(shells) if len(shells) > 1 else (shells[0] if shells else compound)
        doc.commitTransaction()
        doc.recompute()
        closed = obj.Shape.isClosed() if obj.Shape.Shells else False
        Gui.getMainWindow().statusBar().showMessage(
            f"Sew: {len(faces)} faces into {len(shells)} shell(s)"
            + (" (closed solid shell)" if closed else " (open shell)"), 4000)
        return obj


class ShellCommand:
    """A command the shell owns (Customize, Roles, theme): delegates to shell.py."""

    def __init__(self, menu, tip, method, arg=None):
        self.menu, self.tip, self.method, self.arg = menu, tip, method, arg

    def GetResources(self):
        return {"MenuText": self.menu, "ToolTip": self.tip,
                "Pixmap": _pixmap("Std_DlgCustomize", "Std_DlgPreferences")}

    def IsActive(self):
        return True

    def Activated(self):
        from . import shell
        sh = shell.instance()
        if sh is None:
            return None
        fn = getattr(sh, self.method)
        return fn(self.arg) if self.arg is not None else fn()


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
# non-construction points, circles or arcs (BaseProfileType bits: point 1,
# circle 2, arc 4; FreeCAD 1.1+ and 26.3 default to 7 = points, circles and
# arcs, see parametric_fc._hole_positions). A line/profile sketch therefore ends
# in FreeCAD's "Finding axis failed", and on FreeCAD 26.3 the attachment-first
# New Sketch can lose the picked face, leaving the sketch unattached or in the
# wrong Body. Validate and guide instead of handing that sketch over, and
# mirror Extrude/Revolve (controller._ensure_work_body): the picked face's
# Body is made active before the sketch is started.
HOLE_CENTRES = ("Part::GeomPoint", "Part::GeomCircle", "Part::GeomArcOfCircle")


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
        return ("Hole needs a point, circle or arc at each hole centre: place points or circles "
                "(profile lines give Hole no axis), then Finish Sketch again")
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


class EditWithRollbackCommand:
    """NX Edit with Rollback: roll Body.Tip back to selected feature, edit, and restore Tip when done."""

    def GetResources(self):
        return {
            "MenuText": "Edit with Rollback",
            "ToolTip": "Roll Body Tip back to the selected feature to edit it safely, or restore the saved Tip after rollback",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        from . import navigator_core as ncore

        doc = App.ActiveDocument
        sel = Gui.Selection.getSelection()
        if sel:
            feat = sel[0]
            body = _body_of(feat)
            if body is not None and ncore.kind_of(feat) == "feature":
                if ncore.rollback_pending(doc, body) and getattr(body, "Tip", None) is feat:
                    ncore.finish_edit_with_rollback(doc, body)
                    return
                ok, _ = ncore.begin_edit_with_rollback(doc, body, feat)
                if ok:
                    Gui.runCommand("NXStyle_EditParameters")
                return
        for b in ncore.bodies(doc):
            if ncore.rollback_pending(doc, b):
                ncore.finish_edit_with_rollback(doc, b)
                return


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
    def _topopt():
        from . import topopt_ui
        sel = Gui.Selection.getSelection()
        return sel[0] if len(sel) == 1 and topopt_ui.editable(sel[0]) is not None else None

    @staticmethod
    def _modelling():
        """A dress-up (Edge Blend, Chamfer, Draft, Shell), Pattern, Mirror or Rib feature:
        (module, feature) for its NX dialog. Rib is checked before the controller, whose
        Extrude adapter would otherwise claim its Pad."""
        from . import direct_ui, dressup_ui, pattern_ui, rib_ui
        sel = Gui.Selection.getSelection()
        if len(sel) != 1:
            return None
        if direct_ui.editable(sel[0]) is not None:
            return "direct", sel[0]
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
        from . import direct_ui, dressup_ui, pattern_ui, rib_ui
        if kind == "direct":
            return direct_ui.edit(feature)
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
                           "Shell, Rib, Pattern, Mirror, synchronous or design feature in its NX dialog",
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
        topopt = self._topopt()
        if topopt is not None:
            from . import topopt_ui
            Gui.Selection.clearSelection()
            topopt_ui.start(existing=topopt)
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
        "NXStyle_Measure": Measure(),
        "NXStyle_ClipSection": ClipSection(),
        "NXStyle_Sew": Sew(),
        "NXStyle_Customize": ShellCommand(
            "Customize", "Quick Access Toolbar, ribbon, keyboard, roles and theme (NX: Ctrl+1)",
            "open_customize"),
        "NXStyle_Roles": ShellCommand(
            "Roles", "Named layouts: Modeling, Assembly, Drafting, PMI, Essentials, or your own",
            "open_customize", "Roles"),
        "NXStyle_ThemeLight": ShellCommand("Light Theme", "The NX light theme", "set_theme_mode", "light"),
        "NXStyle_ThemeDark": ShellCommand("Dark Theme", "The NX dark theme", "set_theme_mode", "dark"),
        "NXStyle_ThemeSystem": ShellCommand(
            "Theme: Follow System", "Light or dark with the operating system",
            "set_theme_mode", "system"),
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
        "NXStyle_EditWithRollback": EditWithRollbackCommand(),
    }
    from . import (alignment_ui, assembly_config_ui, assembly_constraint_ui, assembly_ops_ui, assembly_ui, cad_exchange_ui, carbon_ui, claims,
                   clearance, collector_ui, dfm_check_ui, direct_ui, drafting_ui, dressup_ui, gdt_ui, inertia_dfa_ui, layers_ui, model_compare_ui, model_health_ui, motion_ui, move_ui,
                   msa_ui, nx_prt_ui, parametric_ui, part_family_ui, pattern_ui, pmi_ui, package_ui, position_ui,
                   primitive_ui, sheetmetal_ui, sketch_ui, stackup_ui, surface_analysis_ui, thread_ui,
                   titleblock_ui, tol_alloc_ui, tolerance_nd_ui, topopt_ui)
    table.update(collector_ui.COMMANDS)
    table.update(cad_exchange_ui.COMMANDS)
    table.update(nx_prt_ui.COMMANDS)
    table.update(direct_ui.COMMANDS)
    table.update(assembly_ops_ui.COMMANDS)
    table.update(surface_analysis_ui.COMMANDS)
    table.update(model_health_ui.COMMANDS)
    table.update(model_compare_ui.COMMANDS)
    table.update(dfm_check_ui.COMMANDS)
    table.update(inertia_dfa_ui.COMMANDS)
    table.update(part_family_ui.COMMANDS)
    table.update(assembly_config_ui.COMMANDS)
    table.update(tolerance_nd_ui.COMMANDS)
    table.update(tol_alloc_ui.COMMANDS)
    table.update(topopt_ui.COMMANDS)
    table.update(layers_ui.COMMANDS)
    # tranche 2 modelling interiors: the single NX Edge Blend dialog supersedes the
    # collector-then-stock route; Chamfer/Draft/Shell/Pattern/Mirror replace stock dialogs
    table.update(dressup_ui.COMMANDS)
    table.update(pattern_ui.COMMANDS)
    table.update(drafting_ui.COMMANDS)
    drafting_ui._dim_ui.install_balloon_observer()
    table.update(primitive_ui.COMMANDS)
    table.update(thread_ui.COMMANDS)
    table.update(move_ui.COMMANDS)
    table.update(sketch_ui.COMMANDS)
    from . import sketch_parity_ui
    table.update(sketch_parity_ui.COMMANDS)
    from . import keyboard_ui
    table.update(keyboard_ui.COMMANDS)
    table.update(alignment_ui.COMMANDS)
    table.update(position_ui.COMMANDS)
    table.update(msa_ui.COMMANDS)
    table.update(titleblock_ui.COMMANDS)
    table.update(claims.COMMANDS)
    table.update(clearance.COMMANDS)
    table.update(assembly_ui.COMMANDS)
    table.update(assembly_constraint_ui.COMMANDS)
    table.update(sheetmetal_ui.COMMANDS)
    from . import journal_ui
    table.update(journal_ui.COMMANDS)
    table["NXStyle_FeatureControlFrame"] = gdt_ui.FeatureControlFrame()
    table["NXStyle_DatumFeatureSymbol"] = gdt_ui.DatumFeatureSymbol()
    table["NXStyle_ToleranceStackup"] = stackup_ui.ToleranceStackup()
    table.update(pmi_ui.COMMANDS)
    from . import samples
    table.update(samples.COMMANDS)
    table.update(parametric_ui.COMMANDS)
    table["NXStyle_PublishPackage"] = package_ui.PublishPackage()
    table.update(carbon_ui.commands())
    table.update(motion_ui.commands())
    for key in config.BACKGROUNDS:
        table[f"NXStyle_Background_{key}"] = Background(key)
    from . import view_core
    for style_id, _label, _host, _diff in view_core.VIEW_STYLES:
        table[f"NXStyle_ViewStyle_{style_id}"] = ViewStyle(view_core.view_style(style_id))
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
    layers_ui.install()
    sketch_parity_ui.install()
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
