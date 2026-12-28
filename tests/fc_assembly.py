# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 6 Assembly management in a real FreeCAD (run with freecadcmd):

    NXSTYLE_OUT=folder freecadcmd tests/fc_assembly.py

Builds a 3-component assembly (plate, pin, block) plus a patterned bolt and
checks, against FreeCAD 1.1.4 semantics measured in the tranche probes:
computed DOF counts, Touch/Align inference, Fit (cylindrical pair + seat),
Center, the silently-dropped Parallel and a contradicting Distance reported
conflicting (not satisfied), a duplicate reported redundant, suppress/delete/
edit from the navigator operations, component pattern placements (linear and
circular, edit round-trip), WAVE linker types/update/broken-link, exploded
distance + tracelines + drawing view, component suppress/replace/occurrence
attributes, and quantities. Prints PASS/FAIL lines to results.txt.
"""

import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import assembly_core as core  # noqa: E402
from nxstyle import assembly_host as host  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line, flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def close(a, b, tol=1e-6):
    return abs(a - b) <= tol


def picks_in_either_order():
    """Fit and Center with the faces picked in any order: the free part moves, the fixed one stays, one undo step."""
    def build():
        doc = App.newDocument("Order")
        doc.UndoMode = 1
        asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
        asm.newObject("Assembly::JointGroup", "Joints")
        plate = doc.addObject("Part::Feature", "PlateSrc")
        plate.Shape = Part.makeBox(40, 40, 5).cut(Part.makeCylinder(4, 5, App.Vector(28, 12, 0)))
        pin = doc.addObject("Part::Cylinder", "PinSrc")
        pin.Radius, pin.Height = 4, 20
        block = doc.addObject("Part::Box", "BlockSrc")
        doc.recompute()
        links = []
        for name, src, at in (("Plate", plate, (0, 0, 0)), ("Pin", pin, (60, 10, 3)), ("Block", block, (3, 15, 30))):
            comp = doc.addObject("App::Link", name)
            comp.LinkedObject = src
            comp.Placement.Base = App.Vector(*at)
            asm.addObject(comp)
            links.append(comp)
        doc.recompute()
        host.fix_component(doc, asm, links[0])
        return doc, asm, links

    def face(comp, wanted):
        return next(f"Face{i}" for i, f in enumerate(comp.LinkedObject.Shape.Faces, 1) if wanted(f))

    def round_face(comp):
        return face(comp, lambda f: isinstance(f.Surface, Part.Cylinder))

    def side(comp, x):
        return face(comp, lambda f: isinstance(f.Surface, Part.Plane) and close(f.CenterOfMass.x, x))
    for pin_first in (True, False):
        doc, asm, (plate, pin, _block) = build()
        steps = len(doc.UndoNames)
        picks = [(pin, round_face(pin)), (plate, round_face(plate))]
        made, notes = host.apply_fit(doc, asm, *(sum(picks if pin_first else picks[::-1], ())))
        at = pin.Placement.Base
        check(len(made) == 1 and close(at.x, 28, 1e-5) and close(at.y, 12, 1e-5) and plate.Placement.isIdentity()
              and len(doc.UndoNames) == steps + 1,
              f"Fit with the {'pin' if pin_first else 'hole'} picked first moves the pin, not the fixed plate",
              (at, plate.Placement, notes, doc.UndoNames))
        App.closeDocument(doc.Name)
    for near in (0, 10):
        for first, second in ((0, 40), (40, 0)):
            doc, asm, (plate, _pin, block) = build()
            steps = len(doc.UndoNames)
            joint, notes = host.apply_center(doc, asm, block, side(block, near), plate, side(plate, first),
                                             plate, side(plate, second))
            check(joint is not None and close(block.Placement.Base.x, 15, 1e-5) and len(doc.UndoNames) == steps + 1,
                  f"Center: block face at {near}, plate sides picked {first} then {second}",
                  (block.Placement.Base, notes, doc.UndoNames))
            App.closeDocument(doc.Name)


def main():
    picks_in_either_order()
    doc = App.newDocument("FcAssembly")
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.newObject("Assembly::JointGroup", "Joints")

    plate_src = doc.addObject("Part::Box", "PlateSrc")
    plate_src.Length, plate_src.Width, plate_src.Height = 40, 40, 5
    outer_src = doc.addObject("Part::Cylinder", "OuterSrc")
    outer_src.Radius, outer_src.Height = 10, 10
    pin_src = doc.addObject("Part::Cylinder", "PinSrc")
    pin_src.Radius, pin_src.Height = 5, 20
    block_src = doc.addObject("Part::Box", "BlockSrc")
    block_src.Length = block_src.Width = block_src.Height = 10
    doc.recompute()

    def link(name, src, at):
        lk = doc.addObject("App::Link", name)
        lk.LinkedObject = src
        lk.Label = name
        lk.Placement.Base = App.Vector(*at)
        asm.addObject(lk)
        return lk

    plate = link("Plate", plate_src, (0, 0, 0))
    outer = link("Outer", outer_src, (60, 20, 5))
    pin = link("Pin", pin_src, (120, 0, 40))
    block = link("Block", block_src, (15, 60, 30))
    doc.recompute()

    # Fix the plate; DOF computed from the graph
    joint, problems = host.fix_component(doc, asm, plate)
    check(joint is not None, "Fix grounds the plate", problems)
    diag = host.diagnose(doc, asm)
    check(diag["dof"]["Plate"] == 0 and diag["dof"]["Pin"] == 6,
          "DOF: fixed plate 0, free pin 6", diag["dof"])

    # Touch/Align inference: block bottom on plate top (opposite normals)
    joint, notes = host.apply_touch_align(doc, asm, plate, "Face6", block, "Face5")
    check(joint is not None and close(block.Placement.Base.z, 5.0),
          "Touch inference seats the block on the plate (z=5)",
          (block.Placement.Base, notes))
    diag = host.diagnose(doc, asm)
    # measured: tilted by 10 degrees the solver lays it flat again, so a Touch holds two turns as well as the distance
    check(diag["dof"]["Block"] == 3,
          "DOF: Touch leaves the block two slides and a turn", diag["dof"])
    row = [r for r in diag["constraints"] if r["name"] == joint.Name][0]
    check(row["status"] == "satisfied" and row["nx_name"] == "Touch/Align"
          and row["label"].startswith("Touch "),
          "Touch constraint satisfied, inferred Touch (opposite outward normals)", row)

    # duplicate Touch -> redundant; contradicting Distance -> conflicting
    dup, _ = host.create_joint(doc, asm, "Distance", [plate, ["Face6"] * 2],
                               [block, ["Face5"] * 2], label="Touch again", distance=0.0)
    bad, _ = host.create_joint(doc, asm, "Distance", [plate, ["Face6"] * 2],
                               [block, ["Face5"] * 2], label="Distance 7", distance=7.0)
    diag = host.diagnose(doc, asm)
    status = {r["name"]: r["status"] for r in diag["constraints"]}
    check(status.get(dup.Name) == "redundant",
          "duplicate Touch reported redundant", status)
    check(status.get(bad.Name) == "conflicting",
          "contradicting Distance reported conflicting (solver returns success)",
          (status, block.Placement.Base))
    check(close(block.Placement.Base.z, 5.0),
          "the contradicting joint did not move the block", block.Placement.Base)

    # suppress + delete + edit from navigator operations
    ok, problems = host.set_joint_suppressed(doc, bad, True)
    diag = host.diagnose(doc, asm)
    status = {r["name"]: r["status"] for r in diag["constraints"]}
    check(ok and status.get(bad.Name) == "suppressed",
          "suppress from the navigator", (problems, status))
    bad_name = bad.Name
    ok, _ = host.delete_joint(doc, bad)
    ok2, _ = host.delete_joint(doc, dup)
    check(ok and ok2 and bad_name not in [j.Name for j in host.joints(asm)],
          "delete from the navigator")
    ok, problems = host.edit_joint(doc, joint, distance=3.0)
    check(ok and close(block.Placement.Base.z, 8.0),
          "edit Touch distance to 3 lifts the block to z=8",
          (block.Placement.Base, problems))
    host.edit_joint(doc, joint, distance=0.0)

    # Parallel from exactly perpendicular: host drops it; we report conflicting
    # block Face1 normal is -x, plate Face6 normal +z: exactly perpendicular.
    par, _ = host.create_joint(doc, asm, "Parallel", [plate, ["Face6"] * 2],
                               [block, ["Face1"] * 2], label="Parallel dropped")
    diag = host.diagnose(doc, asm)
    prow = [r for r in diag["constraints"] if r["name"] == par.Name][0]
    check(prow["status"] == "conflicting" and prow["residual"] > 89,
          "Parallel from perpendicular reported conflicting, not satisfied", prow)
    host.delete_joint(doc, par)

    # Fit: pin into outer (cylindrical pair + seat touch)
    host.fix_component(doc, asm, outer)
    made, notes = host.apply_fit(doc, asm, outer, "Face1", pin, "Face1",
                                 seat1="Face3", seat2="Face2")
    check(len(made) == 2, "Fit builds Align Axes + seat Touch", notes)
    check(close(pin.Placement.Base.x, 60.0) and close(pin.Placement.Base.y, 20.0)
          and close(pin.Placement.Base.z, 15.0),
          "Fit pin coaxial and seated (60,20,15)", pin.Placement.Base)
    diag = host.diagnose(doc, asm)
    check(diag["dof"]["Pin"] == 1, "DOF: Fit leaves spin only (1)", diag["dof"])

    # Center: block between plate side faces? Use two grounded walls instead.
    wall_src = block_src
    w1 = link("Wall1", wall_src, (100, 60, 0))
    w2 = link("Wall2", wall_src, (150, 60, 0))
    doc.recompute()
    host.fix_component(doc, asm, w1)
    host.fix_component(doc, asm, w2)
    # free the block from its Touch first so Center is the only mover in x
    host.set_joint_suppressed(doc, joint, True)
    block.Placement.Base = App.Vector(115, 60, 0)
    doc.recompute()
    cjoint, notes = host.apply_center(doc, asm, block, "Face1",
                                      w1, "Face2", w2, "Face1")
    # inner faces x=110 and x=150, block 10 wide -> x=125, clearance 15 each side
    check(cjoint is not None and close(block.Placement.Base.x, 125.0),
          "Center puts the block at x=125 (15 mm each side)",
          (block.Placement.Base, notes))
    host.set_joint_suppressed(doc, joint, False)

    # Component pattern: linear then circular edit round-trip on a bolt link
    bolt = link("Bolt", pin_src, (0, 60, 5))
    doc.recompute()
    ok, problems = host.apply_component_pattern(
        doc, asm, bolt, {"layout": "linear", "count": 3, "pitch": 15.0,
                         "direction": (1, 0, 0)})
    centers = [tuple(round(v, 6) for v in e.Shape.BoundBox.Center)
               for e in bolt.ElementList]
    check(ok and centers == [(0.0, 60.0, 15.0), (15.0, 60.0, 15.0), (30.0, 60.0, 15.0)],
          "Pattern Component linear placements", (centers, problems))
    check(host.pattern_params(bolt)["count"] == 3,
          "pattern parameters stored for edit round-trip")
    ok, problems = host.apply_component_pattern(
        doc, asm, bolt, {"layout": "circular", "count": 4, "angle_pitch": 90.0,
                         "axis": (0, 0, 1), "center": (0, 60, 5)})
    centers = [tuple(round(v, 4) for v in e.Shape.BoundBox.Center)
               for e in bolt.ElementList]
    # original at (0,60): on the centre, so instances stay centred but clock;
    # move base off-centre by re-patterning from a fresh link instead
    check(ok and len(centers) == 4, "Pattern Component circular builds 4 instances",
          (centers, problems))
    bolt2 = link("Bolt2", pin_src, (20, 60, 5))
    doc.recompute()
    ok, problems = host.apply_component_pattern(
        doc, asm, bolt2, {"layout": "circular", "count": 4, "angle_pitch": 90.0,
                          "axis": (0, 0, 1), "center": (0, 60, 5)})
    centers = [tuple(round(v, 4) for v in e.Shape.BoundBox.Center)
               for e in bolt2.ElementList]
    want = [(20.0, 60.0, 15.0), (0.0, 80.0, 15.0), (-20.0, 60.0, 15.0), (0.0, 40.0, 15.0)]
    check(ok and centers == want, "Pattern Component circular placements",
          (centers, problems))

    # quantities: two pin-source patterned links count their instances
    diag = host.diagnose(doc, asm)
    rows = {r["name"]: r for r in diag["components"]}
    check(rows["Bolt"]["quantity"] == 4 + 4 + 1,
          "quantity counts patterned instances of the same part",
          {k: v["quantity"] for k, v in rows.items()})

    # occurrence attribute + replace + suppress component
    ok, _ = host.set_occurrence_attribute(doc, block, "NXOccurrenceNote", "check torque")
    check(ok and block.NXOccurrenceNote == "check torque",
          "occurrence attribute stored on the instance")
    ok, problems = host.replace_component(doc, block, pin_src)
    doc.recompute()
    check(ok and close(block.Shape.Volume, math.pi * 25 * 20, 1.0),
          "replace component swaps the linked part", problems)
    host.replace_component(doc, block, block_src)
    ok, _ = host.set_component_suppressed(doc, block, True)
    check(ok and block.Suppressed and not block.Visibility,
          "suppress component hides it (host leaves shape visible otherwise)")
    host.set_component_suppressed(doc, block, False)
    check(block.Visibility, "unsuppress restores visibility")

    # WAVE linker: face type, frozen update-on-demand, broken link
    binder, problems = host.wave_create(doc, plate, "Face6", "face",
                                        update="frozen", label="WAVE plate top")
    check(binder is not None and close(binder.Shape.Area, 1600.0, 1.0),
          "WAVE face link area 1600", problems)
    plate_src.Length = 50
    doc.recompute()
    check(close(binder.Shape.Area, 1600.0, 1.0),
          "WAVE frozen does not follow the source", binder.Shape.Area)
    ok, _ = host.wave_update(doc, binder)
    check(ok and close(binder.Shape.Area, 2000.0, 1.0),
          "WAVE update on demand resynchronises", binder.Shape.Area)
    plate_src.Length = 40
    doc.recompute()
    bad_binder, _ = host.wave_create(doc, plate, "Face6", "edge")
    check(bad_binder is None, "WAVE geometry type mismatch refused")
    broken, _ = host.wave_create(doc, plate, "Face6", "face", update="synchronized")
    broken.Support = [(plate, ("Face99",))]
    doc.recompute()
    check("Face99" in host.wave_broken(broken),
          "WAVE broken link reported (host keeps old shape, Up-to-date)",
          host.wave_broken(broken))
    body_binder, problems = host.wave_create(doc, pin, "", "body")
    check(body_binder is not None and body_binder.Shape.Volume > 0,
          "WAVE body link", problems)

    # Exploded view: distance field scales steps, tracelines, restore, drawing
    ev, problems = host.exploded_create(
        doc, asm, [(pin, (0, 0, 10)), (block, (0, 0, 20))], distance=40.0)
    check(ev is not None, "exploded view saved in the ViewGroup", problems)
    steps = {name: vec for name, vec, _l in host.exploded_steps_of(ev)}
    check(close(steps["Pin"][2], 20.0) and close(steps["Block"][2], 40.0),
          "exploded distance field scales the longest step to 40", steps)
    pin_z = pin.Placement.Base.z
    ok, problems = host.exploded_apply(doc, ev, True)
    holder = doc.getObject(ev.Name + "Tracelines")
    check(ok and close(pin.Placement.Base.z, pin_z + 20.0)
          and holder is not None and len(holder.Shape.Edges) == 2,
          "exploded apply moves by the distance and draws tracelines",
          (pin.Placement.Base, problems))
    ok, _ = host.exploded_apply(doc, ev, False)
    check(ok and close(pin.Placement.Base.z, pin_z),
          "exploded restore returns the assembly", pin.Placement.Base)
    page, problems = host.exploded_to_drawing(doc, asm, ev)
    check(page is not None and page.Views and page.Views[0].Source,
          "exploded shape placed on a drawing page", problems)
    check([v.Name for v in host.exploded_views(asm)] == [ev.Name],
          "saved exploded views are listed", host.exploded_views(asm))
    restored_top = page.Views[0].Source[0].Shape.BoundBox.ZMax
    host.exploded_apply(doc, ev, True)
    page2, _ = host.exploded_to_drawing(doc, asm, ev)
    check(close(page2.Views[0].Source[0].Shape.BoundBox.ZMax, restored_top, 1e-6),
          "drawing of an applied explosion does not move the parts twice",
          (restored_top, page2.Views[0].Source[0].Shape.BoundBox.ZMax))
    other, _ = host.exploded_create(doc, asm, [(pin, (0, 0, 5))])
    host.exploded_apply(doc, other, True)
    check(not ev.NXExplodedApplied
          and close(pin.Placement.Base.z, pin_z + 5.0),
          "applying another explosion restores the first", pin.Placement.Base)
    host.exploded_apply(doc, other, False)
    check(close(pin.Placement.Base.z, pin_z), "both restored", pin.Placement.Base)

    # core sanity on the same graph (guards the fc numbers' meaning)
    check(core.dof_removed("Distance") == 1 and core.dof_removed("Cylindrical") == 4,
          "DOF table: Distance 1, Cylindrical 4")

    for name in list(App.listDocuments()):
        App.closeDocument(name)


try:
    main()
except Exception:
    import traceback
    check(False, "the test ran to its end", traceback.format_exc())
print("FAILED: %s" % failures if failures else "ALL PASSED", flush=True)
sys.stdout.flush()
os._exit(1 if failures else 0)
