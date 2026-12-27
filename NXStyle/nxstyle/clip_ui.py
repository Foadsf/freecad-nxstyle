# SPDX-License-Identifier: LGPL-2.1-or-later
"""The NX Clip Section dialog: One Plane, Two Parallel Planes, and Box sections.

One Plane uses the host view's clipping plane; Two Parallel Planes and Box use Coin3D
SoClipPlane nodes in the view's scene graph (leaving the document untouched). Cap fills
the section face and Section Curves draws the cut edges.
"""

from . import view_core as core
from .customize_ui import polish
from .qt import QtWidgets


class ClipSectionDialog(QtWidgets.QDialog):
    def __init__(self, on_apply=None, on_clear=None, face_plane=None, on_apply_planes=None, parent=None):
        """on_apply(point, normal, cap, curves); on_apply_planes(planes, cap, curves);
        on_clear(); face_plane() -> (centre, normal) of the selected planar face, or None."""
        super().__init__(parent)
        self.on_apply = on_apply
        self.on_apply_planes = on_apply_planes
        self.on_clear = on_clear
        self.face_plane = face_plane
        self.setObjectName("NXClipSectionDialog")
        self.setWindowTitle("Clip Section")
        self.resize(400, 380)
        root = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()

        self.section_type = QtWidgets.QComboBox()
        self.section_type.setObjectName("nxClipSectionType")
        self.section_type.setAccessibleName("Section type")
        for key, label in core.SECTION_TYPES:
            self.section_type.addItem(label, key)
        self.section_type.currentIndexChanged.connect(self._sync_mode)
        form.addRow("Type", self.section_type)

        self.source = QtWidgets.QComboBox()
        self.source.setAccessibleName("Section plane")
        self.source.setToolTip("The plane the section starts from")
        for name in ("XY", "XZ", "YZ"):
            self.source.addItem(f"{name} plane", name)
        self.source.addItem("Selected planar face", "face")
        self._source_label = QtWidgets.QLabel("Plane")
        form.addRow(self._source_label, self.source)

        self.offset = QtWidgets.QDoubleSpinBox()
        self.offset.setRange(-100000.0, 100000.0)
        self.offset.setDecimals(3)
        self.offset.setSuffix(" mm")
        self.offset.setAccessibleName("Offset from plane")
        self.offset.setToolTip("Move the section plane along its normal")
        self._offset_label = QtWidgets.QLabel("Offset")
        form.addRow(self._offset_label, self.offset)

        self.thickness = QtWidgets.QDoubleSpinBox()
        self.thickness.setRange(0.01, 100000.0)
        self.thickness.setDecimals(3)
        self.thickness.setValue(20.0)
        self.thickness.setSuffix(" mm")
        self.thickness.setAccessibleName("Slice thickness")
        self.thickness.setToolTip("Distance between the two parallel clip planes")
        self._thickness_label = QtWidgets.QLabel("Thickness")
        form.addRow(self._thickness_label, self.thickness)

        box_row = QtWidgets.QHBoxLayout()
        self.box_x, self.box_y, self.box_z = (QtWidgets.QDoubleSpinBox() for _ in range(3))
        for sb, axis in ((self.box_x, "X"), (self.box_y, "Y"), (self.box_z, "Z")):
            sb.setRange(0.1, 100000.0)
            sb.setDecimals(2)
            sb.setValue(100.0)
            sb.setPrefix(f"{axis}: ")
            sb.setSuffix(" mm")
            box_row.addWidget(sb)
        self._box_widget = QtWidgets.QWidget()
        self._box_widget.setLayout(box_row)
        self._box_label = QtWidgets.QLabel("Box Size")
        form.addRow(self._box_label, self._box_widget)

        root.addLayout(form)
        self.flip = QtWidgets.QCheckBox("Flip (keep the other side)")
        self.flip.setAccessibleName("Flip section")
        root.addWidget(self.flip)
        self.cap = QtWidgets.QCheckBox("Cap section (fill the cut face)")
        self.cap.setChecked(True)
        self.cap.setAccessibleName("Cap section")
        root.addWidget(self.cap)
        self.curves = QtWidgets.QCheckBox("Section curves (draw the cut edges)")
        self.curves.setChecked(True)
        self.curves.setAccessibleName("Section curves")
        root.addWidget(self.curves)
        self.status = QtWidgets.QLabel(
            "Clip Section: One Plane, Two Parallel Planes, or Box (view-only; leaves the part unchanged)."
        )
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        buttons = QtWidgets.QHBoxLayout()
        apply_b = QtWidgets.QPushButton("Apply")
        apply_b.setDefault(True)
        apply_b.setToolTip("Clip the view")
        apply_b.clicked.connect(self.apply_now)
        buttons.addWidget(apply_b)
        remove = QtWidgets.QPushButton("Remove Section")
        remove.setToolTip("Show the whole model again")
        remove.clicked.connect(self._remove)
        buttons.addWidget(remove)
        buttons.addStretch(1)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        root.addLayout(buttons)
        polish(self, self.source)
        self._applied = False
        self._sync_mode()
        self.finished.connect(lambda _result: self._applied and self._remove())

    def _sync_mode(self):
        mode = self.section_type.currentData()
        is_plane = mode in ("one_plane", "two_planes")
        is_two = mode == "two_planes"
        is_box = mode == "box"
        for w in (self._source_label, self.source, self._offset_label, self.offset, self.flip):
            w.setVisible(is_plane)
        self._thickness_label.setVisible(is_two)
        self.thickness.setVisible(is_two)
        self._box_label.setVisible(is_box)
        self._box_widget.setVisible(is_box)

    def plane(self):
        """(point, normal) the dialog defines in One Plane mode."""
        source = self.source.currentData()
        if source == "face":
            got = self.face_plane() if self.face_plane else None
            if not got:
                raise ValueError("Select a planar face first, or choose a datum plane.")
            centre, normal = got
            return core.plane_from_face(centre, normal, self.offset.value(), self.flip.isChecked())
        point, normal = core.DATUM_PLANES[source]
        return core.clip_plane(point, normal, self.offset.value(), self.flip.isChecked())

    def planes(self):
        """List of (point, normal) clip planes for the active section type."""
        mode = self.section_type.currentData()
        if mode == "one_plane":
            return [self.plane()]
        if mode == "two_planes":
            source = self.source.currentData()
            if source == "face":
                got = self.face_plane() if self.face_plane else None
                if not got:
                    raise ValueError("Select a planar face first, or choose a datum plane.")
                centre, normal = got
            else:
                centre, normal = core.DATUM_PLANES[source]
            return core.two_plane_section(
                centre, normal, self.offset.value(), self.thickness.value(), self.flip.isChecked()
            )
        return core.box_section_planes(
            (0.0, 0.0, 0.0), (self.box_x.value(), self.box_y.value(), self.box_z.value())
        )

    def apply_now(self):
        try:
            plane_list = self.planes()
        except ValueError as e:
            self.status.setText(str(e))
            return False
        mode = self.section_type.currentData()
        if mode == "one_plane":
            point, normal = plane_list[0]
            if self.on_apply:
                self.on_apply(point, normal, self.cap.isChecked(), self.curves.isChecked())
                self._applied = True
            self.status.setText(
                f"Section at {tuple(round(c, 3) for c in point)}, "
                f"normal {tuple(round(c, 3) for c in normal)}."
            )
        else:
            if self.on_apply_planes:
                self.on_apply_planes(plane_list, self.cap.isChecked(), self.curves.isChecked())
                self._applied = True
            elif self.on_apply and plane_list:
                self.on_apply(plane_list[0][0], plane_list[0][1], self.cap.isChecked(), self.curves.isChecked())
                self._applied = True
            self.status.setText(f"Applied {self.section_type.currentText()} ({len(plane_list)} clip planes).")
        return True

    def _remove(self):
        self._applied = False
        if self.on_clear:
            self.on_clear()
        self.status.setText("Section removed.")
