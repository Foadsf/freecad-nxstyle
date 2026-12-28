# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Part Families and Parametric Reuse Library UI + OCCT solid builders.

- NXStyle_PartFamilies: a table of variants kept in the part, over its expressions and
  features: try every member, apply one, write each as a part, export CSV or ISO 13584-20.
- NXStyle_ReuseLibrary: generate exact native OCCT solids for ISO 4762 SHCS, ISO 4017
  Hex Bolts, ISO 4032 Hex Nuts, ISO 7089 Washers, ISO 2338 Dowel Pins, ISO 15 Bearings.
"""

from __future__ import annotations

import math
from pathlib import Path

from . import modeless
from . import part_family_core as core
from .qt import Qt, QtCore, QtWidgets


def _hex_prism(across_flats: float, height: float, z0: float = 0.0):
    import FreeCAD as App
    import Part

    r_circ = (float(across_flats) / 2.0) / math.cos(math.pi / 6.0)
    pts = [
        App.Vector(r_circ * math.cos(i * math.pi / 3.0), r_circ * math.sin(i * math.pi / 3.0), z0)
        for i in range(6)
    ]
    pts.append(pts[0])
    face = Part.Face(Part.makePolygon(pts))
    return face.extrude(App.Vector(0, 0, float(height)))


def build_reuse_solid(spec: dict):
    """Build a valid OCCT solid from a validated ``part_family_core.reuse_spec()`` dict."""
    import FreeCAD as App
    import Part

    cat = spec["category"]
    if cat == "iso4762":
        d, dk, k, s, length = spec["d"], spec["dk"], spec["k"], spec["s"], spec["length"]
        shank = Part.makeCylinder(0.5 * d, length, App.Vector(0, 0, -length), App.Vector(0, 0, 1))
        head = Part.makeCylinder(0.5 * dk, k, App.Vector(0, 0, 0), App.Vector(0, 0, 1))
        socket_depth = 0.55 * k
        socket = _hex_prism(s, socket_depth + 0.1, z0=k - socket_depth)
        solid = head.fuse(shank).cut(socket).removeSplitter()
    elif cat == "iso4017":
        d, s, k, length = spec["d"], spec["s"], spec["k"], spec["length"]
        shank = Part.makeCylinder(0.5 * d, length, App.Vector(0, 0, -length), App.Vector(0, 0, 1))
        head = _hex_prism(s, k, z0=0.0)
        solid = head.fuse(shank).removeSplitter()
    elif cat == "iso4032":
        d, s, m = spec["d"], spec["s"], spec["m"]
        body = _hex_prism(s, m, z0=0.0)
        bore = Part.makeCylinder(0.5 * d, m + 0.2, App.Vector(0, 0, -0.1), App.Vector(0, 0, 1))
        solid = body.cut(bore).removeSplitter()
    elif cat == "iso7089":
        d1, d2, h = spec["d1"], spec["d2"], spec["h"]
        outer = Part.makeCylinder(0.5 * d2, h, App.Vector(0, 0, 0), App.Vector(0, 0, 1))
        inner = Part.makeCylinder(0.5 * d1, h + 0.2, App.Vector(0, 0, -0.1), App.Vector(0, 0, 1))
        solid = outer.cut(inner).removeSplitter()
    elif cat == "iso2338":
        d, length = spec["d"], spec["length"]
        solid = Part.makeCylinder(0.5 * d, length, App.Vector(0, 0, 0), App.Vector(0, 0, 1))
    elif cat == "iso15":
        d, D, B = spec["d"], spec["D"], spec["B"]
        r_in = 0.5 * d
        r_out = 0.5 * D
        radial_span = r_out - r_in
        r_inner_od = r_in + 0.30 * radial_span
        r_outer_id = r_out - 0.30 * radial_span
        inner_ring = Part.makeCylinder(r_inner_od, B).cut(
            Part.makeCylinder(r_in, B + 0.2, App.Vector(0, 0, -0.1))
        )
        outer_ring = Part.makeCylinder(r_out, B).cut(
            Part.makeCylinder(r_outer_id, B + 0.2, App.Vector(0, 0, -0.1))
        )
        # Keep as a single compound bearing assembly shape with inner and outer rings
        solid = Part.makeCompound([inner_ring, outer_ring])
    elif cat == "tslot":
        w, bore, s_open, s_inner, s_depth, length = (
            spec["width"], spec["bore"], spec["slot_open"], spec["slot_inner"], spec["slot_depth"], spec["length"]
        )
        half = 0.5 * w
        lip = 0.28 * s_depth
        x_lip = half - lip
        x_bot = half - s_depth
        y_open = 0.5 * s_open
        y_in = 0.5 * s_inner
        web = max(1.1, 0.08 * w)
        x_mid = max(x_bot, min(x_lip - 0.5, y_in + web))
        y_bot = max(0.5 * y_open, min(y_in, x_bot - web))
        base = Part.makeBox(w, w, length, App.Vector(-half, -half, 0))
        center_hole = Part.makeCylinder(0.5 * bore, length + 0.4, App.Vector(0, 0, -0.2))
        solid = base.cut(center_hole)
        # Cut 4 symmetrical beveled T-slots (+X, -X, +Y, -Y) preserving diagonal webs
        slot_pts = [
            App.Vector(half + 0.2, -y_open, -0.2),
            App.Vector(x_lip, -y_open, -0.2),
            App.Vector(x_lip, -y_in, -0.2),
            App.Vector(x_mid, -y_in, -0.2),
            App.Vector(x_bot, -y_bot, -0.2),
            App.Vector(x_bot, y_bot, -0.2),
            App.Vector(x_mid, y_in, -0.2),
            App.Vector(x_lip, y_in, -0.2),
            App.Vector(x_lip, y_open, -0.2),
            App.Vector(half + 0.2, y_open, -0.2),
            App.Vector(half + 0.2, -y_open, -0.2),
        ]
        slot_proto = Part.Face(Part.makePolygon(slot_pts)).extrude(App.Vector(0, 0, length + 0.4))
        for angle in (0, 90, 180, 270):
            slot = slot_proto.copy()
            if angle:
                slot.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), angle)
            solid = solid.cut(slot)
        solid = solid.removeSplitter()
    elif cat == "en10219":
        w, h, t, length = spec["width"], spec["height"], spec["wall"], spec["length"]
        outer = Part.makeBox(w, h, length, App.Vector(-0.5 * w, -0.5 * h, 0))
        inner = Part.makeBox(w - 2.0 * t, h - 2.0 * t, length + 0.4, App.Vector(-0.5 * w + t, -0.5 * h + t, -0.2))
        solid = outer.cut(inner).removeSplitter()
    elif cat == "en10056":
        a, t, length = spec["leg"], spec["thickness"], spec["length"]
        pts = [
            App.Vector(0, 0, 0), App.Vector(a, 0, 0), App.Vector(a, t, 0),
            App.Vector(t, t, 0), App.Vector(t, a, 0), App.Vector(0, a, 0), App.Vector(0, 0, 0),
        ]
        face = Part.Face(Part.makePolygon(pts))
        solid = face.extrude(App.Vector(0, 0, length)).removeSplitter()
    else:
        raise ValueError(f"Unsupported reuse category {cat!r}")

    if solid.isNull() or not solid.Solids or not solid.isValid():
        raise ValueError(f"Reuse part {spec.get('label', cat)} generated invalid geometry")
    return solid


class ReuseLibraryDialog(QtWidgets.QDialog):
    """Standard parts by size. Pick a hole and the size that fits it is chosen and the part goes in; the window stays
    for the next one. where() says what is picked: {"label", "diameter" or None}, or None."""

    def __init__(self, on_insert=None, parent=None, where=None):
        super().__init__(parent)
        self.setObjectName("NXReuseLibraryDialog")
        self.setWindowTitle("Reuse Library")
        self.resize(460, 300)
        self._on_insert = on_insert
        self._where = where or (lambda: None)
        self._seen = None

        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.category = QtWidgets.QComboBox()
        self.category.setObjectName("nxReuseCategory")
        for key, label, _table, _has_len in core.REUSE_CATEGORIES:
            self.category.addItem(label, key)
        form.addRow("Part", self.category)
        self.size = QtWidgets.QComboBox()
        self.size.setObjectName("nxReuseSize")
        form.addRow("Size", self.size)
        self.length = QtWidgets.QDoubleSpinBox()
        self.length.setObjectName("nxReuseLength")
        self.length.setRange(2.0, 6000.0)
        self.length.setValue(20.0)
        self.length.setSuffix(" mm")
        form.addRow("Length", self.length)
        self.place = QtWidgets.QLabel("")
        self.place.setObjectName("nxReusePlace")
        self.place.setWordWrap(True)
        form.addRow("Place", self.place)
        self.fix = QtWidgets.QCheckBox("Constrain it to the hole")
        self.fix.setChecked(True)
        self.fix.setToolTip("In an assembly: on the axis of the hole, seated on its face")
        form.addRow("", self.fix)
        self.summary = QtWidgets.QLabel("")
        self.summary.setWordWrap(True)
        form.addRow("Dimensions", self.summary)
        lay.addLayout(form)
        lay.addStretch(1)
        self.message = QtWidgets.QLabel("")
        self.message.setObjectName("nxReuseMessage")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)

        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.insert = QtWidgets.QPushButton("Insert")
        self.insert.setDefault(True)
        self.insert.clicked.connect(lambda _on=False: self._insert())
        row.addWidget(self.insert)
        close = QtWidgets.QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(lambda _on=False: self.close())
        row.addWidget(close)
        lay.addLayout(row)

        self.category.currentIndexChanged.connect(self._populate_sizes)
        self.size.currentIndexChanged.connect(self._update_summary)
        self.length.valueChanged.connect(self._update_summary)
        self._populate_sizes()
        self.refresh()
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def refresh(self):
        try:
            at = self._where()
        except Exception:
            at = None
        if at == self._seen and self.place.text():
            return
        self._seen = at
        if at is None:
            self.place.setText("Pick a hole, a round edge or a flat face; without one it goes to the origin.")
            return
        hole = at.get("diameter")
        self.place.setText(at["label"] + (f", \N{DIAMETER SIGN}{hole:g} mm" if hole else ""))
        self._fit()

    def _fit(self):
        hole = (self._seen or {}).get("diameter")
        size = core.size_for_hole(self.category.currentData(), hole) if hole else None
        if size is not None:
            self.size.setCurrentIndex(self.size.findData(size))

    def _populate_sizes(self):
        cat_key = self.category.currentData()
        entry = next(c for c in core.REUSE_CATEGORIES if c[0] == cat_key)
        _key, _label, table, has_len = entry
        self.size.blockSignals(True)
        self.size.clear()
        for sz in table:
            self.size.addItem(sz, sz)
        self.size.blockSignals(False)
        self.length.setEnabled(has_len)
        self._fit()
        self._update_summary()

    def current_spec(self) -> dict:
        return core.reuse_spec(
            self.category.currentData(),
            self.size.currentData(),
            self.length.value(),
        )

    def _update_summary(self):
        try:
            spec = self.current_spec()
            dims = ", ".join(f"{k}={v:g} mm" for k, v in spec.items() if isinstance(v, (int, float)))
            self.summary.setText(f"{spec['label']} ({dims})")
        except Exception as exc:
            self.summary.setText(str(exc))

    def _insert(self):
        try:
            text = self._on_insert(self.current_spec()) if self._on_insert is not None else ""
        except Exception as e:
            text = str(e)
        self.message.setText(text or "Inserted.")


# ------------------------------------------------------------------ where a standard part goes
def picked_place():
    """The hole, round edge or flat face picked: {"label", "diameter", "placement" (part's Z out of the material),
    "component", "wall", "seat"}, or None."""
    import FreeCAD as App
    import FreeCADGui as Gui
    from . import body_dialog, direct_shape

    for s in Gui.Selection.getSelectionEx("", 0):
        for i, sub in enumerate(s.SubElementNames):
            target = body_dialog.at(s.Object, sub)
            name = sub.split(".")[-1]
            element = target.element(name) if target is not None else None
            if element is None:
                continue
            point = App.Vector(*s.PickedPoints[i]) if i < len(s.PickedPoints) else element.CenterOfMass
            faces = target.shape.Faces
            wall = seat = edge = None
            if element.ShapeType == "Edge":
                edge = element
            elif type(element.Surface).__name__ == "Cylinder":
                rounds = [e for e in element.Edges if _circle(e)]
                edge = min(rounds, key=lambda e: (e.Curve.Center - point).Length, default=None)
            if edge is not None:
                if not _circle(edge):
                    continue
                at, diameter = edge.Curve.Center, 2 * edge.Curve.Radius
                own = [k for k, f in enumerate(faces) if any(e.isSame(edge) for e in f.Edges)]
                wall = next((k for k in own if type(faces[k].Surface).__name__ == "Cylinder"), None)
                seat = next((k for k in own if direct_shape.plane_of(faces[k]) is not None), None)
                if seat is not None:
                    out = direct_shape.outward(target.shape, faces[seat])[1]
                elif wall is not None:
                    out = App.Vector(edge.Curve.Axis)
                    if out.dot(at - faces[wall].CenterOfMass) < 0:
                        out = out * -1
                else:
                    out = App.Vector(edge.Curve.Axis)
            elif direct_shape.plane_of(element) is not None:
                at, diameter, out = point, None, direct_shape.outward(target.shape, element)[1]
                seat = int(name[4:]) - 1
            else:
                continue
            return {"label": f"{target.label} {name}", "diameter": round(diameter, 4) if diameter else None,
                    "placement": App.Placement(at, App.Rotation(App.Vector(0, 0, 1), out)), "target": target,
                    "wall": None if wall is None else f"Face{wall + 1}", "seat": None if seat is None else f"Face{seat + 1}"}
    return None


def _circle(edge):
    try:
        return type(edge.Curve).__name__ == "Circle"
    except Exception:
        return False


def insert_part(doc, spec, place=None, constrain=True):
    """Put a standard part in the document: a component of the assembly being worked on, the same part used again when
    it is there already, or else a body. Returns (object, sentence)."""
    import FreeCAD as App
    from . import assembly_host as host

    shape = build_reuse_solid(spec)
    asm = host.active_assembly(doc)
    at = App.Placement(place["placement"]) if place else App.Placement()
    if spec["category"] == "iso2338" and place:            # a pin goes into the hole, not onto it
        at = at.multiply(App.Placement(App.Vector(0, 0, -spec["length"]), App.Rotation()))
    doc.openTransaction(f"Insert {spec['label']}")
    try:
        source = next((o for o in doc.Objects if getattr(o, "NXReusePart", "") == spec["label"]), None) if asm else None
        if source is None:
            source = doc.addObject("Part::Feature", spec["label"].replace("-", "_").replace(".", "_"))
            source.Label = spec["label"]
            source.Shape = shape
            source.addProperty("App::PropertyString", "NXReusePart", "NXStyle", "The standard part it is")
            source.NXReusePart = spec["label"]
        obj = source
        if asm is not None:
            source.Visibility = False
            obj = asm.newObject("App::Link", source.Name + "_")
            obj.LinkedObject, obj.Label = source, spec["label"]
            at = asm.getGlobalPlacement().inverse().multiply(at)
        obj.Placement = at
        doc.recompute()
    except Exception:
        doc.abortTransaction()
        raise
    doc.commitTransaction()
    if asm is None or not place or not constrain or place["wall"] is None or spec["category"] == "iso15":
        return obj, f"{obj.Label} inserted" + (f" at {place['label']}." if place else " at the origin.")
    comp = _component(asm, place["target"])
    if comp is None or comp is obj:
        return obj, f"{obj.Label} inserted at {place['label']}."
    side, seat = _own_faces(shape)
    use_seat = place["seat"] is not None and seat is not None and spec["category"] != "iso2338"
    made, notes = host.apply_fit(doc, asm, obj, side, comp, place["wall"],
                                 *((seat, place["seat"]) if use_seat else ()))
    if not made:
        return obj, f"{obj.Label} inserted at {place['label']}, not constrained: {'; '.join(notes)}"
    return obj, f"{obj.Label} inserted and constrained to {place['label']}."


def _component(asm, target):
    """The component of asm a picked body belongs to."""
    from . import assembly_tools
    import FreeCAD as App
    root = App.getDocument(target.document).getObject(target.root)
    return assembly_tools.component_of(asm, root, target.path)[0]


def _own_faces(shape):
    """(the shank or bore, the underside that seats) of a standard part, by name."""
    side = seat = None
    for i, f in enumerate(shape.Faces, 1):
        kind = type(f.Surface).__name__
        if kind == "Cylinder" and (side is None or f.Surface.Radius < side[0]):
            side = (f.Surface.Radius, f"Face{i}")
        if kind == "Plane" and abs(f.CenterOfMass.z) < 1e-6 and f.normalAt(0, 0).z < -0.99:
            seat = f"Face{i}"
    return side[1] if side else None, seat


# ------------------------------------------------------------------ Part Families
STORE = "NXPartFamilyStore"


def load_family(doc):
    """The table kept in the part, or None."""
    holder = doc.getObject(STORE)
    text = getattr(holder, "FamilyJson", "") if holder is not None else ""
    return core.PartFamilyTable.from_json(text) if text else None


def save_family(doc, table) -> None:
    holder = doc.getObject(STORE)
    if holder is None:
        holder = doc.addObject("App::FeaturePython", STORE)
        holder.Label = "NX Part Family"
        holder.addProperty("App::PropertyString", "FamilyJson", "NXStyle", "The part family table")
        if getattr(holder, "ViewObject", None) is not None and hasattr(holder.ViewObject, "ShowInTree"):
            holder.ViewObject.ShowInTree = False
    holder.FamilyJson = table.to_json() if table is not None else ""


def available(doc) -> tuple[list[dict], list]:
    """(the part's expressions, the features that can be left out)."""
    from . import expressions_host
    sheet = expressions_host.find_sheet(doc)
    rows = expressions_host.read_rows(sheet) if sheet is not None else []
    return rows, [f for f, _binding in expressions_host.suppressible_features(doc)]


def _staged(rows, member):
    """The expressions with a member's values in place. A bare number keeps the unit the expression has; an empty cell
    keeps the expression as it is."""
    out = []
    for r in rows:
        formula, value = r["formula"], member.values.get(r["name"], "")
        text = f"{value:.12g}" if isinstance(value, float) else str(value).strip()
        if text:
            try:
                float(text)
                text += r["value"][len(r["value"].split(" ")[0]):]        # "50 mm": the unit it has now
            except ValueError:
                pass
            formula = text
        out.append({**r, "formula": formula})
    return out


def apply_member(doc, table, member, save_as=None) -> None:
    """Give the part a member's values, in one undo step. save_as: write that part to a file instead, and leave this
    one as it is. Raises with the reason when a value does not work."""
    from . import expressions_host
    sheet = expressions_host.find_sheet(doc)
    rows, features = available(doc)
    missing = [p for p in table.parameters if p not in [r["name"] for r in rows]]
    if missing:
        raise ValueError(f"The part has no expression {', '.join(missing)}")
    missing = [n for n in table.features if n not in [f.Name for f in features]]
    if missing:
        raise ValueError(f"The part has no feature {', '.join(missing)}")

    def also():
        for f in features:
            if f.Name in table.features and bool(f.Suppressed) != (f.Name in member.suppressed):
                f.Suppressed = f.Name in member.suppressed
        if save_as is not None:                            # a member is a part of its own, without the table
            save_family(doc, None)
            doc.Label = member.part_no

    def write():
        doc.saveCopy(str(save_as))
    label, undo = doc.Label, doc.UndoMode
    if save_as is not None and not undo:
        doc.UndoMode = 1                                   # it is put back by undoing
    try:
        ok, problems = expressions_host.apply_rows(
            doc, sheet, _staged(rows, member), f"Part Family {member.part_no}", also=also,
            instead=write if save_as is not None else None)
    finally:
        if save_as is not None:
            doc.Label = label
            doc.UndoMode = undo
    if not ok:
        raise ValueError(f"{member.part_no}: {'; '.join(problems)}")


class PartFamilyDialog(QtWidgets.QDialog):
    """A table of variants of the part: a column for each expression or feature chosen, a row for each member.
    host gives rows() of expressions, features(), load(), save(table), apply(table, member), create(table, member,
    folder). The table is kept in the part as it is edited."""

    def __init__(self, host, parent=None):
        super().__init__(parent)
        self.setObjectName("NXPartFamilyDialog")
        self.setWindowTitle("Part Families")
        self.resize(820, 460)
        self.host = host
        self.table = host.load() or core.PartFamilyTable(host.name(), [], [])

        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Family"))
        self.name_edit = QtWidgets.QLineEdit(self.table.family_name)
        self.name_edit.editingFinished.connect(self._keep)
        top.addWidget(self.name_edit, 1)
        lay.addLayout(top)
        split = QtWidgets.QHBoxLayout()
        self.columns = QtWidgets.QTreeWidget(self)
        self.columns.setObjectName("nxPartFamilyColumns")
        self.columns.setHeaderLabels(["Columns", "Now"])
        self.columns.setMaximumWidth(260)
        self.columns.itemChanged.connect(self._column_ticked)
        split.addWidget(self.columns)
        self.grid = QtWidgets.QTableWidget()
        self.grid.setObjectName("nxPartFamilyTable")
        self.grid.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.grid.itemChanged.connect(lambda _i: self._keep())
        split.addWidget(self.grid, 1)
        lay.addLayout(split, 1)
        self.status = QtWidgets.QLabel("")
        self.status.setObjectName("nxPartFamilyStatus")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        bar = QtWidgets.QHBoxLayout()
        for text, slot, tip in (
            ("Add Member", self._add_row, "A new row with the values the part has now"),
            ("Remove", self._remove, "Remove the chosen rows"),
            ("Verify", self._verify, "Try every member on the part and say which do not work; the part is left as it is"),
            ("Apply Values", self._apply_row, "Give the part the values of the chosen row"),
            ("Create Parts\u2026", self._create, "Write the chosen rows, or all of them, as parts of their own"),
            ("Import CSV\u2026", self._import_csv, ""),
            ("Export\u2026", self._export, "As a table (CSV) or as an ISO 13584 parts library"),
        ):
            btn = QtWidgets.QPushButton(text)
            btn.setAutoDefault(False)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _on=False, s=slot: s())
            bar.addWidget(btn)
        bar.addStretch()
        close_btn = QtWidgets.QPushButton("Close")
        close_btn.setAutoDefault(False)
        close_btn.clicked.connect(lambda _on=False: self.close())
        bar.addWidget(close_btn)
        lay.addLayout(bar)
        self._load_columns()
        self._load_grid()
        if not self.host.rows():
            self.status.setText("The part has no expressions yet: name the dimensions that differ in Expressions (Ctrl+E) first.")
        elif not self.table.parameters:
            self.status.setText("Tick what differs between the members, then add a member.")

    def _load_columns(self):
        t = self.columns
        t.blockSignals(True)
        t.clear()
        for title, items, chosen in (
                ("Expressions", [(r["name"], r["name"], r["value"]) for r in self.host.rows()],
                 self.table.parameters),
                ("Features", [(n, label, "") for n, label in self.host.features()], self.table.features)):
            head = QtWidgets.QTreeWidgetItem([title])
            t.addTopLevelItem(head)
            for key, label, now in items:
                item = QtWidgets.QTreeWidgetItem([label, now])
                item.setData(0, 0x100, (title, key))
                item.setCheckState(0, Qt.Checked if key in chosen else Qt.Unchecked)
                head.addChild(item)
            head.setExpanded(title == "Expressions" or bool(chosen))
        t.resizeColumnToContents(0)
        t.blockSignals(False)

    def _column_ticked(self, item, _column):
        kind, key = item.data(0, 0x100) or (None, None)
        if kind is None:
            return
        self.table = self.read_table()
        chosen = self.table.parameters if kind == "Expressions" else self.table.features
        if item.checkState(0) == Qt.Checked and key not in chosen:
            chosen.append(key)
            for m in self.table.members:                   # what the part has now, for a start
                if kind == "Expressions":
                    m.values.setdefault(key, self._now(key))
        elif item.checkState(0) != Qt.Checked and key in chosen:
            chosen.remove(key)
        self._load_grid()
        self._keep()

    def _now(self, name):
        return next((r["formula"] for r in self.host.rows() if r["name"] == name), "")

    def _load_grid(self):
        t, labels = self.table, dict(self.host.features())
        g = self.grid
        g.blockSignals(True)
        g.setColumnCount(2 + len(t.parameters) + len(t.features))
        g.setHorizontalHeaderLabels(["Part number", *t.parameters, *[labels.get(f, f) for f in t.features], "Description"])
        g.setRowCount(len(t.members))
        for r, m in enumerate(t.members):
            for c, text in enumerate([m.part_no, *[_shown(m.values.get(p, "")) for p in t.parameters]]):
                g.setItem(r, c, QtWidgets.QTableWidgetItem(text))
            for c, f in enumerate(t.features, 1 + len(t.parameters)):
                item = QtWidgets.QTableWidgetItem("")
                item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked if f in m.suppressed else Qt.Checked)
                g.setItem(r, c, item)
            g.setItem(r, g.columnCount() - 1, QtWidgets.QTableWidgetItem(m.description))
        g.blockSignals(False)

    def read_table(self) -> core.PartFamilyTable:
        old, g = self.table, self.grid

        def text(r, c):
            item = g.item(r, c)
            return item.text().strip() if item is not None else ""
        members = []
        for r in range(g.rowCount()):
            values = {p: text(r, c) for c, p in enumerate(old.parameters, 1)}
            out = [f for c, f in enumerate(old.features, 1 + len(old.parameters))
                   if g.item(r, c) is not None and g.item(r, c).checkState() != Qt.Checked]
            members.append(core.FamilyMember(text(r, 0), values, out, text(r, g.columnCount() - 1)))
        return core.PartFamilyTable(self.name_edit.text().strip(), list(old.parameters), members, list(old.features))

    def _keep(self):
        self.table = self.read_table()
        try:
            self.host.save(self.table)
        except Exception as e:
            self.status.setText(str(e))

    def _chosen(self):
        return sorted({i.row() for i in self.grid.selectionModel().selectedRows()})

    def _add_row(self):
        self.table = self.read_table()
        taken = {m.part_no for m in self.table.members}
        n = len(taken) + 1
        while f"{self.table.family_name or 'PART'}-{n:03d}" in taken:
            n += 1
        self.table.members.append(core.FamilyMember(f"{self.table.family_name or 'PART'}-{n:03d}",
                                                    {p: self._now(p) for p in self.table.parameters}))
        self._load_grid()
        self.grid.selectRow(self.grid.rowCount() - 1)
        self._keep()

    def _remove(self):
        self.table = self.read_table()
        rows = self._chosen()
        self.table.members = [m for i, m in enumerate(self.table.members) if i not in rows]
        self._load_grid()
        self._keep()

    def _verify(self):
        self._keep()
        problems = self.table.validate()
        if not problems:
            for m in self.table.members:
                try:
                    self.host.create(self.table, m, None)
                except Exception as e:
                    problems.append(str(e))
        if problems:
            self.status.setText("Not every member works: " + "; ".join(problems))
        else:
            self.status.setText(f"Valid: all {len(self.table.members)} members can be made.")
        return problems

    def _apply_row(self):
        self._keep()
        rows = self._chosen()
        if len(rows) != 1:
            self.status.setText("Choose one row.")
            return
        member = self.table.members[rows[0]]
        try:
            self.host.apply(self.table, member)
        except Exception as e:
            self.status.setText(str(e))
            return
        self._load_columns()
        self.status.setText(f"The part has the values of {member.part_no}.")

    def _create(self, folder=None):
        self._keep()
        problems = self.table.validate()
        if problems:
            self.status.setText("; ".join(problems))
            return
        rows = self._chosen()
        members = [m for i, m in enumerate(self.table.members) if i in rows or not rows]
        folder = folder or QtWidgets.QFileDialog.getExistingDirectory(self, "Folder for the Parts")
        if not folder or not members:
            return
        there = [m.part_no for m in members if (Path(folder) / core.file_name(m.part_no)).exists()]
        if there and QtWidgets.QMessageBox.question(
                self, "Create Parts", f"{', '.join(there)} already exist in {folder}. Replace them?") != QtWidgets.QMessageBox.Yes:
            return
        made, failed = 0, []
        for m in members:
            try:
                self.host.create(self.table, m, Path(folder) / core.file_name(m.part_no))
                made += 1
            except Exception as e:
                failed.append(str(e))
        self.status.setText(f"{made} parts written to {folder}." + (" Not made: " + "; ".join(failed) if failed else ""))

    def _import_csv(self, path=None):
        path = path or QtWidgets.QFileDialog.getOpenFileName(self, "Import Part Family", "", "CSV (*.csv)")[0]
        if not path:
            return
        try:
            table = core.PartFamilyTable.from_csv(Path(path).read_text(encoding="utf-8-sig"), self.name_edit.text().strip())
        except Exception as e:
            self.status.setText(str(e))
            return
        self.table = table
        self._load_columns()
        self._load_grid()
        self._keep()
        self.status.setText(f"{len(table.members)} members read from {path}.")

    def _export(self, path=None):
        path = path or QtWidgets.QFileDialog.getSaveFileName(
            self, "Export Part Family", self.name_edit.text(), "Table (*.csv);;ISO 13584 parts library (*.stp *.step)")[0]
        if not path:
            return
        self._keep()
        library = Path(path).suffix.lower() in (".stp", ".step")
        Path(path).write_text(self.table.to_iso13584_p21() if library else self.table.to_csv(), encoding="utf-8")
        self.status.setText(f"Wrote {path}")


def _shown(value):
    return f"{value:.12g}" if isinstance(value, float) else str(value)


class _FamilyHost:
    """What the dialog needs of the part."""

    def __init__(self, name):
        self.document = name

    @property
    def doc(self):
        import FreeCAD as App
        return App.getDocument(self.document)

    def name(self):
        return self.doc.Label

    def rows(self):
        return available(self.doc)[0]

    def features(self):
        return [(f.Name, f.Label) for f in available(self.doc)[1]]

    def load(self):
        return load_family(self.doc)

    def save(self, table):
        now = load_family(self.doc)
        if now is not None and now.to_json() == table.to_json():
            return
        self.doc.openTransaction("Part Family Table")
        save_family(self.doc, table)
        self.doc.commitTransaction()

    def apply(self, table, member):
        apply_member(self.doc, table, member)

    def create(self, table, member, path):
        """path None: only try it."""
        import os
        import tempfile
        if path is not None:
            apply_member(self.doc, table, member, path)
            return
        with tempfile.TemporaryDirectory() as folder:
            apply_member(self.doc, table, member, os.path.join(folder, "try.FCStd"))


class PartFamiliesCommand:
    def GetResources(self):
        return {
            "MenuText": "Part Families",
            "ToolTip": "Variants of this part in a table of expressions and features: try them, apply one, or write each as a part (NX: Tools > Part Families)",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        name = App.ActiveDocument.Name
        return modeless.show("NXPartFamilyDialog", lambda parent: PartFamilyDialog(_FamilyHost(name), parent), name)


class ReuseLibraryCommand:
    def GetResources(self):
        return {
            "MenuText": "Reuse Library",
            "ToolTip": "Standard screws, nuts, washers, pins, bearings and profiles: pick a hole and the size that fits goes in",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        name = App.ActiveDocument.Name

        def where():
            place = picked_place()
            return place and {"label": place["label"], "diameter": place["diameter"]}

        def make(parent):
            def insert(spec):
                return insert_part(App.getDocument(name), spec, picked_place(), dialog[0].fix.isChecked())[1]
            dialog = [None]
            dialog[0] = ReuseLibraryDialog(insert, parent, where)
            return dialog[0]
        return modeless.show("NXReuseLibraryDialog", make, name)


COMMANDS = {
    "NXStyle_PartFamilies": PartFamiliesCommand(),
    "NXStyle_ReuseLibrary": ReuseLibraryCommand(),
}
