# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Drafting's Feature Control Frame and Datum Feature Symbol for TechDraw.

FreeCAD 1.1 ships GD&T characteristic symbols as fixed pictures, with no frame
you fill in. These build the frame as an SVG symbol on the sheet (sizes in mm,
ASME Y14.5 proportions: 7 mm frame height for 3.5 mm text). The symbols are
drawn as paths, so they do not depend on a font having GD&T glyphs. Values are
`freecad:editable` texts: the tolerance and the datum letters can be changed
later in the symbol's EditableTexts property.
"""

from xml.sax.saxutils import escape

H = 7.0          # frame height, mm
TEXT = 3.5       # lettering height, mm
STROKE = 0.35
CELL = 7.0       # width of the symbol cell and of a one-letter datum cell
FONT = "osifont, DejaVu Sans, sans-serif"

# characteristic name -> SVG path data in a 7 x 7 cell (origin top left)
SYMBOLS = {
    "position": "M 3.5 1.2 V 5.8 M 1.2 3.5 H 5.8 M 5.1 3.5 A 1.6 1.6 0 1 1 1.9 3.5 A 1.6 1.6 0 1 1 5.1 3.5",
    "flatness": "M 1.0 5.0 L 2.6 2.0 H 6.0 L 4.4 5.0 Z",
    "straightness": "M 1.0 3.5 H 6.0",
    "circularity": "M 5.6 3.5 A 2.1 2.1 0 1 1 1.4 3.5 A 2.1 2.1 0 1 1 5.6 3.5",
    "cylindricity": "M 4.9 3.5 A 1.6 1.6 0 1 1 1.7 3.5 A 1.6 1.6 0 1 1 4.9 3.5 M 1.6 6.0 L 3.3 1.0 M 3.3 6.0 L 5.0 1.0",
    "perpendicularity": "M 1.0 5.5 H 6.0 M 3.5 5.5 V 1.3",
    "parallelism": "M 1.6 5.8 L 3.4 1.2 M 3.6 5.8 L 5.4 1.2",
    "angularity": "M 1.0 5.5 H 6.0 M 1.0 5.5 L 5.4 1.6",
    "profile of a surface": "M 1.2 5.0 A 2.3 2.3 0 0 1 5.8 5.0 Z",
    "profile of a line": "M 1.2 5.0 A 2.3 2.3 0 0 1 5.8 5.0",
    "concentricity": ("M 5.6 3.5 A 2.1 2.1 0 1 1 1.4 3.5 A 2.1 2.1 0 1 1 5.6 3.5 "
                      "M 4.5 3.5 A 1.0 1.0 0 1 1 2.5 3.5 A 1.0 1.0 0 1 1 4.5 3.5"),
    "symmetry": "M 1.0 3.5 H 6.0 M 1.8 2.2 H 5.2 M 1.8 4.8 H 5.2",
    "circular runout": "M 1.2 5.6 L 5.0 1.8 M 5.0 1.8 L 3.6 2.2 M 5.0 1.8 L 4.6 3.2",
    "total runout": ("M 1.0 5.6 L 3.8 1.8 M 3.8 1.8 L 2.6 2.1 M 3.8 1.8 L 3.5 3.0 M 3.0 5.6 L 5.8 1.8 "
                     "M 5.8 1.8 L 4.6 2.1 M 5.8 1.8 L 5.5 3.0 M 1.0 5.6 H 3.0"),
}
CHARACTERISTICS = list(SYMBOLS)
MODIFIERS = {"": "", "MMC": "M", "LMC": "L", "RFS": ""}   # Y14.5-2009+: RFS is the default, no symbol
# frame modifiers beyond material condition: projected zone, free state, tangent plane (circled
# letters), combined/separate zones and unequally disposed zone (ISO 5458 / ISO 1101 letters)
FRAME_MODIFIERS = ("P", "F", "T", "CZ", "SZ", "UZ")


def _circle_letter(x, letter):
    """Material condition modifier: a letter in a circle, 3.6 mm across, centred at x."""
    return (f'<circle cx="{x:.3f}" cy="{H / 2:.3f}" r="1.8" fill="none" stroke="black" '
            f'stroke-width="{STROKE}"/>'
            f'<text x="{x:.3f}" y="{H / 2 + 0.95:.3f}" font-family="{FONT}" font-size="2.6" '
            f'text-anchor="middle">{letter}</text>')


def _diameter(x):
    """The diameter sign, 3 mm across, centred at x."""
    return (f'<circle cx="{x:.3f}" cy="{H / 2:.3f}" r="1.25" fill="none" stroke="black" '
            f'stroke-width="{STROKE}"/>'
            f'<path d="M {x - 1.4:.3f} {H / 2 + 1.4:.3f} L {x + 1.4:.3f} {H / 2 - 1.4:.3f}" '
            f'stroke="black" stroke-width="{STROKE}" fill="none"/>')


def text_width(s, size=TEXT):
    return 0.62 * size * max(len(s), 1)


def feature_control_frame(characteristic, tolerance, diameter=False, modifier="", datums=(),
                          modifiers=(), projected_height="", unequal_offset=""):
    """SVG for one feature control frame.

    characteristic: a key of SYMBOLS; tolerance: e.g. "0.25"; diameter: Ø before the value;
    modifier: "", "MMC", "LMC" or "RFS"; datums: e.g. [("A", ""), ("B", ""), ("C", "MMC")] (a third
    element "T" is datum translation, drawn as the triangle after the letter); modifiers: frame
    modifiers from FRAME_MODIFIERS, drawn in the tolerance cell after the material condition, the
    projected height / UZ offset as text after their symbol. Returns (svg text, width in mm)."""
    if characteristic not in SYMBOLS:
        raise ValueError(f"unknown characteristic {characteristic!r}")
    parts, x = [], 0.0
    # symbol cell
    parts.append(f'<g transform="translate({x:.3f},0)"><path d="{SYMBOLS[characteristic]}" fill="none" '
                 f'stroke="black" stroke-width="{STROKE}" stroke-linejoin="round"/></g>')
    x += CELL
    walls = [x]
    # tolerance cell: [Ø] value [modifier]
    t0 = x + 1.2
    tx = t0
    if diameter:
        parts.append(_diameter(tx + 1.5))
        tx += 3.6
    parts.append(f'<text x="{tx:.3f}" y="{H / 2 + TEXT / 2 - 0.3:.3f}" font-family="{FONT}" font-size="{TEXT}" '
                 f'freecad:editable="tolerance"><tspan>{escape(tolerance)}</tspan></text>')
    tx += text_width(tolerance) + 0.6
    letter = MODIFIERS.get(modifier, "")
    if letter:
        parts.append(_circle_letter(tx + 1.9, letter))
        tx += 4.0
    for m in modifiers:
        if m in ("P", "F", "T"):
            parts.append(_circle_letter(tx + 1.9, m))
            tx += 4.0
            value = projected_height if m == "P" else ""
            if value:
                parts.append(f'<text x="{tx:.3f}" y="{H / 2 + TEXT / 2 - 0.3:.3f}" font-family="{FONT}" '
                             f'font-size="{TEXT}">{escape(str(value))}</text>')
                tx += text_width(str(value)) + 0.6
        elif m in ("CZ", "SZ", "UZ"):
            parts.append(f'<text x="{tx:.3f}" y="{H / 2 + TEXT / 2 - 0.3:.3f}" font-family="{FONT}" '
                         f'font-size="{TEXT}">{m}</text>')
            tx += text_width(m) + 0.6
            if m == "UZ" and unequal_offset:
                parts.append(f'<text x="{tx:.3f}" y="{H / 2 + TEXT / 2 - 0.3:.3f}" font-family="{FONT}" '
                             f'font-size="{TEXT}">{escape(str(unequal_offset))}</text>')
                tx += text_width(str(unequal_offset)) + 0.6
    x = max(tx + 1.0, x + 10.0)
    walls.append(x)
    # datum cells
    for i, ref in enumerate(datums):
        name, mod = ref[0], (ref[1] if len(ref) > 1 else "")
        translation = len(ref) > 2 and ref[2] == "T"
        extra = (4.2 if MODIFIERS.get(mod, "") else 0.0) + (3.4 if translation else 0.0)
        w = max(CELL, text_width(name) + 2.0) + extra
        cx = x + (w - extra) / 2
        parts.append(f'<text x="{cx:.3f}" y="{H / 2 + TEXT / 2 - 0.3:.3f}" font-family="{FONT}" '
                     f'font-size="{TEXT}" text-anchor="middle" freecad:editable="datum{i + 1}"><tspan>{escape(name)}</tspan></text>')
        ex = x + w - extra
        if MODIFIERS.get(mod, ""):
            parts.append(_circle_letter(ex + 2.1, MODIFIERS[mod]))
            ex += 4.2
        if translation:      # datum translation: an open triangle after the letter (ASME Y14.5)
            parts.append(f'<path d="M {ex + 0.4:.3f} {H / 2 - 1.6:.3f} L {ex + 3.0:.3f} {H / 2:.3f} '
                         f'L {ex + 0.4:.3f} {H / 2 + 1.6:.3f} Z" fill="none" stroke="black" '
                         f'stroke-width="{STROKE}"/>')
        x += w
        walls.append(x)
    width = x
    frame = (f'<rect x="{STROKE / 2:.3f}" y="{STROKE / 2:.3f}" width="{width - STROKE:.3f}" height="{H - STROKE:.3f}" '
             f'fill="white" stroke="black" stroke-width="{STROKE}"/>')
    lines = "".join(f'<path d="M {w:.3f} 0 V {H:.3f}" stroke="black" stroke-width="{STROKE}"/>' for w in walls[:-1])
    return _svg(width, H, frame + lines + "".join(parts)), width


def stacked_frame(characteristic, rows, composite=True):
    """SVG for a two-row frame (ASME Y14.5 composite, or two single-segment frames stacked).

    rows: [(tolerance, diameter, modifier, datums), ...], the pattern-locating row first. A composite
    frame has one symbol cell spanning the rows (the lower rows refine spacing and orientation only);
    stacked single-segment frames repeat the symbol in each row. Returns (svg text, width, height mm)."""
    if characteristic not in SYMBOLS:
        raise ValueError(f"unknown characteristic {characteristic!r}")
    body, width, widths = [], CELL, []
    for i, row in enumerate(rows):
        tolerance, diameter, modifier, datums = row[:4]
        extra = row[4] if len(row) > 4 else {}
        svg, w = feature_control_frame(characteristic, tolerance, diameter, modifier, datums, **extra)
        inner = svg[svg.index(">", svg.index("<svg")) + 1: svg.rindex("</svg>")]
        if i:                                       # editable names stay unique across the rows
            inner = inner.replace('freecad:editable="tolerance"', f'freecad:editable="tolerance{i + 1}"')
            inner = inner.replace('freecad:editable="datum', f'freecad:editable="row{i + 1}_datum')
        body.append(f'<g transform="translate(0,{i * H:.3f})">{inner}</g>')
        widths.append(w)
        width = max(width, w)
    # one rectangle, not a ragged step: a shorter row's border is extended to the common width
    # (its last cell grows; the old right border is covered and the row outline redrawn)
    for i, w in enumerate(widths):
        if w < width:
            body.append(f'<rect x="{w - STROKE:.3f}" y="{i * H + STROKE / 2:.3f}" '
                        f'width="{width - w + STROKE / 2:.3f}" height="{H - STROKE:.3f}" '
                        f'fill="white" stroke="none"/>')
            body.append(f'<rect x="{STROKE / 2:.3f}" y="{i * H + STROKE / 2:.3f}" '
                        f'width="{width - STROKE:.3f}" height="{H - STROKE:.3f}" '
                        f'fill="none" stroke="black" stroke-width="{STROKE}"/>')
    height = H * len(rows)
    if composite and len(rows) > 1:                 # one symbol cell for all rows: blank the others, draw it once
        body.append(f'<rect x="{STROKE:.3f}" y="{STROKE:.3f}" width="{CELL - 2 * STROKE:.3f}" '
                    f'height="{height - 2 * STROKE:.3f}" fill="white" stroke="none"/>')
        body.append(f'<rect x="{STROKE / 2:.3f}" y="{STROKE / 2:.3f}" width="{CELL - STROKE:.3f}" '
                    f'height="{height - STROKE:.3f}" fill="none" stroke="black" stroke-width="{STROKE}"/>')
        body.append(f'<g transform="translate(0,{(height - H) / 2:.3f})"><path d="{SYMBOLS[characteristic]}" '
                    f'fill="none" stroke="black" stroke-width="{STROKE}" stroke-linejoin="round"/></g>')
    return _svg(width, height, "".join(body)), width, height


def datum_feature_symbol(letter, attach="bottom"):
    """SVG for a datum feature symbol: the letter in a square, a stem and a filled triangle.

    attach is the side the triangle is on ("bottom", "top", "left", "right"): the triangle's
    base is the edge that touches the datum feature; the letter always stays upright.
    Returns (svg text, (width, height) in mm)."""
    box = max(CELL, text_width(letter) + 2.0)
    stem, tri = 3.0, 3.0
    reach = stem + tri
    vertical = attach in ("bottom", "top")
    w, h = (box, H + reach) if vertical else (box + reach, H)
    bx = (reach if attach == "left" else 0.0)            # where the letter box sits
    by = (reach if attach == "top" else 0.0)
    cx, cy = bx + box / 2, by + H / 2
    body = (f'<rect x="{bx + STROKE / 2:.3f}" y="{by + STROKE / 2:.3f}" width="{box - STROKE:.3f}" '
            f'height="{H - STROKE:.3f}" fill="white" stroke="black" stroke-width="{STROKE}"/>'
            f'<text x="{cx:.3f}" y="{cy + TEXT / 2 - 0.3:.3f}" font-family="{FONT}" font-size="{TEXT}" '
            f'text-anchor="middle" freecad:editable="datum"><tspan>{escape(letter)}</tspan></text>')
    half = tri / 1.7
    if attach == "bottom":
        stem_d = f"M {cx:.3f} {H:.3f} V {H + stem:.3f}"
        tri_d = f"M {cx - half:.3f} {h:.3f} L {cx + half:.3f} {h:.3f} L {cx:.3f} {H + stem:.3f} Z"
    elif attach == "top":
        stem_d = f"M {cx:.3f} {reach:.3f} V {tri:.3f}"
        tri_d = f"M {cx - half:.3f} 0 L {cx + half:.3f} 0 L {cx:.3f} {tri:.3f} Z"
    elif attach == "left":
        stem_d = f"M {reach:.3f} {cy:.3f} H {tri:.3f}"
        tri_d = f"M 0 {cy - half:.3f} L 0 {cy + half:.3f} L {tri:.3f} {cy:.3f} Z"
    else:
        stem_d = f"M {box:.3f} {cy:.3f} H {box + stem:.3f}"
        tri_d = f"M {w:.3f} {cy - half:.3f} L {w:.3f} {cy + half:.3f} L {box + stem:.3f} {cy:.3f} Z"
    body += (f'<path d="{stem_d}" stroke="black" stroke-width="{STROKE}"/>'
             f'<path d="{tri_d}" fill="black" stroke="black" stroke-width="{STROKE}"/>')
    return _svg(w, h, body), (w, h)


def datum_box(letter, width):
    """SVG of a datum feature symbol's letter box alone; the caller draws the stem and the triangle."""
    return _svg(width, H, f'<rect x="{STROKE / 2:.3f}" y="{STROKE / 2:.3f}" width="{width - STROKE:.3f}" '
                f'height="{H - STROKE:.3f}" fill="white" stroke="black" stroke-width="{STROKE}"/>'
                f'<text x="{width / 2:.3f}" y="{H / 2 + TEXT / 2 - 0.3:.3f}" font-family="{FONT}" font-size="{TEXT}" '
                f'text-anchor="middle">{escape(letter)}</text>')


def _svg(w, h, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:freecad="http://www.freecad.org/wiki/index.php?title=Svg_Namespace" '
            f'width="{w:.3f}mm" height="{h:.3f}mm" viewBox="0 0 {w:.3f} {h:.3f}">{body}</svg>')


def callout(characteristic, tolerance, diameter=False, modifier="", datums=()):
    """The frame as text, for reports: e.g. 'position | Ø0.25 (M) | A | B | C'."""
    tol = ("Ø" if diameter else "") + tolerance + (f" ({MODIFIERS[modifier]})" if MODIFIERS.get(modifier) else "")
    ds = [ref[0] + (f" ({MODIFIERS[ref[1]]})" if len(ref) > 1 and MODIFIERS.get(ref[1]) else "")
          + ("▷" if len(ref) > 2 and ref[2] == "T" else "") for ref in datums]
    return " | ".join([characteristic, tol] + ds)


def stacked_callout(characteristic, rows, composite=True):
    """A two-row frame as text: 'position | Ø0.25 (M) | A | B | C / Ø0.05 (M) | A' (composite: the
    symbol once) or with the symbol repeated after the slash (two single-segment frames)."""
    texts = [callout(characteristic, *row) for row in rows]
    if composite:
        texts = texts[:1] + [t[len(characteristic) + 3:] for t in texts[1:]]
    return " / ".join(texts)


# ------------------------------------------------------------------ datum targets and other PMI symbols
def datum_target_symbol(letter, target=1, target_type="point", size="", movable=False):
    """SVG for a datum target symbol: a circle split by a horizontal line, the target id (A1) below
    and the target size above (ISO 5459 / ASME Y14.5); a movable target's id is underlined with the
    movable arrow. Returns (svg text, (width, height) in mm)."""
    d = 12.0
    cx, cy = d / 2, d / 2
    body = (f'<circle cx="{cx:.3f}" cy="{cy:.3f}" r="{d / 2 - STROKE / 2:.3f}" fill="white" stroke="black" '
            f'stroke-width="{STROKE}"/>'
            f'<path d="M {STROKE:.3f} {cy:.3f} H {d - STROKE:.3f}" stroke="black" stroke-width="{STROKE}"/>')
    if size:
        body += (f'<text x="{cx:.3f}" y="{cy - 1.2:.3f}" font-family="{FONT}" font-size="2.8" '
                 f'text-anchor="middle">{escape(str(size))}</text>')
    else:
        glyph = {"point": f'<circle cx="{cx:.3f}" cy="{cy - 2.6:.3f}" r="0.7" fill="black"/>',
                 "line": f'<path d="M {cx - 2.6:.3f} {cy - 2.6:.3f} H {cx + 2.6:.3f}" stroke="black" '
                         f'stroke-width="{STROKE}"/>',
                 "area": f'<circle cx="{cx:.3f}" cy="{cy - 2.6:.3f}" r="1.7" fill="none" stroke="black" '
                         f'stroke-width="{STROKE}"/>'}[target_type]
        body += glyph
    body += (f'<text x="{cx:.3f}" y="{cy + TEXT + 0.6:.3f}" font-family="{FONT}" font-size="{TEXT}" '
             f'text-anchor="middle" freecad:editable="datumTarget"><tspan>{escape(letter)}{target}</tspan></text>')
    if movable:
        body += (f'<path d="M {cx - 3.4:.3f} {cy + TEXT + 1.6:.3f} H {cx + 3.4:.3f} '
                 f'M {cx + 2.2:.3f} {cy + TEXT + 0.8:.3f} L {cx + 3.4:.3f} {cy + TEXT + 1.6:.3f} '
                 f'L {cx + 2.2:.3f} {cy + TEXT + 2.4:.3f}" fill="none" stroke="black" stroke-width="{STROKE}"/>')
    return _svg(d, d, body), (d, d)


def surface_texture_symbol(value, parameter="Ra", lay="", process="", cutoff=""):
    """SVG for an ISO 1302 surface texture symbol: the check mark with the value on its long arm,
    parameter/lay/process as text. Returns (svg text, (width, height) in mm)."""
    label = f"{parameter} {value}" + (f"  lay {lay}" if lay else "") + (f"  {process}" if process else "")
    if cutoff:
        label += f"  λc {cutoff}"
    w = max(16.0, text_width(label) + 8.0)
    h = 12.0
    body = (f'<path d="M 1.0 7.0 L 5.0 11.0 L 10.5 1.5" fill="none" stroke="black" stroke-width="{STROKE}" '
            f'stroke-linejoin="round"/>'
            f'<path d="M 1.0 7.0 H {w - 1.0:.3f}" stroke="black" stroke-width="{STROKE}"/>'
            f'<text x="11.5" y="5.6" font-family="{FONT}" font-size="{TEXT}">{escape(label)}</text>')
    return _svg(w, h, body), (w, h)


# weld symbol glyphs in a 7 x 7 cell (ISO 2553 elementary symbols, drawn as paths)
WELD_SYMBOLS = {
    "fillet": "M 1.5 1.0 V 6.0 H 6.0 Z",
    "square": "M 2.2 1.0 V 6.0 M 4.8 1.0 V 6.0",
    "V": "M 1.2 1.0 L 3.5 6.0 L 5.8 1.0",
    "bevel": "M 2.0 1.0 V 6.0 L 5.4 1.0",
    "U": "M 1.6 1.0 V 4.2 A 1.9 1.9 0 0 0 5.4 4.2 V 1.0",
    "J": "M 4.8 1.0 V 4.2 A 1.9 1.9 0 0 1 1.2 4.2",
    "plug": "M 1.4 3.5 H 5.6 M 3.5 1.4 V 5.6",
    "spot": "M 5.6 3.5 A 2.1 2.1 0 1 1 1.4 3.5 A 2.1 2.1 0 1 1 5.6 3.5",
    "seam": "M 5.6 3.5 A 2.1 2.1 0 1 1 1.4 3.5 A 2.1 2.1 0 1 1 5.6 3.5 M 1.2 3.5 H 5.8",
}


def weld_symbol(weld_type="fillet", size="", length="", pitch="", contour="", other_side=False):
    """SVG for a weld symbol on its reference line (ISO 2553): size before the elementary symbol,
    length-pitch after it, contour arc over it, the same symbol mirrored below the line for a
    both-sides weld. Returns (svg text, (width, height) in mm)."""
    if weld_type not in WELD_SYMBOLS:
        raise ValueError(f"unknown weld type {weld_type!r}")
    tail = f"{length}-{pitch}" if length and pitch else str(length or "")
    w = 26.0 + text_width(str(size)) + text_width(tail)
    h = 16.0 if other_side else 11.0
    mid = h / 2
    x0 = 6.0 + text_width(str(size))
    body = f'<path d="M 1.0 {mid:.3f} H {w - 1.0:.3f}" stroke="black" stroke-width="{STROKE}"/>'
    body += (f'<path d="M 1.0 {mid:.3f} L 4.6 {mid - 2.2:.3f} M 1.0 {mid:.3f} L 4.6 {mid + 2.2:.3f}" '
             f'fill="none" stroke="black" stroke-width="{STROKE}"/>')   # the arrow end
    if size:
        body += (f'<text x="5.4" y="{mid - 1.6:.3f}" font-family="{FONT}" font-size="{TEXT}">'
                 f'{escape(str(size))}</text>')
    body += (f'<g transform="translate({x0:.3f},{mid - 7.4:.3f})"><path d="{WELD_SYMBOLS[weld_type]}" '
             f'fill="none" stroke="black" stroke-width="{STROKE}" stroke-linejoin="round"/></g>')
    if other_side:
        body += (f'<g transform="translate({x0:.3f},{mid + 0.4:.3f}) scale(1,-1) translate(0,-7)">'
                 f'<path d="{WELD_SYMBOLS[weld_type]}" fill="none" stroke="black" stroke-width="{STROKE}" '
                 f'stroke-linejoin="round"/></g>')
    if contour:
        arc = {"flush": f"M {x0 + 0.8:.3f} {mid - 8.2:.3f} H {x0 + 6.2:.3f}",
               "convex": f"M {x0 + 0.8:.3f} {mid - 8.2:.3f} A 4.5 4.5 0 0 1 {x0 + 6.2:.3f} {mid - 8.2:.3f}",
               "concave": f"M {x0 + 0.8:.3f} {mid - 8.2:.3f} A 4.5 4.5 0 0 0 {x0 + 6.2:.3f} {mid - 8.2:.3f}"}[contour]
        body += f'<path d="{arc}" fill="none" stroke="black" stroke-width="{STROKE}"/>'
    if tail:
        body += (f'<text x="{x0 + 8.0:.3f}" y="{mid - 1.6:.3f}" font-family="{FONT}" font-size="{TEXT}">'
                 f'{escape(tail)}</text>')
    return _svg(w, h, body), (w, h)


def edge_symbol(edge="external", condition="broken", size=""):
    """SVG for an ISO 13715 edge condition symbol: the edge corner with its condition glyph and size
    range. Returns (svg text, (width, height) in mm)."""
    label = f"{condition} {size}".strip()
    w = max(18.0, text_width(label) + 10.0)
    h = 11.0
    corner = "M 1.5 9.5 V 3.5 H 7.5" if edge == "external" else "M 1.5 2.0 H 5.0 V 9.5"
    glyph = {"sharp": "M 3.2 5.2 L 5.6 3.0 M 5.6 5.4 L 3.4 3.2",
             "broken": "M 3.0 6.4 L 6.4 3.0",
             "chamfer": "M 3.0 6.4 L 6.4 3.0",
             "rounded": "M 3.0 6.6 A 3.4 3.4 0 0 1 6.6 3.0",
             "burr-free": "M 3.0 6.4 L 6.4 3.0 M 4.0 7.4 L 7.4 4.0",
             "undercut": "M 3.2 6.8 A 2.6 2.6 0 0 0 6.8 3.2"}[condition]
    body = (f'<path d="{corner}" fill="none" stroke="black" stroke-width="{STROKE}"/>'
            f'<path d="{glyph}" fill="none" stroke="black" stroke-width="{STROKE}"/>'
            f'<text x="9.0" y="6.8" font-family="{FONT}" font-size="{TEXT}">{escape(label)}</text>')
    return _svg(w, h, body), (w, h)
