# SPDX-License-Identifier: LGPL-2.1-or-later
"""A body as points, normals and triangles, for the analyses that need a value everywhere and not one per face:
draft angle, curvature, reflection and wall thickness.

Normals and curvatures are the exact surface's at each point; the points lie on the surface within `deviation`.
"""

import math

import numpy as np

OPPOSITE = 0.5          # a wall's far side faces away from the near one by less than 60 degrees


class Mesh:
    """points, normals: (n, 3). triangles: (m, 3) into points. face: the face number (from 0) of each triangle.
    vertex_face: that of each point. No point is shared by two faces, so an edge stays sharp."""

    def __init__(self, shape, deviation=None):
        size = max(shape.BoundBox.DiagonalLength, 1e-6)
        self.deviation = deviation or max(size * 5e-4, 1e-4)
        self.size = size
        self.shape = shape
        points, normals, triangles, face, vertex_face, self._uv = [], [], [], [], [], []
        base = 0
        for i, f in enumerate(shape.Faces):
            pts, tris = f.tessellate(self.deviation)
            if not tris:
                continue
            flat = type(f.Surface).__name__ == "Plane"      # its triangles have its normal
            uv = [(0.0, 0.0)] * len(pts) if flat else _parameters(f, pts)
            for p, (u, v) in zip(pts, uv):
                points.append((p.x, p.y, p.z))
                if flat:
                    normals.append((0.0, 0.0, 0.0))
                    continue
                try:
                    n = f.normalAt(u, v)
                    normals.append((n.x, n.y, n.z))
                except Exception:
                    normals.append((0.0, 0.0, 0.0))        # a cone's tip: taken from its triangles below
            triangles += [(a + base, b + base, c + base) for a, b, c in tris]
            face += [i] * len(tris)
            vertex_face += [i] * len(pts)
            self._uv += uv
            base += len(pts)
        self.points = np.array(points, float).reshape(-1, 3)
        self.normals = np.array(normals, float).reshape(-1, 3)
        self.triangles = np.array(triangles, int).reshape(-1, 3)
        self.face = np.array(face, int)
        self.vertex_face = np.array(vertex_face, int)
        self._outward()

    def _outward(self):
        """Point every normal the way its triangles face, which is out of the material."""
        a, b, c = (self.points[self.triangles[:, k]] for k in range(3))
        flat = np.cross(b - a, c - a)
        self.area = np.linalg.norm(flat, axis=1) / 2
        flat /= np.maximum(np.linalg.norm(flat, axis=1), 1e-30)[:, None]
        self.flat = flat
        around = np.zeros_like(self.points)
        for k in range(3):
            np.add.at(around, self.triangles[:, k], flat * self.area[:, None])
        length = np.linalg.norm(self.normals, axis=1)
        none = length < 1e-9
        self.normals[none] = around[none]
        self.normals /= np.maximum(np.linalg.norm(self.normals, axis=1), 1e-30)[:, None]
        self.normals[np.einsum("ij,ij->i", self.normals, around) < 0] *= -1.0

    def draft(self, pull):
        """The angle at each point between the surface and the pull direction, in degrees: 0 on a wall along it,
        90 facing it, negative facing away."""
        d = np.asarray(pull, float)
        d = d / np.linalg.norm(d)
        return np.degrees(np.arcsin(np.clip(self.normals @ d, -1.0, 1.0)))

    def curvature(self):
        """The two principal curvatures at each point (1/mm): positive where the surface bulges out of the
        material, negative where it is hollow. (n, 2)"""
        out = np.zeros((len(self.points), 2))
        faces = self.shape.Faces
        kinds = [type(f.Surface).__name__ for f in faces]
        signs = [-1.0 if f.Orientation == "Forward" else 1.0 for f in faces]
        for i, (u, v) in enumerate(self._uv):
            n = self.vertex_face[i]
            if kinds[n] == "Plane":
                continue
            try:
                k = faces[n].curvatureAt(u, v)
            except Exception:
                k = (math.nan, math.nan)                    # not defined there: a pole
            out[i] = (k[0] * signs[n], k[1] * signs[n])
        bad = ~np.isfinite(out).all(axis=1)
        for n in set(self.vertex_face[bad]):
            good = (self.vertex_face == n) & ~bad
            out[bad & (self.vertex_face == n)] = out[good][0] if good.any() else 0.0
        return out

    def fine(self, angle=3.0, samples=6000):
        """(points, triangles, face, normal and centre of each triangle), split until the surface turns by less
        than angle degrees across each one, so that a narrow band on a round face is not missed."""
        points, normals = self.points, self.normals
        todo, own = self.triangles, self.face
        done_t, done_f = [], []
        limit = 2 * math.sin(math.radians(angle) / 2)
        for _ in range(8):
            n = normals[todo]
            turn = np.stack([np.linalg.norm(n[:, (k + 1) % 3] - n[:, k], axis=1) for k in range(3)], axis=1)
            round_ = turn.max(axis=1) > limit
            done_t.append(todo[~round_])
            done_f.append(own[~round_])
            todo, own, turn = todo[round_], own[round_], turn[round_]
            if not len(todo) or len(points) > 100000:
                break
            points, normals, todo, own = _halve(points, normals, todo, own, turn.argmax(axis=1))
        triangles, face = np.concatenate(done_t + [todo]), np.concatenate(done_f + [own])
        area = (float(self.area.sum()) or 1.0) / samples
        points, triangles, face, normals = _refine(points, triangles, face, area, normals)
        middle = normals[triangles].sum(axis=1)
        middle /= np.maximum(np.linalg.norm(middle, axis=1), 1e-30)[:, None]
        return points, triangles, face, middle, points[triangles].mean(axis=1)

    def by_face(self, values):
        """[(lowest, highest)] of a value per point, for every face (None for a face without triangles)."""
        out = []
        for n in range(len(self.shape.Faces)):
            own = values[self.vertex_face == n]
            out.append((float(own.min()), float(own.max())) if len(own) else None)
        return out

    def rays(self, origins, directions, facing=None):
        """How far each ray goes before it meets the body (inf when it never does). facing: count only what it
        meets head on from inside, by at least this cosine; the first thing it meets still stops it."""
        o, d = np.asarray(origins, float).reshape(-1, 3), np.asarray(directions, float).reshape(-1, 3)
        out = np.full(len(o), np.inf)
        if not len(o):
            return out
        table = self._ray_table()
        _way, group = np.unique(np.round(d, 6), axis=0, return_inverse=True)
        group = group.ravel()
        order = np.argsort(group, kind="stable")
        single = []
        for rays in np.split(order, np.flatnonzero(np.diff(group[order])) + 1):
            if len(rays) >= 24:
                out[rays] = self._parallel(table, o[rays], d[rays[0]], facing)
            else:
                single.append(rays)
        if not single:
            return out
        # the rest: rays that start close together and go much the same way share the few triangles near them
        rest = np.concatenate(single)
        side = self.size / min(max(math.sqrt(len(rest) / 16), 4.0), 40.0)
        cell = np.hstack([np.round(d[rest] * 3), np.floor(o[rest] / side)]).astype(int)
        order = np.lexsort(cell.T)
        for rays in np.split(rest[order], np.flatnonzero(np.any(np.diff(cell[order], axis=0) != 0, axis=1)) + 1):
            out[rays] = self._cast(table, o[rays], d[rays], facing)
        return out

    def _parallel(self, table, o, way, facing):
        """Rays that all go one way. Seen along it the triangles are flat, and a grid says which can be met."""
        gu, cu, gv, cv, unit, cn, *corners = table
        across, up = _beside(way)
        x, y = (np.stack([c @ side for c in corners], axis=1) for side in (across, up))
        ox, oy = o @ across, o @ up
        room = self.size * 1e-6
        left, right = x.min(axis=1) - room, x.max(axis=1) + room
        low, high = y.min(axis=1) - room, y.max(axis=1) + room
        seen = np.flatnonzero((right >= ox.min()) & (left <= ox.max()) & (high >= oy.min()) & (low <= oy.max())
                              & (np.stack([c @ way for c in corners], axis=1).max(axis=1) >= (o @ way).min())
                              & (np.abs(unit @ way) > 1e-9))
        best = np.full(len(o), np.inf)
        if not len(seen):
            return best
        left, right, low, high = left[seen], right[seen], low[seen], high[seen]
        if len(o) * len(seen) <= 1e7:
            ray, tri = np.nonzero((left <= ox[:, None]) & (right >= ox[:, None])
                                  & (low <= oy[:, None]) & (high >= oy[:, None]))
            first, last, which = np.searchsorted(ray, np.arange(len(o)), "left"), np.searchsorted(
                ray, np.arange(len(o)), "right"), seen[tri]
        else:
            n = int(min(max(math.sqrt(len(seen)) / 3, 8), 40))
            x0, y0 = ox.min() - room, oy.min() - room
            sx, sy = max(ox.max() + room - x0, room) / n, max(oy.max() + room - y0, room) / n
            cell_x = [np.clip((v - x0) / sx, 0, n - 1).astype(int) for v in (left, right)]
            cell_y = [np.clip((v - y0) / sy, 0, n - 1).astype(int) for v in (low, high)]
            wide, tall = cell_x[1] - cell_x[0] + 1, cell_y[1] - cell_y[0] + 1
            which, k = _runs(wide * tall)                   # one entry per triangle and cell
            cells = (cell_y[0][which] + k // wide[which]) * n + cell_x[0][which] + k % wide[which]
            mine = np.minimum(((oy - y0) / sy).astype(int), n - 1) * n + np.minimum(((ox - x0) / sx).astype(int), n - 1)
            used = np.zeros(n * n, bool)
            used[mine] = True
            cells, which = cells[used[cells]], which[used[cells]]
            order = np.argsort(cells, kind="stable")
            cells, which = cells[order], seen[which[order]]
            first, last = np.searchsorted(cells, mine, "left"), np.searchsorted(cells, mine, "right")
        step = max(1, int(3e6 / max((last - first).mean(), 1)))
        along = unit @ way
        for at in range(0, len(o), step):
            ray, k = _runs((last - first)[at:at + step])
            if not len(ray):
                continue
            ray += at
            tri = which[first[ray] + k]
            t = (cn[tri] - np.einsum("ij,ij->i", o[ray], unit[tri])) / along[tri]
            p = o[ray] + t[:, None] * way
            u = np.einsum("ij,ij->i", p, gu[tri]) + cu[tri]
            v = np.einsum("ij,ij->i", p, gv[tri]) + cv[tri]
            hit = (t >= self.size * 1e-6) & (u >= -1e-7) & (v >= -1e-7) & (u + v <= 1 + 1e-7)
            ray, tri, t = ray[hit], tri[hit], t[hit]
            order = np.lexsort((t, ray))
            ray, tri, t = ray[order], tri[order], t[order]
            lead = np.r_[True, np.diff(ray) != 0] if len(ray) else np.zeros(0, bool)
            ray, tri, t = ray[lead], tri[lead], t[lead]
            best[ray] = t if facing is None else np.where(along[tri] >= facing, t, np.inf)
        return best

    def _ray_table(self):
        if getattr(self, "_table", None) is None:
            a = self.points[self.triangles[:, 0]]
            e1, e2 = self.points[self.triangles[:, 1]] - a, self.points[self.triangles[:, 2]] - a
            n = np.cross(e1, e2)
            nn = np.einsum("ij,ij->i", n, n)
            keep = nn > 1e-30
            a, e1, e2, n, nn = a[keep], e1[keep], e2[keep], n[keep], nn[keep]
            # barycentric coordinates are linear in the point: u = p.gu + cu, v = p.gv + cv
            gu, gv = np.cross(e2, n) / nn[:, None], np.cross(n, e1) / nn[:, None]
            unit = n / np.sqrt(nn)[:, None]
            self._table = (gu, -np.einsum("ij,ij->i", a, gu), gv, -np.einsum("ij,ij->i", a, gv),
                           unit, np.einsum("ij,ij->i", a, unit), a, a + e1, a + e2)
        return self._table

    def _cast(self, table, o, d, facing):
        gu, cu, gv, cv, unit, cn, *corners = table
        way = d.mean(axis=0)
        way = way / max(np.linalg.norm(way), 1e-30)
        across, up = _beside(way)
        # seen along the rays, only triangles over the patch they start from can be met
        room = 1.5 * self.size * np.sqrt(((d - way) ** 2).sum(axis=1).max()) + self.size * 1e-6
        near = np.ones(len(cu), bool)
        for side in (across, up):
            at = [c @ side for c in corners]
            own = o @ side
            near &= np.maximum(np.maximum(at[0], at[1]), at[2]) >= own.min() - room
            near &= np.minimum(np.minimum(at[0], at[1]), at[2]) <= own.max() + room
        near &= np.maximum(np.maximum(*[c @ way for c in corners[:2]]), corners[2] @ way) >= (o @ way).min()
        best = np.full(len(o), np.inf)
        if not near.any():
            return best
        gu, cu, gv, cv, unit, cn = (x[near] for x in (gu, cu, gv, cv, unit, cn))
        step = max(1, int(4e6 / len(cu)))
        for at in range(0, len(o), step):
            oo, dd = o[at:at + step], d[at:at + step]
            along = dd @ unit.T
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (cn - oo @ unit.T) / along
            t[~np.isfinite(t) | (t < self.size * 1e-6)] = np.inf
            far = np.where(np.isfinite(t), t, 0.0)
            u = oo @ gu.T + far * (dd @ gu.T) + cu
            v = oo @ gv.T + far * (dd @ gv.T) + cv
            t[(u < -1e-7) | (v < -1e-7) | (u + v > 1 + 1e-7)] = np.inf
            first = t.argmin(axis=1)
            rows = np.arange(len(oo))
            hit = t[rows, first]
            if facing is not None:
                hit = np.where(along[rows, first] >= facing, hit, np.inf)
            best[at:at + step] = hit
        return best

class Walls:
    """Wall thickness at many places: how far it is straight through the material to the far side.
    triangles of its own (points, triangles, face), small enough to show where it is thin; thickness of each."""

    def __init__(self, mesh, samples=6000):
        self.points, self.triangles, self.face = _refine(
            mesh.points, mesh.triangles, mesh.face, (float(mesh.area.sum()) or 1.0) / samples)
        a, b, c = (self.points[self.triangles[:, k]] for k in range(3))
        flat = np.cross(b - a, c - a)
        length = np.linalg.norm(flat, axis=1)
        self.area = length / 2
        flat = flat / np.maximum(length, 1e-30)[:, None]
        centre = (a + b + c) / 3
        self.centre = centre
        inset = mesh.size * 2e-6
        self.thickness = everywhere(centre, self.face, samples, lambda k: mesh.rays(
            centre[k] - flat[k] * inset, -flat[k], OPPOSITE) + inset)
    def thinnest(self, faces):
        """The least thickness found from every face (inf when nothing is behind it)."""
        out = np.full(faces, np.inf)
        np.minimum.at(out, self.face, self.thickness)
        return out


def _beside(way):
    """Two directions square to one another and to way."""
    across = np.cross(way, np.eye(3)[np.abs(way).argmin()])
    across /= np.linalg.norm(across)
    return across, np.cross(way, across)


def _runs(counts):
    """counts [2, 0, 3] as ([0, 0, 2, 2, 2], [0, 1, 0, 1, 2])."""
    which = np.repeat(np.arange(len(counts)), counts)
    return which, np.arange(len(which)) - np.repeat(np.cumsum(counts) - counts, counts)


def everywhere(centre, face, most, measure):
    """measure(which) at every triangle, or, when there are too many, at an even share of every face, the others
    taking the value of one measured next to them on their face."""
    n = len(face)
    if n <= most:
        return measure(np.arange(n))
    # in the order of a curve that fills space, neighbours in the list are neighbours on the face
    low = centre.min(axis=0)
    grid = ((centre - low) / max(float((centre.max(axis=0) - low).max()), 1e-30) * 1023).astype(np.int64)
    code = np.zeros(n, np.int64)
    for bit in range(10):
        for axis in range(3):
            code |= ((grid[:, axis] >> bit) & 1) << (3 * bit + axis)
    order = np.lexsort((code, face))
    first = np.r_[0, np.flatnonzero(np.diff(face[order])) + 1]
    at = np.unique(np.r_[np.arange(0, n, int(math.ceil(n / most))), first])
    found = measure(order[at])
    before = np.searchsorted(at, np.arange(n), "right") - 1
    after = np.minimum(before + 1, len(at) - 1)
    here, a, b = centre[order], centre[order[at[before]]], centre[order[at[after]]]
    nearer = (((here - b) ** 2).sum(axis=1) < ((here - a) ** 2).sum(axis=1)) & (face[order[at[after]]] == face[order])
    out = np.empty(n, found.dtype)
    out[order] = found[np.where(nearer, after, before)]
    return out

def _refine(points, triangles, face, area, normals=None):
    """The triangles halved across their longest side until none is larger than area."""
    every = np.asarray(points, float)
    todo, own = np.asarray(triangles, int), np.asarray(face, int)
    done_t, done_f = [], []
    while len(todo):
        p = every[todo]
        large = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / 2 > area
        done_t.append(todo[~large])
        done_f.append(own[~large])
        todo, own, p = todo[large], own[large], p[large]
        if not len(todo):
            break
        side = np.stack([np.linalg.norm(p[:, (k + 1) % 3] - p[:, k], axis=1) for k in range(3)], axis=1)
        every, normals, todo, own = _halve(every, normals, todo, own, side.argmax(axis=1))
    out = every, np.concatenate(done_t), np.concatenate(done_f)
    return out if normals is None else (*out, normals)


def _halve(points, normals, triangles, face, side):
    """Each triangle cut in two through the middle of the given side."""
    rows = np.arange(len(triangles))
    i, j, k = (triangles[rows, (side + s) % 3] for s in range(3))
    m = np.arange(len(points), len(points) + len(triangles))
    points = np.concatenate([points, (points[i] + points[j]) / 2])
    if normals is not None:
        n = normals[i] + normals[j]
        normals = np.concatenate([normals, n / np.maximum(np.linalg.norm(n, axis=1), 1e-30)[:, None]])
    return (points, normals, np.concatenate([np.stack([i, m, k], axis=1), np.stack([m, j, k], axis=1)]),
            np.concatenate([face, face]))

def _parameters(face, points):
    """(u, v) of each point. The face's own list is in another order, so they are matched by position."""
    where = {}
    try:
        for u, v in face.getUVNodes():
            p = face.valueAt(u, v)
            where[_key(p)] = (u, v)
    except Exception:
        pass
    out = []
    for p in points:
        uv = where.get(_key(p))
        if uv is None:
            try:
                uv = face.Surface.parameter(p)
            except Exception:
                uv = (0.0, 0.0)
        out.append(uv)
    return out


def _key(p):
    return (round(p.x, 5), round(p.y, 5), round(p.z, 5))


def edge_faces(shape):
    """{edge number from 0: [face numbers]}: two at an edge of a solid, one along a seam or an open border."""
    known = {}
    for i, e in enumerate(shape.Edges):
        known.setdefault(e.hashCode(), []).append((i, e))
    out = {i: [] for i in range(len(shape.Edges))}
    for n, f in enumerate(shape.Faces):
        for e in f.Edges:
            for i, other in known.get(e.hashCode(), ()):
                if other.isSame(e):
                    out[i].append(n)
    return out
