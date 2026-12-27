# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Assembly Operations: Mirror Assembly, Replace Component, and 3D Show Degrees of Freedom."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import assembly_core as acore
from . import assembly_ops_core as core
from .qt import QtWidgets

_DOF_NODES: dict[str, tuple[object, object]] = {}

STANDARD_PLANES = {
    "YZ (X = 0)": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
    "XZ (Y = 0)": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "XY (Z = 0)": ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
}


def _placement_to_rot3(pl: App.Placement) -> list[list[float]]:
    m = pl.toMatrix()
    return [
        [float(m.A11), float(m.A12), float(m.A13)],
        [float(m.A21), float(m.A22), float(m.A23)],
        [float(m.A31), float(m.A32), float(m.A33)],
    ]


def _rot3_to_placement(origin: tuple[float, float, float], rot3: list[list[float]]) -> App.Placement:
    m = App.Matrix(
        rot3[0][0], rot3[0][1], rot3[0][2], origin[0],
        rot3[1][0], rot3[1][1], rot3[1][2], origin[1],
        rot3[2][0], rot3[2][1], rot3[2][2], origin[2],
        0.0, 0.0, 0.0, 1.0,
    )
    return App.Placement(m)


def mirror_assembly_components(
    doc,
    components: list,
    plane_origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
    plane_normal: tuple[float, float, float] = (1.0, 0.0, 0.0),
    mode: str = "associative",
    flip_axis: int = 0,
) -> list:
    """Mirror assembly components across a datum plane.

    - ``mode == "associative"``: creates live OCCT ``Part::Mirroring`` features linked to each component.
    - ``mode == "reuse"``: creates ``App::Link`` (or placement copy) repositioned via proper right-handed
      Householder reflection (det = +1) for symmetric fasteners/hardware.
    """
    if not components:
        raise ValueError("Select at least one component to mirror")
    if mode not in ("associative", "reuse"):
        raise ValueError(f"Unsupported mirror mode {mode!r}")

    created = []
    doc.openTransaction(f"Mirror Assembly ({mode})")
    try:
        for comp in components:
            if mode == "associative":
                mir = doc.addObject("Part::Mirroring", f"{comp.Name}_Mirrored")
                mir.Label = f"{comp.Label} (Mirrored)"
                mir.Source = comp
                mir.Base = App.Vector(*plane_origin)
                mir.Normal = App.Vector(*plane_normal)
                created.append(mir)
            else:
                pl = getattr(comp, "Placement", App.Placement())
                orig = (float(pl.Base.x), float(pl.Base.y), float(pl.Base.z))
                rot3 = _placement_to_rot3(pl)
                new_orig, new_rot = core.mirror_reuse_placement(
                    orig, rot3, plane_origin, plane_normal, flip_axis=flip_axis
                )
                link = doc.addObject("App::Link", f"{comp.Name}_MirReuse")
                link.Label = f"{comp.Label} (Mirror Reuse)"
                link.LinkedObject = comp
                link.Placement = _rot3_to_placement(new_orig, new_rot)
                created.append(link)
        doc.recompute()
        doc.commitTransaction()
        return created
    except Exception:
        doc.abortTransaction()
        raise


def replace_component(doc, old_comp, new_source, keep_placement: bool = True) -> dict:
    """Replace ``old_comp`` with ``new_source`` while preserving Placement and rebinding assembly joints.

    If ``old_comp`` is an ``App::Link``, updates ``LinkedObject`` in place (preserving every
    joint reference automatically!). Otherwise creates a replacement ``App::Link`` at ``old_comp``'s
    placement and rebinds ``Reference1``/``Reference2`` on any joints pointing at ``old_comp``.
    """
    if old_comp is None or new_source is None:
        raise ValueError("Replace Component requires both an existing component and a replacement part")
    if old_comp is new_source:
        raise ValueError("Replacement part is identical to the existing component")

    doc.openTransaction("Replace Component")
    rebound_joints = []
    broken_joints = []
    try:
        saved_pl = App.Placement(old_comp.Placement) if hasattr(old_comp, "Placement") else App.Placement()
        if old_comp.TypeId == "App::Link":
            old_comp.LinkedObject = new_source
            if keep_placement:
                old_comp.Placement = saved_pl
            target = old_comp
            # Collect joints referencing this link
            for obj in doc.Objects:
                for prop in ("Reference1", "Reference2"):
                    ref = getattr(obj, prop, None)
                    if isinstance(ref, tuple) and ref and ref[0] is old_comp:
                        rebound_joints.append(obj.Name)
        else:
            target = doc.addObject("App::Link", f"{new_source.Name}_Replaced")
            target.Label = f"{new_source.Label}"
            target.LinkedObject = new_source
            if keep_placement:
                target.Placement = saved_pl
            # Rebind joints pointing at old_comp
            for obj in doc.Objects:
                for prop in ("Reference1", "Reference2"):
                    ref = getattr(obj, prop, None)
                    if isinstance(ref, tuple) and ref and ref[0] is old_comp:
                        sub = ref[1] if len(ref) > 1 else []
                        try:
                            setattr(obj, prop, (target, sub))
                            rebound_joints.append(obj.Name)
                        except Exception:
                            broken_joints.append(obj.Name)
            if getattr(old_comp, "ViewObject", None) is not None:
                old_comp.ViewObject.Visibility = False
        doc.recompute()
        doc.commitTransaction()
        return {
            "component": target.Name,
            "rebound_joints": sorted(set(rebound_joints)),
            "broken_joints": sorted(set(broken_joints)),
        }
    except Exception:
        doc.abortTransaction()
        raise


def compute_document_dof_arrows(doc) -> list[dict]:
    """Compute per-component DOF and 3D arrow specs for all solid components in ``doc``."""
    comps = []
    for obj in doc.Objects:
        if obj.TypeId in ("PartDesign::Body", "Part::Feature", "App::Link", "App::Part"):
            sh = getattr(obj, "Shape", None)
            if sh is not None and not sh.isNull() and sh.Solids:
                comps.append(obj)
    comp_names = [c.Name for c in comps]
    joints = []
    grounded = []
    for obj in doc.Objects:
        jt = getattr(obj, "JointType", None)
        if jt:
            ref1 = getattr(obj, "Reference1", None)
            ref2 = getattr(obj, "Reference2", None)
            c_list = []
            for r in (ref1, ref2):
                if isinstance(r, tuple) and r and hasattr(r[0], "Name"):
                    c_list.append(r[0].Name)
            if str(jt) == "Grounded" and c_list:
                grounded.append(c_list[0])
            joints.append({
                "name": obj.Name,
                "host_type": str(jt),
                "components": c_list,
                "suppressed": bool(getattr(obj, "Suppressed", False)),
                "residual": 0.0,
                "residual_tol": 1e-3,
                "signature": (str(jt), tuple(sorted(c_list))),
                "broken": "",
            })
        elif obj.TypeId == "Assembly::JointObject" and getattr(obj, "ObjectToGround", None) is not None:
            grounded.append(obj.ObjectToGround.Name)

    analysis = acore.analyse(comp_names, joints, grounded=grounded)
    rows = []
    for comp in comps:
        dof = analysis["dof"].get(comp.Name, 6)
        bb = comp.Shape.BoundBox
        c = bb.Center
        scale = max(bb.DiagonalLength * 0.35, 8.0)
        spec = core.dof_arrow_spec(dof, (float(c.x), float(c.y), float(c.z)), scale=scale)
        spec["name"] = comp.Name
        spec["label"] = comp.Label
        rows.append(spec)
    return rows


def show_dof_arrows_3d(doc) -> list[dict]:
    """Draw 3D red Coin3D translational arrows & rotational arcs on under-constrained components."""
    clear_dof_arrows_3d(doc)
    rows = compute_document_dof_arrows(doc)
    try:
        view = Gui.ActiveDocument.ActiveView
        sg = view.getSceneGraph()
        from pivy import coin
        sep = coin.SoSeparator()
        mat = coin.SoMaterial()
        mat.diffuseColor.setValue(0.92, 0.12, 0.12)
        sep.addChild(mat)
        for row in rows:
            pts = []
            counts = []
            for p0, p1 in row["trans_arrows"]:
                pts.extend([p0, p1])
                counts.append(2)
            for ring in row["rot_rings"]:
                if len(ring) >= 2:
                    pts.extend(ring)
                    counts.append(len(ring))
            if not pts:
                continue
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(pts), pts)
            lines = coin.SoLineSet()
            lines.numVertices.setValues(0, len(counts), counts)
            sep.addChild(coords)
            sep.addChild(lines)
        sg.addChild(sep)
        _DOF_NODES[doc.Name] = (sg, sep)
    except Exception:
        pass
    return rows


def clear_dof_arrows_3d(doc) -> bool:
    if doc is None:
        return False
    entry = _DOF_NODES.pop(doc.Name, None)
    if entry is None:
        return False
    sg, sep = entry
    try:
        sg.removeChild(sep)
    except Exception:
        pass
    return True


class MirrorAssemblyDialog(QtWidgets.QDialog):
    def __init__(self, doc, components, parent=None):
        super().__init__(parent)
        self.setObjectName("NXMirrorAssemblyDialog")
        self.setWindowTitle("Mirror Assembly")
        self.resize(400, 220)
        self._doc = doc
        self._components = list(components)

        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        form.addRow("Components:", QtWidgets.QLabel(", ".join(c.Label for c in self._components)))
        self.plane = QtWidgets.QComboBox()
        for k in STANDARD_PLANES:
            self.plane.addItem(k, STANDARD_PLANES[k])
        form.addRow("Mirror Plane:", self.plane)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("Associative Mirror (live geometry)", "associative")
        self.mode.addItem("Reuse & Reposition (symmetric hardware)", "reuse")
        form.addRow("Method:", self.mode)
        lay.addLayout(form)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        btns.accepted.connect(self._apply)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _apply(self):
        origin, normal = self.plane.currentData()
        try:
            mirror_assembly_components(self._doc, self._components, origin, normal, mode=self.mode.currentData())
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Mirror Assembly", str(exc))
            return
        self.accept()


class MirrorAssemblyCommand:
    def GetResources(self):
        return {
            "MenuText": "Mirror Assembly",
            "ToolTip": "Mirror selected assembly components across a datum plane (Associative Mirror or Reuse & Reposition)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        sel = Gui.Selection.getSelection()
        if not sel:
            Gui.getMainWindow().statusBar().showMessage("Mirror Assembly: select one or more components first", 4000)
            return None
        dlg = MirrorAssemblyDialog(App.ActiveDocument, sel, parent=Gui.getMainWindow())
        dlg.exec()
        return dlg


class ReplaceComponentCommand:
    def GetResources(self):
        return {
            "MenuText": "Replace Component",
            "ToolTip": "Replace a component with another part while preserving Placement and rebinding assembly joints",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        sel = Gui.Selection.getSelection()
        if len(sel) < 2:
            Gui.getMainWindow().statusBar().showMessage(
                "Replace Component: select existing component first, then replacement part", 4000
            )
            return None
        try:
            res = replace_component(App.ActiveDocument, sel[0], sel[1])
            Gui.getMainWindow().statusBar().showMessage(
                f"Replaced with {res['component']}: {len(res['rebound_joints'])} joint(s) preserved", 5000
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(Gui.getMainWindow(), "Replace Component", str(exc))
            return None
        return True


class ShowAssemblyDOFCommand:
    def GetResources(self):
        return {
            "MenuText": "Show Degrees of Freedom",
            "ToolTip": "Toggle 3D red DOF arrows on under-constrained assembly components",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        doc = App.ActiveDocument
        if doc.Name in _DOF_NODES:
            clear_dof_arrows_3d(doc)
            Gui.getMainWindow().statusBar().showMessage("Cleared 3D Assembly DOF indicators", 3000)
            return False
        rows = show_dof_arrows_3d(doc)
        free = [r for r in rows if (r["dof"] or 0) > 0]
        Gui.getMainWindow().statusBar().showMessage(
            f"Assembly DOF: {len(free)} under-constrained component(s) highlighted in 3D", 5000
        )
        return True


COMMANDS = {
    "NXStyle_MirrorAssembly": MirrorAssemblyCommand(),
    "NXStyle_ReplaceComponent": ReplaceComponentCommand(),
    "NXStyle_ShowAssemblyDOF": ShowAssemblyDOFCommand(),
}
