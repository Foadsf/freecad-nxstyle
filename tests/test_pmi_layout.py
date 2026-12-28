# SPDX-License-Identifier: LGPL-2.1-or-later
"""Automatic PMI placement: what a drafter would send back must not be there (no FreeCAD needed)."""

import math
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))

from nxstyle import gdt, pmi_layout as pl, svg_shapes  # noqa: E402

H = 4.0


def left_right(left, right, normal=None):
    if normal == "out":
        return {"left": pl.Attach(left, (-1.0, 0.0)), "right": pl.Attach(right, (1.0, 0.0))}
    return {"left": pl.Attach(left, normal), "right": pl.Attach(right, normal)}


def bush():
    """The guide bush of tutorial T in its Front plane: Ø40 x 8 flange, Ø25 x 30 shank, Ø16 bore."""
    flange = {"left": pl.Attach((-15.0, 8.0), (0.0, 1.0), 0.0, ((-20.0, 8.0), (20.0, 8.0))),
              "right": pl.Attach((15.0, 8.0), (0.0, 1.0), 0.0, ((-20.0, 8.0), (20.0, 8.0)))}
    shank = left_right((-12.5, 23.0), (12.5, 23.0), "out")
    bore = left_right((-8.0, 38.0), (8.0, 38.0), (0.0, 1.0))
    return [pl.Callout("d25", (31, H), shank, "shank", 0, True), pl.Callout("A", (H, 1.75 * H), shank, "shank", 3),
            pl.Callout("B", (H, 1.75 * H), flange, "flange", 3), pl.Callout("d16", (26, H), bore, "bore", 0, True),
            pl.Callout("coax", (18, H), bore, "bore", 1), pl.Callout("perp", (14, H), flange, "flange", 1),
            pl.Linear("30", (8, H), (0, 8), (0, 38), (0.0, 1.0), (-20, 20), (-12.5, 12.5)),
            pl.Linear("8", (14, H), (0, 0), (0, 8), (0.0, 1.0), (-20, 20), (-20, 20))], (-20.0, 0.0, 20.0, 38.0)


def plate(holes=4):
    """A 100 x 70 plate from above, with a callout for each of its holes, its width and its depth."""
    items = [pl.Callout(f"hole{i}", (30, H), dict.fromkeys(("left", "right"), pl.Attach(c, None, 4.0)), i, 0, True)
             for i, c in enumerate([(15.0, 15.0), (85.0, 15.0), (85.0, 55.0), (15.0, 55.0), (50.0, 35.0),
                                    (50.0, 15.0), (50.0, 55.0)][:holes])]
    edge = ((0.0, 0.0), (100.0, 0.0))
    side = ((0.0, 0.0), (0.0, 70.0))
    return items + [
        pl.Callout("B", (H, H), {"left": pl.Attach((12.0, 0.0), (0.0, -1.0), 0.0, edge),
                                 "right": pl.Attach((88.0, 0.0), (0.0, -1.0), 0.0, edge)}, "b", 3, False, True),
        pl.Callout("C", (H, H), {"left": pl.Attach((0.0, 35.0), (-1.0, 0.0), 0.0, side)}, "c", 3, False, True),
        pl.Linear("100", (14, H), (0, 0), (100, 0), (1.0, 0.0), (0, 70), (0, 70)),
        pl.Linear("15", (12, H), (0, 0), (15, 0), (1.0, 0.0), (0, 70), (11, 19)),
        pl.Linear("70", (12, H), (0, 0), (0, 70), (0.0, 1.0), (0, 100), (0, 100))], (0.0, 0.0, 100.0, 70.0)


def rect_of(item, placed):
    if isinstance(item, pl.Callout) and placed.side != "stands":
        return pl.callout_rect(placed.at, item.size, placed.side)
    return pl.rect_at(placed.at, item.size)


class Clean(unittest.TestCase):
    def check(self, items, box, **how):
        placed = pl.arrange(items, box, H, **how)
        self.assertEqual(set(placed), {i.key for i in items})
        self.assertEqual(pl.problems(items, placed, H, how.get("fixed", ())), [])
        for i in items:
            self.assertFalse(pl.overlap(rect_of(i, placed[i.key]), box), f"{i.key} lies over the part")
        return placed

    def test_the_guide_bush(self):
        items, box = bush()
        p = self.check(items, box)
        # one leader for a feature: its frame under its size, the datum symbol under that
        self.assertEqual({k: p[k].host for k in ("d25", "A", "d16", "coax", "perp", "B")},
                         {"d25": None, "A": "d25", "d16": None, "coax": "d16", "perp": None, "B": "perp"})
        for below, above in (("A", "d25"), ("coax", "d16"), ("B", "perp")):
            self.assertEqual(p[below].at[0], p[above].at[0])
            a, b = (rect_of(next(i for i in items if i.key == k), p[k]) for k in (above, below))
            self.assertAlmostEqual(a[1], b[3], msg=f"{below} touches {above}")
        # the short dimension nearer the part than the long one, both beside it
        self.assertLess(20.0, p["8"].at[0])
        self.assertLess(p["8"].at[0], p["30"].at[0])
        self.assertAlmostEqual(p["30"].at[1], 23.0)

    def test_the_old_column_is_found_faulty(self):
        """The control: one column left of the part in the order of creation, as labels were placed before."""
        items, box = bush()
        placed = {i.key: pl.Placed((-42.0, 42.0 - 1.3 * H * n), None, "left") for n, i in enumerate(items)}
        self.assertTrue(any("cross" in t for t in pl.problems(items, placed, H)))

    def test_plates_with_up_to_seven_callouts(self):
        for holes in range(1, 8):
            with self.subTest(holes=holes):
                self.check(*plate(holes))

    def test_a_datum_symbol_stands_on_its_face(self):
        items, box = plate(2)
        p = self.check(items, box)
        for key, normal in (("B", (0.0, -1.0)), ("C", (-1.0, 0.0))):
            self.assertEqual(p[key].side, "stands")
            attach = next(i for i in items if i.key == key).attach["left"]
            foot = pl.standing(attach, p[key].at, H)
            self.assertIsNotNone(foot, key)
            away = pl.sub(p[key].at, foot)
            self.assertAlmostEqual(pl.dot(pl.unit(away), normal), 1.0)

    def test_labels_the_user_placed_are_left_alone(self):
        items, box = bush()
        free = pl.arrange(items, box, H)
        spot = rect_of(items[3], free["d16"])
        fixed = [pl.Fixed(spot, [((spot[2], 40.0), (-8.0, 38.0))])]
        moved = self.check(items[:3] + items[4:6], box, fixed=fixed)
        self.assertNotEqual(moved["coax"].at, free["coax"].at)

    def test_margins_and_the_shunned_side(self):
        items, box = plate(4)
        items = [i for i in items if i.key != "15"]              # as near to one side as to the other
        p = self.check(items, box, margins={"right": 15.0}, first=("right", "up"), shun="right")
        self.assertGreaterEqual(p["70"].at[0] - 6, 115.0 - 1e-6)
        self.assertGreater(p["100"].at[1], 70.0)
        self.assertEqual({p[f"hole{i}"].side for i in range(4)}, {"left"})

    def test_a_leader_does_not_run_across_a_collar(self):
        # a journal left of a collar: from the right its leader would cross the collar
        for blocked, side in (("right", "left"), ("left", "right")):
            at = {s: pl.Attach((50.0, 24.0), (0.0, 1.0), 0.0, blocked=s == blocked) for s in ("left", "right")}
            p = self.check([pl.Callout("d24", (30, H), at, "d24", 0, True)], (0.0, 0.0, 100.0, 36.0))
            self.assertEqual(p["d24"].side, side)

    def test_it_is_quick_enough_to_run_on_every_new_pmi(self):
        items, box = plate(7)
        t = time.perf_counter()
        pl.arrange(items, box, H)
        self.assertLess(time.perf_counter() - t, 1.5)


class Dimensions(unittest.TestCase):
    def item(self, length, width=10.0):
        return pl.Linear("d", (width, H), (0, 0), (length, 0), (1.0, 0.0), (0, 20), (0, 20))

    def test_extension_lines_start_clear_of_the_part_and_pass_the_dimension_line(self):
        ext, line, arrows = pl.linear_lines(self.item(50), (25, -10), H)
        self.assertEqual(len(ext), 2)
        for (a, b), x in zip(ext, (0, 50)):
            self.assertAlmostEqual(a[0], x)
            self.assertAlmostEqual(a[1], -pl.CLEAR * H)
            self.assertAlmostEqual(b[1], -10 - pl.OVERSHOOT * H)
        self.assertEqual([a for a, _ in arrows], [(0, -10), (50, -10)])
        self.assertLess(line[0][1][0], 20)                       # interrupted by the text box, 20 to 30
        self.assertGreater(line[1][0][0], 30)

    def test_short_dimension_has_its_arrows_outside_and_its_text_beside_it(self):
        it = self.item(5)
        centres, _ = pl.lanes([it], (0, 0, 5, 20), H, H, -1)
        self.assertGreater(centres["d"][0] - 5, 5)
        _, line, arrows = pl.linear_lines(it, centres["d"], H)
        self.assertEqual([d for _, d in arrows], [(1.0, 0.0), (-1.0, 0.0)])
        self.assertLess(line[0][0][0], 0)
        below, _ = pl.lanes([it], (0, 0, 5, 20), H, H, -1, beyond=-1)
        self.assertLess(below["d"][0] + 5, 0)

    def test_labels_keep_clear_of_the_other_planes_labels(self):
        items = [pl.Callout("d9", (30, H), {"left": pl.Attach((10.0, 35.0), None, 4.0)}, "hole", 0, True),
                 pl.Callout("pos", (24, H), {"left": pl.Attach((10.0, 35.0), None, 4.0)}, "hole", 1)]
        box = (0.0, 0.0, 100.0, 70.0)
        alone = pl.arrange(items, box, H)
        first = rect_of(items[0], alone["d9"])
        placed = pl.arrange(items, box, H, beside=[pl.outline(first)])
        for i in items:
            self.assertFalse(pl.overlap(rect_of(i, placed[i.key]), first), i.key)
        self.assertEqual(pl.problems(items, placed, H), [])

    def test_outlines_apart(self):
        """Slanted outlines whose boxes overlap can still be apart; a line keeps its distance from an outline."""
        slanted = ((0.0, 0.0), (10.0, 10.0), (9.0, 11.0), (-1.0, 1.0))
        square = pl.outline((6.0, 0.0, 9.0, 3.0))
        self.assertTrue(pl.apart(slanted, square))
        self.assertFalse(pl.apart(slanted, pl.outline((4.0, 0.0, 9.0, 5.0))))
        self.assertTrue(pl.apart(((0.0, 4.0), (10.0, 4.0)), square, 0.9))
        self.assertFalse(pl.apart(((0.0, 4.0), (10.0, 4.0)), square, 1.1))

    def test_chained_dimensions_share_a_lane(self):
        a, b = self.item(30), pl.Linear("e", (10, H), (30, 0), (70, 0), (1.0, 0.0), (0, 20), (0, 20))
        whole = pl.Linear("w", (10, H), (0, 0), (70, 0), (1.0, 0.0), (0, 20), (0, 20))
        c, _ = pl.lanes([whole, a, b], (0, 0, 70, 20), H, H, -1)
        self.assertAlmostEqual(c["d"][1], c["e"][1])
        self.assertLess(c["w"][1], c["d"][1])

    def test_label_dropped_on_the_part_needs_no_extension_lines(self):
        ext, _, _ = pl.linear_lines(self.item(50), (25, 10), H)
        self.assertEqual(ext, [])

    def test_angle(self):
        s = math.sqrt(0.5)
        it = pl.Angular("a", (8, H), (0.0, 0.0), ((1.0, 0.0), (s, s)))
        at = pl.arrange([it], (-30.0, -20.0, 0.0, 20.0), H)["a"].at
        self.assertAlmostEqual(math.degrees(math.atan2(at[1], at[0])), 22.5)
        pieces, rays, arrows = pl.angular_lines(it, at, H)
        radius = math.hypot(*at)
        for p in pieces:
            for q in p:
                self.assertAlmostEqual(math.hypot(*q), radius)
        self.assertAlmostEqual(arrows[0][0][1], 0.0)
        self.assertAlmostEqual(arrows[1][0][0], arrows[1][0][1])


class Leaders(unittest.TestCase):
    def test_a_hole_is_met_radially(self):
        hole = pl.Attach((10.0, 5.0), None, 3.0)
        start, knee, _ = pl.leader(hole, (-20.0, 25.0), "left", H)
        self.assertAlmostEqual(math.hypot(start[0] - 10, start[1] - 5), 3.0)
        a, b = pl.unit(pl.sub(start, hole.point)), pl.unit(pl.sub(knee, hole.point))
        self.assertAlmostEqual(pl.dot(a, b), 1.0)

    def test_text_stands_on_its_reference_line(self):
        pts = pl.leader(pl.Attach((0.0, 0.0)), (-20.0, 10.0), "left", H, (12.0, H))
        self.assertEqual(pts[1][1], 10.0 - H / 2)
        self.assertEqual(pts[2], (-32.0, 10.0 - H / 2))

    def test_crossing_and_touching(self):
        self.assertTrue(pl.crossing((0, 0), (2, 2), (0, 2), (2, 0)))
        self.assertFalse(pl.crossing((0, 0), (2, 2), (2, 2), (4, 0)))
        self.assertTrue(pl.hits((0, 1), (4, 1), (1, 0, 2, 2)))
        self.assertFalse(pl.hits((0, 0), (4, 0), (1, 0, 2, 2)))

    def test_spread_keeps_the_order_and_the_gaps(self):
        out = pl.spread([5.0, 5.0, 5.0], [2.0, 4.0, 2.0], 1.0)
        self.assertAlmostEqual(out[0] - out[1], 4.0)
        self.assertAlmostEqual(out[1] - out[2], 4.0)
        self.assertAlmostEqual(sum(out) / 3, 5.0)
        self.assertEqual(pl.spread([20.0, 0.0], [2.0, 2.0], 1.0), [20.0, 0.0])


class SvgShapes(unittest.TestCase):
    def test_every_symbol_of_gdt_is_read(self):
        for name in gdt.CHARACTERISTICS:
            svg, w = gdt.feature_control_frame(name, "0.05", True, "MMC", [("A", "MMC"), ("B", "")])
            parts = svg_shapes.shapes(svg)
            texts = [p["text"] for p in parts if p["kind"] == "text"]
            self.assertIn("0.05", texts)
            self.assertIn("A", texts)
            for p in parts:
                for x, y in p.get("points", ()):
                    self.assertTrue(-0.5 <= x <= w + 0.5 and -0.5 <= y <= gdt.H + 0.5, f"{name}: ({x}, {y})")
        for weld in gdt.WELD_SYMBOLS:
            self.assertTrue(svg_shapes.shapes(gdt.weld_symbol(weld, "5", "50", "100", "convex", True)[0]))
        for made in (gdt.datum_target_symbol("A", 1, "area", "Ø5", True), gdt.surface_texture_symbol("1.6", "Ra", "M", "ground", "0.8"),
                     gdt.edge_symbol("internal", "sharp", "0.2"), gdt.datum_feature_symbol("A", "left")):
            self.assertTrue(svg_shapes.shapes(made[0]))

    def test_y_points_up_and_groups_move(self):
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 7"><g transform="translate(2,1) scale(1,-1)">'
               '<path d="M 0 0 h 3 v -2 z" fill="none" stroke="black"/></g></svg>')
        (line,) = svg_shapes.shapes(svg)
        self.assertEqual(line["points"], [(2.0, 6.0), (5.0, 6.0), (5.0, 4.0), (2.0, 6.0)])

    def test_arc_goes_the_way_its_flags_say(self):
        (pts, closed), = svg_shapes.path("M 1 0 A 1 1 0 0 1 0 1")       # a quarter about the origin
        self.assertFalse(closed)
        for x, y in pts:
            self.assertAlmostEqual(math.hypot(x, y), 1.0)
        (pts, _), = svg_shapes.path("M 1 0 A 1 1 0 1 0 0 1")            # the other three quarters
        self.assertLess(min(x for x, _ in pts), -0.9)

    def test_unknown_elements_are_refused(self):
        with self.assertRaises(ValueError):
            svg_shapes.shapes('<svg viewBox="0 0 1 1"><image/></svg>')
        with self.assertRaises(ValueError):
            svg_shapes.path("M 0")


if __name__ == "__main__":
    unittest.main()
