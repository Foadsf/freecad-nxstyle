# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python unit tests for clean-room Siemens NX (.prt) / Parasolid decoding."""

import ast
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

from nxstyle import nx_prt_core as core  # noqa: E402


# ---------------------------------------------------------------------------
# Synthetic test fixtures (pure geometry, zero proprietary schemas or files)
# ---------------------------------------------------------------------------
MINIMAL_BREP_SCHEMA = """**SYNTHETIC_TEST_SCHEMA
140 16 42 512
12 BODY; body; 1 3 0
next; p; 1 12 0
shell; p; 1 13 0
transform; p; 1 100 0
13 SHELL; shell; 1 2 0
next; p; 1 13 0
face; p; 1 14 0
14 FACE; face; 1 4 0
next; p; 1 14 0
loop; p; 1 15 0
surface; p; 1 50 0
sense; c; 1 0 0
15 LOOP; loop; 1 2 0
next; p; 1 15 0
halfedge; p; 1 17 0
16 EDGE; edge; 1 2 0
halfedge; p; 1 17 0
curve; p; 1 30 0
17 HALFEDGE; halfedge; 1 5 0
forward; p; 1 17 0
vertex; p; 1 18 0
other; p; 1 17 0
edge; p; 1 16 0
sense; c; 1 0 0
18 VERTEX; vertex; 1 1 0
point; p; 1 29 0
29 POINT; point; 1 1 0
pvec; v; 1 0 0
30 LINE; line; 1 3 0
sense; c; 1 0 0
pvec; v; 1 0 0
direction; v; 1 0 0
38 INTERSECTION; intersection; 1 2 0
sense; c; 1 0 0
surface; p; 1 50 2
45 BSPLINE_VERTICES; verts; 1 1 1
vertices; f; 1 0 1
50 PLANE; plane; 1 3 0
sense; c; 1 0 0
pvec; v; 1 0 0
normal; v; 1 0 0
100 TRANSFORM; transform; 1 3 0
rotation_matrix; f; 1 0 9
translation_vector; v; 1 0 0
scale; f; 1 0 0
127 KNOT_MULT; mult; 1 1 1
mult; n; 1 0 1
128 KNOT_SET; knots; 1 1 1
knots; f; 1 0 1
133 TRIMMED_CURVE; trimmed; 1 4 0
sense; c; 1 0 0
basis_curve; p; 1 30 0
point_1; v; 1 0 0
point_2; v; 1 0 0
134 B_CURVE; bcurve; 1 2 0
sense; c; 1 0 0
nurbs; p; 1 136 0
136 NURBS_CURVE; nurbs_curve; 1 10 0
degree; n; 1 0 0
n_vertices; d; 1 0 0
vertex_dim; n; 1 0 0
n_knots; d; 1 0 0
periodic; l; 1 0 0
closed; l; 1 0 0
rational; l; 1 0 0
bspline_vertices; p; 1 45 0
knot_mult; p; 1 127 0
knots; p; 1 128 0
**END_OF_SCHEMA
"""


def _fix_summary(text: str) -> str:
    """Recompute exact node/field totals for a synthetic test schema."""
    lines = text.splitlines()
    node_count = 0
    field_count = 0
    for ln in lines[2:]:
        s = ln.strip()
        if not s or s.startswith("*"):
            continue
        if core._NODE_RE.fullmatch(s):
            node_count += 1
        elif core._FIELD_RE.fullmatch(s):
            field_count += 1
    lines[1] = f"140 {node_count} {field_count} 512"
    return "\n".join(lines) + "\n"


SCHEMA_TEXT = _fix_summary(MINIMAL_BREP_SCHEMA)


def _enc_ptr(idx: int) -> bytes:
    if idx < 32767:
        return struct.pack(">h", idx + 1)
    q, r = divmod(idx + 1, 32767)
    return struct.pack(">hh", -r, q)


def build_synthetic_cube_xb(edge_m: float = 0.01) -> bytes:
    """Encode an exact closed 6-face cube (edge_m metres) in neutral-binary X_B."""
    out = bytearray()
    out += b"PS\x00\x00"
    mod = b"TRANSMIT FILE (partition) SYNTHETIC"
    out += struct.pack(">H", len(mod)) + mod
    sch = b"SCH_3000000_30000_99999"
    out += struct.pack(">I", len(sch)) + sch
    out += struct.pack(">H", 140)
    out += struct.pack(">I", 0)

    seen_types: set[int] = set()

    def write_rec(ntype: int, idx: int, payload: bytes) -> None:
        out.extend(struct.pack(">H", ntype))
        if ntype not in seen_types:
            out.append(0xFF)  # unchanged from base schema
            seen_types.add(ntype)
        out.extend(_enc_ptr(idx))
        out.extend(payload)

    # 8 vertices (1..8) and 8 points (11..18)
    s = edge_m
    coords = [
        (0.0, 0.0, 0.0), (s, 0.0, 0.0), (s, s, 0.0), (0.0, s, 0.0),
        (0.0, 0.0, s), (s, 0.0, s), (s, s, s), (0.0, s, s),
    ]
    for i, c in enumerate(coords, start=1):
        write_rec(core.POINT, 10 + i, struct.pack(">3d", *c))
        write_rec(core.VERTEX, i, _enc_ptr(10 + i))

    # 6 faces with outward-wound vertex rings:
    # bottom(-Z), top(+Z), front(-Y), back(+Y), left(-X), right(+X)
    faces_spec = [
        ((0, 0, 0), (0, 0, -1), (1, 4, 3, 2)),
        ((0, 0, s), (0, 0, 1),  (5, 6, 7, 8)),
        ((0, 0, 0), (0, -1, 0), (1, 2, 6, 5)),
        ((0, s, 0), (0, 1, 0),  (3, 4, 8, 7)),
        ((0, 0, 0), (-1, 0, 0), (4, 1, 5, 8)),
        ((s, 0, 0), (1, 0, 0),  (2, 3, 7, 6)),
    ]

    # Allocate 12 undirected edges and 24 halfedges
    edge_map: dict[tuple[int, int], int] = {}
    edge_he: dict[int, list[int]] = {}
    next_id = 30

    def alloc() -> int:
        nonlocal next_id
        val = next_id
        next_id += 1
        return val

    face_ids = [alloc() for _ in range(6)]
    loop_ids = [alloc() for _ in range(6)]
    plane_ids = [alloc() for _ in range(6)]
    shell_id = alloc()
    body_id = alloc()

    face_hes: list[list[tuple[int, int, int, int, bytes]]] = []
    for fi, (_org, _norm, ring) in enumerate(faces_spec):
        he_ids = [alloc() for _ in range(4)]
        items = []
        for k in range(4):
            v0, v1 = ring[k], ring[(k + 1) % 4]
            key = (min(v0, v1), max(v0, v1))
            if key not in edge_map:
                edge_map[key] = alloc()
                edge_he[edge_map[key]] = []
            eid = edge_map[key]
            edge_he[eid].append(he_ids[k])
            sense = b"+" if v0 < v1 else b"-"
            items.append((he_ids[k], he_ids[(k + 1) % 4], v0, eid, sense))
        face_hes.append(items)

    # Lines & Edges
    for (v0, v1), eid in edge_map.items():
        lid = alloc()
        p0, p1 = coords[v0 - 1], coords[v1 - 1]
        d = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        mag = (d[0] ** 2 + d[1] ** 2 + d[2] ** 2) ** 0.5
        d = (d[0] / mag, d[1] / mag, d[2] / mag)
        write_rec(core.LINE, lid, b"+" + struct.pack(">3d3d", *p0, *d))
        he0 = edge_he[eid][0]
        write_rec(core.EDGE, eid, _enc_ptr(he0) + _enc_ptr(lid))

    # Halfedges
    for items in face_hes:
        for he_id, fwd_id, v0, eid, sense in items:
            pair = edge_he[eid]
            other = pair[1] if pair[0] == he_id else pair[0]
            write_rec(
                core.HALFEDGE, he_id,
                _enc_ptr(fwd_id) + _enc_ptr(v0) + _enc_ptr(other) + _enc_ptr(eid) + sense,
            )

    # Planes, Loops, Faces
    for fi, (org, norm, _ring) in enumerate(faces_spec):
        write_rec(core.PLANE, plane_ids[fi], b"+" + struct.pack(">3d3d", *org, *norm))
        write_rec(core.LOOP, loop_ids[fi], _enc_ptr(0) + _enc_ptr(face_hes[fi][0][0]))
        nxt_face = face_ids[fi + 1] if fi + 1 < 6 else 0
        write_rec(
            core.FACE, face_ids[fi],
            _enc_ptr(nxt_face) + _enc_ptr(loop_ids[fi]) + _enc_ptr(plane_ids[fi]) + b"+",
        )

    write_rec(core.SHELL, shell_id, _enc_ptr(0) + _enc_ptr(face_ids[0]))
    write_rec(core.BODY, body_id, _enc_ptr(0) + _enc_ptr(shell_id) + _enc_ptr(0))

    # Terminator
    out.extend(struct.pack(">H", 1))
    out.extend(_enc_ptr(0))
    return bytes(out)


def build_synthetic_prt(xb_bytes: bytes) -> bytes:
    """Wrap ``xb_bytes`` in a structurally valid SPLMSSTR v6 container."""
    header = bytearray(256)
    header[0:8] = core.SPLMSSTR_MAGIC
    header[8] = 6
    header[25:31] = b"HEADER"
    header[39:46] = b"/Root/a"
    header[46 : 46 + len(core.SPLMSSTR_ROOT_GUID)] = core.SPLMSSTR_ROOT_GUID
    header[80:120] = b"/Root/Part/ /Root/Geometry/             "
    ps_hdr = (
        b"**PARASOLID ! synthetic test;\n"
        b"APPL=NXStyleTest;SCH=SCH_3000000_30000_99999;DATE=2026-12-27;\n"
        b"**END_OF_HEADER\n"
    )
    comp = zlib.compress(xb_bytes)
    return bytes(header) + ps_hdr + b"\x00\x00\x00\x00" + comp


class TestSplmsstrAndExtractor(unittest.TestCase):
    def test_probe_classifies_all_four_levels(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_bad = Path(tmp) / "not.prt"
            p_bad.write_bytes(b"NOT_NX_DATA" * 10)
            self.assertEqual(core.probe_file(p_bad).evidence_level, "not_nx")

            p_cand = Path(tmp) / "cand.prt"
            p_cand.write_bytes(b"SPLMSSTR" + b"\x00" * 120)
            self.assertEqual(core.probe_file(p_cand).evidence_level, "splmsstr_candidate")

            hdr_only = build_synthetic_prt(b"not parasolid")[:400]
            p_prob = Path(tmp) / "prob.prt"
            p_prob.write_bytes(hdr_only)
            res_prob = core.probe_file(p_prob)
            self.assertEqual(res_prob.evidence_level, "nx_container_probable")
            self.assertEqual(res_prob.header_metadata.get("SCH"), "SCH_3000000_30000_99999")

            xb = build_synthetic_cube_xb(0.02)
            p_ok = Path(tmp) / "cube.prt"
            p_ok.write_bytes(build_synthetic_prt(xb))
            res_ok = core.probe_file(p_ok)
            self.assertEqual(res_ok.evidence_level, "geometry_payload_verified")
            self.assertEqual(res_ok.convertible_payload_count, 1)
            self.assertEqual(res_ok.header_metadata.get("APPL"), "NXStyleTest")

    def test_decompression_limit_rejects_oversized_stream(self):
        big_xb = b"PS\x00\x00\x00\x19TRANSMIT FILE (partition)" + (b"A" * 50000)
        prt = build_synthetic_prt(big_xb)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bomb.prt"
            p.write_bytes(prt)
            with self.assertRaises(core.DecompressionLimitError):
                core.probe_file(p, max_decompressed_bytes=4096)

    def test_extract_payloads_writes_manifest(self):
        xb = build_synthetic_cube_xb(0.01)
        with tempfile.TemporaryDirectory() as tmp:
            prt = Path(tmp) / "cube.prt"
            prt.write_bytes(build_synthetic_prt(xb))
            out_dir = Path(tmp) / "out"
            manifest = core.extract_payloads(prt, out_dir)
            self.assertEqual(manifest["payload_count"], 2)
            self.assertTrue((out_dir / "manifest.json").is_file())
            parsed = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(parsed["source_file"], "cube.prt")


class TestXBDecoderAndEntityGraph(unittest.TestCase):
    def test_synthetic_cube_xb_decodes_and_matches_volume_oracle(self):
        schema = core.parse_text_schema(io.StringIO(SCHEMA_TEXT))
        xb = build_synthetic_cube_xb(0.02)  # 20 mm cube -> 8000 mm^3
        decoded = core.decode_xb_records(io.BytesIO(xb), schema)
        self.assertGreater(decoded.record_count, 40)
        graph = core.build_entity_graph(decoded)
        vol = core.planar_volume_oracle(graph, scale=1000.0)
        self.assertAlmostEqual(vol, 8000.0, places=6)

    def test_schema_resolver_never_guesses_and_finds_configured_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(core.SchemaNotFoundError) as ctx:
                core.resolve_schema("SCH_3000000_30000_99999", 99999, schema_dir=tmp)
            self.assertIn("SCH_3000000_30000_99999", str(ctx.exception))

            sch_file = Path(tmp) / "sch_99999.sch_txt"
            sch_file.write_text(SCHEMA_TEXT, encoding="utf-8")
            found = core.resolve_schema("SCH_3000000_30000_99999", 99999, schema_dir=tmp)
            self.assertEqual(found, sch_file)

    def test_xt_text_decoder_handles_synthetic_stream(self):
        schema = core.parse_text_schema(io.StringIO(SCHEMA_TEXT))
        xt = (
            "**PARASOLID ! synthetic\n"
            "SCH=SCH_3000000_30000_99999;\n"
            "**END_OF_HEADER\n"
            "29 1 0.0 0.0 0.0\n"
            "18 2 1\n"
            "1 0\n"
        ).encode("ascii")
        decoded = core.decode_xt_records(xt, schema)
        self.assertEqual(decoded.record_count, 2)
        self.assertEqual(decoded.records[0].node_type, core.POINT)
        self.assertEqual(decoded.records[1].node_type, core.VERTEX)

    def test_trimmed_curve_and_nurbs_curve_decode_in_graph(self):
        schema = core.parse_text_schema(io.StringIO(SCHEMA_TEXT))
        # Build a minimal stream containing BSPLINE_VERTICES, KNOT_MULT, KNOT_SET, NURBS_CURVE, B_CURVE, TRIMMED_CURVE
        xt = (
            "**PARASOLID ! nurbs\n"
            "SCH=SCH_3000000_30000_99999;\n"
            "**END_OF_HEADER\n"
            "45 6 1 0.0 0.0 0.0 1.0 0.0 0.0\n"
            "127 2 2 2 2\n"
            "128 2 3 0.0 1.0\n"
            "136 4 1 2 3 2 F F F 1 2 3\n"
            "134 5 + 4\n"
            "133 6 + 5 0.0 0.0 0.0 1.0 0.0 0.0\n"
            "1 0\n"
        ).encode("ascii")
        decoded = core.decode_xt_records(xt, schema)
        graph = core.EntityGraph(decoded)
        curve = graph.curve(6)
        self.assertEqual(curve.kind, core.B_CURVE)
        self.assertIsNotNone(curve.nurbs)
        self.assertEqual(curve.nurbs.degree, 1)
        self.assertEqual(len(curve.nurbs.poles), 2)

    def test_no_primitive_or_sewing_fabrication_in_occt_builder(self):
        """AST guard: nx_prt_occt.py must never fabricate primitives or sew broken shells."""
        forbidden = {
            "makeBox", "makeCylinder", "makeSphere", "makeCone", "makeTorus",
            "makeWedge", "makePrism", "makeSolid", "sewShape", "removeSplitter",
            "makeShapeFromMesh",
        }
        src = (ROOT / "NXStyle" / "nxstyle" / "nx_prt_occt.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        hits = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
                if name in forbidden:
                    hits.append(name)
        self.assertEqual(hits, [], f"Forbidden fabrication calls found in nx_prt_occt.py: {hits}")

    def test_no_proprietary_schema_files_committed(self):
        """Public repo guard: never commit Siemens .sch_txt or .prt files."""
        sch_files = list(ROOT.rglob("*.sch_txt"))
        self.assertEqual(sch_files, [], f"Proprietary schema files must not be in repo: {sch_files}")


if __name__ == "__main__":
    unittest.main()
