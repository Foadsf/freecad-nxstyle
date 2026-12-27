# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python ISO 10303-42 Euler-Poincare manifold, G0/G1/G2 continuity, DFM, BORN,
and rebuild-time health scoring (no FreeCAD required).

Standards grounded:
- ISO 10303-42 (Clauses 5.4.25, 5.4.27, 6.4.2, 6.4.3): Euler-Poincare topological invariants
  for open/closed shells and manifold solid B-reps (Eq. 7, 9, 10).
- ISO 10303-42 / ISO 10303-108: G0 (positional), G1 (tangent), and G2 (curvature)
  seam continuity classification across adjacent faces.
- ISO 10303-111 / BORN methodology: micro-edge/sliver detection, sketch DoF hygiene,
  and Base Orphan Reference Node (BORN) topological fragility audit.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import re

_FACE_REF_RE = re.compile(r"\bFace\d+\b")
_EDGE_REF_RE = re.compile(r"\bEdge\d+\b")
_VERTEX_REF_RE = re.compile(r"\bVertex\d+\b")


@dataclass(frozen=True)
class EulerReport:
    """ISO 10303-42 topological manifold summary for a solid or shell."""

    vertices: int
    edges: int
    faces: int
    loops: int
    shells: int
    open_edges: int
    non_manifold_edges: int
    euler_characteristic: int
    genus: float
    closed_parity_ok: bool
    manifold_solid_ok: bool
    volume_positive: bool
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "vertices": self.vertices,
            "edges": self.edges,
            "faces": self.faces,
            "loops": self.loops,
            "shells": self.shells,
            "open_edges": self.open_edges,
            "non_manifold_edges": self.non_manifold_edges,
            "euler_characteristic": self.euler_characteristic,
            "genus": self.genus,
            "closed_parity_ok": self.closed_parity_ok,
            "manifold_solid_ok": self.manifold_solid_ok,
            "volume_positive": self.volume_positive,
            "notes": list(self.notes),
        }


def evaluate_euler_poincare(
    vertices: int,
    edges: int,
    faces: int,
    loops: int,
    shells: int,
    open_edges: int = 0,
    non_manifold_edges: int = 0,
    volume: float | None = None,
) -> EulerReport:
    """Evaluate ISO 10303-42 manifold B-rep Euler-Poincare invariants (Eq. 9 & Eq. 10).

    Note: ``loops`` is the count of inner face loops (holes in faces, ``L_l - F`` in
    ISO 10303-42 notation where total face bounds ``L_b = F + L_inner``). Here we take
    ``loops`` as total face wire bounds (outer + inner), matching OCCT ``sum(len(f.Wires))``.
    Then ``V - E + 2*F - L_b = 2*(S - G_s)`` -> ``G_s = S - (V - E + 2*F - L_b) / 2``.
    For a simple box: V=8, E=12, F=6, L_b=6, S=1 -> 8 - 12 + 12 - 6 = 2 = 2*(1 - 0) -> G_s = 0.
    For a box with one through-hole (two cylindrical half-faces or one seam-edge cylinder):
    - 1 seam-edge cylinder: V=10 (8+2), E=15 (12+2+1), F=7 (6+1), L_b=9 (6+2 inner+1), S=1
      -> 10 - 15 + 14 - 9 = 0 = 2*(1 - 1) -> G_s = 1!
    """
    chi = vertices - edges + 2 * faces - loops
    closed_parity_ok = ((vertices - edges - loops) % 2 == 0) and (
        (vertices - edges - loops) <= 2 - 2 * faces if shells == 1 else True
    )
    genus = shells - 0.5 * chi
    genus_integer = abs(genus - round(genus)) < 1e-9 and genus >= -1e-9
    vol_ok = True if volume is None else (volume > 0.0)
    notes: list[str] = []
    if open_edges > 0:
        notes.append(f"{open_edges} open boundary edge(s) (not watertight)")
    if non_manifold_edges > 0:
        notes.append(f"{non_manifold_edges} non-manifold edge(s) (>2 incident faces)")
    if not closed_parity_ok:
        notes.append("ISO 10303-42 Eq. 9 closed-shell parity failed")
    if not genus_integer:
        notes.append(f"Non-integer or negative genus G_s={genus:.2f}")
    if not vol_ok:
        notes.append(f"Solid volume is non-positive ({volume})")
    manifold_ok = (
        shells >= 1
        and open_edges == 0
        and non_manifold_edges == 0
        and closed_parity_ok
        and genus_integer
        and vol_ok
    )
    return EulerReport(
        vertices=int(vertices),
        edges=int(edges),
        faces=int(faces),
        loops=int(loops),
        shells=int(shells),
        open_edges=int(open_edges),
        non_manifold_edges=int(non_manifold_edges),
        euler_characteristic=int(chi),
        genus=round(genus, 4),
        closed_parity_ok=bool(closed_parity_ok),
        manifold_solid_ok=bool(manifold_ok),
        volume_positive=bool(vol_ok),
        notes=tuple(notes),
    )


def classify_edge_continuity(
    n1: tuple[float, float, float],
    n2: tuple[float, float, float],
    k1: float | None = None,
    k2: float | None = None,
    tangent_tol_deg: float = 0.5,
    near_tangent_deg: float = 10.0,
    curvature_rel_tol: float = 0.05,
) -> tuple[str, float, float | None]:
    """Classify continuity across a shared B-rep edge from unit normals and curvatures.

    Returns ``(grade, angle_deg, rel_curvature_diff)`` where ``grade`` is one of:
    - ``"G2"``: tangent within ``tangent_tol_deg`` AND curvature match within ``curvature_rel_tol``
    - ``"G1"``: tangent within ``tangent_tol_deg`` (curvature mismatch or unavailable)
    - ``"near-G1"``: unintended small crease ``tangent_tol_deg < angle <= near_tangent_deg``
    - ``"G0"``: intentional sharp crease ``angle > near_tangent_deg``
    """
    m1 = math.sqrt(n1[0] ** 2 + n1[1] ** 2 + n1[2] ** 2)
    m2 = math.sqrt(n2[0] ** 2 + n2[1] ** 2 + n2[2] ** 2)
    if m1 < 1e-12 or m2 < 1e-12:
        return "G0", 90.0, None
    dot = (n1[0] * n2[0] + n1[1] * n2[1] + n1[2] * n2[2]) / (m1 * m2)
    dot = max(-1.0, min(1.0, dot))
    angle_deg = math.degrees(math.acos(dot))
    # Normals on opposite-oriented faces along a smooth seam could align after outward flip;
    # callers pass outward-consistent normals so 0 deg = tangent.
    if angle_deg <= tangent_tol_deg:
        if k1 is not None and k2 is not None and math.isfinite(k1) and math.isfinite(k2):
            denom = max(abs(k1), abs(k2), 1e-6)
            rel_diff = abs(k1 - k2) / denom
            if rel_diff <= curvature_rel_tol:
                return "G2", angle_deg, rel_diff
            return "G1", angle_deg, rel_diff
        return "G1", angle_deg, None
    if angle_deg <= near_tangent_deg:
        return "near-G1", angle_deg, None
    return "G0", angle_deg, None


def classify_born_attachment(support_refs: list[tuple[str, str]]) -> tuple[str, str]:
    """Audit a feature/sketch attachment for BORN (Base Orphan Reference Node) compliance.

    ``support_refs`` is a list of ``(object_type_or_name, subelement_name)``.
    Returns ``(status, reason)`` where status is ``"born_safe"``, ``"fragile_brep"``, or ``"unattached"``.
    """
    if not support_refs:
        return "unattached", "No attachment support (free placement)"
    for obj_desc, sub in support_refs:
        sub_s = str(sub or "")
        if _FACE_REF_RE.search(sub_s) or _EDGE_REF_RE.search(sub_s) or _VERTEX_REF_RE.search(sub_s):
            return "fragile_brep", f"Attached to volatile B-rep {obj_desc}.{sub_s} (prefer Datum Plane/Origin)"
    return "born_safe", "Attached to Origin/Datum reference"


def detect_micro_and_sliver_issues(
    bbox_diag: float,
    edge_lengths: list[float],
    face_metrics: list[tuple[str, float, float]],
    micro_ratio: float = 1e-4,
    sliver_aspect: float = 50.0,
) -> dict:
    """Flag micro-edges (<0.01% of model size) and high-aspect sliver faces.

    ``face_metrics`` is a list of ``(face_name, area, perimeter)``.
    A circle has ``perimeter^2 / (4*pi*area) = 1.0``; thin slivers have ``perimeter^2 / area >> 1``.
    Effective aspect is approximated by ``perimeter^2 / (16 * area)`` (1.0 for square, L/W for thin strip).
    """
    diag = max(float(bbox_diag), 1e-6)
    micro_thresh = diag * float(micro_ratio)
    micro_edges = [
        {"edge_index": idx + 1, "length_mm": length}
        for idx, length in enumerate(edge_lengths)
        if 0.0 < length < micro_thresh
    ]
    sliver_faces = []
    min_area_thresh = (micro_thresh ** 2) * 10.0
    for name, area, perim in face_metrics:
        if area <= 0.0:
            sliver_faces.append({"face": name, "area_mm2": area, "aspect": float("inf")})
            continue
        aspect = (perim * perim) / (16.0 * area)
        if aspect >= sliver_aspect or area < min_area_thresh:
            sliver_faces.append({"face": name, "area_mm2": area, "aspect": round(aspect, 1)})
    return {
        "micro_threshold_mm": micro_thresh,
        "micro_edges": micro_edges,
        "sliver_faces": sliver_faces,
    }


def score_model_health(
    euler: EulerReport | None,
    continuity_counts: dict[str, int],
    micro_edge_count: int,
    sliver_face_count: int,
    unconstrained_sketches: list[dict],
    invalid_objects: list[str],
    fragile_born_links: list[dict],
) -> tuple[int, str, list[str]]:
    """Compute a 0..100 model health score, grade, and prioritized action items."""
    score = 100
    findings: list[str] = []

    if invalid_objects:
        penalty = min(40, 20 * len(invalid_objects))
        score -= penalty
        findings.append(f"ERROR: {len(invalid_objects)} invalid/errored object(s): {', '.join(invalid_objects[:5])}")

    if euler is not None and not euler.manifold_solid_ok:
        score -= 25
        findings.append("ERROR: Manifold B-rep check failed: " + "; ".join(euler.notes))

    near_g1 = int(continuity_counts.get("near-G1", 0))
    if near_g1 > 0:
        score -= min(15, 3 * near_g1)
        findings.append(f"WARN: {near_g1} near-tangent seam(s) (1-10 deg crease) may break fillets or shelling")

    if micro_edge_count > 0:
        score -= min(12, 2 * micro_edge_count)
        findings.append(f"WARN: {micro_edge_count} micro-edge(s) (<0.01% of model diagonal)")

    if sliver_face_count > 0:
        score -= min(12, 3 * sliver_face_count)
        findings.append(f"WARN: {sliver_face_count} sliver/tiny face(s) detected")

    if unconstrained_sketches:
        score -= min(15, 5 * len(unconstrained_sketches))
        names = ", ".join(f"{s['name']}(DoF={s['dof']})" for s in unconstrained_sketches[:5])
        findings.append(f"WARN: {len(unconstrained_sketches)} under/over-constrained sketch(es): {names}")

    if fragile_born_links:
        score -= min(10, 2 * len(fragile_born_links))
        names = ", ".join(f["name"] for f in fragile_born_links[:5])
        findings.append(f"INFO: {len(fragile_born_links)} feature/sketch(es) attached to B-rep faces (BORN risk): {names}")

    score = max(0, min(100, score))
    if score >= 90:
        grade = "A (Production Ready)"
    elif score >= 75:
        grade = "B (Minor Warnings)"
    elif score >= 50:
        grade = "C (Needs Cleanup)"
    else:
        grade = "D (Critical Issues)"
    return score, grade, findings


def format_health_markdown(report: dict) -> str:
    """Format a complete Model Health Doctor report as Markdown."""
    lines = [
        f"# Model Health & Performance Report: {report.get('target', 'Document')}",
        "",
        f"- **Score**: `{report['score']}/100` ({report['grade']})",
    ]
    e = report.get("euler")
    if e:
        lines.append(
            f"- **ISO 10303-42 Manifold**: `{'PASS' if e['manifold_solid_ok'] else 'FAIL'}` "
            f"(V={e['vertices']}, E={e['edges']}, F={e['faces']}, Loops={e['loops']}, "
            f"Shells={e['shells']}, Genus={e['genus']}, Open={e['open_edges']}, NonManifold={e['non_manifold_edges']})"
        )
    c = report.get("continuity", {})
    if c:
        lines.append(
            f"- **Edge Continuity**: G2={c.get('G2', 0)}, G1={c.get('G1', 0)}, "
            f"near-G1={c.get('near-G1', 0)}, G0(sharp)={c.get('G0', 0)}"
        )
    lines.append("")
    lines.append("## Findings")
    if report.get("findings"):
        for f in report["findings"]:
            lines.append(f"- {f}")
    else:
        lines.append("- No defects detected.")
    timings = report.get("rebuild_timings") or []
    if timings:
        lines.append("")
        lines.append("## Feature Rebuild Profile")
        lines.append("| Feature | Type | Time (ms) | Share (%) |")
        lines.append("|---|---|---:|---:|")
        for t in timings[:15]:
            lines.append(f"| {t['label']} | {t['type']} | {t['ms']:.2f} | {t['share_pct']:.1f}% |")
    return "\n".join(lines) + "\n"


def format_health_json(report: dict) -> str:
    return json.dumps(report, indent=2)


def validate_nurbs_basis(
    degree: int,
    num_poles: int,
    knots: list[float],
    multiplicities: list[int],
    weights: list[float] | None = None,
    periodic: bool = False,
) -> list[str]:
    """Validate ISO 10303-42 (Clauses 4.4.34-39, 4.6.22-23) & ISO 10303-50 B-spline/NURBS invariants.

    Checks:
    - degree >= 1 and num_poles >= degree + 1
    - strictly increasing distinct knots (len(knots) == len(multiplicities) >= 2)
    - knot-multiplicity sum rule: non-periodic sum(m_j) == degree + num_poles + 1;
      interior multiplicities 1 <= m_j <= degree; end multiplicities 1 <= m_1, m_L <= degree + 1
    - strictly positive rational weights w_i > 0 (when provided)
    """
    problems: list[str] = []
    d = int(degree)
    n_p = int(num_poles)
    if d < 1:
        problems.append(f"B-spline degree {d} must be >= 1")
    if n_p < d + 1 and not periodic:
        problems.append(f"Need at least degree+1 ({d + 1}) poles, got {n_p}")
    if len(knots) != len(multiplicities) or len(knots) < 2:
        problems.append("Knot vector and multiplicity list must match with >= 2 distinct knots")
        return problems
    for i in range(len(knots) - 1):
        if knots[i + 1] <= knots[i]:
            problems.append(f"Distinct knots not strictly increasing at index {i}: {knots[i]} >= {knots[i + 1]}")
            break
    total_m = sum(int(m) for m in multiplicities)
    if not periodic:
        expected = d + n_p + 1
        if total_m != expected:
            problems.append(f"ISO 10303-42 knot multiplicity sum {total_m} != degree+poles+1 ({expected})")
        if not (1 <= multiplicities[0] <= d + 1) or not (1 <= multiplicities[-1] <= d + 1):
            problems.append(f"End knot multiplicities ({multiplicities[0]}, {multiplicities[-1]}) outside [1, {d + 1}]")
        for idx, m in enumerate(multiplicities[1:-1], start=1):
            if not (1 <= m <= d):
                problems.append(f"Interior knot multiplicity m[{idx}]={m} outside [1, {d}]")
    if weights is not None:
        if len(weights) != n_p:
            problems.append(f"Weight count {len(weights)} != pole count {n_p}")
        elif any((not math.isfinite(w)) or w <= 0.0 for w in weights):
            problems.append("ISO 10303-42 curve/surface weights must be strictly positive (> 0)")
    return problems
