# SPDX-License-Identifier: LGPL-2.1-or-later
"""Topology optimization core: SIMP compliance minimisation on a structured 2D grid.

Clean-room implementation from the published literature -- Bendsøe & Sigmund,
*Topology Optimization: Theory, Methods and Applications* (2003); Andreassen et
al., "Efficient topology optimization in MATLAB using 88 lines of code", Struct.
Multidisc. Optim. 43 (2011) (the top88 formulation: density/sensitivity
filtering, optimality-criteria update); Liu & Tovar, "An efficient 3D topology
optimization code written in Matlab", Struct. Multidisc. Optim. 50 (2014)
(top110 passive-element handling). No third-party topology-optimization code
was copied; the element stiffness is derived here by Gauss quadrature of the
bilinear quadrilateral, not transcribed from any published matrix.

Model, in one paragraph: a constant-thickness plate on a regular grid of
bilinear 4-node quadrilateral (Q4) plane-stress elements, fully integrated
(2x2 Gauss). Each designable element carries a density in [xmin, 1]; its
stiffness is scaled by the SIMP interpolation ``emin + (1-emin) * rho**p``
(p = 3 by default, optional continuation ramp). A conical density filter of
physical radius (mm) regularises the design and suppresses checkerboarding.
The optimizer is the classic optimality-criteria (OC) update with move limits
and bisection on the volume Lagrange multiplier, minimising the weighted sum
of load-case compliances under one volume-fraction constraint. Passive solid
elements (e.g. protected collars around bores) are pinned at density 1 and
count toward the volume budget; passive void elements (bore interiors,
outside the stock outline) carry no stiffness at all and their exclusive
nodes are eliminated from the system.

Boundary conditions come in two shapes, both first-class: bore/port models
(circular bores with a protected collar, XY/X/Y component locks and rim-spread
loads, in the spirit of pin-jointed plate design) and plain edge/node
fixities and distributed loads. Multiple weighted load cases are supported.

This module imports NumPy/SciPy only -- never FreeCAD or Qt -- so it is
unit-testable against analytic and finite-difference oracles. It is
deterministic: no randomness anywhere, so the same inputs give bit-identical
designs.

Not offered here (named, not faked): 3D (H8) design domains, MMA, stress /
buckling / displacement / manufacturing constraints, Heaviside projection,
symmetry constraints, GPU acceleration. See docs topology-optimization page.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import sparse
from scipy.sparse import linalg as spla

__all__ = [
    "TopoptError", "Material", "MATERIALS", "Bore", "Problem", "Result",
    "solve", "apply_bores", "edge_nodes", "node_id", "checkerboard_metric",
    "grey_fraction", "smooth_field", "marching_squares", "extract_contours",
    "simplify_polygon", "mbb_problem", "cantilever_problem", "bore_plate_problem",
    "NOT_OFFERED",
]

NOT_OFFERED = (
    "3D design domains (this is a constant-thickness plate solver)",
    "stress, buckling, displacement, frequency or manufacturing constraints "
    "(compliance under a volume constraint only; peak stress is reported, not constrained)",
    "MMA and other general-purpose optimizers (optimality criteria only)",
    "Heaviside projection / robust formulation (grey densities are resolved at extraction)",
    "symmetry constraints on the density field",
    "GPU acceleration (vectorised NumPy assembly + sparse direct solve on CPU)",
    "unstructured or adaptive meshes (regular grid; stair-stepped stock outline)",
)

MAX_CELLS = 40000


class TopoptError(ValueError):
    """A topology-optimization problem that cannot be set up or solved as asked."""


@dataclass(frozen=True)
class Material:
    """Nominal isotropic material. Values are textbook room-temperature figures,
    illustrative for concept design -- not temper/process-certified data."""

    name: str
    youngs_mpa: float
    poisson: float
    density_g_cm3: float


MATERIALS = {
    "Aluminium 7075 (nominal)": Material("Aluminium 7075 (nominal)", 71700.0, 0.33, 2.81),
    "Titanium Ti-6Al-4V (nominal)": Material("Titanium Ti-6Al-4V (nominal)", 114000.0, 0.34, 4.43),
    "Steel 4140 (nominal)": Material("Steel 4140 (nominal)", 205000.0, 0.29, 7.85),
    "Aluminium 6061 (nominal)": Material("Aluminium 6061 (nominal)", 68900.0, 0.33, 2.70),
    "Unit (E=1, for benchmarks)": Material("Unit (E=1, for benchmarks)", 1.0, 0.3, 1.0),
}


@dataclass(frozen=True)
class Bore:
    """A circular bore/port in plate coordinates (mm, origin at the grid's lower-left corner).

    mode: "XY" both components locked on the rim, "X"/"Y" one component locked
    (roller-style), "F" a rim-spread force (fx, fy) in N, "-" a protected but
    unloaded hole. The annulus from radius to radius+wall is passive solid
    (the protected collar); the interior is passive void.
    """

    x: float
    y: float
    radius: float
    wall: float
    mode: str = "-"
    fx: float = 0.0
    fy: float = 0.0


def node_id(nelx, ix, iy):
    return iy * (nelx + 1) + ix


def edge_nodes(nelx, nely, side):
    """Node ids along one grid edge: 'left', 'right', 'bottom' or 'top'."""
    if side == "left":
        return np.array([node_id(nelx, 0, iy) for iy in range(nely + 1)])
    if side == "right":
        return np.array([node_id(nelx, nelx, iy) for iy in range(nely + 1)])
    if side == "bottom":
        return np.array([node_id(nelx, ix, 0) for ix in range(nelx + 1)])
    if side == "top":
        return np.array([node_id(nelx, ix, nely) for ix in range(nelx + 1)])
    raise TopoptError(f"unknown edge {side!r} (left, right, bottom, top)")


def _cell_centers(nelx, nely, hx, hy):
    xs = (np.arange(nelx) + 0.5) * hx
    ys = (np.arange(nely) + 0.5) * hy
    return np.meshgrid(xs, ys)  # each (nely, nelx), row 0 = bottom


def _node_coords(nelx, nely, hx, hy):
    xs = np.arange(nelx + 1) * hx
    ys = np.arange(nely + 1) * hy
    xx, yy = np.meshgrid(xs, ys)
    return xx.ravel(), yy.ravel()


def apply_bores(nelx, nely, hx, hy, domain, bores):
    """Turn bore/port definitions into masks, fixities and a force vector.

    ``domain`` is the (nely, nelx) boolean stock mask. Returns a dict with
    ``passive_solid``, ``passive_void`` (bool arrays), ``fixed`` (bool over
    2*nnode DOFs), ``force`` (float over DOFs) and ``rim_nodes`` per bore.
    Raises TopoptError when a collar leaves the stock, collars overlap, a rim
    has no nodes to carry its load/lock, or the locks leave a rigid-body mode
    free.
    """
    domain = np.asarray(domain, dtype=bool)
    if domain.shape != (nely, nelx):
        raise TopoptError(f"domain shape {domain.shape} does not match grid {(nely, nelx)}")
    cx, cy = _cell_centers(nelx, nely, hx, hy)
    nx, ny = _node_coords(nelx, nely, hx, hy)
    h = min(hx, hy)
    passive_solid = np.zeros_like(domain)
    passive_void = ~domain.copy()
    fixed = np.zeros(2 * len(nx), dtype=bool)
    force = np.zeros(2 * len(nx))
    rim_nodes = []
    collar_owner = -np.ones(domain.shape, dtype=int)
    for i, bore in enumerate(bores):
        if bore.mode not in ("XY", "X", "Y", "F", "-"):
            raise TopoptError(f"bore {i}: mode {bore.mode!r} is not one of XY, X, Y, F, -")
        if bore.radius <= 0 or bore.wall <= 0:
            raise TopoptError(f"bore {i}: radius and wall must be positive")
        if bore.radius < 1.5 * h or bore.wall < 1.5 * h:
            raise TopoptError(
                f"bore {i}: radius {bore.radius:g} mm / wall {bore.wall:g} mm are under "
                f"1.5 cells ({1.5 * h:g} mm); refine the grid or enlarge the bore")
        reach = bore.radius + bore.wall
        if bore.x - reach < 0 or bore.y - reach < 0 or \
                bore.x + reach > nelx * hx or bore.y + reach > nely * hy:
            raise TopoptError(f"bore {i}: protected collar leaves the stock outline")
        dist = np.hypot(cx - bore.x, cy - bore.y)
        interior = dist < bore.radius
        collar = (dist >= bore.radius) & (dist <= bore.radius + bore.wall)
        if np.any(collar & ~domain):
            raise TopoptError(f"bore {i}: protected collar leaves the stock outline")
        if np.any(collar & (collar_owner >= 0)):
            raise TopoptError(f"bore {i}: protected collar overlaps another bore's collar")
        if np.any(interior & passive_solid):
            raise TopoptError(f"bore {i}: interior overlaps another bore's collar")
        collar_owner[collar] = i
        passive_solid |= collar
        passive_void |= interior
        # Rim nodes: within 0.8 cell of the analytic circle, incident to an active cell.
        ndist = np.hypot(nx - bore.x, ny - bore.y)
        active = domain & ~passive_void
        incident = np.zeros(len(nx), dtype=bool)
        ey, ex = np.nonzero(active)
        for dy in (0, 1):
            for dx in (0, 1):
                incident[node_id(nelx, ex + dx, ey + dy)] = True
        rim = np.nonzero((np.abs(ndist - bore.radius) <= 0.8 * h) & incident)[0]
        rim_nodes.append(rim)
        if bore.mode in ("XY", "X", "Y"):
            if len(rim) == 0:
                raise TopoptError(f"bore {i}: no rim nodes to lock; refine the grid")
            if "X" in bore.mode:
                fixed[2 * rim] = True
            if "Y" in bore.mode:
                fixed[2 * rim + 1] = True
        elif bore.mode == "F":
            if len(rim) == 0:
                raise TopoptError(f"bore {i}: no rim nodes to load; refine the grid")
            if bore.fx == 0.0 and bore.fy == 0.0:
                raise TopoptError(f"bore {i}: load mode with zero force")
            force[2 * rim] += bore.fx / len(rim)
            force[2 * rim + 1] += bore.fy / len(rim)
    passive_solid &= ~passive_void
    _check_rigid_body(nelx, nely, hx, hy, fixed)
    return {"passive_solid": passive_solid, "passive_void": passive_void,
            "fixed": fixed, "force": force, "rim_nodes": rim_nodes}


def _check_rigid_body(nelx, nely, hx, hy, fixed):
    """The locked DOFs must restrain both translations and rotation."""
    nx, ny = _node_coords(nelx, nely, hx, hy)
    xc, yc = nx.mean(), ny.mean()
    rows = []
    for dof in np.nonzero(fixed)[0]:
        node, comp = divmod(int(dof), 2)
        if comp == 0:
            rows.append([1.0, 0.0, -(ny[node] - yc)])
        else:
            rows.append([0.0, 1.0, nx[node] - xc])
    if len(rows) < 3 or np.linalg.matrix_rank(np.array(rows)) < 3:
        raise TopoptError(
            "the locks do not restrain all rigid-body modes (need at least three "
            "locked components that also stop rotation)")


@dataclass
class Problem:
    """One topology-optimization problem on a structured plate grid.

    Densities live on (nely, nelx) arrays, row 0 at the bottom (y = 0).
    ``load_cases`` is a list of (force vector over 2*nnode DOFs, weight).
    ``volfrac`` is the retained fraction of the *active* stock (designable +
    passive solid; passive void excluded), so protected collars spend part
    of the budget.
    """

    nelx: int
    nely: int
    hx: float = 1.0
    hy: float = 1.0
    thickness: float = 1.0
    material: Material = field(default_factory=lambda: MATERIALS["Aluminium 7075 (nominal)"])
    volfrac: float = 0.5
    penal: float = 3.0
    penal_start: float | None = None   # continuation: ramp penal_start -> penal
    filter_radius_mm: float = 2.5      # physical radius; converted with cell pitch
    passive_solid: np.ndarray | None = None
    passive_void: np.ndarray | None = None
    fixed: np.ndarray | None = None
    load_cases: list = field(default_factory=list)
    xmin: float = 0.001
    emin: float = 1e-6                 # relative stiffness floor
    move_limit: float = 0.2
    max_iterations: int = 200
    change_tol: float = 0.01
    min_iterations: int = 10

    def validate(self):
        if self.nelx < 2 or self.nely < 2:
            raise TopoptError("grid must be at least 2x2 cells")
        if self.nelx * self.nely > MAX_CELLS:
            raise TopoptError(
                f"grid {self.nelx}x{self.nely} exceeds the {MAX_CELLS}-cell cap; "
                "coarsen the pitch (concept-design resolution, by design)")
        if self.hx <= 0 or self.hy <= 0 or self.thickness <= 0:
            raise TopoptError("cell pitch and thickness must be positive")
        if not 0.02 <= self.volfrac <= 0.98:
            raise TopoptError(f"volume fraction {self.volfrac:g} outside [0.02, 0.98]")
        if self.penal < 1.0:
            raise TopoptError("penalization exponent must be >= 1")
        if self.filter_radius_mm <= 0:
            raise TopoptError("filter radius must be positive")
        if not self.load_cases:
            raise TopoptError("no load case: add a force bore, an edge load or a load case")
        shape = (self.nely, self.nelx)
        for name in ("passive_solid", "passive_void"):
            mask = getattr(self, name)
            if mask is not None and np.asarray(mask).shape != shape:
                raise TopoptError(f"{name} shape {np.asarray(mask).shape} != grid {shape}")
        nnode = (self.nelx + 1) * (self.nely + 1)
        if self.fixed is None or len(self.fixed) != 2 * nnode:
            raise TopoptError("fixed DOF mask missing or wrong length")
        if not np.any(self.fixed):
            raise TopoptError("nothing is locked; the plate would float")
        for force, weight in self.load_cases:
            if len(force) != 2 * nnode:
                raise TopoptError("load-case force vector has the wrong length")
            if weight <= 0:
                raise TopoptError("load-case weights must be positive")
            free_force = np.asarray(force, dtype=float)[~np.asarray(self.fixed, dtype=bool)]
            if not np.any(free_force):
                raise TopoptError("a load case applies no force to free DOFs")
        solid = self._mask("passive_solid")
        void = self._mask("passive_void")
        if np.any(solid & void):
            raise TopoptError("passive solid and passive void overlap")
        active = ~void
        if solid.sum() >= self.volfrac * active.sum():
            raise TopoptError(
                f"protected material alone ({solid.sum()} cells) meets or exceeds the "
                f"volume budget ({self.volfrac:g} of {active.sum()} active cells); "
                "raise the volume fraction or shrink the collars")
        return self

    def _mask(self, name):
        mask = getattr(self, name)
        if mask is None:
            return np.zeros((self.nely, self.nelx), dtype=bool)
        return np.asarray(mask, dtype=bool)


@dataclass
class Result:
    density: np.ndarray          # design variables (nely, nelx); passive solid 1, void 0
    physical: np.ndarray         # filtered densities actually analysed
    compliance: float            # weighted sum over load cases, N*mm
    history: list                # per-iteration dicts
    iterations: int
    converged: bool
    cancelled: bool
    reason: str
    von_mises: np.ndarray        # element-centre effective von Mises, MPa (first load case)
    displacement: np.ndarray     # nodal displacements, first load case (2*nnode)
    max_displacement: float      # mm, first load case
    volfrac: float               # achieved, of active stock
    problem: Problem = None

    @property
    def grey_fraction(self):
        return grey_fraction(self.physical)

    @property
    def checkerboard(self):
        return checkerboard_metric(self.physical)


def grey_fraction(physical):
    """Fraction of active cells at intermediate density (0.1..0.9)."""
    active = physical[physical > 0]
    if active.size == 0:
        return 0.0
    return float(np.mean((active > 0.1) & (active < 0.9)))


def checkerboard_metric(physical):
    """Fraction of 2x2 blocks in a perfect alternating high/low pattern.

    A filtered design should score ~0; an unfiltered Q4 design checkerboards
    and scores high. This is the falsifying guard for the filter.
    """
    x = physical
    if x.shape[0] < 2 or x.shape[1] < 2:
        return 0.0
    a, b = x[:-1, :-1], x[:-1, 1:]
    c, d = x[1:, :-1], x[1:, 1:]
    hi, lo = 0.9, 0.1
    alt1 = (a > hi) & (d > hi) & (b < lo) & (c < lo)
    alt2 = (b > hi) & (c > hi) & (a < lo) & (d < lo)
    return float(np.mean(alt1 | alt2))


# --------------------------------------------------------------------- FEM core
def _element_stiffness(hx, hy, nu):
    """Q4 plane-stress element stiffness for E = 1, thickness = 1, by 2x2 Gauss quadrature.

    Local node order: bottom-left, bottom-right, top-right, top-left.
    """
    dmat = (1.0 / (1.0 - nu ** 2)) * np.array(
        [[1.0, nu, 0.0], [nu, 1.0, 0.0], [0.0, 0.0, (1.0 - nu) / 2.0]])
    ke = np.zeros((8, 8))
    g = 1.0 / math.sqrt(3.0)
    for xi in (-g, g):
        for eta in (-g, g):
            # derivatives of the bilinear shape functions w.r.t. x, y
            dndxi = 0.25 * np.array([-(1 - eta), (1 - eta), (1 + eta), -(1 + eta)])
            dndeta = 0.25 * np.array([-(1 - xi), -(1 + xi), (1 + xi), (1 - xi)])
            dndx, dndy = dndxi * (2.0 / hx), dndeta * (2.0 / hy)
            bmat = np.zeros((3, 8))
            bmat[0, 0::2] = dndx
            bmat[1, 1::2] = dndy
            bmat[2, 0::2] = dndy
            bmat[2, 1::2] = dndx
            ke += bmat.T @ dmat @ bmat * (hx * hy / 4.0)
    return ke


def _centroid_b(hx, hy):
    dndx = np.array([-1.0, 1.0, 1.0, -1.0]) / (2.0 * hx)
    dndy = np.array([-1.0, -1.0, 1.0, 1.0]) / (2.0 * hy)
    bmat = np.zeros((3, 8))
    bmat[0, 0::2] = dndx
    bmat[1, 1::2] = dndy
    bmat[2, 0::2] = dndy
    bmat[2, 1::2] = dndx
    return bmat


class _Solver:
    """Precomputed assembly indices + density filter for one Problem."""

    def __init__(self, problem):
        p = problem.validate()
        self.p = p
        nelx, nely = p.nelx, p.nely
        self.solid = p._mask("passive_solid")
        self.void = p._mask("passive_void")
        self.active = ~self.void
        self.designable = self.active & ~self.solid
        # element DOF table
        ey, ex = np.mgrid[0:nely, 0:nelx]
        n1 = node_id(nelx, ex, ey)
        nodes = np.stack([n1, n1 + 1, n1 + nelx + 2, n1 + nelx + 1], axis=-1)
        self.edof = np.zeros((nely, nelx, 8), dtype=int)
        self.edof[..., 0::2] = 2 * nodes
        self.edof[..., 1::2] = 2 * nodes + 1
        self.edof_flat = self.edof.reshape(-1, 8)
        self.ik = np.repeat(self.edof_flat, 8, axis=1).ravel()
        self.jk = np.tile(self.edof_flat, (1, 8)).ravel()
        self.ke0 = _element_stiffness(p.hx, p.hy, p.material.poisson)
        self.ke_flat = self.ke0.ravel()
        # free DOFs: incident to an active element and not locked. Nodes touched
        # only by void carry no stiffness and are eliminated outright.
        incident = np.zeros((nely + 1) * (nelx + 1), dtype=bool)
        incident[np.unique(nodes[self.active])] = True
        ndof = 2 * len(incident)
        self.free = np.nonzero(np.repeat(incident, 2) & ~np.asarray(p.fixed, dtype=bool))[0]
        self.ndof = ndof
        self._build_filter()

    def _build_filter(self):
        """Conical density filter over active elements, radius in mm."""
        p = self.p
        nelx, nely = p.nelx, p.nely
        r = p.filter_radius_mm
        rx = int(math.ceil(r / p.hx))
        ry = int(math.ceil(r / p.hy))
        active_idx = -np.ones((nely, nelx), dtype=int)
        n = int(self.active.sum())
        active_idx[self.active] = np.arange(n)
        self.active_idx = active_idx
        rows, cols, vals = [], [], []
        # one neighbour offset at a time, for all cells at once
        for dy in range(-min(ry, nely - 1), min(ry, nely - 1) + 1):
            for dx in range(-min(rx, nelx - 1), min(rx, nelx - 1) + 1):
                w = r - math.hypot(dx * p.hx, dy * p.hy)
                if w <= 0:
                    continue
                here = active_idx[max(0, -dy):nely - max(0, dy), max(0, -dx):nelx - max(0, dx)]
                there = active_idx[max(0, dy):nely - max(0, -dy), max(0, dx):nelx - max(0, -dx)]
                both = (here >= 0) & (there >= 0)
                rows.append(here[both])
                cols.append(there[both])
                vals.append(np.full(int(both.sum()), w))
        self.H = sparse.csc_matrix(
            (np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
        self.Hs = np.asarray(self.H.sum(axis=1)).ravel()
        self.Hs[self.Hs == 0] = 1.0

    def physical(self, x):
        """Filtered densities: designable from the filter, solid 1, void 0."""
        full = np.zeros((self.p.nely, self.p.nelx))
        full[self.solid] = 1.0
        full[self.designable] = x[self.designable]
        phys = np.zeros_like(full)
        phys[self.active] = (self.H @ full[self.active]) / self.Hs
        phys[self.solid] = 1.0
        phys[self.void] = 0.0
        return phys

    def analyse(self, phys, penal):
        """Compliance, dCompliance/dPhys, displacements and von Mises for a physical field."""
        p = self.p
        mult = np.zeros_like(phys)
        mult[self.active] = p.emin + (1.0 - p.emin) * phys[self.active] ** penal
        scale = p.material.youngs_mpa * p.thickness
        values = (scale * mult.ravel()[:, None] * self.ke_flat[None, :]).ravel()
        kmat = sparse.csc_matrix((values, (self.ik, self.jk)), shape=(self.ndof, self.ndof))
        kfree = kmat[self.free][:, self.free]
        try:
            factor = spla.splu(kfree.tocsc())
        except RuntimeError as exc:
            raise TopoptError(
                "the stiffness matrix is singular: the locks probably leave a "
                "rigid-body mode free, or loaded material is disconnected") from exc
        compliance = 0.0
        dc_dphys = np.zeros_like(phys)
        displacements = []
        for force, weight in p.load_cases:
            force = np.asarray(force, dtype=float)
            u = np.zeros(self.ndof)
            u[self.free] = factor.solve(force[self.free])
            if not np.all(np.isfinite(u)):
                raise TopoptError("the equilibrium solve produced non-finite displacements")
            residual = kfree @ u[self.free] - force[self.free]
            scale_f = max(np.linalg.norm(force[self.free]), 1e-30)
            if np.linalg.norm(residual) / scale_f > 1e-6:
                raise TopoptError("equilibrium residual too large; the system is ill-conditioned")
            ue = u[self.edof_flat]                       # (nel, 8)
            ce = np.einsum("ei,ij,ej->e", ue, self.ke0, ue).reshape(phys.shape)
            compliance += weight * float(force @ u)
            dc_dphys[self.active] -= (
                weight * scale * penal * (1.0 - p.emin)
                * phys[self.active] ** (penal - 1.0) * ce[self.active])
            displacements.append(u)
        von_mises = self._von_mises(phys, penal, displacements[0])
        return compliance, dc_dphys, displacements, von_mises

    def _von_mises(self, phys, penal, u):
        """Element-centre effective (SIMP-scaled) von Mises stress, MPa."""
        p = self.p
        nu = p.material.poisson
        dmat = (p.material.youngs_mpa / (1.0 - nu ** 2)) * np.array(
            [[1.0, nu, 0.0], [nu, 1.0, 0.0], [0.0, 0.0, (1.0 - nu) / 2.0]])
        bmat = _centroid_b(p.hx, p.hy)
        ue = u[self.edof_flat]
        stress = ue @ (dmat @ bmat).T                    # (nel, 3): sx, sy, txy
        mult = np.zeros_like(phys)
        mult[self.active] = p.emin + (1.0 - p.emin) * phys[self.active] ** penal
        stress = stress * mult.ravel()[:, None]
        sx, sy, txy = stress[:, 0], stress[:, 1], stress[:, 2]
        vm = np.sqrt(np.maximum(sx ** 2 - sx * sy + sy ** 2 + 3.0 * txy ** 2, 0.0))
        return vm.reshape(phys.shape)

    def chain_rule(self, dc_dphys):
        """dCompliance/dDesign and dVolume/dDesign through the density filter."""
        dc = np.zeros_like(dc_dphys)
        dv = np.zeros_like(dc_dphys)
        # Protected cells stay at 1 whatever the design does, so neither their
        # compliance nor their volume passes through the filter to the cells
        # beside them.
        follows = (~self.solid)[self.active].astype(float)
        dc[self.active] = self.H.T @ (follows * dc_dphys[self.active] / self.Hs)
        dv[self.active] = self.H.T @ (follows / self.Hs)
        return dc, dv


def solve(problem, callback=None, cancelled=None):
    """Run the SIMP/OC optimisation. Deterministic; cancellable.

    ``callback(info)`` is called after each iteration with a dict (iteration,
    density, physical, compliance, volfrac, von_mises, change, penal); return
    False to stop. ``cancelled()`` returning True also stops. Either way the
    best-so-far design is returned with ``cancelled=True``.
    """
    solver = _Solver(problem)
    p = problem
    n_active = int(solver.active.sum())
    target_volume = p.volfrac * n_active

    # Uniform volume-feasible start (bisection; the filter of a uniform field
    # is uniform away from passive material, so this converges exactly).
    lo, hi = p.xmin, 1.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        x = np.full((p.nely, p.nelx), mid)
        if solver.physical(x).sum() < target_volume:
            lo = mid
        else:
            hi = mid
    x = np.full((p.nely, p.nelx), 0.5 * (lo + hi))
    x[solver.solid] = 1.0
    x[solver.void] = 0.0

    history = []
    compliance = math.inf
    von_mises = np.zeros_like(x)
    displacement = np.zeros(solver.ndof)
    converged = cancelled_flag = False
    reason = f"iteration limit ({p.max_iterations}) reached"
    iteration = 0
    for iteration in range(1, p.max_iterations + 1):
        if p.penal_start is not None and p.penal_start < p.penal:
            ramp = min(1.0, iteration / max(1, p.max_iterations // 2))
            penal = p.penal_start + (p.penal - p.penal_start) * ramp
        else:
            penal = p.penal
        phys = solver.physical(x)
        compliance, dc_dphys, displacements, von_mises = solver.analyse(phys, penal)
        displacement = displacements[0]
        dc, dv = solver.chain_rule(dc_dphys)
        volfrac = float(phys.sum() / n_active)
        # OC update with bisection on the volume multiplier. The volume of the
        # *physical* field is what must meet the budget, so each trial design
        # is filtered before its volume is measured.
        x_new = _oc_update(solver, x, dc, dv, target_volume)
        change = float(np.max(np.abs(x_new[solver.designable] - x[solver.designable])))
        history.append({"iteration": iteration, "compliance": compliance,
                        "volfrac": volfrac, "change": change, "penal": penal,
                        "max_displacement": float(np.max(np.hypot(
                            displacement[0::2], displacement[1::2]))),
                        "peak_von_mises": float(von_mises.max()) if von_mises.size else 0.0})
        x = x_new
        if callback is not None:
            info = {"iteration": iteration, "density": x.copy(),
                    "physical": solver.physical(x), "compliance": compliance,
                    "volfrac": volfrac, "von_mises": von_mises.copy(),
                    "change": change, "penal": penal}
            if callback(info) is False:
                cancelled_flag, reason = True, "cancelled by callback"
                break
        if cancelled is not None and cancelled():
            cancelled_flag, reason = True, "cancelled"
            break
        if iteration >= p.min_iterations and change < p.change_tol:
            converged, reason = True, f"density change {change:.4g} below {p.change_tol:g}"
            break
    phys = solver.physical(x)
    compliance, _dc, displacements, von_mises = solver.analyse(phys, p.penal)
    displacement = displacements[0]
    return Result(
        density=x, physical=phys, compliance=compliance, history=history,
        iterations=iteration, converged=converged, cancelled=cancelled_flag,
        reason=reason, von_mises=von_mises, displacement=displacement,
        max_displacement=float(np.max(np.hypot(displacement[0::2], displacement[1::2]))),
        volfrac=float(phys.sum() / n_active), problem=p)


def _oc_update(solver, x, dc, dv, target_volume):
    p = solver.p
    designable = solver.designable
    ratio = np.zeros_like(x)
    # dc <= 0, dv > 0 on designable cells; guard the degenerate dc == 0 cell
    ratio[designable] = -dc[designable] / np.maximum(dv[designable], 1e-30)
    lo_bound = np.maximum(p.xmin, x - p.move_limit)
    hi_bound = np.minimum(1.0, x + p.move_limit)

    def trial(lam):
        cand = x.copy()
        cand[designable] = np.clip(
            x[designable] * np.sqrt(ratio[designable] / lam),
            lo_bound[designable], hi_bound[designable])
        cand[solver.solid] = 1.0
        cand[solver.void] = 0.0
        return cand

    lam_lo, lam_hi = 1e-12, 1e12
    for _ in range(200):
        lam = math.sqrt(lam_lo * lam_hi)
        cand = trial(lam)
        volume = solver.physical(cand).sum()
        if volume > target_volume:
            lam_lo = lam
        else:
            lam_hi = lam
        if abs(volume - target_volume) < 1e-6 * max(target_volume, 1.0):
            break
    return trial(math.sqrt(lam_lo * lam_hi))


# ------------------------------------------------------------------ extraction
def smooth_field(physical, sigma_cells=0.8):
    """Separable Gaussian smoothing with edge renormalisation (for contouring)."""
    if sigma_cells <= 0:
        return physical.copy()
    radius = max(1, int(math.ceil(3 * sigma_cells)))
    t = np.arange(-radius, radius + 1)
    kernel = np.exp(-0.5 * (t / sigma_cells) ** 2)

    def conv_axis(a, axis):
        pad = [(0, 0)] * a.ndim
        pad[axis] = (radius, radius)
        ap = np.pad(a, pad, mode="edge")
        wp = np.pad(np.ones_like(a), pad, mode="constant")
        out = np.apply_along_axis(lambda m: np.convolve(m, kernel, mode="valid"), axis, ap)
        wsum = np.apply_along_axis(lambda m: np.convolve(m, kernel, mode="valid"), axis, wp)
        return out / np.maximum(wsum, 1e-30)

    return conv_axis(conv_axis(physical, 1), 0)


def marching_squares(field_values, threshold):
    """Contour loops of ``field_values >= threshold`` on the cell-centre lattice.

    Returns a list of (points, depth) where points is an (n, 2) array in
    cell-centre coordinates (x = column, y = row) and depth is the nesting
    depth (0 = outer boundary, 1 = hole, ...). The border added around the
    field closes every loop, exactly on the edge of the grid (half a cell
    beyond the outermost centres) where material reaches it.
    """
    f = np.pad(np.asarray(field_values, dtype=float), 1, mode="edge")
    ring = np.ones(f.shape, dtype=bool)
    ring[1:-1, 1:-1] = False
    f[ring] = np.minimum(2.0 * threshold - f[ring], threshold - 1e-9)
    segments = []          # ((x1, y1), (x2, y2)) in padded coordinates
    above = (f >= threshold).astype(int)
    cases = above[:-1, :-1] + 2 * above[:-1, 1:] + 4 * above[1:, 1:] + 8 * above[1:, :-1]
    for j, i in np.argwhere((cases > 0) & (cases < 15)).tolist():
        corners = [float(v) for v in (f[j, i], f[j, i + 1], f[j + 1, i + 1], f[j + 1, i])]  # BL BR TR TL
        case = int(cases[j, i])
        # edge crossing points: bottom, right, top, left
        def interp(pa, pb, va, vb):
            t = 0.5 if vb == va else (threshold - va) / (vb - va)
            return (pa[0] + t * (pb[0] - pa[0]), pa[1] + t * (pb[1] - pa[1]))
        pts = {
            "B": interp((i, j), (i + 1, j), corners[0], corners[1]),
            "R": interp((i + 1, j), (i + 1, j + 1), corners[1], corners[2]),
            "T": interp((i, j + 1), (i + 1, j + 1), corners[3], corners[2]),
            "L": interp((i, j), (i, j + 1), corners[0], corners[3]),
        }
        table = {
            1: [("L", "B")], 2: [("B", "R")], 3: [("L", "R")], 4: [("R", "T")],
            6: [("B", "T")], 7: [("L", "T")], 8: [("T", "L")], 9: [("B", "T")],
            11: [("R", "T")], 12: [("R", "L")], 13: [("B", "R")], 14: [("L", "B")],
        }
        if case == 5:      # saddle BL+TR
            pairs = [("L", "T"), ("B", "R")] if np.mean(corners) >= threshold \
                else [("L", "B"), ("R", "T")]
        elif case == 10:   # saddle BR+TL
            pairs = [("L", "B"), ("R", "T")] if np.mean(corners) >= threshold \
                else [("L", "T"), ("B", "R")]
        else:
            pairs = table[case]
        for a, b in pairs:
            segments.append((pts[a], pts[b]))
    loops = _stitch(segments)
    # back to unpadded cell-centre coordinates
    loops = [pts - 1.0 for pts in loops if len(pts) >= 3]
    result = []
    for pts in loops:
        depth = sum(1 for other in loops
                    if other is not pts and _point_in_polygon(pts[0], other))
        result.append((pts, depth))
    return result


def _stitch(segments):
    """Join marching-squares segments into closed loops by matching endpoints."""
    def key(pt):
        return (round(pt[0], 9), round(pt[1], 9))
    adjacency = {}
    for idx, (a, b) in enumerate(segments):
        adjacency.setdefault(key(a), []).append(idx)
        adjacency.setdefault(key(b), []).append(idx)
    used = [False] * len(segments)
    loops = []
    for start in range(len(segments)):
        if used[start]:
            continue
        used[start] = True
        a, b = segments[start]
        loop = [a, b]
        while key(loop[-1]) != key(loop[0]):
            nxt = None
            for idx in adjacency.get(key(loop[-1]), []):
                if not used[idx]:
                    nxt = idx
                    break
            if nxt is None:
                break
            used[nxt] = True
            p, q = segments[nxt]
            loop.append(q if key(p) == key(loop[-1]) else p)
        if len(loop) >= 4 and key(loop[-1]) == key(loop[0]):
            loops.append(np.array(loop[:-1], dtype=float))
    return loops


def _point_in_polygon(pt, polygon):
    x, y = pt
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            if x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                inside = not inside
    return inside


def polygon_area(points):
    x, y = points[:, 0], points[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def simplify_polygon(points, tol=0.15):
    """Douglas-Peucker simplification of a closed polygon (tol in cell units)."""
    pts = [tuple(p) for p in points]
    if len(pts) <= 4:
        return np.array(pts)
    # split the ring at the point farthest from pts[0] so DP sees two chains
    far = max(range(len(pts)),
              key=lambda i: (pts[i][0] - pts[0][0]) ** 2 + (pts[i][1] - pts[0][1]) ** 2)
    chain1 = pts[:far + 1]
    chain2 = pts[far:] + [pts[0]]

    def dp(chain):
        if len(chain) <= 2:
            return chain
        a, b = np.array(chain[0]), np.array(chain[-1])
        ab = b - a
        norm = np.hypot(*ab)
        dists = []
        for p in chain[1:-1]:
            if norm == 0:
                dists.append(np.hypot(*(np.array(p) - a)))
            else:
                dists.append(abs(ab[0] * (p[1] - a[1]) - ab[1] * (p[0] - a[0])) / norm)
        if not dists or max(dists) <= tol:
            return [chain[0], chain[-1]]
        k = int(np.argmax(dists)) + 1
        return dp(chain[:k + 1])[:-1] + dp(chain[k:])

    ring = dp(chain1)[:-1] + dp(chain2)[:-1]
    return np.array(ring, dtype=float)


def extract_contours(physical, target_area_cells=None, sigma_cells=0.8, simplify_tol=0.15):
    """Volume-matched contour extraction from a physical density field.

    The field is Gaussian-smoothed, then the threshold is bisected so the
    enclosed area matches ``target_area_cells`` (default: the density volume
    sum) -- volume-matched thresholding rather than a fixed 0.5 cut, so the
    extracted solid keeps the optimizer's material budget. Returns
    (loops, threshold, enclosed_area_cells); loops are (points, depth) with
    points in cell-centre coordinates, simplified.
    """
    field_values = smooth_field(np.asarray(physical, dtype=float), sigma_cells)
    if target_area_cells is None:
        target_area_cells = float(np.asarray(physical, dtype=float).sum())

    def enclosed(thr):
        loops = marching_squares(field_values, thr)
        area = sum(((-1) ** depth) * abs(polygon_area(pts)) for pts, depth in loops)
        return loops, area

    lo, hi = 0.02, 0.98
    loops, area = enclosed(0.5)
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        loops, area = enclosed(mid)
        if area > target_area_cells:
            lo = mid
        else:
            hi = mid
        if abs(area - target_area_cells) < 1e-3 * max(target_area_cells, 1.0):
            break
    threshold = 0.5 * (lo + hi)
    loops, area = enclosed(threshold)
    simplified = []
    for pts, depth in loops:
        if abs(polygon_area(pts)) < 0.5:      # sub-cell debris
            continue
        simple = simplify_polygon(pts, simplify_tol)
        if len(simple) >= 3:
            simplified.append((simple, depth))
    if not simplified:
        raise TopoptError("extraction found no material contour; the design may be all void")
    return simplified, threshold, area


# -------------------------------------------------------------------- presets
def mbb_problem(nelx=60, nely=20, volfrac=0.5, filter_radius_cells=1.5, **kw):
    """The MBB beam (half-model): unit load down at the top-left corner, left edge
    rollers in x, bottom-right corner supported in y. Unit material, unit cells --
    the classic benchmark of Bendsøe & Sigmund / Andreassen et al. (top88)."""
    fixed = np.zeros(2 * (nelx + 1) * (nely + 1), dtype=bool)
    fixed[2 * edge_nodes(nelx, nely, "left")] = True                    # symmetry rollers
    fixed[2 * node_id(nelx, nelx, 0) + 1] = True                        # support
    force = np.zeros_like(fixed, dtype=float)
    force[2 * node_id(nelx, 0, nely) + 1] = -1.0
    return Problem(nelx=nelx, nely=nely, volfrac=volfrac,
                   material=MATERIALS["Unit (E=1, for benchmarks)"],
                   filter_radius_mm=filter_radius_cells, fixed=fixed,
                   load_cases=[(force, 1.0)], **kw)


def cantilever_problem(nelx=60, nely=30, volfrac=0.5, filter_radius_cells=1.5, **kw):
    """Cantilever: left edge clamped, unit downward load at the right-edge midpoint."""
    fixed = np.zeros(2 * (nelx + 1) * (nely + 1), dtype=bool)
    left = edge_nodes(nelx, nely, "left")
    fixed[2 * left] = True
    fixed[2 * left + 1] = True
    force = np.zeros_like(fixed, dtype=float)
    force[2 * node_id(nelx, nelx, nely // 2) + 1] = -1.0
    return Problem(nelx=nelx, nely=nely, volfrac=volfrac,
                   material=MATERIALS["Unit (E=1, for benchmarks)"],
                   filter_radius_mm=filter_radius_cells, fixed=fixed,
                   load_cases=[(force, 1.0)], **kw)


def bore_plate_problem(nelx=60, nely=40, volfrac=0.45, **kw):
    """A pin-jointed plate: two locked bores on the left, one loaded bore on the
    right, protected collars throughout -- the bore/port modelling shape."""
    hx = hy = 2.0
    domain = np.ones((nely, nelx), dtype=bool)
    bores = [
        Bore(16.0, 16.0, 6.0, 5.0, "XY"),
        Bore(16.0, 64.0, 6.0, 5.0, "XY"),
        Bore(104.0, 40.0, 6.0, 5.0, "F", fx=0.0, fy=-4000.0),
    ]
    # scale bore positions if a different grid was requested
    sx, sy = nelx * hx / 120.0, nely * hy / 80.0
    bores = [Bore(b.x * sx, b.y * sy, b.radius * min(sx, sy), b.wall * min(sx, sy),
                  b.mode, b.fx, b.fy) for b in bores]
    applied = apply_bores(nelx, nely, hx, hy, domain, bores)
    return Problem(nelx=nelx, nely=nely, hx=hx, hy=hy, thickness=8.0,
                   volfrac=volfrac, filter_radius_mm=5.0,
                   passive_solid=applied["passive_solid"],
                   passive_void=applied["passive_void"],
                   fixed=applied["fixed"],
                   load_cases=[(applied["force"], 1.0)], **kw)
