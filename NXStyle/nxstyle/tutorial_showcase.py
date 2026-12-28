# SPDX-License-Identifier: LGPL-2.1-or-later
"""Showcase tutorials, our own designs (docs: tutorials/bh.adoc to bk.adoc):

  BH  a fan rotor: a domed hub, a twisted and swept blade through three sections, nine of them round the axis, and
      the ring that joins their tips
  BI  a guide wheel from six loose parts: Fix, Fit with seats, Touch, then the parts list and an exploded view
  BJ  a bearing flange documented with 3D PMI: three datums' worth of sizes, frames and lengths that lay themselves out
  BK  a piston engine: read as a mechanism, driven at 3000 rpm, solved, the piston against its closed form
"""

import math
import os
import time

import FreeCAD as App
import FreeCADGui as Gui

from . import motion_ui
from .qt import QtWidgets

SAME, DIFFERS, FAIL = "same", "differs", "FAILED"
V = App.Vector

# the fan's sizes, mm: hub radius and height, bore radius; per blade section: distance from the axis, chord, angle to
# the plane of rotation, thickness, and how far it leads
HUB, HUB_H, DOME, BORE = 28.0, 18.0, 34.0, 5.0
SECTIONS = ((24.0, 24.0, 52.0, 3.4, 0.0), (52.0, 32.0, 36.0, 2.8, 2.0), (84.0, 40.0, 24.0, 2.2, 4.0))
BLADES, RING, RING_Z = 9, (83.0, 88.0), (-2.0, 24.0)


def _out():
    return os.environ.get("NXSTYLE_TUTORIAL_OUT", "")


def dome_centre():
    """The centre of the dome's arc on the axis: through (HUB, HUB_H) and (0, DOME)."""
    return (DOME ** 2 - HUB ** 2 - HUB_H ** 2) / (2 * (DOME - HUB_H))


def section_curves(chord, angle, thick, lead, height=10.0, bow=0.1):
    """A blade section: two arcs through the same ends, bowed by a tenth of the chord. ((start, middle, end), ...)"""
    a = math.radians(angle)
    c, s = math.cos(a), math.sin(a)

    def at(u, v):
        return u * c - v * s + lead, u * s + v * c + height
    return ((at(-chord / 2, 0), at(0, bow * chord + thick / 2), at(chord / 2, 0)),
            (at(chord / 2, 0), at(0, bow * chord - thick / 2), at(-chord / 2, 0)))


class ShowcaseTutorials:
    """Mixin for tutorial.Replay."""

    # ------------------------------------------------------------- helpers
    def sc_new(self, title, name):
        def new():
            self.tutorial = title
            self._docs_before = set(App.listDocuments())
            self.key("Ctrl+N")
            self.wait = 1200
        new.__name__ = name
        return new

    def sc_named(self, name, call):
        def step():
            call()
        step.__name__ = name
        return step

    def sc_sketch(self, label, key, clicks, geometry, detail):
        """The sketch that has opened: the tool by its key and clicks as a user makes them, then the typed sizes."""
        sk = self.sketch_opened()
        if sk is None:
            raise RuntimeError(f"{label}: no sketch in edit")
        _, tool, n, ended = self.draw_clicks(key, clicks)
        self.add_geometry(sk, geometry)
        self.step(label, f"{key} key + MB1 clicks + MB2; sizes applied as values", DIFFERS if tool and n and ended else FAIL,
                  f"{detail}; tool {tool}, {n} curves drawn")
        self.wait = 300
        return sk

    def sc_finish(self):
        self.key("Ctrl+Q")
        self.wait = 1800

    def sc_part_picture(self, name, **how):
        self.result_picture(name, **how)

    # ------------------------------------------------------------- BH, the fan rotor
    def BH_STEPS(self):
        steps = [self.p_modeling, self.sc_new("BH: A fan rotor with twisted blades", "bh_new"), self.bh_hub,
                 self.bh_hub_plane, self.bh_hub_sketch, self.sc_named("bh_hub_finish", self.sc_finish), self.bh_hub_ok]
        for k in range(len(SECTIONS)):
            for name, call in (("plane", self.bh_datum), ("plane_ok", self.bh_datum_ok), ("sketch", self.bh_section),
                               ("curves", self.bh_curves), ("finish", lambda _k: self.sc_finish())):
                steps.append(self.sc_named(f"bh_section{k + 1}_{name}", lambda call=call, k=k: call(k)))
        return steps + [self.bh_loft, self.bh_loft_ok, self.bh_hide, self.bh_pattern, self.bh_pattern_ok, self.bh_ring,
                        self.bh_ring_plane, self.bh_ring_sketch, self.sc_named("bh_ring_finish", self.sc_finish),
                        self.bh_ring_ok, self.bh_show]

    def bh_hub(self):
        self.wait_for("the new part's Body", lambda: self.body() is not None, 30000)
        self.step("File > New (Ctrl+N), Model template", "Ctrl+N",
                  SAME if set(App.listDocuments()) - self._docs_before and self.body() else FAIL, "")
        Gui.Selection.clearSelection()
        b, self._bh_where = self.click_ribbon("Revolve")
        self.wait = 1500

    def bh_hub_plane(self):
        self.wait_dialog("bh_hub_plane")
        picked = self.pick_in_feature_list("XZ")
        self.mb2_click()
        self.step("Revolve, sketch on the XC-ZC plane", f"ribbon '{self._bh_where} > Revolve', plane row + MB2",
                  SAME if picked else FAIL, f"picked {picked}")
        self.wait = 1500

    def bh_hub_sketch(self):
        import Part
        c = dome_centre()
        r = DOME - c
        top = c + math.sqrt(r * r - BORE ** 2)
        turn = lambda x, z: math.atan2(z - c, x)                                                    # noqa: E731
        geometry = [Part.LineSegment(V(BORE, top, 0), V(BORE, 0, 0)), Part.LineSegment(V(BORE, 0, 0), V(HUB, 0, 0)),
                    Part.LineSegment(V(HUB, 0, 0), V(HUB, HUB_H, 0)),
                    Part.ArcOfCircle(Part.Circle(V(0, c, 0), V(0, 0, 1), r), turn(HUB, HUB_H), turn(BORE, top))]
        self.sc_sketch("The hub's section: bore Ø10, Ø56 x 18, a dome to 34", "L",
                       [(BORE, top), (BORE, 0), (BORE, 0), (HUB, 0), (HUB, 0), (HUB, HUB_H)], geometry,
                       "three lines and an arc")

    def bh_hub_ok(self):
        self.wait_dialog("bh_hub_ok")
        self.mb2_click()
        c = dome_centre()
        r = DOME - c
        top = c + math.sqrt(r * r - BORE ** 2)
        # rings under the dome from the bore to the rim, and the cylinder below them
        dome = 2 * math.pi / 3 * ((r * r - BORE ** 2) ** 1.5 - (r * r - HUB ** 2) ** 1.5) + math.pi * c * (HUB ** 2 - BORE ** 2)
        del top
        self._bh_hub = dome
        self.check_volume("360° about ZC, OK", "Ctrl+Q, MB2 = OK", dome)
        self._bh_axis = self.newest("PartDesign::Revolution").Profile[0]
        self.wait = 600

    def bh_datum(self, k):
        body = self.body()
        plane = next(f for f in body.Origin.OriginFeatures if f.Role == "YZ_Plane")
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(App.ActiveDocument.Name, body.Name, f"{body.Origin.Name}.{plane.Name}.")
        self._bh_where = self.click_dropdown("Datum", "Datum Plane")
        self.wait = 1200

    def bh_datum_ok(self, k):
        self.wait_dialog(f"bh_datum_ok {k}")
        plane = self.newest("PartDesign::Plane")
        field = self.set_quantity("attachmentoffsetz", SECTIONS[k][0])
        self.mb2_click()
        App.ActiveDocument.recompute()
        x = plane.Placement.Base.x
        self._bh_plane = plane
        self.step(f"Datum Plane, At Distance {SECTIONS[k][0]:g} from the YC-ZC plane",
                  f"YZ-plane selected + ribbon '{self._bh_where} > Datum > Datum Plane'; '{field}', MB2 = OK",
                  SAME if abs(x - SECTIONS[k][0]) < 1e-6 and not Gui.Control.activeDialog() else FAIL,
                  f"the plane is at x = {x:.2f} mm")
        self.wait = 500

    def bh_section(self, k):
        self.select_sub(self._bh_plane, "")
        b, self._bh_where = self.click_ribbon("Sketch")
        self.wait = 1500

    def bh_curves(self, k):
        import Part
        x, chord, angle, thick, lead = SECTIONS[k]
        sk = self.sketch_opened()
        if sk is None:
            raise RuntimeError(f"section {k + 1}: no sketch in edit")
        inverse = sk.getGlobalPlacement().inverse()
        flat = lambda p: tuple(inverse.multVec(V(x, p[0], p[1])))[:2]                                # noqa: E731
        curves = [[flat(p) for p in arc] for arc in section_curves(chord, angle, thick, lead)]
        (a, m, b), (_b, m2, _a) = curves
        self.sc_sketch(f"Section {k + 1}: two arcs, chord {chord:g} at {angle:g}°, {thick:g} thick", "L",
                       [a, m, m, b, b, m2, m2, a],
                       [Part.Arc(V(*p, 0), V(*q, 0), V(*r, 0)) for p, q, r in curves],
                       f"the section leads by {lead:g}; both arcs share their ends")
        self._bh_sections = getattr(self, "_bh_sections", []) if k else []
        self._bh_sections.append(sk)

    def bh_loft(self):
        doc, body = App.ActiveDocument, self.body()
        Gui.Selection.clearSelection()
        for s in self._bh_sections:
            Gui.Selection.addSelection(doc.Name, body.Name, f"{s.Name}.")
        b, self._bh_where = self.click_ribbon("Through Curves", tab="Home")
        self.wait = 1500

    def bh_loft_ok(self):
        self.wait_dialog("bh_loft_ok")
        self.view().viewIsometric()
        self.shot("BH_sections.png")
        self.mb2_click()
        App.ActiveDocument.recompute()
        loft = self.newest("PartDesign::AdditiveLoft")
        got = self.solid_volume()
        sections = 1 + len(loft.Sections) if loft is not None else 0
        ok = loft is not None and loft.isValid() and sections == 3 and got > self._bh_hub \
            and len(self.body().Shape.Solids) == 1 and not Gui.Control.activeDialog()
        self._bh_blade = got - self._bh_hub
        self.step("Through Curves: the three sections from the hub outwards, Unite, OK",
                  f"3 sketches selected + ribbon '{self._bh_where} > Through Curves', MB2 = OK", SAME if ok else FAIL,
                  f"{sections} sections; the blade adds {self._bh_blade:.0f} mm^3; one solid. NX asks for each section with "
                  "MB2 between them; here they are selected in order first")
        self.sc_part_picture("BH_blade-part.png")
        self.wait = 500

    def bh_hide(self):
        """The planes have done their work: Hide, as in NX."""
        doc, body = App.ActiveDocument, self.body()
        planes = [o for o in doc.Objects if o.TypeId == "PartDesign::Plane"]
        Gui.Selection.clearSelection()
        for p in planes:
            Gui.Selection.addSelection(doc.Name, body.Name, f"{p.Name}.")
        self.key("Ctrl+B")
        QtWidgets.QApplication.processEvents()
        shown = [p.Label for p in planes if p.ViewObject.Visibility]
        self.step("Hide the three datum planes", "planes selected + Ctrl+B", SAME if planes and not shown else FAIL,
                  f"{len(planes) - len(shown)} of {len(planes)} hidden")
        Gui.Selection.clearSelection()
        self.wait = 300

    def bh_pattern(self):
        self.select_sub(self.newest("PartDesign::AdditiveLoft"), "")
        b, self._bh_where = self.click_ribbon("Circular Pattern")
        self.wait = 1500

    def bh_pattern_ok(self):
        self.wait_dialog("bh_pattern_ok")
        panel = self.feature_panel("Pattern Feature")
        axis = self.pick_origin(panel, "axis", "Z_Axis") if panel else None
        count = self.set_spin("nxPatternCount", BLADES)
        if panel:
            panel._poll(force=True)
        pat = self.newest("PartDesign::PolarPattern")
        if pat is None or pat.Occurrences != BLADES:
            Gui.Control.closeDialog()
            raise RuntimeError(f"pattern count not set: {self.pattern_state()}")
        self.mb2_click()
        self.check_volume(f"Pattern Feature, Circular: ZC axis, {BLADES} over 360°, OK",
                          f"blade selected + ribbon '{self._bh_where} > Circular Pattern'; axis '{axis}', '{count}' = "
                          f"{BLADES}, MB2 = OK", self._bh_hub + BLADES * self._bh_blade)
        self.wait = 600

    def bh_ring(self):
        Gui.Selection.clearSelection()
        self._bh_before = self.solid_volume()
        b, self._bh_where = self.click_ribbon("Revolve")
        self.wait = 1500

    def bh_ring_plane(self):
        self.wait_dialog("bh_ring_plane")
        picked = self.pick_in_feature_list("XZ")
        self.mb2_click()
        self.step("Revolve again, on the XC-ZC plane", "plane row + MB2", SAME if picked else FAIL, f"picked {picked}")
        self.wait = 1500

    def bh_ring_sketch(self):
        import Part
        (r0, r1), (z0, z1) = RING, RING_Z
        p = [(r0, z0), (r1, z0), (r1, z1), (r0, z1)]
        self.sc_sketch("The ring's section: Ø166 to Ø176, from -2 to 24", "R", [p[0], p[2]],
                       [Part.LineSegment(V(*p[i], 0), V(*p[(i + 1) % 4], 0)) for i in range(4)], "a rectangle")

    def bh_ring_ok(self):
        self.wait_dialog("bh_ring_ok")
        self.mb2_click()
        App.ActiveDocument.recompute()
        got, shape = self.solid_volume(), self.body().Shape
        ring = math.pi * (RING[1] ** 2 - RING[0] ** 2) * (RING_Z[1] - RING_Z[0])
        box = shape.optimalBoundingBox(False)              # the shape's own; the plain one follows the display mesh
        # the blade tips end inside the ring: it adds its own volume less what they fill
        ok = len(shape.Solids) == 1 and shape.isValid() and 0.93 * ring < got - self._bh_before < ring and \
            abs(box.XLength - 2 * RING[1]) < 0.1 and abs(box.YLength - 2 * RING[1]) < 0.1 and not Gui.Control.activeDialog()
        self.step("360°, Unite, OK: one solid", "Ctrl+Q, MB2 = OK", SAME if ok else FAIL,
                  f"the ring alone is {ring:.0f} mm^3, the part grew by {got - self._bh_before:.0f}: the blade tips are inside "
                  f"it. {len(shape.Solids)} solid, {box.XLength:.1f} x {box.YLength:.1f} x {box.ZLength:.1f} mm")
        self.wait = 600

    def bh_show(self):
        App.ActiveDocument.saveAs(os.path.join(_out(), "FanRotor.FCStd"))
        Gui.Selection.clearSelection()
        self.view().viewIsometric()
        self.fit()
        self.check_drawn("The finished rotor is shown in the graphics window", "BH_fan.png")
        self.shot("BH_window.png")

    # ------------------------------------------------------------- BI, the guide wheel
    def BI_STEPS(self):
        from .samples import APART
        return [self.p_modeling, self.bi_open, self.bi_fix, self.bi_axle, self.bi_bush, self.bi_bush2, self.bi_wheel,
                self.bi_touch, self.bi_nut, self.bi_check, self.bi_bom, self.bi_bom_ok] + \
               [self.sc_named(f"bi_explode{k + 1}", lambda k=k: self.bi_explode(k)) for k in range(len(APART))] + \
               [self.bi_restore, self.bi_end]

    def bi_comp(self, label):
        return next(o for o in self.g_links() if o.Label == label)

    def bi_face(self, label, test):
        """(component, 'FaceN', a point on it): test gets the face as the part has it, in the part's own coordinates."""
        comp = self.bi_comp(label)
        for i, f in enumerate(comp.LinkedObject.Shape.Faces, 1):
            if test(f):
                p = f.valueAt(*[(a + b) / 2 for a, b in zip(f.ParameterRange[::2], f.ParameterRange[1::2])])
                return comp, f"Face{i}", comp.Placement.multVec(p)
        raise RuntimeError(f"{label}: no such face")

    @staticmethod
    def bi_cylinder(radius, side=0):
        return lambda f: type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - radius) < 1e-6 and \
            (not side or f.CenterOfMass.y * side > 0)

    @staticmethod
    def bi_flat(axis, at):
        return lambda f: type(f.Surface).__name__ == "Plane" and abs(getattr(f.normalAt(0, 0), axis)) > 0.999 and \
            abs(getattr(f.CenterOfMass, axis) - at) < 1e-6

    def bi_pick(self, *faces):
        asm = self.assembly()
        Gui.Selection.clearSelection()
        for comp, sub, p in faces:
            Gui.Selection.addSelection(App.ActiveDocument.Name, asm.Name, f"{comp.Name}.{sub}", p.x, p.y, p.z)
            QtWidgets.QApplication.processEvents()
        self.qwait(300)

    def qwait(self, ms):
        from .tutorial import qtest
        qtest().qWait(ms)

    def bi_command(self, label, faces, shot=None, fill=None):
        """Pick, start the command, MB2 = OK. Returns (new constraints, where, the dialog's message)."""
        from . import assembly_host as host, feature_ui
        before = {j.Name for j in host.joints(self.assembly())}
        self.bi_pick(*faces)
        _b, where = self.click_ribbon(label, tab="Assemblies")
        self.wait_for(f"the {label} dialog", lambda: feature_ui.current() is not None, 10000)
        panel = feature_ui.current()
        if panel is None:
            return [], where, "no dialog"
        if fill:
            fill(panel)
        self.qwait(400)
        if shot:
            self.shot(shot)
        message = str(getattr(panel, "error", "") or "")
        self.mb2_click()
        self.qwait(400)
        if panel.open:
            panel.cancel()
            message = message or "MB2 did not close the dialog"
        App.ActiveDocument.recompute()
        return [j for j in host.joints(self.assembly()) if j.Name not in before], where, message

    def bi_open(self):
        self.tutorial = "BI: A guide wheel, assembled and exploded"
        before = set(App.listDocuments())
        _b, where = self.click_ribbon("Guide Wheel Parts", tab="Assemblies")
        self.qwait(500)
        new = sorted(set(App.listDocuments()) - before)
        names = [o.Label for o in self.g_links()] if new and self.assembly() is not None else []
        self.step("Open the loose parts: bracket, wheel, two bushes, axle, cap nut", f"ribbon '{where} > Guide Wheel Parts'",
                  DIFFERS if len(names) == 6 else FAIL, f"components {names}, no constraints yet. In NX: File > New > "
                  "Assembly, then Add Component for each part")
        self.sc_part_picture("BI_parts-part.png", finishes=self.bi_finishes())
        self.wait = 500

    @staticmethod
    def bi_finishes():
        from . import samples
        return samples.GUIDE_WHEEL

    def bi_fix(self):
        from . import assembly_host as host
        comp = self.bi_comp("Bracket")

        def fill(panel):
            panel.type_list.setCurrentIndex(panel.type_list.findData("Fix"))
            panel._type_chosen("Fix")
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(App.ActiveDocument.Name, self.assembly().Name, f"{comp.Name}.")
        self.qwait(300)
        from . import feature_ui
        _b, where = self.click_ribbon("Assembly Constraints", tab="Assemblies")
        self.wait_for("the Assembly Constraints dialog", lambda: feature_ui.current() is not None, 10000)
        panel = feature_ui.current()
        fill(panel)
        if not panel.picks["fixed"]:
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(App.ActiveDocument.Name, self.assembly().Name, f"{comp.Name}.")
        self.qwait(400)
        self.mb2_click()
        self.qwait(300)
        if panel.open:
            panel.cancel()
        self.step("Assembly Constraints, Fix: the bracket", f"ribbon '{where} > Assembly Constraints', Type Fix, bracket "
                  "picked, MB2 = OK", SAME if host.is_fixed(self.assembly(), comp) else FAIL, "")
        self.wait = 300

    def bi_fit(self, label, faces, want, shot=None):
        made, where, message = self.bi_command("Fit", faces, shot)
        self.step(label, f"{', '.join(f'{c.Label} {s}' for c, s, _p in faces)} picked + ribbon '{where} > Fit', MB2 = OK",
                  SAME if len(made) == want else FAIL, "; ".join(j.Label for j in made) or message)
        self.wait = 300
        return made

    def bi_axle(self):
        from .samples import WHEEL as d
        r, ear = d["axle"] / 2, d["gap"] / 2 + d["ear"]
        self.bi_fit("Fit: the axle in the front ear, its head against the ear",
                    [self.bi_face("Axle", self.bi_cylinder(r)), self.bi_face("Bracket", self.bi_cylinder(r, -1)),
                     self.bi_face("Axle", self.bi_flat("z", 0.0)), self.bi_face("Bracket", self.bi_flat("y", -ear))], 2,
                    "BI_fit.png")

    def bi_bushes(self, label, side):
        from .samples import WHEEL as d
        r, half = d["bush"] / 2, d["wheel"] / 2
        self.bi_fit(f"Fit: the {label.lower()} in the wheel, its flange against the wheel",
                    [self.bi_face(label, self.bi_cylinder(r)), self.bi_face("Wheel", self.bi_cylinder(r)),
                     self.bi_face(label, self.bi_flat("z", 0.0)), self.bi_face("Wheel", self.bi_flat("x", side * half))], 2)

    def bi_bush(self):
        self.bi_bushes("Bush", -1)

    def bi_bush2(self):
        self.bi_bushes("Second Bush", 1)

    def bi_wheel(self):
        from .samples import WHEEL as d
        self.bi_fit("Fit: the wheel on the axle", [self.bi_face("Wheel", self.bi_cylinder(d["bush"] / 2)),
                                                   self.bi_face("Axle", self.bi_cylinder(d["axle"] / 2))], 1)

    def bi_touch(self):
        from .samples import WHEEL as d
        t = (d["gap"] - d["wheel"]) / 2
        faces = [self.bi_face("Bush", self.bi_flat("z", -t)), self.bi_face("Bracket", self.bi_flat("y", -d["gap"] / 2))]
        made, where, message = self.bi_command("Touch/Align", faces)
        self.step("Touch: the bush's flange to the inside of the ear", f"two faces picked + ribbon '{where} > Touch/Align', "
                  "MB2 = OK", SAME if len(made) == 1 else FAIL, "; ".join(j.Label for j in made) or message)
        self.wait = 300

    def bi_nut(self):
        from .samples import WHEEL as d
        r, ear = d["axle"] / 2, d["gap"] / 2 + d["ear"]
        self.bi_fit("Fit: the cap nut behind the back ear",
                    [self.bi_face("Cap Nut", self.bi_cylinder(r)), self.bi_face("Bracket", self.bi_cylinder(r, 1)),
                     self.bi_face("Cap Nut", self.bi_flat("z", 0.0)), self.bi_face("Bracket", self.bi_flat("y", ear))], 2)

    def bi_check(self):
        import Part
        from .samples import WHEEL as d
        shapes = {o.Label: Part.getShape(o) for o in self.g_links()}
        names = list(shapes)
        clash = [(a, b) for i, a in enumerate(names) for b in names[i + 1:] if shapes[a].common(shapes[b]).Volume > 1e-3]
        c = shapes["Wheel"].BoundBox.Center
        ok = not clash and abs(c.y) < 1e-3 and abs(c.z - d["axis"]) < 1e-3
        self.step("The assembled guide wheel: nothing overlaps, the wheel in the middle", "the parts' solids compared",
                  SAME if ok else FAIL, f"wheel at y = {c.y:.3f}, z = {c.z:.3f} mm; overlapping pairs: {clash or 'none'}")
        Gui.Selection.clearSelection()
        self.view().viewIsometric()
        self.fit()
        self.check_drawn("It is shown in the graphics window", "BI_drawn.png")
        self.sc_part_picture("BI_assembled-part.png", finishes=self.bi_finishes())
        self.shot("BI_window.png")
        self.wait = 300

    def bi_bom(self):
        self._bi_sheets = {o.Name for o in App.ActiveDocument.Objects if o.isDerivedFrom("Spreadsheet::Sheet")}
        _b, self._bi_where = self.click_ribbon("Bill of Materials", tab="Assemblies")
        self.wait = 1200

    def bi_bom_ok(self):
        self.wait_dialog("bi_bom")
        self.mb2_click()
        self.qwait(400)
        if Gui.Control.activeDialog():
            from .navigation import accept_task_dialog
            accept_task_dialog()
            self.qwait(300)
        App.ActiveDocument.recompute()
        sheet = next((o for o in App.ActiveDocument.Objects if o.isDerivedFrom("Spreadsheet::Sheet")
                      and o.Name not in self._bi_sheets), None)
        cells = {}
        for cell in (sheet.getNonEmptyCells() if sheet is not None else []):
            cells[cell] = str(sheet.get(cell))
        text = " | ".join(cells.values())
        ok = all(n in text for n in ("Bracket", "Wheel", "Bush", "Axle", "Cap Nut"))
        self.step("Bill of Materials: five part numbers, the bush twice", f"ribbon '{self._bi_where} > Bill of Materials', OK",
                  DIFFERS if ok else FAIL, f"{text[:300]}. A spreadsheet; NX puts the parts list on the drawing")
        self.wait = 300

    def bi_explode(self, k):
        """One move of the exploded view: pick the parts, Exploded View, Direction and Distance, MB2."""
        from . import assembly_host as host, feature_ui
        from .samples import APART
        names, axis, distance = APART[k]
        if not k:
            self._bi_home = {o.Name: App.Placement(o.Placement) for o in self.g_links()}
        doc, asm = App.ActiveDocument, self.assembly()
        before = {o.Label: App.Vector(o.Placement.Base) for o in self.g_links()}
        Gui.Selection.clearSelection()
        for name in names:
            Gui.Selection.addSelection(doc.Name, asm.Name, f"{self.bi_comp(name).Name}.")
        self.qwait(300)
        _b, where = self.click_ribbon("Exploded View", tab="Assemblies")
        self.wait_for("the Exploded View dialog", lambda: feature_ui.current() is not None, 10000)
        panel = feature_ui.current()
        kind = panel.kind
        way = panel.fields["Way"]
        way.setCurrentIndex(way.findData(axis))
        panel._chosen()
        panel.fields["Distance"].set_value_mm(distance)
        self.qwait(600)
        if k == len(APART) - 1:
            self.shot("BI_explode.png")
        said = f"{panel.error or 'no error'}; picks { {k: [p.label for p in v] for k, v in panel.picks.items() if v} }"
        self.mb2_click()
        self.qwait(500)
        if panel.open:
            panel.cancel()
        moved = {o.Label: getattr(o.Placement.Base - before[o.Label], axis.lower()) for o in self.g_links()}
        ok = len(host.exploded_views(asm)) == 1 and kind == ("Edit" if k else "New") + " Exploded View" and \
            all(abs(d - (distance if n in names else 0.0)) < 1e-3 for n, d in moved.items())
        self.step(f"{'Edit' if k else 'New'} Exploded View: {' and '.join(n.lower() for n in names)} {distance:g} along {axis}C",
                  f"picked + ribbon '{where} > Exploded View', type {kind}, Along {axis}, Distance {distance:g}, MB2 = OK",
                  SAME if ok else FAIL, f"moved {', '.join(n for n, d in moved.items() if abs(d) > 1e-3)}" + ("" if ok else f"; {said}; {moved}"))
        Gui.Selection.clearSelection()
        if k == len(APART) - 1:
            self.sc_part_picture("BI_exploded-part.png", finishes=self.bi_finishes())
        self.wait = 300
    def bi_restore(self):
        from . import feature_ui
        Gui.Selection.clearSelection()
        self.qwait(300)
        _b, where = self.click_ribbon("Exploded View", tab="Assemblies")
        self.wait_for("the Exploded View dialog", lambda: feature_ui.current() is not None, 10000)
        panel = feature_ui.current()
        kind = panel.kind if panel is not None else ""
        self.qwait(600)                                    # a user looks at the dialog before the click
        self.mb2_click()
        self.qwait(600)
        if panel is not None and panel.open:
            panel.cancel()
        App.ActiveDocument.recompute()
        back = all(self.same_place(o.Placement, self._bi_home[o.Name], 1e-3) for o in self.g_links())
        self.step("Restore Assembly: everything goes back", f"ribbon '{where} > Exploded View' with nothing picked, MB2 = OK",
                  SAME if back and kind == "Saved Exploded View" else FAIL, f"dialog on {kind}; back in place {back}")
        self.wait = 300

    def bi_end(self):
        App.ActiveDocument.saveAs(os.path.join(_out(), "GuideWheel.FCStd"))
        self.wait = 300

    # ------------------------------------------------------------- BJ, the bearing flange
    def BJ_STEPS(self):
        return [self.p_modeling, self.bj_open, self.sc_named("bj_standard", self.t_tolerancing), self.bj_datum_a,
                self.bj_flatness, self.bj_bore,
                self.bj_datum_b, self.bj_square, self.bj_boss, self.bj_runout, self.bj_holes, self.bj_position,
                self.bj_height, self.bj_thick, self.bj_clean, self.bj_plan, self.bj_views]

    def bj_open(self):
        self.tutorial = "BJ: A bearing flange documented with 3D PMI"
        before = set(App.listDocuments())
        _b, where = self.click_ribbon("Bearing Flange", tab="PMI")
        self.qwait(500)
        new = sorted(set(App.listDocuments()) - before)
        self._bj_body = self.body() if new else None
        ok = self._bj_body is not None and len(self._bj_body.Shape.Solids) == 1
        self.step("Open the part: Ø100 x 12, a Ø56 boss to 40, a Ø35 bore, six Ø9 holes on Ø80",
                  f"ribbon '{where} > Bearing Flange'", DIFFERS if ok else FAIL, "an ordinary Body with its features, no PMI yet")
        self.wait = 500

    def bj_faces(self, what):
        from .samples import FLANGE as d
        find = {"under": self.p_plane_at("z", 0.0), "top": self.p_plane_at("z", d["height"]),
                "plate": self.p_plane_at("z", d["thick"]), "bore": self.p_cylinder(d["bore"] / 2),
                "boss": self.p_cylinder(d["boss"] / 2)}
        shape = self._bj_body.Shape
        if what == "hole":
            return [f"Face{i}" for i, f in enumerate(shape.Faces, 1) if self.p_cylinder(d["hole"] / 2)(f)][:1]
        return [self.p_face(self._bj_body, find[what])]

    def bj_pmi(self, label, picks, ribbon, fill, check, how):
        from . import pmi_ui
        doc = App.ActiveDocument
        before = {o.Name for o in pmi_ui.all_pmi(doc)}
        faces = [f for p in picks for f in self.bj_faces(p)]
        self.p_select([(self._bj_body, f) for f in faces])
        _b, where = self.click_ribbon(ribbon, tab="PMI")
        QtWidgets.QApplication.processEvents()
        filled = fill()
        place = self.p_widget(QtWidgets.QCheckBox, "placeAtClick")
        self.mb2_click()
        QtWidgets.QApplication.processEvents()
        doc.recompute()
        new = [o for o in pmi_ui.all_pmi(doc) if o.Name not in before]
        o = new[-1] if new else None
        ok = bool(filled) and o is not None and check(o) and not Gui.Control.activeDialog()
        self.step(label, f"{', '.join(picks)} selected + ribbon '{where} > {ribbon}'; {how}; MB2 = OK",
                  SAME if ok else FAIL, (o.Callout if o is not None else "no PMI made"))
        del place
        self.wait = 300
        return o

    def bj_datum(self, face, letter, what):
        self.bj_pmi(f"Datum Feature Symbol {letter}: {what}", [face], "Datum Feature Symbol",
                    lambda: self.p_type("datumLetter", letter), lambda o: o.Letter == letter, f"letter {letter}")

    def bj_frame(self, label, face, characteristic, tol, datums=(), diameter=False, modifier=None):
        def fill():
            combo = self.p_widget(QtWidgets.QComboBox, "characteristic")
            i = next((k for k in range(combo.count()) if combo.itemText(k).lower() == characteristic), -1)
            combo.setCurrentIndex(i)
            if diameter:
                self.p_check("zoneDiameter")
            self.p_type("tolerance", tol)
            if modifier:
                self.set_combo("materialCondition", modifier)
            for k, d in enumerate(datums):
                self.p_type(f"datum{k + 1}", d)
            return i >= 0
        return self.bj_pmi(label, [face], "Feature Control Frame", fill,
                           lambda o: o.Characteristic.lower() == characteristic and abs(o.Tolerance - float(tol)) < 1e-12,
                           f"{characteristic}, {'Ø' if diameter else ''}{tol}" +
                           (f", datum {'|'.join(datums)}" if datums else ""))

    def bj_size(self, label, face, how, starts, fill):
        return self.bj_pmi(label, [face], "Rapid Dimension", fill, lambda o: o.Callout.startswith(starts), how)

    def bj_datum_a(self):
        self.bj_datum("under", "A", "the mounting face")

    def bj_flatness(self):
        self.bj_frame("Flatness 0.03 of the mounting face", "under", "flatness", "0.03")

    def bj_bore(self):
        self.bj_size("Rapid Dimension: the bore Ø35 H7 with the envelope Ⓔ", "bore", "'H7' typed, Envelope ticked",
                     "Ø35.000 H7", lambda: self.p_type("fit", "H7") and self.p_check("envelope"))

    def bj_datum_b(self):
        self.bj_datum("bore", "B", "the bore's axis")

    def bj_square(self):
        self.bj_frame("Perpendicularity of the bore Ø0.02 to A", "bore", "perpendicularity", "0.02", ["A"], True)

    def bj_boss(self):
        self.bj_size("Rapid Dimension: the boss Ø56 h8", "boss", "'h8' typed", "Ø56.000 h8", lambda: self.p_type("fit", "h8"))

    def bj_runout(self):
        self.bj_frame("Circular runout of the boss 0.05 to B", "boss", "circular runout", "0.05", ["B"])

    def bj_holes(self):
        self.bj_size("Rapid Dimension: six holes Ø9 H13", "hole", "Quantity 6, 'H13' typed", "6X Ø9.000 H13",
                     lambda: self.p_spin("quantity", 6) and self.p_type("fit", "H13"))

    def bj_position(self):
        self.bj_frame("Position of the holes Ø0.2 to A and B", "hole", "position", "0.2", ["A", "B"], True)

    def bj_length(self, label, picks, nominal, up, down):
        def fill():
            return self.p_spin("upperDeviation", up) and self.p_spin("lowerDeviation", down)
        self.bj_pmi(label, picks, "Rapid Dimension", fill, lambda o: abs(o.Nominal - nominal) < 1e-9, f"±{up:g} typed")

    def bj_height(self):
        self.bj_length("Rapid Dimension: the height 40 ±0.1", ["under", "top"], 40.0, 0.1, 0.1)

    def bj_thick(self):
        self.bj_length("Rapid Dimension: the flange 12 ±0.05", ["under", "plate"], 12.0, 0.05, 0.05)

    def bj_clean(self):
        """What a drafter would send back, measured on what is drawn."""
        from . import pmi_draw, pmi_layout as pl, pmi_ui
        doc = App.ActiveDocument
        faults, drawn = [], []
        for p in pmi_ui.all_pmi(doc):
            s = pmi_draw.scene(p)
            if s is None:
                faults.append(f"{p.Label} is not drawn")
                continue
            plane = s["plane"]
            rect = pl.rect_at(plane.flat(s["label"]), s["size"])
            if pl.overlap(rect, pmi_draw.flat_box(doc, plane)[0]):
                faults.append(f"{p.Label} lies over the part")
            for q, key, other in drawn:
                if key == plane.key and pl.overlap(rect, other):
                    faults.append(f"{p.Label} and {q} overlap")
            drawn.append((p.Label, plane.key, rect))
        planes = sorted({str(p.AnnotationPlane) for p in pmi_ui.all_pmi(doc)})
        self.step("The labels have laid themselves out", "nothing moved by hand", SAME if not faults else FAIL,
                  f"{len(drawn)} PMI in the {' and '.join(planes)} planes; " + ("; ".join(faults) or "no label over the part "
                  "or another label") + ". Click or drag one to move it; Arrange Labels lays them out again")
        Gui.Selection.clearSelection()
        self.view().viewIsometric()
        self.fit()
        self.check_drawn("The flange with its PMI in the graphics window", "BJ_drawn.png")
        self.sc_part_picture("BJ_pmi-part.png")
        self.shot("BJ_window.png")
        self.wait = 300

    def bj_plan(self):
        _b, where = self.click_ribbon("Inspection Plan", tab="PMI")
        QtWidgets.QApplication.processEvents()
        text = self.p_info_text()
        ok = "35" in text and "position" in text.lower()
        self.step("Inspection Plan: every characteristic with its limits", f"ribbon '{where} > Inspection Plan'",
                  DIFFERS if ok else FAIL, "the balloons on the labels are the plan's numbers")
        self.p_shot_info("BJ_plan.png")
        self.p_close_info()
        Gui.Selection.clearSelection()
        self.sc_part_picture("BJ_balloons-part.png")
        self.wait = 300

    def bj_views(self):
        """The same labels square on, plane by plane."""
        self.sc_part_picture("BJ_front-part.png", look="Front")
        self.sc_part_picture("BJ_top-part.png", look="Top")
        App.ActiveDocument.saveAs(os.path.join(_out(), "BearingFlange.FCStd"))
        self.wait = 300

    # ------------------------------------------------------------- BK, the piston engine
    BK_RPM = 3000.0

    def BK_STEPS(self):
        return [self.p_modeling, self.bk_app, self.bk_example, self.bk_check, self.bk_solution, self.bk_driver, self.bk_solve,
                self.bk_solved, self.bk_play, self.bk_graph, self.bd_end]

    def bk_app(self):
        self.tutorial = "BK: A piston engine at 3000 rpm (Motion)"
        self.mo_app()

    def bk_example(self):
        before = set(App.listDocuments())
        _b, where = self.click_ribbon("Piston Engine")
        self.qwait(500)
        new = sorted(set(App.listDocuments()) - before)
        self._bd_doc = new[0] if new else ""
        doc = App.ActiveDocument
        self.step("Open the engine: crank radius 25, rod 88, piston Ø44, steel", where,
                  DIFFERS if new and doc.getObject("Piston") else FAIL,
                  "an assembly of four parts with Revolute joints Main, BigEnd and SmallEnd and a Slider, Cylinder")
        Gui.Selection.clearSelection()
        self.sc_part_picture("BK_engine-part.png", finishes={"Crankcase": "blue", "Crankshaft": "steel", "Rod": "orange",
                                                             "Piston": "brass"})
        self.wait = 500

    def bk_check(self):
        _b, where = self.click_ribbon("Mechanism Check")
        text = self.mo_information()
        self.step("What moves: links, joints, degrees of freedom", where, SAME if "1 degree(s) of freedom" in text else FAIL,
                  " ".join(text.split())[:700])
        self.mo_close()
        self.wait = 300

    def bk_solution(self):
        _b, where = self.click_ribbon("Solution")
        self.mo_field("duration").setValue(0.04)
        self.mo_field("steps").setValue(360)
        how = self.mo_ok()
        sim = motion_ui.current(quiet=True)
        self.step("Solution: 0.04 s in 360 steps, two turns", f"{where}; {how} = OK",
                  SAME if sim and sim.Steps == 360 else FAIL, "")
        self.wait = 300

    def bk_driver(self):
        doc = App.ActiveDocument
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "Main")
        _b, where = self.click_ribbon("Driver")
        joint = self.mo_field("Joint").currentText()
        self.mo_field("Velocity").setValue(6 * self.BK_RPM)
        self.mo_shot("BK_driver.png")
        how = self.mo_ok()
        drivers = [o for o in doc.Objects if o.Name.startswith("MotionDriver")]
        self.step("Driver on the main bearing: constant, 18000 degrees per second", f"joint Main selected; {where}; {how} = OK",
                  SAME if joint == "Main" and len(drivers) == 1 else FAIL, f"joint {joint}")
        self.wait = 300

    def bk_solve(self):
        self._bd_begin = time.monotonic()
        _b, self._bd_where = self.click_ribbon("Solve")
        self.mo_wait()
        self.wait = 300

    def bk_solved(self):
        from .motion_examples import ENGINE, piston_height
        s, text = self.mo_result(), self.mo_information()
        if s is None:
            self.step("Solve", self._bd_where, FAIL, text)
            return
        turn, move = s.coordinate(0), s.coordinate(3, "tz")
        start = math.radians(55.0)
        # the driver may turn either way about Y: take the sign that fits best
        off = min((max(abs(abs(1000 * m) - abs(piston_height(start + way * t) - piston_height(start)))
                       for t, m in zip(turn, move)), way) for way in (1, -1))
        stroke = 1000 * (max(move) - min(move))
        ok = off[0] < 0.01 and abs(stroke - 2 * ENGINE["crank"]) < 0.02
        self.step("Solve: the piston against its closed form", self._bd_where, SAME if ok else FAIL,
                  f"{time.monotonic() - self._bd_begin:.0f} s, mostly compiling. Stroke {stroke:.3f} mm, twice the crank radius "
                  f"is {2 * ENGINE['crank']:g}; at no time more than {off[0]:.4f} mm from r sin a + sqrt(l^2 - r^2 cos^2 a). "
                  f"{' '.join(text.split())[:400]}")
        self.mo_close()
        self.mo_field("animationSlider").setValue(90)
        self.mo_shot("BK_animation.png")
        self.wait = 300

    def bk_play(self):
        shaft = App.ActiveDocument.getObject("Crankshaft")
        self.mo_field("animationSlider").setValue(0)
        start = App.Placement(shaft.Placement)
        self.mo_field("animationSpeed").setValue(0.02)
        self.mo_field("animationPlay").click()
        turned, end = 0.0, time.monotonic() + 25
        while self.mo_field("animationPlay").isChecked() and time.monotonic() < end:
            self.qwait(30)
            turned = max(turned, math.degrees(shaft.Placement.Rotation.multiply(start.Rotation.inverted()).Angle))
        frame = self.mo_field("animationSlider").value()
        motion_ui.shown["panel"].reject()
        back = shaft.Placement.isSame(start, 1e-9)
        self.step("Animation: Play at a fiftieth of the speed, then Close", "Animation panel: speed 0.02, Play, Close",
                  SAME if frame > 100 and turned > 90 and back else FAIL,
                  f"played to frame {frame}; closing put the parts back: {back}")
        self.wait = 300

    def bk_graph(self):
        window = motion_ui.graph()
        window.choose({"Cylinder displacement", "Main driver torque"})
        QtWidgets.QApplication.processEvents()
        window.canvas.draw()
        try:
            window.grab().save(os.path.join(_out(), "BK_graph.png"))
        except Exception as e:
            self.info["BK_graph.png"] = str(e)
        units = sorted(a.get_ylabel() for a in window.figure.axes)
        self.step("Graph: the piston's travel and the torque at the crankshaft", "ribbon 'Home > Analysis > Graph', two "
                  "quantities ticked", SAME if units == ["N m", "mm"] else FAIL, f"axes {units}")
        window.close()
        self.wait = 300
