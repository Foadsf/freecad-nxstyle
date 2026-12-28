# SPDX-License-Identifier: LGPL-2.1-or-later
"""FreeCAD's File > Open and Import for Siemens NX, Parasolid, JT and PLM XML files.

``NXStyle/Init.py`` registers this module, so that opening, importing, dropping a file on
the window and naming it on the command line all come here.  ``exchange_read`` reads the
file without FreeCAD; this module builds the document:

- a solid becomes an editable ``PartDesign::Body``, a sheet a ``Part::Feature``;
- facets become a ``Mesh::Feature`` whose label says so;
- an assembly becomes an ``Assembly::AssemblyObject`` with one ``App::Link`` per
  component; every different part is in the document once.

What could not be read is written into the document, its label and the report.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import FreeCAD as App

from . import exchange_occt, exchange_read
from .exchange_model import Component, ExchangeError, IDENTITY, Result, is_rigid, multiply

GROUP = "Imported File"
LISTED = 20


class Report:
    """What an import did: the reader's result, the objects made and the text for the user."""

    def __init__(self, path: str, result: Result) -> None:
        self.path, self.result = path, result
        self.bodies: list = []              # (object, shape or mesh, Body)
        self.colors: dict = {}              # name of an object: a colour or None for each of its faces
        self.instances = 0
        self.missing = list(result.missing)
        self.root = None

    @property
    def complete(self) -> bool:
        return not self.missing

    def miss(self, text: str) -> None:
        if text not in self.missing:
            self.missing.append(text)

    def text(self) -> str:
        result = self.result
        kinds = [body.kind for _o, _g, body in self.bodies]
        counts = [f"{kinds.count(k)} {name}" for k, name in (("solid", "solid(s)"), ("sheet", "sheet body(ies)"),
                                                             ("facets", "body(ies) of facets")) if k in kinds]
        lines = [f"{Path(self.path).name}: {result.format}{', ' + result.version if result.version else ''}"]
        if not self.complete:
            lines.append("INCOMPLETE: parts of this file could not be read. See the list below.")
        lines.append("Read: " + ", ".join(counts)
                     + (f"; {self.instances} component(s), {len(result.files)} file(s)" if self.instances else ""))
        for obj, got, body in self.bodies[:LISTED]:
            box = got.BoundBox
            size = f"{box.XLength:.3f} x {box.YLength:.3f} x {box.ZLength:.3f} mm"
            if body.kind == "facets":
                lines.append(f"  {obj.Label}: {got.CountFacets} triangles, {size}")
            else:
                volume = f"volume {got.Volume:.4f} mm3, " if body.kind == "solid" else ""
                lines.append(f"  {obj.Label}: {len(got.Faces)} faces, {volume}area {got.Area:.4f} mm2, {size}")
        if len(self.bodies) > LISTED:
            lines.append(f"  and {len(self.bodies) - LISTED} more")
        if self.missing:
            lines += ["", "Not read:"] + [f"  - {t}" for t in self.missing]
        if result.notes:
            lines += ["", "Good to know:"] + [f"  - {t}" for t in result.notes]
        if result.format == exchange_read.NX:
            lines += ["", "Sketches, features and expressions of NX are not read; the solids can be edited with "
                          "direct modelling and Recognize Features."]
        return "\n".join(lines)


def _identifier(text: str, fallback: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_]", "_", text).strip("_")
    if not clean:
        return fallback
    return clean if not clean[0].isdigit() else f"{fallback}_{clean}"


def _property(obj, name: str, value, kind: str = "App::PropertyString") -> None:
    if name not in obj.PropertiesList:
        obj.addProperty(kind, name, GROUP, "")
    setattr(obj, name, value)
    obj.setEditorMode(name, 1)


class _Builder:
    """Puts the components of a result into a document."""

    def __init__(self, doc, report: Report) -> None:
        self.doc, self.report, self.result = doc, report, report.result
        self.assembly = bool(self.result.root.children)
        self.store = None
        self.parts: dict = {}
        self.copies: list = []              # keeps mirrored copies alive: ``parts`` goes by identity
        total = len(self.result.bodies)
        self.progress = App.Base.ProgressIndicator() if total > 1 and hasattr(App.Base, "ProgressIndicator") else None
        if self.progress:
            self.progress.start("Building bodies", total)

    def run(self):
        root = self.result.root
        try:
            if self.assembly:
                made = self._assembly(root)
            else:
                made = self._part(root, None)
        finally:
            if self.progress:
                self.progress.stop()
        self.report.root = made
        return made

    # ---- parts
    def _part(self, component: Component, store):
        """The objects of one part; inside an assembly they are made one thing that can be linked."""
        name = component.name or "Part"
        made = []
        for body in component.bodies:
            obj = self._body(body, component)
            if obj is not None:
                made.append(obj)
        if store is None:
            return made[0] if len(made) == 1 else None
        if not made:
            return None
        if len(made) == 1:
            single = made[0]
            single.Label = self._facet_label(name) if single.isDerivedFrom("Mesh::Feature") else name
        else:
            single = self.doc.addObject("App::Part", _identifier(name, "Part"))
            single.Label = name
            for obj in made:
                single.addObject(obj)
        self._store(single)
        self._describe(single, component)
        return single

    def _store(self, obj) -> None:
        """The originals stand in one hidden group; the assembly shows links to them."""
        if self.store is None:
            self.store = self.doc.addObject("App::DocumentObjectGroup", "Parts")
            self.store.Label = "Parts"
        self.store.addObject(obj)
        if App.GuiUp and obj.ViewObject is not None:
            obj.ViewObject.Visibility = False

    @staticmethod
    def _facet_label(name: str) -> str:
        return f"{name} (facets)"

    def _body(self, body, component):
        label = body.name or component.name or "Body"
        safe = _identifier(label, "Body")
        try:
            if body.kind == "facets":
                got = exchange_occt.mesh(body)
                obj = self.doc.addObject("Mesh::Feature", safe)
                obj.Mesh = got
                obj.Label = self._facet_label(label)
            else:
                got, remarks = exchange_occt.shape(body)
                for text in remarks:
                    self.report.miss(f"{label}: {text}")
                if body.kind == "solid" and len(got.Solids) == 1:
                    from . import step_import
                    obj, _raw = step_import.wrap_solid_in_editable_body(self.doc, got, label, safe)
                else:
                    obj = self.doc.addObject("Part::Feature", safe)
                    obj.Shape = got
                    obj.Label = label
        except ExchangeError as err:
            self.report.miss(f"{label}: {err}")
            return None
        finally:
            if self.progress:
                self.progress.next()
        self.report.bodies.append((obj, got, body))
        if body.face_colors:
            colors, unknown = exchange_occt.face_colors(body, got)
            self.report.colors[obj.Name] = colors
            if unknown:
                self.result.note(f"{label}: the colours of {unknown} faces are left out, as these faces cannot be told apart")
        self._describe(obj, component)
        if body.layer is not None and 1 <= body.layer <= 256:
            obj.addProperty("App::PropertyInteger", "NXLayer", "NXStyle", "NX layer number (1..256)")
            obj.NXLayer = body.layer
        if body.density:
            _property(obj, "NXDensity", float(body.density), "App::PropertyFloat")
            obj.setDocumentationOfProperty("NXDensity", "Density in the file, kg/m3")
        return obj

    def _describe(self, obj, component) -> None:
        source = component.source or self.report.path
        _property(obj, "NXSourceFile", Path(source).name)
        _property(obj, "NXContainerFormat", f"{self.result.format} {self.result.version}".strip())
        if component.attributes:
            _property(obj, "NXAttributes", {str(k): str(v) for k, v in component.attributes.items()}, "App::PropertyMap")

    # ---- assemblies
    def _assembly(self, component: Component):
        key = id(component)
        if key in self.parts:
            return self.parts[key]
        if not component.children:
            made = self.parts[key] = self._part(component, True)
            return made
        children = list(component.children)
        if component.bodies:
            # an assembly part with bodies of its own
            own = Component(f"{component.name} (own bodies)", component.bodies, source=component.source)
            children.insert(0, (own, IDENTITY, own.name))
        asm = self.doc.addObject("Assembly::AssemblyObject", _identifier(component.name, "Assembly"))
        asm.Label = component.name or "Assembly"
        self.parts[key] = asm
        asm.addObject(self.doc.addObject("Assembly::JointGroup", "Joints"))
        for child, place, name in children:
            if not is_rigid(place, 1e-4):
                child, place = _baked(child, place), IDENTITY
                self.copies.append(child)
            part = self._assembly(child)
            if part is None:
                continue
            link = asm.newObject("App::Link", _identifier(name, "Component"))
            link.LinkedObject = part
            link.Placement = App.Placement(App.Matrix(*place))
            link.Label = name
            self.report.instances += 1
        self._describe(asm, component)
        if component is not self.result.root:
            self._store(asm)
        return asm


def _baked(component: Component, m) -> Component:
    """A copy of a component with a mirror or a scale worked into its bodies.

    A placement in FreeCAD can turn and move only.  The copy is a part of its own,
    as the opposite hand of a part is in NX.
    """
    out = Component(component.name, attributes=component.attributes, source=component.source, color=component.color)
    for body in component.bodies:
        out.bodies.append(_transformed(body, m))
    for child, place, name in component.children:
        out.children.append((_baked(child, multiply(m, place)), IDENTITY, name))
    return out


def _transformed(body, m):
    from dataclasses import replace

    def move(p):
        return tuple(m[i] * p[0] + m[i + 1] * p[1] + m[i + 2] * p[2] + m[i + 3] for i in (0, 4, 8))

    mirrored = (m[0] * (m[5] * m[10] - m[6] * m[9]) - m[1] * (m[4] * m[10] - m[6] * m[8])
                + m[2] * (m[4] * m[9] - m[5] * m[8])) < 0
    if body.kind == "facets":
        return replace(body, points=[move(p) for p in body.points],
                       triangles=[(a, c, b) if mirrored else (a, b, c) for a, b, c in body.triangles])
    return replace(body, corners=[move(p) for p in body.corners],
                   face_corners=[[move(p) for p in corners] for corners in body.face_corners], matrix=multiply(m, body.matrix or IDENTITY))


# ---- colours, in the window only

def _paint(report: Report) -> None:
    for obj, got, body in report.bodies:
        view = obj.ViewObject
        if view is None or not (body.color or body.face_colors):
            continue
        base = body.color or (0.8, 0.8, 0.8)
        colors = [c or base for c in report.colors.get(obj.Name, ())] or [base]
        views = [view]
        tip = getattr(obj, "Tip", None)
        if tip is not None and tip.ViewObject is not None:
            views.append(tip.ViewObject)
        for item in views:
            try:
                if body.kind == "facets":
                    item.ShapeColor = base
                    item.Transparency = int(round(100 * body.transparency))
                    continue
                look = App.Material()
                shades = []
                for color in colors if item is not view or tip is None else [base]:
                    look = App.Material()
                    look.DiffuseColor = (*color, 1.0)
                    look.Transparency = body.transparency
                    shades.append(look)
                item.ShapeAppearance = tuple(shades)
            except (AttributeError, TypeError, ValueError) as err:
                App.Console.PrintLog(f"NXStyle: colour of {obj.Label} not set: {err}\n")


# ---- the calls FreeCAD makes

def import_into_document(doc, filename: str) -> Report:
    """Read ``filename`` and add what it holds to ``doc``; one step to undo."""
    from . import step_import

    report = Report(filename, exchange_read.read(filename))
    doc.openTransaction("Import CAD File")
    try:
        root = _Builder(doc, report).run()
        if not report.bodies:
            raise ExchangeError(f"Nothing in {Path(filename).name} could be built: " + "; ".join(report.missing[:12]) + ".")
        step_import.record_exchange_meta(doc, filename, source_format=report.result.format)
        holder = doc.getObject(step_import._META_OBJ)
        _property(holder, "NotRead", report.missing, "App::PropertyStringList")
        _property(holder, "Remarks", report.result.notes, "App::PropertyStringList")
        if report.missing and root is not None:
            root.Label = f"{root.Label} (incomplete)"
        doc.recompute()
        if App.GuiUp:
            _paint(report)
        doc.commitTransaction()
    except Exception:
        doc.abortTransaction()
        raise
    return report


def _tell(report: Report) -> None:
    text = report.text()
    if not App.GuiUp:
        App.Console.PrintMessage(text + "\n")
        return
    import FreeCADGui as Gui

    try:
        Gui.SendMsgToActiveView("ViewFit")
    except Exception:
        pass
    if report.missing or report.result.notes:
        from .commands import show_information
        show_information(text)          # writes it to the Report view as well
    else:
        App.Console.PrintMessage(text + "\n")


def insert(filename: str, docname: str):
    """FreeCAD's import: into the document called ``docname``."""
    doc = App.getDocument(docname) if docname in App.listDocuments() else App.newDocument(docname)
    _tell(import_into_document(doc, filename))
    return doc


def open(filename: str):  # noqa: A001  (FreeCAD's name for it)
    """FreeCAD's open: into a new document."""
    if not os.path.isfile(filename):
        raise FileNotFoundError(filename)
    doc = App.newDocument(_identifier(Path(filename).stem, "NX"))
    doc.Label = Path(filename).stem
    try:
        report = import_into_document(doc, filename)
    except Exception:
        App.closeDocument(doc.Name)
        raise
    _tell(report)
    return doc
