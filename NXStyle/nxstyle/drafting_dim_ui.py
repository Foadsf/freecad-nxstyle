# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Drafting dimensioning dialogs and commands (tranche 7).

The Block UI surface over drafting_dim_core (decisions) and drafting_host
(TechDraw writes): the dimension dialog (method, tolerance, decimals,
prefix/suffix, driving/reference/basic presentation), ordinate/chain/
baseline sets, the parts list with balloons, auxiliary and revolved
views, Drafting Preferences (customer defaults), and hole/thread
callouts. Picks come from the current selection in a drawing view, as in
NX: select the vertices/edges first (an arc or circle pick snaps to its
centre for point methods), then the command; editing selects the
dimension. Every command is one undo step.

What the host cannot do is named in the dialogs (core.NOT_OFFERED), never
a dead control: Feature Parameters are blocked (TechDraw dimensions are
reference-only), stacked limit display and per-dimension decimal
rendering are host limits.

Original layout and wording only; no Siemens assets.
"""

from . import drafting_dim_core as core, theme
from .block_ui import BlockSection
from .qt import Qt, QtWidgets

HISTORY = []                 # one dict per command outcome (self-test/replay)
_observer = {"balloon": None}


# ------------------------------------------------------------------ dialog base
class _Scroll(QtWidgets.QScrollArea):
    """A frameless scroll area that asks for its whole content and can be made smaller than it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)

    def sizeHint(self):
        return self.widget().sizeHint() if self.widget() is not None else super().sizeHint()


class _Dialog(QtWidgets.QDialog):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName("nx" + "".join(c for c in title if c.isalnum()))
        self._outer = QtWidgets.QVBoxLayout(self)
        body = QtWidgets.QWidget()
        self._lay = QtWidgets.QVBoxLayout(body)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._scroll = _Scroll(self)
        self._scroll.setWidget(body)
        self._outer.addWidget(self._scroll, 1)          # sections scroll; problems and buttons stay
        self.problem = QtWidgets.QLabel(self)
        self.problem.setObjectName("nxDraftingProblem")
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet("color: #B00020;")
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.setMinimumWidth(360)

    def showEvent(self, event):
        super().showEvent(event)
        screen = self.screen()
        if screen is not None:                           # never taller than the screen has room for
            room = screen.availableGeometry().height() - 60
            self.resize(self.width(), min(self.sizeHint().height(), room))

    def add_section(self, title, collapsed=False):
        section = BlockSection(title, self, collapsed=collapsed)
        self._lay.addWidget(section)
        return section

    def finish(self, note=""):
        if note:
            label = QtWidgets.QLabel(note, self)
            label.setObjectName("nxNotOffered")
            label.setWordWrap(True)
            label.setStyleSheet(f"color: {theme.TOKENS['muted']};")
            self._lay.addWidget(label)
        self._outer.addWidget(self.problem)
        self._outer.addWidget(self.buttons)

    def set_problems(self, problems):
        self.problem.setText("\n".join(problems))
        ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        if ok is not None:
            ok.setEnabled(not problems)


def _combo(name, options, value=None):
    combo = QtWidgets.QComboBox()
    combo.setObjectName(name)
    for key, label in options:
        combo.addItem(label, key)
    if value is not None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)
    return combo


def _spin(name, value, lo=-1000.0, hi=1000.0, decimals=3, suffix=" mm"):
    spin = QtWidgets.QDoubleSpinBox()
    spin.setObjectName(name)
    spin.setRange(lo, hi)
    spin.setDecimals(decimals)
    spin.setSuffix(suffix)
    spin.setValue(float(value))
    return spin


def _hint(text):
    label = QtWidgets.QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet(f"color: {theme.TOKENS['muted']};")
    return label


# ------------------------------------------------------------------ dimension dialog
class DimensionDialog(_Dialog):
    """NX's dimension dialog: method, tolerance, text, presentation."""

    def __init__(self, params=None, picks_text="", editing=False, parent=None):
        super().__init__("Dimension" if not editing else "Edit Dimension", parent)
        p = core.merged(params)
        section = self.add_section("Dimension")
        self.method = _combo("nxDimMethod", [(k, label) for k, label, _t in core.METHODS],
                             p["method"])
        self.method.setEnabled(not editing)
        section.add_row("Method", self.method)
        self.picks = QtWidgets.QLabel(picks_text or "Select vertices or edges in the view first")
        self.picks.setObjectName("nxDimPicks")
        self.picks.setWordWrap(True)
        section.add_row("Picks", self.picks)
        section.add_widget(_hint(
            "An arc or circle pick snaps to its centre for point methods; "
            "Radial/Diameter take the arc itself."))
        section = self.add_section("Tolerance")
        self.tolerance_type = _combo("nxDimToleranceType", core.TOLERANCE_TYPES,
                                     p["tolerance_type"])
        section.add_row("Type", self.tolerance_type)
        self.upper = _spin("nxDimUpper", p["upper"])
        self.lower = _spin("nxDimLower", p["lower"])
        section.add_row("Upper Deviation", self.upper)
        section.add_row("Lower Deviation", self.lower)
        self.tolerance_preview = QtWidgets.QLabel("")
        self.tolerance_preview.setObjectName("nxDimTolerancePreview")
        section.add_row("Tolerance", self.tolerance_preview)
        section = self.add_section("Text")
        self.decimals = QtWidgets.QSpinBox()
        self.decimals.setObjectName("nxDimDecimals")
        self.decimals.setRange(0, 6)
        self.decimals.setValue(int(p["decimals"]))
        section.add_row("Decimals", self.decimals)
        self.prefix = QtWidgets.QLineEdit(p["prefix"])
        self.prefix.setObjectName("nxDimPrefix")
        section.add_row("Prefix", self.prefix)
        self.suffix = QtWidgets.QLineEdit(p["suffix"])
        self.suffix.setObjectName("nxDimSuffix")
        section.add_row("Suffix", self.suffix)
        self.show_units = QtWidgets.QCheckBox("Show Units")
        self.show_units.setObjectName("nxDimShowUnits")
        self.show_units.setChecked(bool(p["show_units"]))
        section.add_widget(self.show_units)
        section = self.add_section("Presentation")
        self.presentation = _combo("nxDimPresentation", core.PRESENTATIONS, p["presentation"])
        section.add_row("Dimension", self.presentation)
        section.add_widget(_hint(
            "Reference is parenthesised; Basic draws the theoretical-exact box. "
            "Driving is the plain presentation — a drawing dimension cannot drive "
            "the model here (Feature Parameters are not offered)."))
        self.finish("Not offered: Feature Parameters (TechDraw dimensions are "
                    "reference-only); stacked limit display; per-dimension decimal "
                    "rendering (host Units preference); arc length / thickness.")
        for widget in (self.method, self.tolerance_type, self.presentation):
            widget.currentIndexChanged.connect(self._sync)
        for widget in (self.upper, self.lower, self.decimals):
            widget.valueChanged.connect(self._sync)
        for widget in (self.prefix, self.suffix):
            widget.textChanged.connect(self._sync)
        self._sync()

    def values(self):
        return {"method": self.method.currentData(),
                "tolerance_type": self.tolerance_type.currentData(),
                "upper": self.upper.value(), "lower": self.lower.value(),
                "decimals": self.decimals.value(),
                "prefix": self.prefix.text(), "suffix": self.suffix.text(),
                "presentation": self.presentation.currentData(),
                "show_units": self.show_units.isChecked()}

    def problems(self):
        return core.validate(self.values())

    def _sync(self):
        kind = self.tolerance_type.currentData()
        self.upper.setEnabled(kind != "none")
        self.lower.setEnabled(kind in ("bilateral", "limit"))
        self.tolerance_preview.setText(core.tolerance_text(self.values()) or "—")
        self.set_problems(self.problems())


class DimensionSetDialog(_Dialog):
    """NX Ordinate / Baseline / Chain: a set from a datum origin."""

    def __init__(self, kind="ordinate", points_text="", params=None, parent=None):
        super().__init__(f"{kind.capitalize()} Dimension", parent)
        p = core.merged(params)
        section = self.add_section("Dimension Set")
        self.kind = _combo("nxSetKind", core.SET_KINDS, kind)
        section.add_row("Type", self.kind)
        self.axis = _combo("nxSetAxis", core.SET_AXES, "horizontal")
        section.add_row("Direction", self.axis)
        self.points = QtWidgets.QLabel(points_text or
                                       "Select the datum origin, then the points, in the view")
        self.points.setObjectName("nxSetPoints")
        self.points.setWordWrap(True)
        section.add_row("Points", self.points)
        section.add_widget(_hint(
            "The first pick is the datum origin. Arc and circle picks snap to "
            "their centres. Members stay associative; delete or edit a member "
            "without dissolving the set."))
        section = self.add_section("Text")
        self.decimals = QtWidgets.QSpinBox()
        self.decimals.setObjectName("nxSetDecimals")
        self.decimals.setRange(0, 6)
        self.decimals.setValue(int(p["decimals"]))
        section.add_row("Decimals", self.decimals)
        self.finish("Not offered: ordinate text without a dimension line (the host "
                    "dimension still draws its line and arrows).")
        self.set_problems([])

    def values(self):
        return {"kind": self.kind.currentData(), "axis": self.axis.currentData(),
                "decimals": self.decimals.value()}


class PartsListDialog(_Dialog):
    """NX Parts List: rows from the assembly, renumber by reordering."""

    def __init__(self, rows=None, parent=None):
        super().__init__("Parts List", parent)
        self.rows = [dict(r) for r in (rows or [])]
        section = self.add_section("Parts List")
        self.table = QtWidgets.QTableWidget(0, len(core.PARTS_LIST_COLUMNS))
        self.table.setObjectName("nxPartsListTable")
        self.table.setHorizontalHeaderLabels(core.PARTS_LIST_COLUMNS)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(160)
        section.add_widget(self.table)
        row = QtWidgets.QHBoxLayout()
        self.up = QtWidgets.QPushButton("Move Up")
        self.up.setObjectName("nxPartsListUp")
        self.up.clicked.connect(lambda: self._move(-1))
        self.down = QtWidgets.QPushButton("Move Down")
        self.down.setObjectName("nxPartsListDown")
        self.down.clicked.connect(lambda: self._move(1))
        row.addWidget(self.up)
        row.addWidget(self.down)
        row.addStretch(1)
        holder = QtWidgets.QWidget()
        holder.setLayout(row)
        section.add_widget(holder)
        section.add_widget(_hint(
            "Quantity counts every occurrence of the same part. Reordering "
            "renumbers the items and their balloons together; clicking a "
            "balloon highlights its component and row."))
        self.finish()
        self._fill()
        self.set_problems([] if self.rows else
                          ["No assembly components: open an assembly, or select a view of one"])

    def _fill(self):
        table = core.parts_list_table(self.rows)
        self.table.setRowCount(len(table) - 1)
        for r, cells in enumerate(table[1:]):
            for c, value in enumerate(cells):
                item = QtWidgets.QTableWidgetItem(str(value))
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()

    def _move(self, delta):
        index = self.table.currentRow()
        other = index + delta
        if index < 0 or not 0 <= other < len(self.rows):
            return
        self.rows[index], self.rows[other] = self.rows[other], self.rows[index]
        self.rows = core.renumber(self.rows, [r["source"] for r in self.rows])
        self._fill()
        self.table.setCurrentCell(other, 0)

    def values(self):
        return {"rows": self.rows}


class DraftingPreferencesDialog(_Dialog):
    """NX Drafting Preferences / customer defaults."""

    def __init__(self, prefs=None, scope="profile", parent=None):
        super().__init__("Drafting Preferences", parent)
        p = core.normalize_prefs(prefs)
        section = self.add_section("Standard")
        self.standard = _combo("nxPrefStandard", core.STANDARDS, p["standard"])
        section.add_row("Drafting Standard", self.standard)
        self.projection = _combo("nxPrefProjection",
                                 [("First angle", "First Angle (ISO)"),
                                  ("Third angle", "Third Angle (ASME)")],
                                 p["projection"])
        section.add_row("Projection", self.projection)
        section.add_widget(_hint(
            "JIS and DIN have no separate host dimension style; they use the "
            "ISO style, named here rather than pretended."))
        section = self.add_section("Dimension Defaults")
        self.decimals = QtWidgets.QSpinBox()
        self.decimals.setObjectName("nxPrefDecimals")
        self.decimals.setRange(0, 6)
        self.decimals.setValue(p["decimals"])
        section.add_row("Decimals", self.decimals)
        self.tolerance_type = _combo("nxPrefToleranceType", core.TOLERANCE_TYPES,
                                     p["tolerance_type"])
        section.add_row("Tolerance Type", self.tolerance_type)
        self.text_height = _spin("nxPrefTextHeight", p["text_height"], 0.5, 50.0)
        section.add_row("Text Height", self.text_height)
        self.arrow_style = _combo("nxPrefArrowStyle",
                                  [(k, label) for k, label, _h in core.ARROW_STYLES],
                                  p["arrow_style"])
        section.add_row("Arrow Style", self.arrow_style)
        self.arrow_size = _spin("nxPrefArrowSize", p["arrow_size"], 0.5, 50.0)
        section.add_row("Arrow Size", self.arrow_size)
        section = self.add_section("Apply To")
        self.scope_profile = QtWidgets.QRadioButton("Customer Defaults (this profile)")
        self.scope_profile.setObjectName("nxPrefScopeProfile")
        self.scope_sheet = QtWidgets.QRadioButton("This Sheet Only (override)")
        self.scope_sheet.setObjectName("nxPrefScopeSheet")
        (self.scope_sheet if scope == "sheet" else self.scope_profile).setChecked(True)
        section.add_widget(self.scope_profile)
        section.add_widget(self.scope_sheet)
        section.add_widget(_hint(
            "Defaults apply to new dimensions, balloons and callouts; a sheet "
            "override wins over the profile for that sheet."))
        self.finish()
        self.standard.currentIndexChanged.connect(self._standard_changed)
        self.set_problems([])

    def _standard_changed(self):
        prefs = core.prefs_for_standard(self.standard.currentData())
        index = self.projection.findData(prefs["projection"])
        if index >= 0:
            self.projection.setCurrentIndex(index)

    def values(self):
        return {"standard": self.standard.currentData(),
                "projection": self.projection.currentData(),
                "decimals": self.decimals.value(),
                "tolerance_type": self.tolerance_type.currentData(),
                "text_height": self.text_height.value(),
                "arrow_style": self.arrow_style.currentData(),
                "arrow_size": self.arrow_size.value(),
                "scope": "sheet" if self.scope_sheet.isChecked() else "profile"}


class ViewDialog(_Dialog):
    """Auxiliary / Revolved Section confirmation with its named limits."""

    def __init__(self, kind, edge_text="", parent=None):
        title = "Auxiliary View" if kind == "auxiliary" else "Revolved Section View"
        super().__init__(title, parent)
        section = self.add_section(title)
        label = QtWidgets.QLabel(edge_text or "Select an edge in the parent view first")
        label.setObjectName("nxViewEdge")
        label.setWordWrap(True)
        section.add_row("Edge" if kind == "auxiliary" else "Axis", label)
        if kind == "auxiliary":
            section.add_widget(_hint(
                "The view looks normal to the selected edge: the edge at true "
                "length, its face in true shape, at the parent scale. It stays "
                "where placed when the parent is dragged."))
            self.finish()
        else:
            section.add_widget(_hint(
                "The section plane contains the axis; features on it appear "
                "revolved into the section plane."))
            self.finish("Not offered: true revolved geometry for features off the "
                        "section plane (the host cut is planar; such a feature is "
                        "cut where the plane meets it).")
        self.set_problems([] if edge_text else ["Select an edge in a drawing view first"])


class HoleCalloutDialog(_Dialog):
    """NX Hole Callout: diameter/depth/thread from a Hole feature."""

    def __init__(self, holes=None, parent=None):
        super().__init__("Hole Callout", parent)
        self.holes = list(holes or [])       # [(name, label, [lines])]
        section = self.add_section("Hole")
        self.hole = _combo("nxCalloutHole",
                           [(name, label) for name, label, _l in self.holes])
        section.add_row("Hole Feature", self.hole)
        self.count = QtWidgets.QSpinBox()
        self.count.setObjectName("nxCalloutCount")
        self.count.setRange(1, 999)
        self.count.setValue(1)
        section.add_row("Count", self.count)
        self.preview = QtWidgets.QLabel("")
        self.preview.setObjectName("nxCalloutPreview")
        self.preview.setWordWrap(True)
        section.add_row("Callout", self.preview)
        section.add_widget(_hint(
            "Select a view edge first for the leader's terminating point. The "
            "live diameter rides in the note caption (the host note text takes "
            "no expression); Update Callouts regenerates the text."))
        self.finish()
        self.hole.currentIndexChanged.connect(self._sync)
        self.count.valueChanged.connect(self._sync)
        self._sync()

    def _sync(self):
        name = self.hole.currentData()
        lines = next((l for n, _label, l in self.holes if n == name), [])
        if lines and self.count.value() > 1:
            lines = [f"{self.count.value()}X " + lines[0]] + lines[1:]
        self.preview.setText("\n".join(lines) or "—")
        self.set_problems([] if self.holes else
                          ["No Hole feature in this document: make one with Hole first"])

    def values(self):
        return {"hole": self.hole.currentData(), "count": self.count.value()}


# ------------------------------------------------------------------ host glue
def _host():
    import FreeCAD as App
    import FreeCADGui as Gui
    from . import config, drafting_host as host
    return App, Gui, config, host


def _warn(text):
    from .commands import show_information
    show_information(text)


def _selection():
    """(page, view, [subs], dimension-or-None) from the current selection."""
    App, Gui, _config, host = _host()
    from . import gdt_ui
    view, subs, dim = None, [], None
    for sel in Gui.Selection.getSelectionEx():
        obj = sel.Object
        if obj.isDerivedFrom("TechDraw::DrawViewDimension"):
            dim = obj
        elif obj.isDerivedFrom("TechDraw::DrawViewPart") or \
                obj.isDerivedFrom("TechDraw::DrawViewSection"):
            if view is None or obj is view:
                view = obj
                subs.extend(sel.SubElementNames or [])
    page = host.owning_page(dim or view) if (dim or view) else gdt_ui.active_page()
    if view is None and page is not None:
        from .drafting_ui import parent_view
        view = parent_view()
    return page, view, subs, dim


def _prefs(page):
    _App, _Gui, config, host = _host()
    profile = config.get().get("drafting") or {}
    return core.effective_prefs(profile, host.sheet_prefs(page) if page else None)


def _transact(doc, name, work):
    doc.openTransaction(name)
    try:
        result = work()
    except Exception:
        doc.abortTransaction()
        doc.recompute()
        raise
    doc.commitTransaction()
    doc.recompute()
    return result


def _run_dialog(dialog):
    from .qt import exec_dialog
    return exec_dialog(dialog) == QtWidgets.QDialog.Accepted


class _Command:
    MENU = ""
    TIP = ""
    ICON = "dimension.svg"

    def GetResources(self):
        from . import config
        return {"MenuText": self.MENU, "ToolTip": self.TIP,
                "Pixmap": config.resource("icons", self.ICON)}

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None


class DimensionCommand(_Command):
    """Rapid Dimension and the per-method dimension commands."""

    def __init__(self, method=None):
        self.method = method
        self.MENU = "Rapid Dimension" if method is None else core.METHOD_LABELS[method]
        self.TIP = ("NX Drafting dimension dialog: select vertices/edges in a view "
                    "(arc picks snap to centres), then method, tolerance, decimals, "
                    "prefix/suffix and presentation; select a dimension to edit it")

    def Activated(self):
        App, Gui, _config, host = _host()
        page, view, subs, dim = _selection()
        if page is None:
            _warn("There is no drawing sheet. Make a sheet first (New Sheet).")
            return
        prefs = _prefs(page)
        if dim is not None and self.method is None:
            dialog = DimensionDialog(host.params_from_dimension(dim),
                                     picks_text=f"Editing {dim.Label}", editing=True)
            if _run_dialog(dialog):
                _transact(page.Document, "Edit Dimension",
                          lambda: host.edit_dimension(dim, dialog.values(), prefs))
                HISTORY.append({"command": "edit_dimension", "dimension": dim.Name,
                                "values": dialog.values()})
            return
        if view is None:
            _warn("Select a drawing view and the vertices or edges to dimension.")
            return
        # inferred from what was picked: one circle is a diameter, and only two snap to two centres
        method = self.method or core.infer_method(host.resolve_picks(view, subs, snap_centres=False)) \
            or core.infer_method(host.resolve_picks(view, subs, snap_centres=True)) or "linear"
        picks = host.resolve_picks(view, subs, snap_centres=method not in ("radial", "diameter"))
        params = {**core.dimension_defaults(prefs), "method": method}
        picks_text = ", ".join(f"{p['raw']} → {p['sub']}" if p["raw"] != p["sub"]
                               else p["sub"] for p in picks) or "Nothing selected"
        dialog = DimensionDialog(params, picks_text=picks_text)
        if not _run_dialog(dialog):
            return
        values = dialog.values()
        picks = host.resolve_picks(view, subs, snap_centres=values["method"] not in ("radial", "diameter"))
        try:
            made = _transact(page.Document, f"{core.METHOD_LABELS[values['method']]} Dimension",
                             lambda: host.create_dimension(page, view, values, picks, prefs))
        except ValueError as e:
            _warn(str(e))
            return
        HISTORY.append({"command": "dimension", "dimension": made.Name,
                        "method": values["method"], "value": host.dimension_value(made)})


class DimensionSetCommand(_Command):
    def __init__(self, kind):
        self.kind = kind
        self.MENU = f"{kind.capitalize()} Dimension"
        self.TIP = (f"NX {kind} dimension set: select the datum origin, then the "
                    "points (arc picks snap to centres); members stay associative")
        self.ICON = f"{kind}_dimension.svg"

    def Activated(self):
        App, Gui, _config, host = _host()
        page, view, subs, _dim = _selection()
        if page is None or view is None:
            _warn("Select the datum origin and the points in a drawing view first.")
            return
        prefs = _prefs(page)
        dialog = DimensionSetDialog(self.kind, points_text=", ".join(subs) or "Nothing selected",
                                    params=core.dimension_defaults(prefs))
        if not _run_dialog(dialog):
            return
        values = dialog.values()
        params = {**core.dimension_defaults(prefs), "decimals": values["decimals"]}
        try:
            set_id, dims = _transact(
                page.Document, f"{self.kind.capitalize()} Dimension",
                lambda: host.create_set(page, view, values["kind"], values["axis"],
                                        subs, params, prefs))
        except ValueError as e:
            _warn(str(e))
            return
        HISTORY.append({"command": "dimension_set", "set": set_id,
                        "values": [host.dimension_value(d) for d in dims]})


class PartsListCommand(_Command):
    MENU = "Parts List"
    TIP = ("NX Parts List: table on the sheet from the assembly components "
           "(quantity, name, material), balloons numbered to match; reorder "
           "to renumber both together")
    ICON = "parts_list.svg"

    def Activated(self):
        App, Gui, _config, host = _host()
        from . import assembly_host
        page, view, _subs, _dim = _selection()
        if page is None:
            _warn("There is no drawing sheet. Make a sheet first (New Sheet).")
            return
        doc = page.Document
        asm = assembly_host.active_assembly(doc)
        if asm is None:
            _warn("No assembly in this document: a parts list lists assembly components.")
            return
        rows = core.parts_list_rows(host.component_dicts(doc, asm))
        old_table = host.parts_list_objects(page)[0]
        if old_table is not None:
            rows = core.keep_order(rows, host.untag(old_table, "parts_list"))
        dialog = PartsListDialog(rows)
        if not _run_dialog(dialog):
            return
        rows = dialog.values()["rows"]
        points = {}
        if view is not None:
            for comp in assembly_host.components(asm):
                point = host.component_balloon_point(view, comp)
                if point is not None:
                    points[comp.Name] = point
        prefs = _prefs(page)
        table_view, balloons = _transact(
            doc, "Parts List",
            lambda: host.create_parts_list(page, rows, view=view,
                                           balloon_points=points, prefs=prefs))
        install_balloon_observer()
        HISTORY.append({"command": "parts_list", "rows": rows,
                        "balloons": [b.Text for b in balloons]})


class AuxiliaryViewCommand(_Command):
    MENU = "Auxiliary View"
    TIP = "NX Auxiliary View: projected normal to the selected inclined edge"
    ICON = "auxiliary_view.svg"

    def Activated(self):
        _view_command("auxiliary")


class RevolvedViewCommand(_Command):
    MENU = "Revolved Section View"
    TIP = "NX Revolved Section: section plane through the selected axis"
    ICON = "revolved_view.svg"

    def Activated(self):
        _view_command("revolved")


def _view_command(kind):
    App, Gui, _config, host = _host()
    page, view, subs, _dim = _selection()
    edge = next((s for s in subs if s.startswith("Edge")), None)
    dialog = ViewDialog(kind, edge_text=f"{view.Label} {edge}" if view and edge else "")
    if not _run_dialog(dialog):
        return
    make = host.auxiliary_view if kind == "auxiliary" else host.revolved_view
    try:
        made = _transact(page.Document, dialog.windowTitle(), lambda: make(view, edge))
    except ValueError as e:
        _warn(str(e))
        return
    HISTORY.append({"command": kind, "view": made.Name,
                    "direction": tuple(made.Direction)})


class DraftingPreferencesCommand(_Command):
    MENU = "Drafting Preferences"
    TIP = ("NX Drafting Preferences / customer defaults: standard, projection, "
           "dimension defaults, text height, arrow style; profile or sheet")
    ICON = "drafting_preferences.svg"

    def Activated(self):
        App, Gui, config, host = _host()
        page, _view, _subs, _dim = _selection()
        # a sheet with an override opens on "This Sheet Only", or OK would
        # copy the sheet's values into the profile
        dialog = DraftingPreferencesDialog(
            _prefs(page),
            scope="sheet" if page is not None and host.sheet_prefs(page) else "profile")
        if not _run_dialog(dialog):
            return
        values = dialog.values()
        scope = values.pop("scope")
        if scope == "sheet":
            if page is None:
                _warn("There is no drawing sheet to override.")
                return
            _transact(page.Document, "Drafting Preferences",
                      lambda: host.set_sheet_prefs(page, values))
        else:
            _save_profile_prefs(config, values)
            host.set_new_sheet_projection(values)
        HISTORY.append({"command": "drafting_preferences", "scope": scope, "values": values})


def _save_profile_prefs(config, values):
    import json
    import os
    path = config.user_file()
    data = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    data["drafting"] = values
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    config.load()


class HoleCalloutCommand(_Command):
    MENU = "Hole Callout"
    TIP = ("NX Hole Callout: diameter, depth and thread spec from a Hole "
           "feature, with a leader to the selected view edge")
    ICON = "hole_callout.svg"

    def Activated(self):
        App, Gui, _config, host = _host()
        from . import hole_core
        from .drafting_ui import terminating_point
        page, view, _subs, _dim = _selection()
        if page is None:
            _warn("There is no drawing sheet. Make a sheet first (New Sheet).")
            return
        holes = [(h.Name, h.Label,
                  core.hole_callout_lines(hole_core.params_from_feature(h)))
                 for h in host.hole_features(page.Document)]
        dialog = HoleCalloutDialog(holes)
        if not _run_dialog(dialog):
            return
        values = dialog.values()
        hole = page.Document.getObject(values["hole"])
        _v, tip, _sub = terminating_point()
        prefs = _prefs(page)
        note, _leader = _transact(
            page.Document, "Hole Callout",
            lambda: host.hole_callout(page, view, hole, tip=tip,
                                      count=values["count"], prefs=prefs))
        HISTORY.append({"command": "hole_callout", "note": note.Name,
                        "text": list(note.Text)})


class UpdateCalloutsCommand(_Command):
    MENU = "Update Callouts"
    TIP = "Regenerate hole callout texts from their Hole features"
    ICON = "hole_callout.svg"

    def Activated(self):
        App, Gui, _config, host = _host()
        page, _view, _subs, _dim = _selection()
        if page is None:
            _warn("There is no drawing sheet.")
            return
        updated = _transact(page.Document, "Update Callouts",
                            lambda: host.refresh_hole_callouts(page))
        HISTORY.append({"command": "update_callouts",
                        "notes": [n.Name for n in updated]})


# ------------------------------------------------------------------ balloon highlight
class _BalloonObserver:
    """Clicking a balloon highlights its component (and its parts-list row
    is named in the status line); the balloon stays selected."""

    def addSelection(self, doc_name, obj_name, sub, point):
        try:
            self._highlight(doc_name, obj_name)
        except Exception:
            pass

    def removeSelection(self, *_args):
        pass

    def setSelection(self, *_args):
        pass

    def clearSelection(self, *_args):
        pass

    @staticmethod
    def _highlight(doc_name, obj_name):
        import FreeCAD as App
        import FreeCADGui as Gui
        from . import drafting_host as host
        doc = App.getDocument(doc_name)
        balloon = doc.getObject(obj_name) if doc is not None else None
        if balloon is None or not host.untag(balloon, "balloon_source"):
            return
        page = host.owning_page(balloon)
        comp_name, row = host.balloon_component(page, balloon)
        comp = doc.getObject(comp_name) if comp_name else None
        if comp is not None:
            Gui.Selection.addSelection(comp)
        if row is not None:
            App.Console.PrintMessage(
                f"Parts List item {row['item']}: {row['label']} x{row['qty']}\n")
        HISTORY.append({"command": "balloon_highlight", "balloon": balloon.Name,
                        "component": comp_name,
                        "item": row["item"] if row else None})


def install_balloon_observer():
    if _observer["balloon"] is not None:
        return _observer["balloon"]
    import FreeCADGui as Gui
    observer = _BalloonObserver()
    Gui.Selection.addObserver(observer)
    _observer["balloon"] = observer
    return observer


COMMANDS = {
    "NXStyle_DraftingRapidDimension": DimensionCommand(),
    "NXStyle_LinearDimension": DimensionCommand("linear"),
    "NXStyle_HorizontalDimension": DimensionCommand("horizontal"),
    "NXStyle_VerticalDimension": DimensionCommand("vertical"),
    "NXStyle_AngularDimension": DimensionCommand("angular"),
    "NXStyle_RadialDimension": DimensionCommand("radial"),
    "NXStyle_DiameterDimension": DimensionCommand("diameter"),
    "NXStyle_ChamferDimension": DimensionCommand("chamfer"),
    "NXStyle_OrdinateDimension": DimensionSetCommand("ordinate"),
    "NXStyle_BaselineDimension": DimensionSetCommand("baseline"),
    "NXStyle_ChainDimension": DimensionSetCommand("chain"),
    "NXStyle_PartsList": PartsListCommand(),
    "NXStyle_AuxiliaryView": AuxiliaryViewCommand(),
    "NXStyle_RevolvedView": RevolvedViewCommand(),
    "NXStyle_DraftingPreferences": DraftingPreferencesCommand(),
    "NXStyle_HoleCallout": HoleCalloutCommand(),
    "NXStyle_UpdateCallouts": UpdateCalloutsCommand(),
}
