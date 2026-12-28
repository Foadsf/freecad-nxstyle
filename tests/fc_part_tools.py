# SPDX-License-Identifier: LGPL-2.1-or-later
"""Layers, part families, the reuse library and the body analyses on real documents (freecadcmd): what each command
does to the part, checked on the part and in the files it writes."""

import math
import os
import sys
import tempfile
import time
import traceback
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

sys.modules.setdefault("FreeCADGui", types.ModuleType("FreeCADGui"))

OUT = Path(os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp())
OUT.mkdir(parents=True, exist_ok=True)
RESULTS = OUT / "results.txt"
V = App.Vector
failures = []


def check(name, ok, detail=""):
    with RESULTS.open("a", encoding="utf-8") as f:
        f.write(f"{'PASS' if ok else 'FAIL'} {name} {detail}\n")
    if not ok:
        failures.append(name)


def close(a, b, tol=1e-6):
    return abs(a - b) <= tol * max(1.0, abs(b))


def bracket(name="Bracket"):
    """A body driven by expressions, with a blend that can be left out."""
    from nxstyle import expressions_host
    doc = App.newDocument(name)
    doc.UndoMode = 1
    sheet = expressions_host.ensure_sheet(doc)
    rows = [{"name": n, "formula": f, "cell": ""} for n, f in (("Length", "50 mm"), ("Width", "30 mm"), ("Thick", "6 mm"))]
    ok, why = expressions_host.apply_rows(doc, sheet, rows)
    assert ok, why
    body = doc.addObject("PartDesign::Body", "Body")
    box = body.newObject("PartDesign::AdditiveBox", "Block")
    for prop, n in (("Length", "Length"), ("Width", "Width"), ("Height", "Thick")):
        box.setExpression(prop, f"Expressions.{n}")
    doc.recompute()
    up = [f"Edge{i}" for i, e in enumerate(box.Shape.Edges, 1) if e.BoundBox.ZLength > 5]
    blend = body.newObject("PartDesign::Fillet", "Blend")
    blend.Base, blend.Radius = (box, up), 4
    doc.recompute()
    return doc, sheet, body, blend


def volume(l, w, t, r):
    return (l * w - (4 - math.pi) * r * r) * t


def families():
    from nxstyle import part_family_core as core, part_family_ui as ui
    doc, sheet, body, blend = bracket()
    check("part_family_base", close(body.Shape.Volume, volume(50, 30, 6, 4)), body.Shape.Volume)
    host = ui._FamilyHost(doc.Name)
    check("part_family_reads_the_part", [r["name"] for r in host.rows()] == ["Length", "Width", "Thick"]
          and ("Blend", "Blend") in host.features(), (host.rows(), host.features()))
    table = core.PartFamilyTable("Bracket", ["Length", "Thick"], [
        core.FamilyMember("BRK-080", {"Length": "80", "Thick": ""}),             # a bare number has the part's unit
        core.FamilyMember("BRK-120", {"Length": "120 mm", "Thick": "10 mm"}, ["Blend"]),
        core.FamilyMember("BRK-BAD", {"Length": "-5 mm", "Thick": "6 mm"})], ["Blend"])
    host.save(table)
    check("part_family_kept_in_the_part", host.load().to_json() == table.to_json())
    host.apply(table, table.members[1])
    check("part_family_apply", close(body.Shape.Volume, 120 * 30 * 10), body.Shape.Volume)
    doc.undo()
    doc.recompute()
    check("part_family_apply_is_one_undo", close(body.Shape.Volume, volume(50, 30, 6, 4)) and not blend.Suppressed,
          (body.Shape.Volume, blend.Suppressed))
    folder = OUT / "members"
    folder.mkdir(exist_ok=True)
    steps, label = doc.UndoNames, doc.Label
    for m in table.members[:2]:
        host.create(table, m, folder / core.file_name(m.part_no))
    check("part_family_create_leaves_the_part", close(body.Shape.Volume, volume(50, 30, 6, 4)) and doc.Label == label
          and doc.UndoNames == steps and host.load() is not None, (body.Shape.Volume, doc.Label, doc.UndoNames))
    try:
        host.create(table, table.members[2], None)
        check("part_family_refuses_a_bad_member", False)
    except ValueError as e:
        check("part_family_refuses_a_bad_member", "BRK-BAD" in str(e) and close(body.Shape.Volume, volume(50, 30, 6, 4)), e)
    for no, want in (("BRK-080", volume(80, 30, 6, 4)), ("BRK-120", 120 * 30 * 10)):
        made = App.openDocument(str(folder / f"{no}.FCStd"))
        made.recompute()
        got = made.getObject("Body").Shape.Volume
        check(f"part_family_file_{no}", close(got, want) and ui.load_family(made) is None and made.Label == no, (got, want, made.Label))
        App.closeDocument(made.Name)
    again = core.PartFamilyTable.from_csv(table.to_csv(), "Bracket")
    check("part_family_csv", again.members[1].suppressed == ["Blend"] and again.features == ["Blend"]
          and again.members[0].values["Length"] == 80.0, again)
    App.closeDocument(doc.Name)


def layers():
    from nxstyle import layers_ui as ui
    doc, sheet, body, blend = bracket("Layers")
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    plane = body.newObject("PartDesign::Plane", "Datum")
    loose = doc.addObject("Part::Feature", "Loose")
    loose.Shape = Part.makeBox(5, 5, 5)
    doc.recompute()
    names = {o.Name for o in ui.layered(doc)}
    check("layers_what_is_on_one", {"Body", "Sketch", "Datum", "Loose"} <= names and not {"Block", "Blend"} & names, names)
    check("layers_convention", [ui.object_layer(o) for o in (body, sketch, plane, loose)] == [1, 21, 61, 1])
    loose.Visibility = False                                                     # by hand
    mgr = ui.load_layers(doc)
    mgr.set_state(21, "invisible")
    mgr.set_work_layer(5)
    mgr.set_state(1, "invisible")
    doc.openTransaction("Layers")
    ui.apply_layers_to_document(doc, mgr)
    doc.commitTransaction()
    check("layers_hide", not sketch.Visibility and not body.Visibility and blend.Visibility, (sketch.Visibility, body.Visibility))
    mgr.set_state(1, "selectable")
    ui.apply_layers_to_document(doc, mgr)
    check("layers_show_only_what_they_hid", body.Visibility and not loose.Visibility and not sketch.Visibility,
          (body.Visibility, loose.Visibility, sketch.Visibility))
    moved = ui.move_to_layer(doc, [blend, sketch], 7)                            # a feature takes its body along
    check("layers_move", moved == [body, sketch] and ui.object_layer(body) == 7 and sketch.Visibility
          and ui.object_layer(blend) == 1, ([o.Name for o in moved], ui.object_layer(body), sketch.Visibility))
    ui._new_objects = None
    made = ui._NewObjects()
    new = doc.addObject("Part::Feature", "New")
    ui.QtCore = types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda _ms, f: f()))
    made.slotCreatedObject(new)
    check("layers_new_objects_on_the_work_layer", ui.object_layer(new) == 5, ui.object_layer(new))
    mgr.add_category("Fixtures", 141, 160)
    ui.save_layers(doc, mgr)
    path = str(OUT / "layers.FCStd")
    doc.saveAs(path)
    App.closeDocument(doc.Name)
    doc = App.openDocument(path)
    mgr = ui.load_layers(doc)
    check("layers_saved", mgr.work_layer == 5 and mgr.categories["Fixtures"] == (141, 160)
          and ui.object_layer(doc.getObject("Body")) == 7 and mgr.state_of(21) == "invisible", mgr.to_json())
    App.closeDocument(doc.Name)


def reuse():
    from nxstyle import assembly_host as host, part_family_core as core, part_family_ui as ui
    from nxstyle.body_dialog import at
    fits = [core.size_for_hole(c, h) for c, h in (("iso4762", 6.6), ("iso4762", 9.0), ("iso4017", 11.0), ("iso2338", 6.0),
                                                  ("iso2338", 6.6), ("iso4762", 100.0), ("iso7089", 6.6))]
    check("reuse_size_for_hole", fits[:3] == ["M6", "M8", "M10"] and fits[4] is None and fits[5] is None and fits[6] == "M6", fits)
    doc = App.newDocument("Reuse")
    doc.UndoMode = 1
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.newObject("Assembly::JointGroup", "Joints")
    source = doc.addObject("Part::Feature", "PlateSource")
    source.Shape = Part.makeBox(60, 40, 10).cut(Part.makeCylinder(3.3, 10, V(20, 15, 0))).cut(Part.makeCylinder(3.3, 10, V(45, 15, 0)))
    source.Visibility = False
    plate = asm.newObject("App::Link", "Plate")
    plate.LinkedObject = source
    plate.Placement = App.Placement(V(10, 5, 3), App.Rotation(V(1, 0, 0), 90))
    doc.recompute()
    host.fix_component(doc, asm, plate)
    top = next(f"Face{i}" for i, f in enumerate(source.Shape.Faces, 1)
               if type(f.Surface).__name__ == "Plane" and close(f.CenterOfMass.z, 10))
    walls = [f"Face{i}" for i, f in enumerate(source.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]
    target = at(asm, f"Plate.{top}")
    check("reuse_target_in_place", target.obj == plate and close(target.shape.BoundBox.ZMax, 43), target.shape.BoundBox)
    spec = core.reuse_spec("iso4762", "M6", 20.0)
    ui.host_active = host.active_assembly
    host.active_assembly = lambda _doc: asm
    try:
        made = []
        for wall in walls:
            hole = source.Shape.Faces[int(wall[4:]) - 1].Surface.Center
            centre = plate.Placement.multVec(V(hole.x, hole.y, 10))
            way = plate.Placement.Rotation.multVec(V(0, 0, 1))
            place = {"label": "Plate", "diameter": 6.6, "target": target, "wall": wall, "seat": top,
                     "placement": App.Placement(centre, App.Rotation(V(0, 0, 1), way))}
            obj, text = ui.insert_part(doc, spec, place)
            p = obj.Placement
            axis = p.Rotation.multVec(V(0, 0, 1))
            check(f"reuse_screw_in_{wall}", close((p.Base - centre).Length, 0, 1e-4) and axis.dot(way) > 0.999999
                  and "constrained" in text and plate.Placement.Base.isEqual(V(10, 5, 3), 1e-6), (text, p, centre))
            made.append(obj)
        check("reuse_same_part_used_again", made[0].LinkedObject == made[1].LinkedObject and len(host.joints(asm)) == 5,
              [j.Label for j in host.joints(asm)])
        clash = sum(source.Shape.transformed(plate.Placement.toMatrix()).common(
            m.LinkedObject.Shape.transformed(m.Placement.toMatrix())).Volume for m in made)
        check("reuse_screws_do_not_cut_the_plate", clash < 1e-6, clash)
    finally:
        host.active_assembly = ui.host_active
    App.closeDocument(doc.Name)


def analyses():
    from nxstyle import body_dialog, dfm_check_ui, inertia_dfa_ui, model_compare_ui, model_health_ui, surface_analysis_ui as s
    pocket = Part.makeBox(60, 40, 20).cut(Part.makeBox(40, 20, 12, V(10, 10, 8)))
    up = [e for e in pocket.Edges if 11 < e.BoundBox.ZLength < 13]
    r = dfm_check_ui.analyze_shape_dfm(pocket)
    named = [pocket.Edges[int(n[4:]) - 1] for n in r["sharp_edges"]]
    check("dfm_only_the_upright_corners_are_unreachable", len(named) == 4 and all(any(e.isSame(u) for u in up) for e in named),
          r["sharp_edges"])
    check("dfm_walls", r["wall_thickness"]["measured_min_mm"] == 8.0 and not r["findings"][4:], r["wall_thickness"])
    r = dfm_check_ui.analyze_shape_dfm(pocket.makeFillet(1.0, up))
    check("dfm_rounded_corners_and_reach", not r["sharp_edges"] and len(r["corners"]) == 4
          and all("reach" in c["flags"][0] for c in r["corners"]), r["corners"])
    open_step = Part.makeBox(60, 40, 20).cut(Part.makeBox(40, 60, 12, V(-10, -10, 8)))
    check("dfm_an_open_step_is_made", not dfm_check_ui.analyze_shape_dfm(open_step)["sharp_edges"])

    ball = Part.makeSphere(10)
    d = s.analyze_draft(ball)
    check("draft_over_the_whole_face", d["rows"][0]["low_deg"] < -85 and d["rows"][0]["high_deg"] > 85
          and d["counts"]["undercut"] == 0, d["rows"])
    block = Part.makeBox(30, 30, 10)
    block = block.makeFillet(2, block.Edges[:1]).cut(Part.makeCylinder(4, 10, V(15, 15, 0)))
    c = s.analyze_curvature(block)
    check("curvature_hollow_side", close(c["min_hollow_radius_mm"], 4) and close(c["global_min_radius_mm"], 2), c["counts"])
    torus = s.analyze_curvature(Part.makeTorus(10, 2))
    low, high = torus["rows"][0]["gaussian"]
    check("curvature_gaussian_of_a_torus", close(low, -1 / 16, 2e-2) and close(high, 1 / 24, 2e-2), (low, high))

    square = Part.makeBox(30, 30, 5)
    square.rotate(V(), V(0, 0, 1), 20)
    i = inertia_dfa_ui.analyze_inertia_fea_dfa(square)
    check("symmetry_of_a_turned_square_plate", i["dfa_symmetry"]["symmetric_axes_count"] == 3
          and not i["dfa_symmetry"]["poka_yoke_hazards"], i["dfa_symmetry"])
    for name, shape, genus in (("sphere", ball, 0), ("torus", Part.makeTorus(10, 2), 1), ("cone", Part.makeCone(5, 0, 9), 0)):
        e, extra = model_health_ui.analyze_shape_topology(shape)
        check(f"health_{name}_is_a_solid", e.manifold_solid_ok and close(e.genus, genus) and not extra["micro_edges"], e.notes)
    apart = Part.makeCompound([f.copy() for f in Part.makeBox(5, 5, 5).Faces])
    e, extra = model_health_ui.analyze_shape_topology(apart)
    check("health_faces_that_only_touch_are_open", not e.manifold_solid_ok and e.open_edges == 24, e.open_edges)

    doc, _sheet, body, blend = bracket("Compare")
    path = str(OUT / "revision.FCStd")
    doc.saveCopy(path)
    doc.getObject("Block").setExpression("Height", None)
    doc.getObject("Block").Height = 8
    doc.recompute()
    opened = set(App.listDocuments())
    old = model_compare_ui.shape_in_file(path)
    r, _solids = model_compare_ui.compare_shapes(old, body.Shape)
    check("compare_with_a_file", close(r["volume"]["added_volume_mm3"], volume(50, 30, 2, 4)) and r["volume"]["removed_volume_mm3"] < 1e-6
          and set(App.listDocuments()) == opened and App.ActiveDocument == doc, r["volume"])
    body.Placement = App.Placement(V(7, 0, 0), App.Rotation())
    outer = doc.addObject("App::Part", "Outer")
    outer.Placement = App.Placement(V(0, 0, 100), App.Rotation())
    outer.addObject(body)
    doc.recompute()
    t1, t2 = body_dialog.at(outer, "Body.Blend.Face1"), body_dialog.at(blend)
    check("a_feature_stands_for_its_body_in_place", all(t.obj == body and close(t.shape.BoundBox.ZMin, 100)
                                                        and close(t.shape.BoundBox.XMin, 7) for t in (t1, t2)),
          [(t.label, t.shape.BoundBox) for t in (t1, t2)])
    check("the_only_body", [t.obj for t in body_dialog.bodies(doc)] == [body])
    App.closeDocument(doc.Name)

    plate = Part.makeBox(100, 100, 20).cut(Part.makeCompound(
        [Part.makeCylinder(3, 30, V(8 + 12 * i, 8 + 12 * j, -1)) for i in range(8) for j in range(8)]))
    start = time.perf_counter()
    d = s.analyze_draft(plate)
    took = time.perf_counter() - start
    check("draft_of_64_holes_in_time", d["counts"]["undercut"] == 0 and took < 20, f"{took:.1f} s")


def main():
    RESULTS.write_text("", encoding="utf-8")
    for part in (families, layers, reuse, analyses):
        try:
            part()
        except Exception:
            traceback.print_exc()
            check(part.__name__, False, traceback.format_exc()[-1200:].replace("\n", " | "))


try:
    main()
except Exception:
    traceback.print_exc()
    failures.append("uncaught exception")
sys.stdout.flush()
os._exit(1 if failures else 0)
