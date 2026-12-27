# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assembly clearance analysis: how a pair of objects is classified (no FreeCAD needed).

NX's Assembly Clearance reports four kinds of interference between two objects:

- hard:        the objects intersect (a common volume);
- containment: one object lies completely inside the other (a hard interference whose common
               volume is the whole of the smaller object);
- touching:    they touch but do not intersect (distance zero, no common volume);
- soft:        they do not touch, but are closer than the clearance zone.

Pairs further apart than the zone are clear. The zone is the set's default, or a pair's own.
"""

KINDS = ("hard", "containment", "touching", "soft")
VOLUME_TOL = 1e-3        # mm^3: a smaller common volume is a numerical sliver, not an interference
DISTANCE_TOL = 1e-6      # mm: closer than this is touching


def classify(distance, common_volume, volume_a, volume_b, zone=0.0, vtol=VOLUME_TOL, dtol=DISTANCE_TOL):
    """'hard', 'containment', 'touching', 'soft' or None (clear)."""
    if common_volume > vtol:
        smaller = min(volume_a, volume_b)
        if smaller > 0 and abs(common_volume - smaller) <= max(vtol, 1e-6 * smaller):
            return "containment"
        return "hard"
    if distance <= dtol:
        return "touching"
    if zone > 0 and distance <= zone:
        return "soft"
    return None


def pair_key(a, b):
    """Order-independent key of a pair of object names."""
    return "|".join(sorted((a, b)))


def parse_rules(lines):
    """Pair rules as stored in a clearance set, one per line:
        'Bolt|Plate=exclude'   leave this pair out
        'Shaft|Bushing=0.5'    this pair's own clearance zone (mm)
    Returns {pair key: 'exclude' or zone float}."""
    rules = {}
    for line in lines or []:
        if "=" not in line or "|" not in line:
            continue
        pair, value = line.split("=", 1)
        a, b = (p.strip() for p in pair.split("|", 1))
        value = value.strip().lower()
        if value in ("exclude", "excluded", "ignore"):
            rules[pair_key(a, b)] = "exclude"
        else:
            try:
                rules[pair_key(a, b)] = float(value)
            except ValueError:
                continue
    return rules


def status(previous, current):
    """NX's clearance browser marks each interference New, Unchanged or Changed against the last
    run, and lists the ones that are gone. previous / current: {pair key: kind}."""
    out = {}
    for k, kind in current.items():
        if k not in previous:
            out[k] = "New"
        elif previous[k] == kind:
            out[k] = "Unchanged"
        else:
            out[k] = f"Changed (was {previous[k]})"
    for k in previous:
        if k not in current:
            out[k] = "Gone"
    return out


def sweep_and_prune_pairs(boxes, margin=0.0):
    """O(N log N + k) AABB broad-phase collision candidate finder.

    ``boxes`` is a sequence of ``(key, xmin, xmax, ymin, ymax, zmin, zmax)``.
    Sorts along the highest-spread axis and sweeps active intervals so far-apart
    components in large assemblies are pruned before expensive OCCT B-rep queries.
    Returns candidate pairs ``[(key_a, key_b), ...]``.
    """
    n = len(boxes)
    if n < 2:
        return []
    m = max(0.0, float(margin))
    # Choose sweep axis with maximum centroid spread to minimize active interval overlap
    spreads = []
    for lo_i, hi_i in ((1, 2), (3, 4), (5, 6)):
        cs = [0.5 * (b[lo_i] + b[hi_i]) for b in boxes]
        spreads.append(max(cs) - min(cs))
    axis = spreads.index(max(spreads))
    a_lo, a_hi = (1, 2) if axis == 0 else (3, 4) if axis == 1 else (5, 6)
    o1_lo, o1_hi = (3, 4) if axis == 0 else (1, 2)
    o2_lo, o2_hi = (5, 6) if axis != 2 else (3, 4)

    ordered = sorted(boxes, key=lambda b: b[a_lo])
    candidates = []
    for i in range(n):
        bi = ordered[i]
        limit = bi[a_hi] + m
        bi_o1_lo, bi_o1_hi = bi[o1_lo] - m, bi[o1_hi] + m
        bi_o2_lo, bi_o2_hi = bi[o2_lo] - m, bi[o2_hi] + m
        ki = bi[0]
        for j in range(i + 1, n):
            bj = ordered[j]
            if bj[a_lo] > limit:
                break
            if bj[o1_hi] >= bi_o1_lo and bj[o1_lo] <= bi_o1_hi and bj[o2_hi] >= bi_o2_lo and bj[o2_lo] <= bi_o2_hi:
                candidates.append((ki, bj[0]))
    return candidates
