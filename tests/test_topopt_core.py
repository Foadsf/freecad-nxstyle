# SPDX-License-Identifier: LGPL-2.1-or-later
"""Topology optimization core against analytic, finite-difference and
qualitative oracles (NumPy/SciPy, no FreeCAD).

Benchmark framing, stated plainly: the MBB beam and cantilever below are the
classic cases of Bendsøe & Sigmund, *Topology Optimization: Theory, Methods
and Applications* (2003) and Andreassen et al., "Efficient topology
optimization in MATLAB using 88 lines of code", Struct. Multidisc. Optim. 43
(2011). No exact published compliance for our exact configuration (density
filter, our BC placement) could be sourced, so -- rather than hand-computing
an "expected" number and calling it an oracle -- these tests assert the
properties any correct implementation must have: compliance far below the
uniform-density design at equal volume, monotone improvement, volume
constraint met, symmetry of the MBB half-model's mirror, mesh-refinement
stability, and no checkerboarding. Where an exact oracle exists it is used:
the uniaxial patch test (closed-form compliance and stress) and central
finite differences of the compliance for the analytic sensitivity.
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle"))
try:
    import numpy as np
    import scipy.sparse  # noqa: F401  the solver's
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_QT") == "1":
        raise
    raise unittest.SkipTest("numpy or scipy is not installed") from None
from nxstyle import topopt_core as tc  # noqa: E402


class PatchTest(unittest.TestCase):
    def test_uniaxial_bar_matches_closed_form(self):
        # Bar L=10, height 2, t=1, E=1, total traction F=1 (consistent nodal
        # weights: corners half). Exact: compliance F^2 L/(EA) = 5, sx = 0.5.
        nelx, nely = 10, 2
        fixed = np.zeros(2 * (nelx + 1) * (nely + 1), dtype=bool)
        fixed[2 * tc.edge_nodes(nelx, nely, "left")] = True
        fixed[2 * tc.node_id(nelx, 0, 0) + 1] = True
        force = np.zeros_like(fixed, dtype=float)
        right = tc.edge_nodes(nelx, nely, "right")
        force[2 * right] = np.array([0.25, 0.5, 0.25])
        problem = tc.Problem(nelx=nelx, nely=nely,
                             material=tc.MATERIALS["Unit (E=1, for benchmarks)"],
                             fixed=fixed, load_cases=[(force, 1.0)], volfrac=0.9)
        solver = tc._Solver(problem)
        compliance, _dc, _u, von_mises = solver.analyse(np.ones((nely, nelx)), 3.0)
        self.assertAlmostEqual(compliance, 5.0, delta=1e-6)
        self.assertAlmostEqual(float(von_mises.max()), 0.5, delta=1e-6)


class Sensitivity(unittest.TestCase):
    def test_analytic_sensitivity_matches_finite_differences(self):
        problem = tc.cantilever_problem(12, 8)
        solver = tc._Solver(problem)
        rng = np.random.default_rng(7)
        x = 0.3 + 0.4 * rng.random((8, 12))
        _c, dc_dphys, _u, _vm = solver.analyse(solver.physical(x), 3.0)
        dc, _dv = solver.chain_rule(dc_dphys)
        for ey, ex in ((2, 3), (5, 9), (0, 11), (7, 0)):
            eps = 1e-6
            xp = x.copy(); xp[ey, ex] += eps
            xm = x.copy(); xm[ey, ex] -= eps
            cp = solver.analyse(solver.physical(xp), 3.0)[0]
            cm = solver.analyse(solver.physical(xm), 3.0)[0]
            fd = (cp - cm) / (2 * eps)
            self.assertAlmostEqual(fd, dc[ey, ex], delta=1e-4 * max(1.0, abs(fd)),
                                   msg=f"cell {(ey, ex)}")

    def test_sensitivities_beside_protected_collars(self):
        """Collars stay solid whatever the design does: beside them the gradient was 69% off, volume 58%."""
        problem = tc.bore_plate_problem(60, 40)
        solver = tc._Solver(problem)
        x = np.where(solver.designable, 0.3 + 0.4 * np.random.default_rng(1).random((40, 60)), 0.0)
        x[solver.solid] = 1.0
        dc, dv = solver.chain_rule(solver.analyse(solver.physical(x), 3.0)[1])
        solid = np.pad(solver.solid, 1)
        beside = (solid[2:, 1:-1] | solid[:-2, 1:-1] | solid[1:-1, 2:] | solid[1:-1, :-2]) & solver.designable
        cells = np.argwhere(beside)
        self.assertGreater(len(cells), 20)
        for ey, ex in cells[::len(cells) // 6].tolist():
            compliance, volume = [], []
            for step in (1e-5, -1e-5):
                moved = x.copy()
                moved[ey, ex] += step
                field = solver.physical(moved)
                compliance.append(solver.analyse(field, 3.0)[0])
                volume.append(field.sum())
            self.assertAlmostEqual((compliance[0] - compliance[1]) / 2e-5 / dc[ey, ex], 1.0, delta=1e-3)
            self.assertAlmostEqual((volume[0] - volume[1]) / 2e-5 / dv[ey, ex], 1.0, delta=1e-6)

    def test_filter_weights_are_the_cone_over_the_neighbours(self):
        problem = tc.cantilever_problem(9, 6, hx=2.0, hy=1.5, passive_void=np.arange(54).reshape(6, 9) % 11 == 5)
        problem.filter_radius_mm = 4.0
        solver = tc._Solver(problem)
        cells = np.argwhere(solver.active)
        self.assertEqual(solver.H.shape, (len(cells), len(cells)))
        apart = cells[:, None, :] - cells[None, :, :]
        weights = np.maximum(0.0, 4.0 - np.hypot(apart[..., 1] * 2.0, apart[..., 0] * 1.5))
        self.assertLess(float(np.abs(solver.H.toarray() - weights).max()), 1e-12)


class Benchmarks(unittest.TestCase):
    def test_mbb_beam_improves_far_below_uniform_at_equal_volume(self):
        result = tc.solve(tc.mbb_problem(60, 20, max_iterations=120))
        uniform = result.history[0]["compliance"]
        self.assertLess(result.compliance, 0.35 * uniform)
        self.assertAlmostEqual(result.volfrac, 0.5, delta=2e-3)
        self.assertEqual(result.checkerboard, 0.0)
        # compliance history falls overall (OC is not strictly monotone, so
        # compare windowed means, not neighbours)
        hist = [h["compliance"] for h in result.history]
        self.assertLess(np.mean(hist[-10:]), np.mean(hist[:10]))

    def test_cantilever_converges_and_beats_uniform(self):
        result = tc.solve(tc.cantilever_problem(60, 30))
        self.assertTrue(result.converged, result.reason)
        self.assertLess(result.compliance, 0.3 * result.history[0]["compliance"])
        self.assertAlmostEqual(result.volfrac, 0.5, delta=2e-3)
        self.assertEqual(result.checkerboard, 0.0)
        # material must reach the loaded tip and the clamped root
        self.assertGreater(result.physical[14:17, -3:].mean(), 0.3)
        self.assertGreater(result.physical[:, :3].mean(), 0.3)   # root chords

    def test_refinement_keeps_compliance_in_band(self):
        coarse = tc.solve(tc.cantilever_problem(30, 15, filter_radius_cells=1.5,
                                                max_iterations=100))
        fine = tc.solve(tc.cantilever_problem(60, 30, filter_radius_cells=3.0,
                                              max_iterations=100))
        # same physical filter radius (1.5 coarse cells = 3 fine cells): the
        # finer design may be a little better, never wildly different
        self.assertLess(fine.compliance, 1.15 * coarse.compliance)
        self.assertGreater(fine.compliance, 0.6 * coarse.compliance)

    def test_more_material_is_stiffer(self):
        light = tc.solve(tc.cantilever_problem(40, 20, volfrac=0.3, max_iterations=80))
        heavy = tc.solve(tc.cantilever_problem(40, 20, volfrac=0.6, max_iterations=80))
        self.assertLess(heavy.compliance, light.compliance)

    def test_deterministic(self):
        a = tc.solve(tc.cantilever_problem(24, 12, max_iterations=30))
        b = tc.solve(tc.cantilever_problem(24, 12, max_iterations=30))
        self.assertTrue(np.array_equal(a.physical, b.physical))
        self.assertEqual(a.compliance, b.compliance)


class PassiveAndBores(unittest.TestCase):
    def test_bore_plate_collars_and_interiors_respected(self):
        problem = tc.bore_plate_problem(48, 32, max_iterations=60)
        result = tc.solve(problem)
        self.assertTrue(np.all(result.physical[problem.passive_solid] == 1.0))
        self.assertTrue(np.all(result.physical[problem.passive_void] == 0.0))
        self.assertAlmostEqual(result.volfrac, 0.45, delta=2e-3)
        self.assertLess(result.compliance, 0.4 * result.history[0]["compliance"])

    def test_bore_validation_refusals(self):
        domain = np.ones((20, 30), dtype=bool)
        with self.assertRaises(tc.TopoptError):   # collar leaves the stock
            tc.apply_bores(30, 20, 2.0, 2.0, domain,
                           [tc.Bore(4.0, 20.0, 6.0, 5.0, "XY"),
                            tc.Bore(50.0, 20.0, 6.0, 5.0, "F", fy=-1.0)])
        with self.assertRaises(tc.TopoptError):   # no rigid-body restraint
            tc.apply_bores(30, 20, 2.0, 2.0, domain,
                           [tc.Bore(30.0, 20.0, 6.0, 5.0, "F", fy=-1.0)])
        with self.assertRaises(tc.TopoptError):   # bore too small for the grid
            tc.apply_bores(30, 20, 2.0, 2.0, domain,
                           [tc.Bore(15.0, 20.0, 2.0, 5.0, "XY"),
                            tc.Bore(45.0, 20.0, 6.0, 5.0, "F", fy=-1.0)])

    def test_volume_budget_below_collars_refused(self):
        problem = tc.bore_plate_problem(48, 32)
        problem.volfrac = 0.05
        with self.assertRaises(tc.TopoptError):
            tc.solve(problem)


class LoadCasesAndControl(unittest.TestCase):
    def test_multiple_load_cases_weighted(self):
        nelx, nely = 30, 15
        fixed = np.zeros(2 * (nelx + 1) * (nely + 1), dtype=bool)
        left = tc.edge_nodes(nelx, nely, "left")
        fixed[2 * left] = True
        fixed[2 * left + 1] = True
        down = np.zeros_like(fixed, dtype=float)
        down[2 * tc.node_id(nelx, nelx, nely) + 1] = -1.0
        up = np.zeros_like(fixed, dtype=float)
        up[2 * tc.node_id(nelx, nelx, 0) + 1] = 1.0
        problem = tc.Problem(
            nelx=nelx, nely=nely, material=tc.MATERIALS["Unit (E=1, for benchmarks)"],
            fixed=fixed, load_cases=[(down, 1.0), (up, 1.0)],
            filter_radius_mm=1.5, max_iterations=60)
        result = tc.solve(problem)
        # symmetric load pair on a symmetric domain -> symmetric design
        self.assertLess(float(np.max(np.abs(result.physical - result.physical[::-1]))), 0.05)
        self.assertAlmostEqual(result.volfrac, 0.5, delta=2e-3)

    def test_callback_cancellation_returns_partial(self):
        seen = []

        def callback(info):
            seen.append(info["iteration"])
            return info["iteration"] < 5

        result = tc.solve(tc.cantilever_problem(24, 12), callback=callback)
        self.assertTrue(result.cancelled)
        self.assertEqual(result.iterations, 5)
        self.assertEqual(seen, [1, 2, 3, 4, 5])

    def test_continuation_runs_and_meets_volume(self):
        result = tc.solve(tc.cantilever_problem(30, 15, penal_start=1.0,
                                                max_iterations=60))
        self.assertAlmostEqual(result.volfrac, 0.5, delta=2e-3)
        self.assertLess(result.compliance, result.history[0]["compliance"])


class Extraction(unittest.TestCase):
    def test_volume_matched_contours(self):
        result = tc.solve(tc.cantilever_problem(40, 20, max_iterations=60))
        loops, threshold, area = tc.extract_contours(result.physical)
        self.assertTrue(0.02 < threshold < 0.98)
        self.assertAlmostEqual(area, float(result.physical.sum()),
                               delta=0.02 * float(result.physical.sum()))
        outers = [pts for pts, depth in loops if depth % 2 == 0]
        self.assertEqual(len(outers), 1)

    def test_marching_squares_on_a_disc(self):
        y, x = np.mgrid[0:41, 0:41]
        field = np.exp(-((x - 20) ** 2 + (y - 20) ** 2) / 50.0)
        loops = tc.marching_squares(field, 0.5)
        self.assertEqual(len(loops), 1)
        area = abs(tc.polygon_area(loops[0][0]))
        # level set radius sqrt(50 ln 2) -> area pi * 50 * ln 2
        self.assertAlmostEqual(area, np.pi * 50 * np.log(2), delta=3.0)

    def test_material_ends_on_the_edge_of_the_grid(self):
        """At any threshold: the body stuck out of the plate by a part of a cell, or fell short of it."""
        for threshold in (0.2, 0.5, 0.9):
            loops = tc.marching_squares(np.ones((6, 10)), threshold)
            self.assertEqual(len(loops), 1)
            points = loops[0][0]
            for got, want in zip((*points.min(axis=0), *points.max(axis=0)), (-0.5, -0.5, 9.5, 5.5)):
                self.assertAlmostEqual(got, want, delta=1e-6, msg=f"threshold {threshold}")


class Validation(unittest.TestCase):
    def test_refusals(self):
        with self.assertRaises(tc.TopoptError):
            tc.solve(tc.cantilever_problem(300, 200))          # over the cell cap
        problem = tc.cantilever_problem(20, 10)
        problem.load_cases = []
        with self.assertRaises(tc.TopoptError):
            tc.solve(problem)
        problem = tc.cantilever_problem(20, 10, volfrac=0.99)
        with self.assertRaises(tc.TopoptError):
            tc.solve(problem)


if __name__ == "__main__":
    unittest.main()
