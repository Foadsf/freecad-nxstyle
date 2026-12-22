# SPDX-License-Identifier: LGPL-2.1-or-later
"""The NX Clip Section dialog over the host's clipping plane.

The plane is defined by a datum plane (XY/XZ/YZ) or the selected planar face, moved by
an offset and optionally flipped. Cap fills the section face and Section Curves draws
the section edges; both are computed from the solids in the view (commands.py), because
Coin clipping alone leaves a hollow shell. Two-plane and box sections are not offered:
the host view holds one clipping plane (named in the dialog, not faked).
"""

from . import view_core as core
from .customize_ui import polish
from .qt import QtWidgets


class ClipSectionDialog(QtWidgets.QDialog):
    def __init__(self, on_apply=None, on_clear=None, face_plane=None, parent=None):
        """on_apply(point, normal, cap, curves); on_clear(); face_plane() -> (centre, normal)
        of the selected planar face, or None."""
        super().__init__(parent)
        self.on_apply, self.on_clear, self.face_plane = on_apply, on_clear, face_plane
        self.setObjectName("NXClipSectionDialog")
        self.setWindowTitle("Clip Section")
        self.resize(380, 320)
        root = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.source = QtWidgets.QComboBox()
        self.source.setAccessibleName("Section plane")
        self.source.setToolTip("The plane the section starts from")
        for name in ("XY", "XZ", "YZ"):
            self.source.addItem(f"{name} plane", name)
        self.source.addItem("Selected planar face", "face")
        form.addRow("Plane", self.source)
        self.offset = QtWidgets.QDoubleSpinBox()
        self.offset.setRange(-100000.0, 100000.0)
        self.offset.setDecimals(3)
        self.offset.setSuffix(" mm")
        self.offset.setAccessibleName("Offset from plane")
        self.offset.setToolTip("Move the section plane along its normal")
        form.addRow("Offset", self.offset)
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
            "One section plane: the host view clips with a single plane, so NX's two-plane "
            "and box sections are not offered.")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        buttons = QtWidgets.QHBoxLayout()
        apply_b = QtWidgets.QPushButton("Apply")
        apply_b.setDefault(True)
        apply_b.setToolTip("Clip the view at this plane")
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
        # the section is a way of looking: it goes with its dialog, not into the saved part
        self.finished.connect(lambda _result: self._applied and self._remove())

    def plane(self):
        """(point, normal) the dialog currently defines; ValueError with the reason when the
        selected-face source has no planar face to take."""
        source = self.source.currentData()
        if source == "face":
            got = self.face_plane() if self.face_plane else None
            if not got:
                raise ValueError("Select a planar face first, or choose a datum plane.")
            centre, normal = got
            return core.plane_from_face(centre, normal, self.offset.value(), self.flip.isChecked())
        point, normal = core.DATUM_PLANES[source]
        return core.clip_plane(point, normal, self.offset.value(), self.flip.isChecked())

    def apply_now(self):
        try:
            point, normal = self.plane()
        except ValueError as e:
            self.status.setText(str(e))
            return False
        if self.on_apply:
            self.on_apply(point, normal, self.cap.isChecked(), self.curves.isChecked())
            self._applied = True
        self.status.setText(f"Section at {tuple(round(c, 3) for c in point)}, "
                            f"normal {tuple(round(c, 3) for c in normal)}.")
        return True

    def _remove(self):
        self._applied = False
        if self.on_clear:
            self.on_clear()
        self.status.setText("Section removed.")
