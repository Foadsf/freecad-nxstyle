# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX keyboard shortcuts mapped onto FreeCAD.

The table follows https://github.com/Foadsf/NXtips (the NX default bindings
with their NX command IDs), plus a few NX defaults from the NX textbooks
(Ctrl+T Move Object, Ctrl+Q Finish Sketch). Each row names the FreeCAD
command that does the same job, or the closest one; rows without an
equivalent show an explanation instead of doing nothing.

Qt ignores a key that two enabled actions share, and a single key such as
"S" never fires while any shortcut chord starts with it ("S, B"). So every
key used here is first taken away from every other action in the window.
"""

from dataclasses import dataclass, field, replace

import FreeCAD as App
import FreeCADGui as Gui

from .qt import QAction, QtCore, QtGui, QtWidgets, Qt


@dataclass
class Entry:
    nx: str                       # NX command name
    keys: str                     # NX key binding
    cmd: object = None            # FreeCAD command name or list of candidates
    context: str = "doc"          # where it is meaningful: doc | sketch
    note: str = ""                # how the FreeCAD behaviour differs, if it does
    alias: bool = False           # keep the command's own key, add this one beside it
    workbench: str = ""           # workbench to load first (command not registered yet)
    message: str = ""             # no FreeCAD equivalent: explain instead
    nx_id: str = ""
    resolved: str = field(default="", repr=False)


TABLE = [
    # ---- File
    Entry("New", "Ctrl+N", "Std_New", nx_id="UG_FILE_NEW"),
    Entry("Open", "Ctrl+O", "Std_Open", nx_id="UG_FILE_OPEN"),
    Entry("Save", "Ctrl+S", "Std_Save", nx_id="UG_FILE_SAVE_PART"),
    Entry("Save As", "Ctrl+Shift+A", "Std_SaveAs", nx_id="UG_FILE_SAVE_AS"),
    Entry("Save as New Item Type", "Ctrl+Alt+Shift+I", "Std_SaveCopy", nx_id="UI_FILE_SAVE_AS_NEW_ITEM_TYPE",
          note="Teamcenter item types do not exist in FreeCAD; saves a copy under a new name"),
    Entry("Save as Non-Master Parts", "Ctrl+Alt+Shift+N", nx_id="UI_FILE_SAVE_AS_NON_MASTER_PARTS",
          message="Non-master parts are a Teamcenter/NX concept with no FreeCAD equivalent. "
                  "Use File > Save a Copy, or link the part into a new document (Std_LinkMake)."),
    Entry("Plot", "Ctrl+P", "Std_Print", nx_id="UG_FILE_PLOT"),
    Entry("Execute NXOpen", "Ctrl+U", "NXStyle_PlayJournal", nx_id="UG_FILE_RUN_UFUN",
          note="plays a Python journal for NXOpen, or a FreeCAD Python macro"),
    Entry("Play Journal", "Alt+F8", "NXStyle_PlayJournal", alias=True, nx_id="UG_JOURNAL_PLAY"),
    Entry("Execute GRIP", "Ctrl+G", "Std_DlgMacroExecute", alias=True, nx_id="UG_FILE_RUN_GRIP",
          note="GRIP does not exist in FreeCAD; opens the macro (Python) runner"),
    Entry("Execute Debug GRIP", "Ctrl+Shift+G", "Std_MacroStartDebug", nx_id="UG_FILE_RUN_GRIP_DEBUG",
          note="debugs the macro open in FreeCAD's macro editor"),
    # ---- Edit
    Entry("Undo", "Ctrl+Z", "Std_Undo", nx_id="UG_EDIT_UNDO"),
    Entry("Redo", "Ctrl+Y", "Std_Redo", nx_id="UG_EDIT_REDO"),
    Entry("Cut", "Ctrl+X", "Std_Cut", nx_id="UG_EDIT_CUT"),
    Entry("Copy", "Ctrl+C", "Std_Copy", nx_id="UG_EDIT_COPY"),
    Entry("Paste", "Ctrl+V", "Std_Paste", nx_id="UG_EDIT_PASTE"),
    Entry("Paste Special", "Ctrl+Alt+V", "Std_DuplicateSelection", nx_id="UG_EDIT_PASTE_SPECIAL",
          note="FreeCAD's Duplicate Selection (copy with dependency options)"),
    Entry("Delete", "Ctrl+D", "Std_Delete", alias=True, nx_id="UG_EDIT_DELETE", note="the Delete key still works"),
    # ---- View
    Entry("Front View", "Ctrl+Alt+F", "Std_ViewFront", nx_id="UG_VIEW_POPUP_ORIENT_FRONT"),
    Entry("Top View", "Ctrl+Alt+T", "Std_ViewTop", nx_id="UG_VIEW_POPUP_ORIENT_TOP"),
    Entry("Left View", "Ctrl+Alt+L", "Std_ViewLeft", nx_id="UG_VIEW_POPUP_ORIENT_LEFT"),
    Entry("Right View", "Ctrl+Alt+R", "Std_ViewRight", nx_id="UG_VIEW_POPUP_ORIENT_RIGHT"),
    Entry("Trimetric View", "Home", "Std_ViewTrimetric", nx_id="UG_VIEW_POPUP_ORIENT_TFRTRI"),
    Entry("Isometric View", "End", "Std_ViewIsometric", nx_id="UG_VIEW_POPUP_ORIENT_TFRISO"),
    Entry("Orient to Active Sketch", "Shift+F8", "Sketcher_ViewSketch", "sketch",
          nx_id="UG_SKETCH_ORIENT_VIEW_TO_SKETCH"),
    Entry("Snap to Closest Standard View", "F8", "NXStyle_SnapView", nx_id="UG_VIEW_POPUP_SNAP_VIEW"),
    Entry("Fit", "Ctrl+F", "Std_ViewFitAll", nx_id="UG_VIEW_FIT"),
    Entry("Zoom", "F6", "Std_ViewBoxZoom", nx_id="UG_VIEW_POPUP_ZOOM", note="drag a rectangle to zoom"),
    Entry("Rotate", "F7", "NXStyle_RotateMode", nx_id="UG_VIEW_POPUP_ROTATE",
          note="MB1 drag rotates until Esc, MB2 or MB3"),
    Entry("Refresh", "F5", "NXStyle_Refresh", nx_id="UG_VIEW_POPUP_REFRESH",
          note="redraws the view; recompute stays on FreeCAD's Ctrl+R"),
    Entry("Toggle WCS Display", "W", "Std_AxisCross", nx_id="UG_WCS_DISPLAY",
          note="FreeCAD's axis cross at the origin; FreeCAD has no movable WCS"),
    Entry("Edit Section", "Ctrl+H", ["NXStyle_ClipSection", "Part_SectionCut"], nx_id="UG_VIEW_SECTIONING",
          note="the Clip Section dialog: plane, offset, cap and section curves"),
    Entry("Toggle Full Screen", "Alt+Return", "Std_MainFullscreen", nx_id="UG_VIEW_FULL_SCREEN_MODE"),
    # ---- Modeling
    Entry("Extrude", "X", ["NXStyle_Extrude", "PartDesign_Pad"], nx_id="UG_MODELING_EXTRUDED_FEATURE",
          note="with nothing selected: sketch first, Finish Sketch continues into the Extrude dialog"),
    Entry("Move Object", "Ctrl+T", ["NXStyle_MoveObject", "Std_TransformManip"],
          note="Distance, Angle, Point to Point; Dynamic is FreeCAD's Transform dragger"),
    # ---- Sketch (sketch edit mode)
    Entry("Profile", "Z", "Sketcher_CreatePolyline", "sketch", nx_id="UG_SKETCH_PROFILE"),
    Entry("Rectangle", "R", "Sketcher_CreateRectangle", "sketch", nx_id="UG_SKETCH_RECTANGLE"),
    Entry("Line", "L", "Sketcher_CreateLine", "sketch", nx_id="UG_SKETCH_LINE"),
    Entry("Arc", "A", "Sketcher_CreateArc", "sketch", nx_id="UG_SKETCH_ARC"),
    Entry("Circle", "O", "Sketcher_CreateCircle", "sketch", nx_id="UG_SKETCH_CIRCLE"),
    Entry("Polygon", "P", ["Sketcher_CreateRegularPolygon", "Sketcher_CreateHexagon"], "sketch"),
    Entry("Studio Spline", "S", ["Sketcher_CreateBSplineByInterpolation", "Sketcher_CreateBSpline"], "sketch",
          note="Type Through Points (the spline passes through the points); By Poles is 'From control points' "
               "in the tool's drop-down; MB2 ends it"),
    Entry("Quick Trim", "T", "Sketcher_Trimming", "sketch"),
    Entry("Quick Extend", "E", "Sketcher_Extend", "sketch"),
    Entry("Fillet", "F", "Sketcher_CreateFillet", "sketch"),
    Entry("Rapid Dimension", "D", ["NXStyle_RapidDimension", "Sketcher_Dimension"], "sketch"),
    Entry("Geometric Constraints", "C", ["NXStyle_GeometricConstraints", "Sketcher_ConstrainCoincidentUnified"],
          "sketch", note="NX's gallery as a menu; each choice runs FreeCAD's tool on the selection"),
    Entry("Finish Sketch", "Ctrl+Q", "Sketcher_LeaveSketch", "sketch", nx_id="UG_DIRECT_SKETCH_FINISH"),
    # ---- Selection, show and hide
    Entry("Hide", "Ctrl+B", ["NXStyle_Hide", "Std_HideSelection"],
          note="in a sketch: the selected dimensions and constraints (FreeCAD's virtual space)"),
    Entry("Show and Hide Panel", "Ctrl+W", "NXStyle_ShowHide"),
    Entry("Immediate Hide", "Ctrl+Shift+I", "NXStyle_ImmediateHide", note="pick objects to hide them; Esc to finish"),
    Entry("Show Panel", "Ctrl+Shift+K", ["NXStyle_Show", "Std_ShowSelection"],
          note="shows the objects selected in the Part Navigator (in a sketch, the dimensions selected in the "
               "constraint list); with nothing selected, a list of the hidden objects to pick from"),
    Entry("Show All", "Ctrl+Shift+U", ["NXStyle_ShowAll", "Std_ShowObjects"],
          note="in a sketch, the hidden dimensions and constraints too"),
    Entry("Invert Show/Hidden", "Ctrl+Shift+B", "NXStyle_InvertVisibility"),
    Entry("Edit Display", "Ctrl+J", ["Std_SetAppearance", "Std_DlgDisplayProperties"]),
    Entry("Object Information", "Ctrl+I", "NXStyle_ObjectInfo"),
    # ---- Applications
    Entry("Modeling", "Ctrl+M", "NXStyle_App_modeling"),
    Entry("Sheet Metal", "Ctrl+Shift+M", "NXStyle_App_sheet_metal",
          message="Sheet Metal uses FreeCAD's SheetMetal add-on, which NXStyle bundles: start FreeCAD with "
                  "launch_nx.py after 'git submodule update --init' (and without --no-sheetmetal or "
                  "\"sheet_metal\": \"none\" in nxstyle.json), or install the add-on in this NX profile with "
                  "Tools > Add-on Manager."),
    Entry("Drafting", "Ctrl+Shift+D", "NXStyle_App_drafting"),
    Entry("Layout", "Ctrl+Shift+Y", "NXStyle_App_draft", note="FreeCAD's Draft 2D workbench"),
    Entry("Shape Studio", "Ctrl+Alt+S", "NXStyle_App_shape_studio", note="FreeCAD's Surface workbench"),
    # ---- Other
    Entry("Customize", "Ctrl+1", "NXStyle_Customize",
          note="Quick Access, ribbon, keyboard, roles and theme; FreeCAD's own Customize stays on Tools"),
    Entry("User Interface Preferences", "Ctrl+2", "Std_DlgPreferences"),
    Entry("Layer Settings", "Ctrl+L", ["NXStyle_LayerSettings", "Draft_LayerManager"],
          note="NX 1-256 layer settings and categories (Solids, Sketches, Datums, PMI)"),
    Entry("Expressions", "Ctrl+E", "NXStyle_Expressions", note="the Expressions dialog over the spreadsheet named Expressions"),
    Entry("Repeat Command", "F4", "NXStyle_RepeatCommand",
          note="runs the last modelling command again; Touch Mode (larger icons) has no key"),
    # ---- Keyboard access (NXStyle extensions, not claimed NX defaults). Keys no FreeCAD command holds: F10 is
    # Std_MacroStepOver and Ctrl+Space BIM's Arch_ToggleSubs, so the Finder is Alt+Q (Office's command search)
    # and the ribbon Alt+0, beside the other areas' Alt+1 to Alt+5. The smoke lists what any of these displaces.
    Entry("Command Finder", "Alt+Q", "NXStyle_CommandFinder", "global", note="NXStyle keyboard access extension"),
    Entry("Focus Ribbon", "Alt+0", "NXStyle_FocusRibbon", "global", note="NXStyle keyboard access extension"),
    Entry("Focus Part Navigator", "Alt+1", "NXStyle_FocusNavigator", "global", note="NXStyle keyboard access extension"),
    Entry("Focus Task Panel", "Alt+2", "NXStyle_FocusTasks", "global", note="NXStyle keyboard access extension"),
    Entry("Focus Graphics View", "Alt+3", "NXStyle_FocusView", "global", note="NXStyle keyboard access extension"),
    Entry("Focus Resource Bar", "Alt+4", "NXStyle_FocusResourceBar", "global", note="NXStyle keyboard access extension"),
    Entry("Focus Selection Bar", "Alt+5", "NXStyle_FocusSelectionBar", "global", note="NXStyle keyboard access extension"),
    Entry("Select Geometry by Name", "Ctrl+Shift+Space", "NXStyle_SelectGeometry", "global",
          note="NXStyle keyboard access extension: objects, faces, edges and vertices"),
    Entry("Keyboard Access Help", "Ctrl+Alt+K", "NXStyle_KeyboardHelp", "global", note="NXStyle keyboard access extension"),
    Entry("Keyboard Pointer", "F12", "NXStyle_KeyboardPointer", "global",
          note="NXStyle keyboard access extension: arrows move, Enter clicks; Ctrl+Enter starts/ends dragging"),
]

# Keys FreeCAD's own commands get instead, so nothing important is lost
RELOCATE = {
    "Std_Quit": "",                  # Ctrl+Q finishes a sketch; Alt+F4 still quits
    "Std_CloseActiveWindow": "Ctrl+F4",
    "Std_Refresh": "Ctrl+R",         # F5 redraws the view (NX Refresh); Ctrl+R stays recompute
}


def norm(seq):
    return QtGui.QKeySequence(seq).toString()


def first_chord(seq):
    return norm(seq).split(",")[0].strip()


def _known():
    return set(Gui.listCommands())


def resolve(entry, known):
    for name in ([entry.cmd] if isinstance(entry.cmd, str) else (entry.cmd or [])):
        if name in known:
            return name
    return ""


def enable_if_active(name, act=None):
    """Give a command's action the state its command reports now. FreeCAD sets it on a timer after a selection
    change (Gui.updateCommands() only schedules that), so right after a pick the action of a command that needs a
    selection is still disabled: Qt drops its key, and trigger() does nothing. True when it was enabled here."""
    try:
        cmd = Gui.Command.get(name)
        acts = [act] if act is not None else list(cmd.getAction() or [])
        if not acts or all(a.isEnabled() for a in acts) or not cmd.isActive():
            return False
        for a in acts:
            a.setEnabled(True)
        return True
    except Exception:
        return False


def event_key(ev):
    """The key of a QKeyEvent as norm() writes it ('Ctrl+Shift+K')."""
    mods = ev.modifiers() & (Qt.ShiftModifier | Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
    try:
        seq = QtGui.QKeySequence(QtCore.QKeyCombination(mods, Qt.Key(ev.key())))
    except (AttributeError, TypeError):              # Qt 5: an int
        seq = QtGui.QKeySequence(int(mods) | int(ev.key()))
    return seq.toString()


class KeyGate(QtCore.QObject):
    """Qt sends ShortcutOverride to the focus widget before it looks a key up in its shortcut map: there, the
    action of an NX key's command gets the state its command reports now (enable_if_active). Without it, a key
    pressed right after a pick in the Part Navigator did nothing (tutorial AX: Ctrl+B, Ctrl+Shift+K).

    Only the part-level keys ("doc" context) and the keyboard access keys ("global"): in a sketch FreeCAD greys a
    creation tool while it hands over from the last one, and isActive() does not say so. Enabling Profile (Z) there right after the last Profile ended
    started it half-way (smoke: "Profile left open", measured 2026-10-28)."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.last = None             # (key, command) the gate last enabled, for tests

    def eventFilter(self, obj, ev):
        if ev.type() == QtCore.QEvent.ShortcutOverride:
            try:
                key = event_key(ev)
                name = self.owner.commands.get(key)
                if name and enable_if_active(name, self.owner.targets.get(key)):
                    self.last = (key, name)
            except Exception:
                pass
        return False


def _cmd_actions():
    """id(QAction) -> command name, for actions that belong to a FreeCAD command."""
    out = {}
    for n in Gui.listCommands():
        try:
            for a in Gui.Command.get(n).getAction() or []:
                out[id(a)] = n
        except Exception:
            continue
    return out


class Shortcuts:
    """Applies TABLE; alias keys and fallbacks live on extra QActions in the main window."""

    def __init__(self, shell, overrides=None, previous=None):
        self.previous = dict(previous or {})     # {key: command} the instance before this one set
        self.shell = shell
        self.overrides = dict(overrides or {})
        self.mw = Gui.getMainWindow()
        self.aliases = {}       # key -> QAction
        self.targets = {}       # key -> QAction that should fire
        self.commands = {}      # key -> command whose own action is the target (not an alias)
        self.rows = []          # report rows
        # the user's rebinding (Customise > Keyboard) replaces the NX default key;
        # an empty override unbinds the entry
        self.entries = [replace(e, keys=self.overrides[e.nx]) if e.nx in self.overrides else e
                        for e in TABLE]
        self.displaced = {}     # key -> {(FreeCAD command or action, its sequence)} that held it before us
        self.gate = KeyGate(self)
        self.watched = {}
        self.guarding = False

    # ---------------------------------------------------------------- apply
    def apply(self):
        known = _known()
        ours = set()
        relocated = []          # (key, command, QAction)
        for name, seq in RELOCATE.items():
            if name not in known:
                continue
            cmd = Gui.Command.get(name)
            cmd.setShortcut(seq)
            acts = cmd.getAction() or []
            if seq:
                key = norm(seq)
                for act in acts:
                    act.setShortcut(QtGui.QKeySequence(key))
                    act.setShortcutContext(Qt.WindowShortcut)
                    ours.add(id(act))
                if acts:
                    self.targets[key] = acts[0]
                    self.commands[key] = name
                    relocated.append((key, name, acts[0]))
            else:
                for act in acts:
                    act.setShortcut(QtGui.QKeySequence())
        primaries = {}
        wanted = []             # (key, entry, command or "")
        for e in self.entries:
            e.resolved = resolve(e, known)
            if e.keys:
                wanted.append((norm(e.keys), e))
        self._forget_unbound(known)
        for key, e in wanted:
            act = self._target_action(key, e, primaries)
            if act is not None:
                ours.add(id(act))
                self.targets[key] = act
        self._free_keys([k for k, _ in wanted] + [k for k, _, _ in relocated], ours)
        # assign after freeing, so freeing cannot remove our own keys
        for key, name, act in relocated:
            Gui.Command.get(name).setShortcut(key)
            if norm(act.shortcut().toString()) != key:
                act.setShortcut(QtGui.QKeySequence(key))
        for key, e in wanted:
            act = self.targets.get(key)
            if act is None:
                continue
            if act in self.aliases.values():
                act.setShortcut(QtGui.QKeySequence(key))
            else:
                if e.context in ("doc", "global"):
                    self.commands[key] = e.resolved
                cmd = Gui.Command.get(e.resolved)
                cmd.setShortcut(key)
                if norm(act.shortcut().toString()) != key:
                    act.setShortcut(QtGui.QKeySequence(key))
        self.attach_to_window()
        QtWidgets.QApplication.instance().installEventFilter(self.gate)
        self.rows = [self._row(k, e) for k, e in wanted]
        return self.rows

    def _forget_unbound(self, known):
        """FreeCAD stores a key set on a command and gives it back at the next start, so an unbound entry's
        key is taken out of its preferences: only a key NX-Style set, never one set in FreeCAD itself."""
        unbound = [e for e in TABLE if self.overrides.get(e.nx) == ""]
        if not unbound:
            return
        stored = App.ParamGet("User parameter:BaseApp/Preferences/Shortcut")
        for default in unbound:
            name = resolve(default, known)
            if not name or name not in known:
                continue
            ours = {norm(default.keys)} if default.keys else set()
            ours |= {key for key, command in self.previous.items() if command == name}
            if norm(stored.GetString(name, "")) in ours:
                Gui.Command.get(name).resetShortcut()

    def shortcuts_for(self, command):
        """Live keys, including aliases and relocated FreeCAD keys; never infer from defaults."""
        found = []
        for entry in self.entries:
            if entry.resolved != command:
                continue
            act = self.targets.get(norm(entry.keys))
            if act is None:
                continue
            try:
                found.extend(s.toString() for s in act.shortcuts() if not s.isEmpty())
            except RuntimeError:
                continue
        if RELOCATE.get(command):
            act = self.targets.get(norm(RELOCATE[command]))
            if act is not None:
                try:
                    found.extend(s.toString() for s in act.shortcuts() if not s.isEmpty())
                except RuntimeError:
                    pass
        return list(dict.fromkeys(found))

    def attach_to_window(self):
        """Qt only fires a window shortcut if its action sits on a *visible* widget.
        NXStyle hides FreeCAD's menu bar and toolbars, so every action with a key
        is also added to the main window itself (which shows nothing)."""
        attached = set(id(a) for a in self.mw.actions())
        for act in self.mw.findChildren(QAction):
            if id(act) not in self.watched:
                callback = lambda a=act: self.guard_action(a)
                act.changed.connect(callback)
                self.watched[id(act)] = (act, callback)
            if id(act) in attached:
                continue
            if any(not s.isEmpty() for s in act.shortcuts()):
                self.mw.addAction(act)

    def guard_action(self, action):
        """Native command groups can copy a child's shortcut after activation.

        Keep reserved keys unique when that happens, without changing the
        group's remembered command or registering another shortcut.
        """
        if self.guarding or any(action is own for own in self.targets.values()):
            return
        try:
            before = action.shortcuts()
            after = [seq for seq in before if not any(norm(seq.toString()) == key or
                     norm(seq.toString()).startswith(key + ",") for key in self.targets)]
            if before != after:
                self.guarding = True
                action.setShortcuts(after)
        except RuntimeError:
            pass
        finally:
            self.guarding = False

    def disconnect_guards(self):
        for action, callback in self.watched.values():
            try:
                action.changed.disconnect(callback)
            except (RuntimeError, TypeError):
                pass
        self.watched.clear()

    def _target_action(self, key, e, primaries):
        cmd_act = None
        if e.resolved:
            acts = Gui.Command.get(e.resolved).getAction() or []
            cmd_act = acts[0] if acts else None
        needs_alias = (e.alias or e.workbench or e.message and not e.resolved
                       or cmd_act is None or e.resolved in primaries)
        if not needs_alias:
            primaries[e.resolved] = key
            return cmd_act
        act = self.aliases.get(key)
        if act is None:
            act = QAction(e.nx, self.mw)
            act.setObjectName(f"NXShortcut_{e.nx.replace(' ', '')}")
            act.setShortcutContext(Qt.WindowShortcut)
            act.triggered.connect(lambda _=False, entry=e: self._run_alias(entry))
            self.mw.addAction(act)
            self.aliases[key] = act
        return act

    def _run_alias(self, e):
        from . import commands
        from .ribbon import trigger
        if e.workbench and not e.resolved:
            self.shell.preload([e.workbench])
            e.resolved = resolve(e, _known())
        if e.resolved:
            commands.remember(e.resolved)
            if e.context == "doc":                # else trigger() on the still disabled action does nothing
                enable_if_active(e.resolved)
            trigger(e.resolved)
        elif e.message:
            QtWidgets.QMessageBox.information(self.mw, e.nx, e.message)

    def _free_keys(self, keys, ours):
        """Take each key away from every other action, including chords that start with it."""
        singles = set(keys)
        by_cmd = _cmd_actions()
        cleared = set()
        for act in self.mw.findChildren(QAction):
            if id(act) in ours:
                continue
            seqs = [s.toString() for s in act.shortcuts()] or [act.shortcut().toString()]
            hits = []
            for s in seqs:
                if not s:
                    continue
                if norm(s) in singles or first_chord(s) in singles:
                    hits.append(s)
            if not hits:
                continue
            name = by_cmd.get(id(act))
            for s in hits:                        # what the key did in FreeCAD before (smoke, docs)
                key = norm(s) if norm(s) in singles else first_chord(s)
                self.displaced.setdefault(key, set()).add((name or act.objectName() or act.text(), s))
            if name and name not in cleared:
                try:
                    Gui.Command.get(name).setShortcut("")
                except Exception:
                    pass
                cleared.add(name)
            act.setShortcut(QtGui.QKeySequence())
        self.cleared = sorted(cleared)

    def reapply(self):
        """After a workbench loads new commands, take our keys back from them."""
        if not self.targets:
            return
        self._free_keys(list(self.targets), {id(a) for a in self.targets.values()})
        for key, act in self.targets.items():
            if norm(act.shortcut().toString()) != key:
                act.setShortcut(QtGui.QKeySequence(key))
        self.attach_to_window()

    def _row(self, key, e):
        act = self.targets.get(key)
        how = "alias" if act in self.aliases.values() else "command"
        status = "mapped" if (e.resolved or e.message or e.workbench) else "missing"
        return {"nx": e.nx, "keys": key, "freecad": e.resolved or (e.cmd if e.workbench else ""),
                "context": e.context, "via": how, "status": status, "note": e.note or e.message}


_instance = None


def apply(shell, overrides=None):
    global _instance
    previous = _instance.commands if _instance is not None else {}
    if _instance is not None:
        QtWidgets.QApplication.instance().removeEventFilter(_instance.gate)
        _instance.disconnect_guards()
        # a rebinding must not leave the old key live on an alias or command action
        for act in list(_instance.aliases.values()) + list(_instance.targets.values()):
            try:
                act.setShortcut(QtGui.QKeySequence())
            except RuntimeError:
                pass
    _instance = Shortcuts(shell, overrides, previous)
    return _instance.apply()


def instance():
    return _instance


def report(rows):
    bad = [r for r in rows if r["status"] == "missing"]
    for r in bad:
        App.Console.PrintWarning(f"NXStyle: no FreeCAD command for {r['nx']} ({r['keys']})\n")
    return bad
