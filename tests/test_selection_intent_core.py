# SPDX-License-Identifier: LGPL-2.1-or-later
"""Selection Intent core (tranche 4): face rules on fake topology, multi-kind Type
Filter values, snap-point choice, per-command cue text, sketch QuickPick labels.

The fake part mirrors the real-host fixture in tests/fc_selection_intent.py: a block
with a cylindrical boss (top fillet), a rectangular pocket and a filleted vertical
corner, so the expected face sets are known from the construction, not from the code.
These tests fail on the tranche-3 base, which has none of these functions.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))

from nxstyle import selection_core as core  # noqa: E402


def plane(normal, point):
    return {"surface": "plane", "normal": normal, "axis": None, "point": point,
            "radius": None, "span_deg": None}


def curved(surface, point, span, axis=(0, 0, 1)):
    return {"surface": surface, "normal": None, "axis": axis, "point": point,
            "radius": 2.0, "span_deg": span}


def fixture():
    """Block 60x40x10, boss r8 z10..18 at (15,20) with a top fillet, pocket
    x38..54 y14..26 z5..10, vertical corner x=y=0 filleted."""
    faces = {
        "top": plane((0, 0, 1), (30, 20, 10)),
        "bottom": plane((0, 0, -1), (30, 20, 0)),
        "front": plane((0, -1, 0), (31, 0, 5)),
        "back": plane((0, 1, 0), (30, 40, 5)),
        "left": plane((-1, 0, 0), (0, 21, 5)),
        "right": plane((1, 0, 0), (60, 20, 5)),
        "corner_blend": curved("cylinder", (0.7, 0.7, 5), 90),
        "boss_side": curved("cylinder", (15, 20, 13), 360),
        "boss_top": plane((0, 0, 1), (15, 20, 18)),
        "boss_fillet": curved("torus", (15, 20, 17.2), 90),
        "pocket_bottom": plane((0, 0, 1), (46, 20, 5)),
        "pocket_front": plane((0, 1, 0), (46, 14, 7.5)),
        "pocket_back": plane((0, -1, 0), (46, 26, 7.5)),
        "pocket_left": plane((1, 0, 0), (38, 20, 7.5)),
        "pocket_right": plane((-1, 0, 0), (54, 20, 7.5)),
    }
    # (a, b, tangent) shared edges
    links = [
        ("top", "front", False), ("top", "back", False), ("top", "left", False),
        ("top", "right", False), ("top", "corner_blend", False),
        ("top", "boss_side", False),
        ("top", "pocket_front", False), ("top", "pocket_back", False),
        ("top", "pocket_left", False), ("top", "pocket_right", False),
        ("bottom", "front", False), ("bottom", "back", False),
        ("bottom", "left", False), ("bottom", "right", False),
        ("bottom", "corner_blend", False),
        ("front", "right", False), ("back", "left", False), ("back", "right", False),
        ("corner_blend", "left", True), ("corner_blend", "front", True),
        ("boss_side", "boss_fillet", True), ("boss_fillet", "boss_top", True),
        ("pocket_bottom", "pocket_front", False), ("pocket_bottom", "pocket_back", False),
        ("pocket_bottom", "pocket_left", False), ("pocket_bottom", "pocket_right", False),
        ("pocket_front", "pocket_left", False), ("pocket_front", "pocket_right", False),
        ("pocket_back", "pocket_left", False), ("pocket_back", "pocket_right", False),
    ]
    adjacency = {name: [] for name in faces}
    for i, (a, b, tangent) in enumerate(links):
        adjacency[a].append((b, f"Edge{i}", tangent))
        adjacency[b].append((a, f"Edge{i}", tangent))
    return faces, adjacency


BOSS = {"boss_side", "boss_top", "boss_fillet"}
POCKET = {"pocket_bottom", "pocket_front", "pocket_back", "pocket_left", "pocket_right"}


class FaceRules(unittest.TestCase):
    def setUp(self):
        self.faces, self.adjacency = fixture()

    def rule(self, seed, rule):
        found, note = core.face_rule_faces(self.faces, self.adjacency, seed, rule)
        return set(found), note

    def test_single_face(self):
        self.assertEqual(self.rule("boss_side", "single"), ({"boss_side"}, ""))

    def test_boss_faces_from_side_top_and_fillet(self):
        for seed in ("boss_side", "boss_top", "boss_fillet"):
            found, note = self.rule(seed, "boss")
            self.assertEqual(found, BOSS, seed)
            self.assertEqual(note, "", seed)

    def test_pocket_faces_from_wall_and_bottom(self):
        for seed in ("pocket_front", "pocket_bottom", "pocket_left"):
            found, note = self.rule(seed, "pocket")
            self.assertEqual(found, POCKET, seed)
            self.assertEqual(note, "", seed)

    def test_boss_and_pocket_do_not_cross(self):
        found, note = self.rule("pocket_front", "boss")
        self.assertEqual(found, {"pocket_front"})
        self.assertIn("no clean boss", note)
        found, note = self.rule("boss_side", "pocket")
        self.assertEqual(found, {"boss_side"})
        self.assertIn("no clean pocket", note)

    def test_base_face_is_not_a_boss(self):
        found, note = self.rule("top", "boss")
        self.assertEqual(found, {"top"})
        self.assertIn("no clean boss", note)

    def test_tangent_faces_follow_smooth_edges_only(self):
        self.assertEqual(self.rule("boss_fillet", "tangent"),
                         ({"boss_fillet", "boss_side", "boss_top"}, ""))
        self.assertEqual(self.rule("corner_blend", "tangent"),
                         ({"corner_blend", "left", "front"}, ""))
        found, note = self.rule("top", "tangent")
        self.assertEqual(found, {"top"})
        self.assertIn("no face is tangent", note)

    def test_blend_faces_take_the_fillet_not_its_neighbours(self):
        self.assertEqual(self.rule("boss_fillet", "blend"), ({"boss_fillet"}, ""))
        self.assertEqual(self.rule("corner_blend", "blend"), ({"corner_blend"}, ""))

    def test_blend_faces_refuse_a_boss_side_and_a_plane(self):
        for seed in ("boss_side", "top"):
            found, note = self.rule(seed, "blend")
            self.assertEqual(found, {seed}, seed)
            self.assertIn("not a blend face", note, seed)

    def test_blend_chain_rounds_a_corner_through_a_sphere_patch(self):
        faces = {
            "blend_a": curved("cylinder", (0, 0, 5), 90),
            "corner": curved("sphere", (1, 1, 9), 90),
            "blend_b": curved("cylinder", (5, 0, 9), 90),
            "side_a": plane((0, -1, 0), (0, 0, 5)),
            "side_b": plane((0, 0, 1), (5, 0, 10)),
            "top": plane((0, 0, 1), (5, 5, 10)),
        }
        links = [("blend_a", "side_a", True), ("blend_a", "corner", True),
                 ("corner", "blend_b", True), ("blend_b", "top", True),
                 ("blend_b", "side_b", False), ("corner", "top", True)]
        adjacency = {name: [] for name in faces}
        for i, (a, b, tangent) in enumerate(links):
            adjacency[a].append((b, f"E{i}", tangent))
            adjacency[b].append((a, f"E{i}", tangent))
        found, note = core.face_rule_faces(faces, adjacency, "blend_a", "blend")
        self.assertEqual(set(found), {"blend_a", "corner", "blend_b"})
        self.assertEqual(note, "")

    def test_rectangular_boss_and_hole(self):
        faces = {
            "base_top": plane((0, 0, 1), (0, 0, 10)),
            "boss_top": plane((0, 0, 1), (0, 0, 16)),
            "boss_front": plane((0, -1, 0), (0, -5, 13)),
            "boss_back": plane((0, 1, 0), (0, 5, 13)),
            "boss_left": plane((-1, 0, 0), (-5, 0, 13)),
            "boss_right": plane((1, 0, 0), (5, 0, 13)),
            "hole_wall": curved("cylinder", (20, 0, 6), 360),
            "hole_bottom": plane((0, 0, 1), (20, 0, 2)),
        }
        links = [("boss_top", w, False) for w in
                 ("boss_front", "boss_back", "boss_left", "boss_right")]
        links += [("base_top", w, False) for w in
                  ("boss_front", "boss_back", "boss_left", "boss_right", "hole_wall")]
        links += [("hole_wall", "hole_bottom", False),
                  ("boss_front", "boss_left", False), ("boss_front", "boss_right", False),
                  ("boss_back", "boss_left", False), ("boss_back", "boss_right", False)]
        adjacency = {name: [] for name in faces}
        for i, (a, b, tangent) in enumerate(links):
            adjacency[a].append((b, f"E{i}", tangent))
            adjacency[b].append((a, f"E{i}", tangent))
        found, note = core.face_rule_faces(faces, adjacency, "boss_front", "boss")
        self.assertEqual(set(found),
                         {"boss_top", "boss_front", "boss_back", "boss_left", "boss_right"})
        self.assertEqual(note, "")
        found, note = core.face_rule_faces(faces, adjacency, "hole_wall", "pocket")
        self.assertEqual(set(found), {"hole_wall", "hole_bottom"})
        self.assertEqual(note, "")

    def test_pierced_wall_refuses_the_group(self):
        # A cross hole through the pocket wall: topology no longer proves the pocket.
        faces, adjacency = fixture()
        faces["cross_hole"] = curved("cylinder", (46, 14, 7.5), 360, axis=(0, 1, 0))
        adjacency["cross_hole"] = [("pocket_front", "EdgeX", False)]
        adjacency["pocket_front"].append(("cross_hole", "EdgeX", False))
        found, note = core.face_rule_faces(faces, adjacency, "pocket_front", "pocket")
        self.assertEqual(set(found), {"pocket_front"})
        self.assertIn("no clean pocket", note)

    def test_rib_faces_named_not_offered(self):
        found, note = self.rule("boss_side", "rib")
        self.assertEqual(found, {"boss_side"})
        self.assertIn("Rib Faces is not offered", note)
        self.assertIn("rib", core.FACE_RULES_NOT_OFFERED)

    def test_unknown_seed_and_rule(self):
        self.assertEqual(core.face_rule_faces(self.faces, self.adjacency, "nope", "boss")[0], [])
        found, note = self.rule("top", "similar")
        self.assertEqual(found, {"top"})
        self.assertIn("unknown face rule", note)


class TypeFilterKinds(unittest.TestCase):
    def test_normalize_combines_in_bar_order(self):
        self.assertEqual(core.normalize_type_kinds(["face", "edge", "vertex"]),
                         ("edge", "face", "vertex"))
        self.assertEqual(core.normalize_type_kinds("face"), ("face",))
        self.assertEqual(core.normalize_type_kinds(None), ())
        self.assertEqual(core.normalize_type_kinds(["face", "bogus", "face"]), ("face",))

    def test_labels_and_reason_name_the_combination(self):
        self.assertEqual(core.type_filter_label(()), "No Selection Filter")
        self.assertEqual(core.type_filter_label(["face"]), "Face")
        self.assertEqual(core.type_filter_label(["face", "edge", "sketch"]),
                         "Edge + Face + Sketch")
        reason = core.type_filter_reason(["face", "edge"], "Sketch", "sketch")
        self.assertIn("the Type Filter is Edge + Face", reason)
        self.assertIn("is a sketch", reason)


class SnapChoice(unittest.TestCase):
    def test_inferred_takes_the_nearest_candidate(self):
        candidates = [("End Point", (0, 0, 0)), ("End Point", (10, 0, 0)),
                      ("Mid Point", (5, 0, 0))]
        self.assertEqual(core.snap_choice(candidates, (4.8, 0, 0)),
                         ("Mid Point", (5, 0, 0)))
        self.assertEqual(core.snap_choice(candidates, (0.2, 0, 0)),
                         ("End Point", (0, 0, 0)))

    def test_snap_points_cover_nx_types_and_name_the_rest(self):
        keys = {key for _label, key in core.SNAP_POINTS}
        self.assertTrue({"endpoint", "midpoint", "center", "intersection", "quadrant",
                         "existing"} <= keys)
        self.assertTrue(any("datum-point" in text for text in core.SNAP_NOT_OFFERED))


class CueText(unittest.TestCase):
    def test_collector_step_text_follows_the_count(self):
        self.assertEqual(core.cue_for("Edge Blend", "edges"), "Select edge to blend")
        self.assertIn("(1 selected", core.cue_for("Edge Blend", "edges", 1, 1))
        self.assertIn("select more, or OK", core.cue_for("Shell", "faces", 2, 1))

    def test_ready_and_error_text(self):
        self.assertIn("ready", core.cue_for("Draft", "faces", 1, 1, ready=True))
        self.assertEqual(core.cue_for("Draft", "faces", error="angle too large"),
                         "Draft: angle too large")

    def test_every_named_command_has_cue_text(self):
        for command in ("Hole", "Edge Blend", "Chamfer", "Draft", "Shell",
                        "Pattern Feature", "Mirror Feature", "Mirror Body", "Rib",
                        "Extrude", "Revolve", "Expressions"):
            self.assertIn(command, core.CUE_TEXT, command)
            self.assertTrue(core.cue_for(command, next(iter(core.CUE_TEXT[command]))))


class SketchLabels(unittest.TestCase):
    def test_element_labels(self):
        self.assertEqual(core.sketch_element_label("Part::GeomLineSegment", 2), "Line 3")
        self.assertEqual(core.sketch_element_label("Part::GeomArcOfCircle", 1, True),
                         "Arc 2 (construction)")
        self.assertEqual(core.sketch_element_label("Part::GeomCircle", 0, False, "Vertex1"),
                         "Point of Circle 1")


if __name__ == "__main__":
    unittest.main()
