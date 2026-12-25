# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Expressions decisions: names, formulas, references and p-names (no FreeCAD, no Qt).

Tranche 3 of the NX parity programme. NX's Expressions dialog lists a part's named
expressions (name, formula, value, unit/type) and edits them in place; here the storage
stays the Spreadsheet named ``Expressions`` that Ctrl+E has always opened, so every
existing ``=Expressions.name`` reference keeps working. This module is the part that can
be decided without the host: what a legal name looks like, which other expressions a
formula refers to (so a circular definition is refused before anything is written),
how a staged edit set is ordered onto the sheet, and how driven dimensions get their
p-names. The host remains the authority on semantics: unit mismatches, unknown names
and names that are unit symbols are FreeCAD's to refuse (expressions_host asks it and
reports its words), never re-implemented here.

Honesty rules, from the parity programme: an NX expressions capability with no host
equivalent is named in NOT_OFFERED and shown in the dialog, never a dead control.
"""

import re

NOT_OFFERED = [
    ("Persistent p-number identity for every parameter",
     "the host has no p-number registry; p-names here label the driven dimensions "
     "in timeline order and can renumber when features are added"),
    ("Measured / geometric expressions",
     "no host expression function measures model geometry into an expression"),
    ("List expressions",
     "the spreadsheet holds one value per name; NX list types have no equivalent"),
    ("Part families / KF rules",
     "no family table or rule engine in the host profile layer"),
]

# What FreeCAD accepts as a spreadsheet alias, as far as shape goes (measured on
# FreeCAD 1.1.4: 'width', 'p1', 'a_b_c', 'x' accepted; '1abc', 'a b', 'a-b', '_x'
# refused). Names that are unit symbols or constants ('N', 'mm', 'deg', 'in', 'e',
# 'pi', 'True') are also refused by the host; that list is the host's, so the dialog
# asks the host instead of copying a unit table that would go stale.
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
RESERVED = {"true", "false"}          # expression literals, any case the host folds

_IDENT_RE = re.compile(r"<<([^>]+)>>#([A-Za-z][A-Za-z0-9_]*)\.([A-Za-z][A-Za-z0-9_]*)"
                       r"|([A-Za-z][A-Za-z0-9_]*)\.([A-Za-z][A-Za-z0-9_]*)"
                       r"|([A-Za-z][A-Za-z0-9_]*)")
_NUMBER_RE = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")


def not_offered_note():
    return "Not offered: " + "; ".join(f"{name} ({why})" for name, why in NOT_OFFERED)


def validate_name(name, existing=()):
    """Problems with a proposed expression name, as refusal reasons (empty = shape is fine).

    ``existing`` is the names already taken (excluding the row being renamed). A name
    that passes here can still be refused by the host for being a unit symbol; that
    refusal comes from the host at apply time, in the host's words.
    """
    name = (name or "").strip()
    if not name:
        return ["an expression needs a name"]
    problems = []
    if not NAME_RE.match(name):
        problems.append(
            f"{name!r} is not a usable expression name: start with a letter, then "
            "letters, digits and underscores (no spaces or dashes)")
    if name.lower() in RESERVED:
        problems.append(f"{name!r} is an expression literal, not a name")
    if name in set(existing):
        problems.append(f"an expression named {name!r} already exists")
    return problems


def clean_formula(formula):
    """A formula as the user types it in the dialog: no leading '=' (NX shows none)."""
    text = (formula or "").strip()
    return text[1:].strip() if text.startswith("=") else text


def sheet_formula(formula):
    """A dialog formula as a spreadsheet cell's contents."""
    return "=" + clean_formula(formula)


def display_formula(contents):
    """A spreadsheet cell's contents as the dialog's Formula column shows it."""
    return clean_formula(contents or "")


def is_plain_number(formula):
    return bool(_NUMBER_RE.match(clean_formula(formula)))


def references(formula, sheet_name="Expressions"):
    """Names in this part's expression sheet that a formula refers to.

    Bare identifiers count (``width * 2``), as does ``Expressions.width``; identifiers
    followed by '(' are functions, ``Object.Property`` is another object's property,
    and ``<<Other part>>#Expressions.name`` is an interpart reference to a different
    part, so none of those are this sheet's names. Unit symbols are bare identifiers
    too ('40 mm'); callers intersect with the sheet's actual names, so a unit only
    matters if an expression shares its spelling -- which the host refuses anyway.
    """
    text = clean_formula(formula)
    out = []
    for m in _IDENT_RE.finditer(text):
        interpart_doc, interpart_sheet, interpart_name, obj, prop, bare = m.groups()
        if interpart_doc is not None:
            continue                    # another part's expression, not this sheet's
        if obj is not None:
            if obj == sheet_name:
                out.append(prop)
            continue
        # bare identifier: a function call is not a reference
        rest = text[m.end():].lstrip()
        if rest.startswith("("):
            continue
        if bare.lower() in RESERVED:
            continue
        out.append(bare)
    return out


def interpart_references(formula):
    """[(document label, sheet, name)] a formula links to in other parts."""
    return [(m.group(1), m.group(2), m.group(3))
            for m in _IDENT_RE.finditer(clean_formula(formula)) if m.group(1) is not None]


def find_cycle(rows, sheet_name="Expressions"):
    """A circular chain among staged rows [(name, formula)], as [a, b, ..., a], or None.

    Only references to names in the staged set can circle; a reference to a name that
    does not exist is the host's error to report, not a cycle.
    """
    names = {name for name, _formula in rows}
    graph = {}
    for name, formula in rows:      # a duplicate name is reported elsewhere; first wins
        graph.setdefault(name, [r for r in references(formula, sheet_name) if r in names])
    state = {}                          # name -> 'open' (on the path) | 'done'
    path = []

    def visit(name):
        state[name] = "open"
        path.append(name)
        for nxt in graph.get(name, []):
            if state.get(nxt) == "open":
                return path[path.index(nxt):] + [nxt]
            if state.get(nxt) is None:
                found = visit(nxt)
                if found:
                    return found
        path.pop()
        state[name] = "done"
        return None

    for name, _formula in rows:
        if state.get(name) is None:
            found = visit(name)
            if found:
                return found
    return None


def validate_rows(rows, sheet_name="Expressions"):
    """Problems with a whole staged expression set [(name, formula)] (empty = apply it).

    Shape only: names, duplicates, empty formulas, circular definitions. Whether a
    formula evaluates (units, unknown names, a linked part that is not saved) is the
    host's verdict, asked in expressions_host.
    """
    problems = []
    seen = set()
    for name, formula in rows:
        name = (name or "").strip()
        problems += validate_name(name, existing=seen)
        seen.add(name)
        if not clean_formula(formula):
            problems.append(f"{name or 'an expression'} needs a formula or value")
    cycle = find_cycle([(n.strip(), f) for n, f in rows if (n or "").strip()], sheet_name)
    if cycle:
        problems.append("circular definition: " + " -> ".join(cycle)
                        + " (an expression cannot depend on itself)")
    return problems


def filter_rows(rows, query):
    """Rows whose name or formula contains the search text (case-insensitive)."""
    q = (query or "").strip().lower()
    if not q:
        return list(rows)
    return [r for r in rows
            if q in (r.get("name", "").lower()) or q in (r.get("formula", "").lower())]


def describe_value(value):
    """(value text, unit/type text) for a host value, duck-typed.

    A FreeCAD Quantity carries .Value and .Unit (whose .Type names the dimension,
    'Length', 'Angle', ...); a bool is a Boolean (suppression flags), a plain number
    is unitless, anything else is shown as the host stringified it. An error string
    from a failed cell ('ERR: ...') is passed through so the dialog shows the failure
    instead of a made-up value.
    """
    if value is None:
        return "", ""
    if isinstance(value, bool):
        return ("True" if value else "False"), "Boolean"
    if isinstance(value, (int, float)):
        return _num_text(value), "Number"
    unit = getattr(value, "Unit", None)
    number = getattr(value, "Value", None)
    if unit is not None and isinstance(number, (int, float)):
        kind = getattr(unit, "Type", "") or ""
        symbol = str(unit).strip()
        # FreeCAD prints a unit as 'Unit: mm (1,0,...) [Length]'; keep the symbol only
        m = re.match(r"Unit:\s*(\S*)", symbol)
        if m:
            symbol = m.group(1)
        if kind in ("", "1") and not symbol:
            return _num_text(number), "Number"
        return f"{_num_text(number)} {symbol}".strip(), (kind or symbol)
    return str(value), "String" if isinstance(value, str) else type(value).__name__


def _num_text(value):
    if isinstance(value, int):
        return str(value)
    text = f"{float(value):.10g}"
    return text


def driven_dimensions(bindings):
    """p-names for driven dimensions.

    ``bindings`` is [(object label, property, expression)] in timeline order, as read
    off the document's ExpressionEngine entries. Each driven dimension gets the next
    p-number (p0, p1, ... as NX numbers them from creation); the number is a display
    label for this listing, not a stored identity (see NOT_OFFERED).
    """
    return [{"p": f"p{i}", "object": label, "property": prop, "expression": expr}
            for i, (label, prop, expr) in enumerate(bindings)]


def expression_reference(expression, sheet_name="Expressions"):
    """The sheet name an ExpressionEngine entry drives from, or None.

    'Expressions.width' and 'Expressions.width * 2' both drive from 'width'; a bare
    alias is not a valid property binding in the host, so only the sheet-qualified
    form counts, plus interpart '<<Part>>#Expressions.width' (returned qualified).
    """
    text = clean_formula(expression)
    for doc, sheet, name in interpart_references(text):
        if sheet == sheet_name:
            return f"<<{doc}>>#{sheet}.{name}"
    for m in _IDENT_RE.finditer(text):
        if m.group(4) == sheet_name:
            return m.group(5)
    return None


def plan_apply(current, staged):
    """Order a staged edit set onto the sheet: (deletes, renames, edits, creates).

    ``current`` and ``staged`` are row dicts with name/formula (current rows also carry
    their cell). A staged row whose 'cell' matches a current row is that expression,
    possibly renamed and/or re-formulated; a staged row without a cell is new; a
    current row no staged row claims is deleted. Deletes go first so a freed name can
    be reused, renames next (the host rewrites every reference to a renamed alias, so
    formulas staged against the new name still land), then formula edits, then creates.
    A rename onto a name another rename is vacating goes through a temporary name.
    """
    by_cell = {r["cell"]: r for r in current if r.get("cell")}
    claimed = set()
    deletes, renames, edits, creates = [], [], [], []
    for row in staged:
        old = by_cell.get(row.get("cell"))
        if old is None:
            creates.append(row)
            continue
        claimed.add(old["cell"])
        if row["name"] != old["name"]:
            renames.append((old, row))
        if clean_formula(row["formula"]) != clean_formula(old["formula"]):
            edits.append((old, row))
    deletes = [r for r in current if r.get("cell") and r["cell"] not in claimed]
    vacating = {old["name"] for old, _row in renames}
    first, second = [], []
    for old, row in renames:
        if row["name"] in vacating:
            temp = _temp_name(current, staged + [{"name": r[1]["name"]} for r in first])
            first.append((old, {"name": temp, "formula": row["formula"],
                                "cell": row.get("cell")}))
            second.append(({"name": temp, "formula": row["formula"], "cell": old["cell"]}, row))
        else:
            first.append((old, row))
    return deletes, first + second, edits, creates


def _temp_name(current, staged):
    taken = {r["name"] for r in current} | {r["name"] for r in staged}
    i = 0
    while f"nxstyle_rename_{i}" in taken:
        i += 1
    return f"nxstyle_rename_{i}"
