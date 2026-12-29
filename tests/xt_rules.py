# SPDX-License-Identifier: LGPL-2.1-or-later
"""The rules a Parasolid file has to keep, checked record by record.

They come from the published XT Format Reference, and each was tried on parts that NX
and Parasolid wrote: a rule that such parts break is not a rule.  (Of 71 files from
Parasolid 5 to 35, 69 keep them all, and two old ones break one each.)  The tests hold the
files of ``xt_write`` against them.  Reading a file back cannot do that, as a reader
forgives much that Parasolid does not.
"""

import math

(ASSEMBLY, INSTANCE, BODY, SHELL, FACE, LOOP, EDGE, FIN, VERTEX, REGION) = range(10, 20)
POINT, LINE, CIRCLE, ELLIPSE, INTERSECTION = 29, 30, 31, 32, 38
SURFACES = {50, 51, 52, 53, 54, 56, 59, 60, 67, 68, 120, 124}
CURVES = {30, 31, 32, 38, 130, 133, 134, 137}
TRIMMED, B_CURVE, SP_CURVE, OWNER = 133, 134, 137, 141
NEAR = 1.0e-8

#: What a pointer field of a record may point to.
TARGETS = {
    BODY: {"shell": {SHELL}, "region": {REGION}, "edge": {EDGE}, "vertex": {VERTEX}, "boundary_surface": SURFACES,
           "boundary_curve": CURVES, "boundary_point": {POINT}, "ref_instance": {INSTANCE}},
    REGION: {"body": {BODY}, "next": {REGION}, "previous": {REGION}, "shell": {SHELL}},
    SHELL: {"body": {BODY}, "next": {SHELL}, "face": {FACE}, "front_face": {FACE}, "region": {REGION}, "edge": {EDGE},
            "vertex": {VERTEX}},
    FACE: {"next": {FACE}, "previous": {FACE}, "loop": {LOOP}, "shell": {SHELL}, "front_shell": {SHELL}, "surface": SURFACES,
           "next_front": {FACE}, "previous_front": {FACE}},
    LOOP: {"halfedge": {FIN}, "face": {FACE}, "next": {LOOP}},
    FIN: {"loop": {LOOP}, "forward": {FIN}, "backward": {FIN}, "vertex": {VERTEX}, "other": {FIN}, "edge": {EDGE},
          "curve": CURVES, "next_at_vx": {FIN}},
    EDGE: {"halfedge": {FIN}, "next": {EDGE}, "previous": {EDGE}, "curve": CURVES, "owner": {BODY, SHELL}},
    VERTEX: {"halfedge": {FIN}, "next": {VERTEX}, "previous": {VERTEX}, "point": {POINT}, "owner": {BODY, SHELL}},
    INSTANCE: {"part": {BODY, ASSEMBLY}, "transform": {100}, "assembly": {ASSEMBLY}, "next_in_part": {INSTANCE},
               "prev_in_part": {INSTANCE}, "next_of_part": {INSTANCE}, "prev_of_part": {INSTANCE}},
    ASSEMBLY: {"sub_instance": {INSTANCE}, "ref_instance": {INSTANCE}},
}
#: The fields by which one piece of geometry is defined by another.
DEPENDS = {TRIMMED: ("basis_curve",), SP_CURVE: ("surface",), 60: ("surface",), 67: ("section",), 68: ("profile",),
           INTERSECTION: ("surface",), 56: ("surface", "spine"), 59: ("blend",)}


def violations(stream, geometry=None, limit=60) -> list:
    """What is wrong with the parts of a decoded file; ``geometry`` (``xt_step.Geometry``) adds the shape checks."""
    return _Check(stream, geometry, limit).run()


class _Check:
    def __init__(self, stream, geometry, limit) -> None:
        self.nodes, self.geometry, self.limit = stream.nodes, geometry, limit
        self.found: list = []

    def say(self, node, text) -> None:
        if len(self.found) < self.limit:
            self.found.append(f"{node.kind}#{node.index}: {text}")

    def run(self) -> list:
        self._targets()
        self._knots()
        for node in list(self.nodes.values()):
            if node.kind == BODY:
                self._body(node)
            elif node.kind == ASSEMBLY:
                self._assembly(node)
        return self.found

    # ---- records
    def _targets(self) -> None:
        for node in self.nodes.values():
            for name, kinds in TARGETS.get(node.kind, {}).items():
                at = node.get(name) or 0
                if at > 0 and (at not in self.nodes or self.nodes[at].kind not in kinds):
                    self.say(node, f"{name} points to {self.nodes[at].kind if at in self.nodes else 'nothing'}")
            sense = node.get("sense")
            if sense is not None and sense not in "+-" and (node.kind != FIN or node["edge"]):
                self.say(node, f"sense {sense!r}")

    def _knots(self) -> None:
        for node in self.nodes.values():
            if node.kind == 136:
                self._knot_set(node, node["degree"], node["n_vertices"], node["n_knots"], node["knot_mult"], node["knots"], node["periodic"])
                self._size(node, node["n_vertices"], node["vertex_dim"], (2, 3), node["rational"])
            elif node.kind == 126:
                for d in "uv":
                    self._knot_set(node, node[f"{d}_degree"], node[f"n_{d}_vertices"], node[f"n_{d}_knots"], node[f"{d}_knot_mult"],
                                   node[f"{d}_knots"], node[f"{d}_periodic"])
                self._size(node, node["n_u_vertices"] * node["n_v_vertices"], node["vertex_dim"], (3,), node["rational"])
            if node.kind in (126, 136):
                for d in ("u_", "v_") if node.kind == 126 else ("",):
                    if node[d + "periodic"] and not node[d + "closed"]:
                        self.say(node, "periodic and not closed")

    def _knot_set(self, node, degree, count, knots, mults_at, knots_at, periodic) -> None:
        mults, values = self.nodes[mults_at]["mult"], self.nodes[knots_at]["knots"]
        if None in values:
            return
        if len(mults) != knots or len(values) != knots or sum(mults) != count + degree + 1:
            self.say(node, f"{len(values)} knots of {sum(mults)} for {count} vertices of degree {degree}")
        if any(b <= a for a, b in zip(values, values[1:])):
            self.say(node, "knots out of order")
        if any(m > degree for m in mults[1:-1]) or max(mults[0], mults[-1]) > degree + 1 or min(mults) < 1:
            self.say(node, f"multiplicities {mults}")

    def _size(self, node, count, dim, plain, rational) -> None:
        if dim - bool(rational) not in plain:
            self.say(node, f"vertices of {dim} numbers")
        poles = self.nodes[node["bspline_vertices"]]["vertices"]
        if len(poles) != count * dim:
            self.say(node, f"{len(poles)} numbers for {count} vertices")
        if rational and min(poles[dim - 1::dim]) <= 0:
            self.say(node, "a weight is not positive")

    def _chain(self, first, link="next", back="previous") -> list:
        out, seen, last = [], set(), 0
        at = first or 0
        while at in self.nodes:
            node = self.nodes[at]
            if at in seen:
                self.say(node, f"the {link} chain runs in a circle")
                break
            seen.add(at)
            if back and (node.get(back) or 0) != last:
                self.say(node, f"{back} is {node.get(back)}, not {last}")
            out.append(node)
            last, at = at, node.get(link) or 0
        return out

    # ---- a body
    def _body(self, body) -> None:
        if "region" not in body.values or body.get("region") not in self.nodes:
            return                          # written before regions existed
        nodes = self.nodes
        regions = self._chain(body["region"])
        kind = body["body_type"]
        if regions[0]["type"] != "V":
            self.say(body, "the first region is not the space outside")
        faces: dict = {}
        shells = []
        for region in regions:
            if region["body"] != body.index:
                self.say(region, "belongs to another body")
            for shell in self._chain(region["shell"], back=None):
                shells.append(shell)
                if shell["region"] != region.index:
                    self.say(shell, "belongs to another region")
                back, front = self._chain(shell["face"]), self._chain(shell["front_face"], "next_front", "previous_front")
                if not back and not front and not shell.get("edge") and not shell.get("vertex"):
                    self.say(shell, "is empty")
                for face in back:
                    faces.setdefault(face.index, [0, 0])[0] += 1
                    if face["shell"] != shell.index:
                        self.say(face, "its back belongs to another shell")
                for face in front:
                    faces.setdefault(face.index, [0, 0])[1] += 1
                    if face["front_shell"] != shell.index:
                        self.say(face, "its front belongs to another shell")
                if kind == 1 and region["type"] == "S" and (shell["body"] != body.index or front):
                    self.say(shell, "a shell of material without its body, or with fronts")
                if kind == 1 and region["type"] == "V" and (shell["body"] or back):
                    self.say(shell, "a shell of space with a body, or with backs")
        for index, sides in faces.items():
            if sides != [1, 1]:
                self.say(nodes[index], f"its sides are in {sides} shells")
        if kind == 1:
            if not any(r["type"] == "S" for r in regions):
                self.say(body, "a solid without a region of material")
            if not body["shell"] or nodes[nodes[body["shell"]]["region"]]["type"] != "S":
                self.say(body, "the first shell is not one of the material")
        elif kind == 3 and any(r["type"] == "S" for r in regions):
            self.say(body, "a sheet with material")
        edges, vertices = self._chain(body["edge"]), self._chain(body["vertex"])
        fins = self._loops(faces)
        self._edges(body, edges, fins, kind)
        self._vertices(body, vertices, fins)
        self._geometry(body, faces, edges, vertices, fins)
        self._numbers(body, regions + shells + [nodes[f] for f in faces] + edges + vertices)
        if self.geometry:
            self._shape(faces, edges, fins)

    def _loops(self, faces) -> dict:
        fins: dict = {}
        for index in faces:
            for loop in self._chain(self.nodes[index]["loop"], back=None):
                if loop["face"] != index:
                    self.say(loop, "belongs to another face")
                at, ring = loop["halfedge"], []
                while at in self.nodes and at not in fins:
                    fin = fins[at] = self.nodes[at]
                    ring.append(fin)
                    if fin["loop"] != loop.index:
                        self.say(fin, "belongs to another loop")
                    if self.nodes[fin["forward"]]["backward"] != at:
                        self.say(fin, "forward and backward disagree")
                    at = fin["forward"]
                if not ring or at != ring[0].index:
                    self.say(loop, "does not close")
                for fin in ring:
                    if not fin["edge"]:
                        if len(ring) != 1 or not fin["vertex"] or fin["other"]:
                            self.say(fin, "a fin without an edge in a loop of several")
                    elif (self.nodes[fin["other"]]["vertex"] or 0) != (self.nodes[fin["backward"]]["vertex"] or 0):
                        self.say(fin, "does not start where the one before ends")
        return fins

    def _edges(self, body, edges, fins, kind) -> None:
        known = {e.index for e in edges}
        used = {f["edge"] for f in fins.values() if f["edge"]}
        for index in used ^ known:
            self.say(self.nodes[index], "an edge is in the chain of the body or in a loop, but not in both")
        for edge in edges:
            if edge["owner"] != body.index:
                self.say(edge, "belongs to another body")
            ring, at = [], edge["halfedge"]
            while at in self.nodes and at not in ring:
                ring.append(at)
                at = self.nodes[at]["other"]
            if at != edge["halfedge"]:
                self.say(edge, "its fins do not form a ring")
            around = [self.nodes[i] for i in ring]
            if any(f["edge"] != edge.index for f in around):
                self.say(edge, "a fin of it belongs to another edge")
            if around[0]["sense"] != "+":
                self.say(edge, "its first fin runs against it")
            if kind in (1, 3) and sorted(f["sense"] for f in around) != ["+", "-"]:
                self.say(edge, f"its fins have the senses {[f['sense'] for f in around]}")
            real = [f for f in around if f["loop"]]
            if kind == 1 and len(real) != 2 or not real:
                self.say(edge, f"{len(real)} faces")
            for fin in around:
                if not fin["loop"] and any(fin[n] for n in ("forward", "backward", "curve")):
                    self.say(fin, "a fin without a loop has more than its vertex")
            if len({bool(f["vertex"]) for f in around}) != 1:
                self.say(edge, "a vertex at one end only")
            if edge["tolerance"] is None:
                if not edge["curve"]:
                    self.say(edge, "no curve")
                if any(f["curve"] for f in real):
                    self.say(edge, "an accurate edge has curves on its faces")
            else:
                if edge["tolerance"] < NEAR:
                    self.say(edge, f"tolerance {edge['tolerance']}")
                if edge["curve"]:
                    self.say(edge, "a tolerant edge has a curve of its own")
                for fin in real:
                    self._tolerant(edge, fin)

    def _tolerant(self, edge, fin) -> None:
        curve = self.nodes.get(fin["curve"] or 0)
        if curve is None:
            self.say(fin, "a tolerant edge without a curve on this face")
            return
        if curve.kind != TRIMMED or curve["sense"] != "+" or curve["owner"] != fin.index:
            self.say(curve, "the curve of a tolerant fin is not a trimmed one of its own")
            return
        basis = self.nodes[curve["basis_curve"]]
        if basis.kind != SP_CURVE:
            self.say(basis, "the curve of a tolerant fin is not on a surface")
            return
        face = self.nodes[self.nodes[fin["loop"]]["face"]]
        if basis["surface"] != face["surface"]:
            self.say(basis, "is on the surface of another face")
        vertex = self.nodes[fin["vertex"] or fin.index]
        if vertex.kind == VERTEX and (vertex["tolerance"] or 0.0) < edge["tolerance"] - 1e-12:
            self.say(vertex, f"tolerance {vertex['tolerance']} at an edge with {edge['tolerance']}")
        flat = self.nodes[self.nodes[basis["b_curve"]]["nurbs"]]
        if flat["vertex_dim"] - bool(flat["rational"]) != 2:
            self.say(flat, "a curve on a surface that is not flat")

    def _vertices(self, body, vertices, fins) -> None:
        # The reference leaves the fins without a loop out of the chain at a vertex.  In the sheets
        # of Parasolid 10 and 27 at hand all 805 of them are in it.
        ends: dict = {}
        for fin in [*fins.values(), *(self.nodes[self.nodes[f["edge"]]["halfedge"]] for f in fins.values() if f["edge"]),
                    *(self.nodes[f["other"]] for f in fins.values() if f["other"])]:
            if fin["vertex"]:
                ends.setdefault(fin["vertex"], set()).add(fin.index)
        if set(ends) != {v.index for v in vertices}:
            self.say(body, "the vertices of the fins are not those of the body")
        for vertex in vertices:
            if vertex["owner"] != body.index:
                self.say(vertex, "belongs to another body")
            chain = [f.index for f in self._chain(vertex["halfedge"], "next_at_vx", None)]
            if set(chain) != ends.get(vertex.index, set()):
                self.say(vertex, "the chain of fins that end here is wrong")
            if vertex["tolerance"] is not None and vertex["tolerance"] < NEAR:
                self.say(vertex, f"tolerance {vertex['tolerance']}")

    def _geometry(self, body, faces, edges, vertices, fins) -> None:
        nodes = self.nodes
        for name in ("surface", "curve", "point"):
            if any(n.index not in nodes for n in self._chain(body[name])):
                self.say(body, f"the chain of {name}s is broken")
        chains = {n: {x.index for x in self._chain(body[f"boundary_{n}"])} for n in ("surface", "curve", "point")}
        for owner, name in ([(nodes[f], "surface") for f in faces] + [(e, "curve") for e in edges]
                            + [(f, "curve") for f in fins.values()] + [(v, "point") for v in vertices]):
            at = owner[name]
            if not at:
                continue
            if at not in chains[name]:
                self.say(owner, f"its {name} is not in the chain of the body")
            if nodes[at]["owner"] != owner.index and name != "surface" and not owner.get("next_on_curve") \
                    and not owner.get("previous_on_curve"):
                self.say(nodes[at], "does not know its owner")
            if nodes[at]["sense"] != "+" and nodes[at].kind == TRIMMED if name == "curve" else False:
                self.say(nodes[at], "a trimmed curve against its sense")
        needed: dict = {}
        for name in ("surface", "curve"):
            for index in chains[name]:
                node = nodes[index]
                for field in DEPENDS.get(node.kind, ()):
                    value = node[field]
                    for on in value if isinstance(value, (list, tuple)) else (value,):
                        if on:
                            needed.setdefault(on, set()).add(index)
                            if on not in chains["surface"] | chains["curve"]:
                                self.say(node, f"{field} is not in a chain of the body")
        for index in chains["surface"] | chains["curve"]:
            node = nodes[index]
            ring, at = [], node["geometric_owner"] or 0
            while at in nodes and at not in ring:
                ring.append(at)
                entry = nodes[at]
                if entry.kind != OWNER or entry["shared_geometry"] != index:
                    self.say(node, "a wrong entry in the ring of what depends on it")
                    break
                if nodes[entry["next"]]["previous"] != at:
                    self.say(entry, "the ring is not linked both ways")
                at = entry["next"]
            if {nodes[i]["owner"] for i in ring} != needed.get(index, set()):
                self.say(node, "the ring of what depends on it is incomplete")
            self._frame(node)

    def _frame(self, node) -> None:
        """Directions are unit vectors and square to each other, and nothing is outside of Parasolid's world."""
        place = node.get("pvec") or node.get("centre")
        if place and max(map(abs, place)) > 500.0:
            self.say(node, "is more than 500 m from the origin")
        main = next((node.get(n) for n in ("normal", "axis", "direction", "sweep") if node.get(n)), None)
        if main is not None and abs(math.hypot(*main) - 1) > 1e-11:
            self.say(node, "a direction is not a unit vector")
        x = node.get("x_axis")
        if x and main and (abs(math.hypot(*x) - 1) > 1e-11 or abs(sum(a * b for a, b in zip(x, main))) > 1e-11):
            self.say(node, "the x axis is not square to the axis")
        for name in ("radius", "minor_radius"):
            if node.get(name) is not None and (node[name] < 0 or node[name] == 0 and node.kind != 52):
                self.say(node, f"{name} {node[name]}")
        if node.kind == ELLIPSE and node["major_radius"] < node["minor_radius"]:
            self.say(node, "the radii of the ellipse are the wrong way round")

    def _numbers(self, body, topology) -> None:
        """Numbers are unique in a part, and the part knows the highest."""
        items = list(topology)
        for name in ("boundary_surface", "boundary_curve", "boundary_point"):
            items += self._chain(body[name])
        used: dict = {}
        for node in items:
            number = node.get("node_id")
            if not number:
                self.say(node, "has no number")
            elif number in used:
                self.say(node, f"number {number} is also that of record {used[number]}")
            used[number] = node.index
        if used and max(n or 0 for n in used) > (body["highest_node_id"] or 0):
            self.say(body, f"highest number {body['highest_node_id']}, but {max(used)} is used")

    # ---- shape
    def _shape(self, faces, edges, fins) -> None:
        """Accurate edges are on their faces, and vertices at the ends of their edges."""
        g, nodes = self.geometry, self.nodes
        for edge in edges:
            around = [nodes[edge["halfedge"]]]
            around.append(nodes[around[0]["other"]])
            sides = [nodes[nodes[nodes[f["loop"]]["face"]]["surface"]] for f in around if f["loop"]]
            ends = [nodes[f["vertex"]] if f["vertex"] else None for f in reversed(around)]
            if edge["tolerance"] is None:
                self._accurate(edge, nodes[edge["curve"]], sides, ends)
                continue
            for fin in around:
                if not fin["loop"]:
                    continue
                curve = nodes[fin["curve"]]
                basis = nodes[curve["basis_curve"]]
                flat = g.b_curve(nodes[basis["b_curve"]])
                low, high = curve["parm_1"], curve["parm_2"]
                a, b = (low, high) if basis["sense"] == "+" else (high, low)
                if not a < b or a < flat.low - 1e-12 or b > flat.high + 1e-12 and not flat.closed:
                    self.say(curve, f"trimmed from {low} to {high} on {flat.low} to {flat.high}")
                if nodes[basis["surface"]].kind not in (50, 51, 52, 53, 54, 67, 124):
                    continue                # the reference does not say which parameters blends and offsets have
                mine = ends if fin["sense"] == "+" else ends[::-1]
                for t, point, vertex in ((low, curve["point_1"], mine[0]), (high, curve["point_2"], mine[1])):
                    try:
                        on = g.at(basis["surface"], *flat.value(t)[:2])[0]
                    except Exception:
                        continue            # surfaces the reader has no parameters for
                    if math.dist(on, point) > NEAR:
                        self.say(curve, f"its end is {math.dist(on, point):.1e} m off its own curve")
                    if vertex and math.dist(point, nodes[vertex["point"]]["pvec"]) > (vertex["tolerance"] or NEAR) + NEAR:
                        self.say(vertex, "is not at the end of its tolerant edge")

    def _accurate(self, edge, curve, sides, ends) -> None:
        if curve.kind == TRIMMED:
            low, high = curve["parm_1"], curve["parm_2"]
            if not low < high and self.nodes[curve["basis_curve"]]["sense"] == "+":
                self.say(curve, f"trimmed from {low} to {high}")
            basis = self.nodes[curve["basis_curve"]]
            for t, point in ((low, curve["point_1"]), (high, curve["point_2"])):
                if basis.kind in (LINE, CIRCLE, ELLIPSE, B_CURVE) and math.dist(self.geometry.along(basis.index, t), point) > NEAR:
                    self.say(curve, "a trimmed end is not where its parameter says")
        elif curve.kind == B_CURVE:
            flat = self.nodes[curve["nurbs"]]
            if flat["closed"] and not flat["periodic"]:
                self.say(curve, "a closed curve with a corner on an edge")
        for vertex in ends:
            if vertex is None:
                continue
            place = self.nodes[vertex["point"]]["pvec"]
            slack = (vertex["tolerance"] or 0.0) + NEAR
            for side in sides:
                gap = self._gap(side, place)
                if gap is not None and gap > slack:
                    self.say(vertex, f"is {gap:.1e} m off surface {side.index}")
        if curve.kind not in (LINE, CIRCLE, ELLIPSE, B_CURVE):
            return
        for t in self._steps(curve, ends):
            place = self.geometry.along(curve.index, t)
            for side in sides:
                gap = self._gap(side, place)
                if gap is not None and gap > NEAR:
                    self.say(edge, f"is {gap:.1e} m off surface {side.index}")
                    return

    def _steps(self, curve, ends) -> list:
        if curve.kind == LINE:
            if None in ends:
                return []
            at = [sum(d * (p - q) for d, p, q in zip(curve["direction"], self.nodes[v["point"]]["pvec"], curve["pvec"])) for v in ends]
            return [at[0] + (at[1] - at[0]) * i / 4 for i in range(5)]
        if curve.kind == B_CURVE:
            spline = self.geometry.b_curve(curve)
            if None not in ends:
                places = [self.nodes[v["point"]]["pvec"] for v in ends]
                if max(math.dist(spline.value(t), p) for t, p in zip((spline.low, spline.high), places)) > NEAR:
                    return []               # the edge uses a part of it, or runs the other way
            return [spline.low + (spline.high - spline.low) * i / 16 for i in range(17)]
        return [math.tau * i / 8 for i in range(8)] if None in ends else []

    def _gap(self, side, place):
        """Distance to a surface in its natural form, None for kinds that need more than a formula."""
        def polar(origin):
            rel = [a - b for a, b in zip(place, origin)]
            h = sum(a * b for a, b in zip(rel, side["axis"]))
            # not as a difference of squares: that loses 1e-8 m where the origin is far from the part
            return math.dist(rel, [h * a for a in side["axis"]]), h
        if side.kind == 50:
            return abs(sum((a - b) * n for a, b, n in zip(place, side["pvec"], side["normal"])))
        if side.kind == 51:
            return abs(polar(side["pvec"])[0] - side["radius"])
        if side.kind == 52:
            r, h = polar(side["pvec"])
            return abs((r - side["radius"]) * side["cos_half_angle"] - h * side["sin_half_angle"])
        if side.kind == 53:
            return abs(math.dist(place, side["centre"]) - side["radius"])
        if side.kind == 54 and side["major_radius"] > side["minor_radius"]:
            r, h = polar(side["centre"])
            return abs(math.hypot(r - side["major_radius"], h) - side["minor_radius"])
        if side.kind == 124:
            try:
                return math.dist(self.geometry.surface(side.index).foot(place)[0], place)
            except Exception:
                return None                 # at a pole the search for the nearest point has no direction
        return None

    # ---- an assembly
    def _assembly(self, assembly) -> None:
        for item in self._chain(assembly["sub_instance"], "next_in_part", "prev_in_part"):
            if item["assembly"] != assembly.index:
                self.say(item, "belongs to another assembly")
            part = self.nodes[item["part"]]
            if item.index not in {i.index for i in self._chain(part["ref_instance"], "next_of_part", "prev_of_part")}:
                self.say(item, "is not in the list of uses of its part")
            place = self.nodes.get(item["transform"] or 0)
            if place is None:
                continue
            rows = [place["rotation_matrix"][i:i + 3] for i in (0, 3, 6)]
            for i in range(3):
                for j in range(3):
                    if abs(sum(a * b for a, b in zip(rows[i], rows[j])) - (i == j)) > 1e-9:
                        self.say(place, "the rotation is not one")
            moved = any(abs(v) > 0 for v in place["translation_vector"])
            turned = any(abs(rows[i][j] - (i == j)) > 0 for i in range(3) for j in range(3))
            if (place["flag"] & 1) != moved or bool(place["flag"] & 2) != turned:
                self.say(place, f"flag {place['flag']} for moved {moved}, turned {turned}")
