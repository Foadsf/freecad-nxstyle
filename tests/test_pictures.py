# SPDX-License-Identifier: LGPL-2.1-or-later
"""The documentation's pictures: their look (nxstyle/pictures.py, the parts that need no FreeCAD) and where they come
from (tools/pictures.py, docs/results/pictures.json)."""

import ast
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))
sys.path.insert(0, str(ROOT / "tools"))


def load():
    stand_ins = {"FreeCAD": types.ModuleType("FreeCAD"), "FreeCADGui": types.ModuleType("FreeCADGui"),
                 "nxstyle.qt": types.SimpleNamespace(QtWidgets=None)}
    with mock.patch.dict(sys.modules, stand_ins):
        sys.modules.pop("nxstyle.pictures", None)
        import importlib
        module = importlib.import_module("nxstyle.pictures")
    sys.modules.pop("nxstyle.pictures", None)
    return module


class Look(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pictures = load()

    def test_every_finish_is_a_colour_and_has_its_turn(self):
        p = self.pictures
        self.assertEqual(set(p.ORDER), set(p.FINISHES))
        for name in p.FINISHES:
            self.assertTrue(all(0 <= c <= 1 for c in p.colour(name)))
        self.assertEqual(p.colour("#FF8000"), (1.0, 128 / 255, 0.0))

    def test_only_parts_without_a_colour_get_one_in_window_pictures(self):
        p, new = self.pictures, 0xA7ADB4FF
        self.assertTrue(p.unpainted((0xA7 / 255, 0xAD / 255, 0xB4 / 255, 0.0), new))
        for name in p.FINISHES:                                         # what a sample or a user chose stays
            self.assertFalse(p.unpainted(p.colour(name), new), name)

    def test_a_picture_with_many_parts_keeps_their_mesh(self):
        p = self.pictures

        def changed(count):
            keep, view = mock.Mock(), mock.Mock(ShapeAppearance=[mock.Mock(DiffuseColor=(0.8, 0.8, 0.8, 0.0))])
            doc = types.SimpleNamespace(Name="D")
            parts = [types.SimpleNamespace(Label=f"P{i}", Name=f"P{i}", Document=doc) for i in range(count)]
            params = types.SimpleNamespace(GetUnsigned=lambda *_: 0xCCCCCCFF)
            with mock.patch.object(p, "App", types.SimpleNamespace(ParamGet=lambda _: params, Material=dict)), \
                    mock.patch.object(p, "models", lambda _: parts), mock.patch.object(p, "_source", lambda o: o), \
                    mock.patch.object(p, "_painted", lambda _: [view]):
                p.finish(doc, keep=keep)
            return [c.args[1] for c in keep.set.call_args_list]

        self.assertEqual(changed(p.FINE_PARTS).count("Deviation"), p.FINE_PARTS)
        many = changed(p.FINE_PARTS + 1)
        self.assertEqual(many.count("ShapeAppearance"), p.FINE_PARTS + 1)       # coloured all the same
        self.assertNotIn("Deviation", many)
        self.assertNotIn("AngularDeflection", many)
    def test_the_model_fills_the_picture(self):
        p = self.pictures
        points = [(x, y, z) for x in (0, 80) for y in (-5, 5) for z in (10, 40)]
        cr, cu, w, h = p.extents(points, (1, 0, 0), (0, 0, 1))
        self.assertEqual((cr, cu, w, h), (40, 25, 80, 30))
        height = p.camera_height(w, h, (1600, 1000), 0.1)
        # 80 wide in 1.6 : 1 with a tenth of the picture free at each side
        self.assertAlmostEqual(height * 1.6 * 0.8, 80)
        self.assertGreaterEqual(p.camera_height(10, 100, (1600, 1000), 0.1) * 0.8, 100 - 1e-9)

    def test_small_or_cut_off(self):
        p = self.pictures
        self.assertTrue(p.small_or_cut(20, 10, 100, 60))
        self.assertTrue(p.small_or_cut(120, 10, 100, 60))
        self.assertTrue(p.small_or_cut(60, 40, 100, 60))
        self.assertFalse(p.small_or_cut(80, 40, 100, 60))

    def test_joint_markers_and_sketches_stay_out(self):
        def thing(kind, **fields):
            return types.SimpleNamespace(isDerivedFrom=lambda t: t == kind, **fields)
        helper = self.pictures.is_helper
        self.assertTrue(helper(thing("Sketcher::SketchObject")))
        self.assertTrue(helper(thing("App::FeaturePython", JointType="Revolute")))
        self.assertTrue(helper(thing("App::FeaturePython", ObjectToGround=None)))
        self.assertFalse(helper(thing("App::Link")))

    def test_the_name_of_the_picture_beside(self):
        self.assertEqual(self.pictures.beside("out/A_adjuster.png"), "out/A_adjuster-part.png")


class Sources(unittest.TestCase):
    def setUp(self):
        self.table = json.loads((ROOT / "docs" / "results" / "pictures.json").read_text(encoding="utf-8"))

    def test_every_source_is_a_picture_the_replay_or_the_ui_script_takes(self):
        named = set()
        for f in [*(ROOT / "NXStyle" / "nxstyle").glob("tutorial*.py"), ROOT / "tools" / "ui_pictures.py"]:
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    named.add(node.value)
        for doc, source in self.table.items():
            stem = re.sub(r"(-part)?\.png$", "", source)
            self.assertTrue({f"{stem}.png", f"{stem}-part.png", stem} & named, f"{doc}: nothing takes {source}")

    def test_tutorial_pictures_are_mapped_and_used(self):
        images = ROOT / "docs" / "modules" / "ROOT" / "images"
        pages = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "docs").rglob("*.adoc"))
        pages += (ROOT / "README.md").read_text(encoding="utf-8")
        pages += (ROOT / "docs" / "TUTORIAL-REPLAY.md").read_text(encoding="utf-8")
        for name in sorted(p.name for p in images.glob("*.png")):
            if name.startswith("tutorial-"):
                self.assertTrue(name in self.table, f"{name} is not in docs/results/pictures.json")
            self.assertTrue(name in pages, f"no page shows {name}")


class Gallery(unittest.TestCase):
    """The visual tutorial index (tools/gen_docs.py)."""

    def setUp(self):
        import gen_docs
        self.docs = gen_docs

    def made(self, **changes):
        out = {}
        with mock.patch.multiple(self.docs, write=lambda name, text: out.setdefault(name, text), **changes):
            self.docs.gen_gallery()
        return out["tutorial-gallery.adoc"]

    def test_every_tutorial_page_is_in_it_once_with_a_picture_that_exists(self):
        text = self.made()
        pages = {p.stem for p in Path(self.docs.PAGES).glob("*.adoc")} - {"index"}
        self.assertEqual(sorted(re.findall(r"xref:tutorials/(\w+)\.adoc", text)), sorted(pages))
        images = ROOT / "docs" / "modules" / "ROOT" / "images"
        for name in re.findall(r"image:([^\[]+)\[", text):
            self.assertTrue((images / name).is_file(), name)

    def test_no_title_line_reads_as_block_attributes(self):
        """AsciiDoc drops a line from "[" to "]" without a word: the cards had no titles."""
        lines = self.made().splitlines()
        titles = [lines[i + 1] for i, line in enumerate(lines) if line.startswith("* image:")]
        self.assertTrue(titles)
        self.assertEqual([t for t in titles if not re.match(r"\{empty\}\[\.nx-key\]##\w+## xref:", t)], [])

    def test_a_forgotten_tutorial_stops_the_build(self):
        with self.assertRaisesRegex(ValueError, "BK"):
            self.made(GALLERY=(("All", " ".join(g for _, g in self.docs.GALLERY).replace(" BK", "")),))


if __name__ == "__main__":
    unittest.main()