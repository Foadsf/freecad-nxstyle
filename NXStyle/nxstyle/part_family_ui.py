# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Part Families and Parametric Reuse Library UI + OCCT solid builders.

- NXStyle_PartFamilies: manage parametric family tables over ``Expressions``, verify
  members, batch-export ``.FCStd`` / ``.step``, and export ISO 13584-20 PLIB Step P21.
- NXStyle_ReuseLibrary: generate exact native OCCT solids for ISO 4762 SHCS, ISO 4017
  Hex Bolts, ISO 4032 Hex Nuts, ISO 7089 Washers, ISO 2338 Dowel Pins, ISO 15 Bearings.
"""

from __future__ import annotations

import math
from pathlib import Path

from . import part_family_core as core
from .qt import QtWidgets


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
    """Parametric ISO Mechanical Hardware Reuse Library dialog."""

    def __init__(self, on_insert=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXReuseLibraryDialog")
        self.setWindowTitle("Reuse Library (ISO Mechanical Hardware)")
        self.resize(440, 260)
        self._on_insert = on_insert

        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()

        self.category = QtWidgets.QComboBox()
        self.category.setObjectName("nxReuseCategory")
        for key, label, _table, _has_len in core.REUSE_CATEGORIES:
            self.category.addItem(label, key)
        form.addRow("Standard:", self.category)

        self.size = QtWidgets.QComboBox()
        self.size.setObjectName("nxReuseSize")
        form.addRow("Size:", self.size)

        self.length = QtWidgets.QDoubleSpinBox()
        self.length.setObjectName("nxReuseLength")
        self.length.setRange(2.0, 500.0)
        self.length.setValue(20.0)
        self.length.setSuffix(" mm")
        form.addRow("Length:", self.length)

        self.summary = QtWidgets.QLabel("")
        self.summary.setWordWrap(True)
        form.addRow("Dimensions:", self.summary)
        lay.addLayout(form)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.button(QtWidgets.QDialogButtonBox.Ok).setText("Insert Component")
        buttons.accepted.connect(self._insert)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self.category.currentIndexChanged.connect(self._populate_sizes)
        self.size.currentIndexChanged.connect(self._update_summary)
        self.length.valueChanged.connect(self._update_summary)
        self._populate_sizes()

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
        spec = self.current_spec()
        if self._on_insert is not None:
            self._on_insert(spec)
        self.accept()


class PartFamilyDialog(QtWidgets.QDialog):
    """NX Part Families spreadsheet & ISO 13584-20 PLIB exporter."""

    def __init__(self, table: core.PartFamilyTable | None = None, on_apply=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXPartFamilyDialog")
        self.setWindowTitle("Part Families (ISO 13584-20)")
        self.resize(640, 380)
        self._on_apply = on_apply
        self.family = table or core.PartFamilyTable(
            "BracketFamily",
            ["Length", "Width", "Thickness"],
            [
                core.FamilyMember("BRK-050", {"Length": 50.0, "Width": 30.0, "Thickness": 6.0}, description="Compact"),
                core.FamilyMember("BRK-080", {"Length": 80.0, "Width": 40.0, "Thickness": 8.0}, description="Standard"),
                core.FamilyMember("BRK-120", {"Length": 120.0, "Width": 50.0, "Thickness": 10.0}, description="Heavy"),
            ],
        )

        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Family Name:"))
        self.name_edit = QtWidgets.QLineEdit(self.family.family_name)
        top.addWidget(self.name_edit)
        lay.addLayout(top)

        self.grid = QtWidgets.QTableWidget()
        self.grid.setObjectName("nxPartFamilyTable")
        lay.addWidget(self.grid)

        bar = QtWidgets.QHBoxLayout()
        for text, slot in (
            ("Add Member", self._add_row),
            ("Verify", self._verify),
            ("Apply Row", self._apply_row),
            ("Export CSV", self._export_csv),
            ("Export ISO 13584 P21", self._export_p21),
        ):
            btn = QtWidgets.QPushButton(text)
            btn.clicked.connect(slot)
            bar.addWidget(btn)
        bar.addStretch()
        close_btn = QtWidgets.QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        bar.addWidget(close_btn)
        lay.addLayout(bar)

        self.status = QtWidgets.QLabel("")
        lay.addWidget(self.status)
        self._load_grid()

    def _load_grid(self):
        headers = ["DB_PART_NO", *self.family.parameters, "DESCRIPTION"]
        self.grid.setColumnCount(len(headers))
        self.grid.setHorizontalHeaderLabels(headers)
        self.grid.setRowCount(len(self.family.members))
        for r, m in enumerate(self.family.members):
            self.grid.setItem(r, 0, QtWidgets.QTableWidgetItem(m.part_no))
            for c, p in enumerate(self.family.parameters, start=1):
                self.grid.setItem(r, c, QtWidgets.QTableWidgetItem(str(m.values.get(p, ""))))
            self.grid.setItem(r, len(headers) - 1, QtWidgets.QTableWidgetItem(m.description))

    def read_table(self) -> core.PartFamilyTable:
        members = []
        ncols = self.grid.columnCount()
        for r in range(self.grid.rowCount()):
            pno_item = self.grid.item(r, 0)
            pno = pno_item.text().strip() if pno_item else ""
            vals = {}
            for c, p in enumerate(self.family.parameters, start=1):
                item = self.grid.item(r, c)
                txt = item.text().strip() if item else ""
                try:
                    vals[p] = float(txt)
                except ValueError:
                    vals[p] = txt
            desc_item = self.grid.item(r, ncols - 1)
            desc = desc_item.text().strip() if desc_item else ""
            members.append(core.FamilyMember(pno, vals, description=desc))
        return core.PartFamilyTable(self.name_edit.text().strip(), list(self.family.parameters), members)

    def _add_row(self):
        r = self.grid.rowCount()
        self.grid.insertRow(r)
        self.grid.setItem(r, 0, QtWidgets.QTableWidgetItem(f"PART-{r + 1:03d}"))

    def _verify(self):
        tbl = self.read_table()
        problems = tbl.validate()
        if problems:
            self.status.setText("Validation failed: " + "; ".join(problems))
        else:
            self.status.setText(f"Valid: {len(tbl.members)} member(s), {len(tbl.parameters)} parameter(s).")

    def _apply_row(self):
        row = self.grid.currentRow()
        tbl = self.read_table()
        if not (0 <= row < len(tbl.members)):
            self.status.setText("Select a member row first.")
            return
        member = tbl.members[row]
        if self._on_apply is not None:
            self._on_apply(member)
            self.status.setText(f"Applied {member.part_no} to document Expressions.")

    def _export_csv(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export Part Family CSV", "", "CSV (*.csv)")
        if path:
            Path(path).write_text(self.read_table().to_csv(), encoding="utf-8")
            self.status.setText(f"Wrote {path}")

    def _export_p21(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export ISO 13584-20 Part 21", "", "STEP Part 21 (*.stp *.step)"
        )
        if path:
            Path(path).write_text(self.read_table().to_iso13584_p21(), encoding="utf-8")
            self.status.setText(f"Wrote ISO 13584-20 P21 to {path}")


class PartFamiliesCommand:
    def GetResources(self):
        return {
            "MenuText": "Part Families",
            "ToolTip": "Create and verify parametric part family variants and export ISO 13584-20 PLIB tables (NX: Tools > Part Families)",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui
        from . import expressions_host

        doc = App.ActiveDocument
        sheet = doc.getObject("Expressions")
        params = []
        if sheet is not None:
            for row in expressions_host.read(sheet):
                params.append(row["name"])
        table = None
        if params:
            vals = {row["name"]: row["value"] for row in expressions_host.read(sheet)}
            table = core.PartFamilyTable(
                doc.Label or "PartFamily",
                params,
                [core.FamilyMember(f"{doc.Label}-001", vals, description="Base")],
            )

        def _apply(member: core.FamilyMember):
            sh = expressions_host.ensure_sheet(doc)
            doc.openTransaction(f"Apply Part Family {member.part_no}")
            try:
                rows = expressions_host.read(sh)
                by_name = {r["name"]: r for r in rows}
                for k, v in member.values.items():
                    if k in by_name:
                        by_name[k]["formula"] = str(v)
                    else:
                        rows.append({"name": k, "formula": str(v), "unit": "mm", "comment": member.part_no})
                expressions_host.write(sh, rows)
                doc.recompute()
                doc.commitTransaction()
            except Exception:
                doc.abortTransaction()
                raise

        dlg = PartFamilyDialog(table=table, on_apply=_apply, parent=Gui.getMainWindow())
        dlg.exec()


class ReuseLibraryCommand:
    def GetResources(self):
        return {
            "MenuText": "Reuse Library",
            "ToolTip": "Insert standard ISO mechanical hardware (SHCS, hex bolts, nuts, washers, dowel pins, ball bearings)",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui

        doc = App.ActiveDocument

        def _insert(spec: dict):
            shape = build_reuse_solid(spec)
            doc.openTransaction(f"Insert {spec['label']}")
            try:
                obj = doc.addObject("Part::Feature", spec["label"].replace("-", "_"))
                obj.Label = spec["label"]
                obj.Shape = shape
                doc.recompute()
                doc.commitTransaction()
            except Exception:
                doc.abortTransaction()
                raise

        dlg = ReuseLibraryDialog(on_insert=_insert, parent=Gui.getMainWindow())
        dlg.exec()


COMMANDS = {
    "NXStyle_PartFamilies": PartFamiliesCommand(),
    "NXStyle_ReuseLibrary": ReuseLibraryCommand(),
}
