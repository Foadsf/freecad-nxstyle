# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Expressions dialog's host layer: the Spreadsheet named ``Expressions``.

No Gui here, so freecadcmd can exercise it (tests/fc_expressions.py). Storage is the
sheet Ctrl+E has always opened -- name in column A, value/formula in column B, the
value cell aliased with the expression's name -- so ``=Expressions.name`` references
from dimensions, feature properties and sketch constraints keep working, and the
sheet itself remains editable in FreeCAD's spreadsheet view. Aliased cells anywhere
in the sheet are listed, not only column B, so a hand-built sheet is not orphaned.

Semantics are the host's (measured on FreeCAD 1.1.4, tranche 3 probes):
- renaming an alias rewrites every reference to it, in sheet formulas and in
  ExpressionEngine bindings alike;
- a name that is a unit symbol or constant ('N', 'mm', 'pi') is refused by
  setAlias with 'Invalid alias';
- unit mismatches and unknown names surface as failed cells after recompute;
- an interpart formula '<<Other part>>#Expressions.name' works once the linked
  document is saved; before that the host refuses with 'Linked document not saved';
- binding a feature's Suppressed property to an expression drives suppression
  (a numeric flag works directly: 1 suppresses, 0 does not).
Validation therefore trial-applies a staged set in a transaction, recomputes, reads
the host's verdict, and aborts -- the document is left exactly as it was, and the
refusal the user sees is the host's own words where the host has words.
"""

import re

import FreeCAD as App

from . import expressions_core as core

_CELL_RE = re.compile(r"^([A-Z]+)(\d+)$")


def ensure_sheet(doc):
    """This part's expression sheet, created if needed (the old Ctrl+E behaviour).

    If another object already owns the name Expressions, the sheet is ExpressionSheet
    and the user is told; references then read '=ExpressionSheet.name'.
    """
    sheet = doc.getObject("Expressions")
    if sheet is not None and sheet.TypeId != "Spreadsheet::Sheet":
        App.Console.PrintWarning(
            f"NXStyle: '{sheet.Label}' already uses the name Expressions and is not a "
            "spreadsheet; the expression sheet is ExpressionSheet\n")
        sheet = doc.getObject("ExpressionSheet")
        if sheet is not None and sheet.TypeId != "Spreadsheet::Sheet":
            sheet = None
    if sheet is None:
        import Spreadsheet  # noqa: F401  (registers the type)
        name = "Expressions" if doc.getObject("Expressions") is None else "ExpressionSheet"
        doc.openTransaction("Create expression sheet")
        try:
            sheet = doc.addObject("Spreadsheet::Sheet", name)
            sheet.set("A1", "Name")
            sheet.set("B1", "Value")
        except Exception:
            doc.abortTransaction()
            raise
        doc.commitTransaction()
        doc.recompute()
    return sheet


def find_sheet(doc):
    """The expression sheet if the part has one, else None (never creates)."""
    for name in ("Expressions", "ExpressionSheet"):
        sheet = doc.getObject(name)
        if sheet is not None and sheet.TypeId == "Spreadsheet::Sheet":
            return sheet
    return None


def read_rows(sheet):
    """[{name, formula, cell, value, unit}] for every aliased cell, in sheet order."""
    rows = []
    for cell in sheet.getUsedCells():
        try:
            alias = sheet.getAlias(cell)
        except Exception:
            alias = None
        if not alias:
            continue
        try:
            contents = sheet.getContents(cell)
        except Exception:
            contents = ""
        try:
            value = sheet.get(cell)
        except Exception as e:
            value = f"ERR: {e}"
        text, unit = core.describe_value(value)
        rows.append({"name": alias, "formula": core.display_formula(contents),
                     "cell": cell, "value": text, "unit": unit, "raw_value": value})
    rows.sort(key=lambda r: _cell_key(r["cell"]))
    return rows


def _cell_key(cell):
    m = _CELL_RE.match(cell or "")
    return (int(m.group(2)), m.group(1)) if m else (0, cell or "")


def _label_cell(cell):
    """The column-A cell beside a column-B value cell, else None."""
    m = _CELL_RE.match(cell or "")
    return f"A{m.group(2)}" if m and m.group(1) == "B" else None


def _label_text(sheet, cell):
    label = _label_cell(cell)
    if label is None:
        return None
    try:
        return (sheet.getContents(label) or "").lstrip("'")
    except Exception:
        return None


def _free_row(sheet):
    used = set(sheet.getUsedCells())
    row = 2
    while f"A{row}" in used or f"B{row}" in used:
        row += 1
    return row


def _apply_plan(sheet, current, staged):
    """Write a staged set onto the sheet (inside the caller's transaction)."""
    deletes, renames, edits, creates = core.plan_apply(current, staged)
    for row in deletes:
        if _label_text(sheet, row["cell"]) == row["name"]:
            sheet.clear(_label_cell(row["cell"]))
        sheet.clear(row["cell"])
    for old, row in renames:
        _set_alias(sheet, old["cell"], row["name"])
        if _label_text(sheet, old["cell"]) == old["name"]:
            sheet.set(_label_cell(old["cell"]), f"'{row['name']}")
    for old, row in edits:
        sheet.set(old["cell"], core.sheet_formula(row["formula"]))
    for row in creates:
        n = _free_row(sheet)
        sheet.set(f"A{n}", f"'{row['name']}")
        sheet.set(f"B{n}", core.sheet_formula(row["formula"]))
        _set_alias(sheet, f"B{n}", row["name"])


def _set_alias(sheet, cell, name):
    try:
        sheet.setAlias(cell, name)
    except Exception as e:
        if "Invalid alias" in str(e):
            raise ValueError(
                f"{name}: {e} (a name that is a unit symbol or constant, like 'N' "
                "or 'mm', cannot be an expression name)") from e
        raise


def _staged_errors(sheet, staged):
    """[(name, host error text)] for staged expressions the host failed to evaluate."""
    errors = []
    for row in staged:
        cell = None
        try:
            cell = sheet.getCellFromAlias(row["name"])
        except Exception:
            cell = None
        if not cell:
            errors.append((row["name"], "the host did not keep this name "
                                        "(a unit symbol or constant cannot be an expression name)"))
            continue
        try:
            value = sheet.get(cell)
        except Exception as e:
            errors.append((row["name"], str(e)))
            continue
        if isinstance(value, str) and value.startswith("ERR"):
            errors.append((row["name"], value[4:].lstrip(": ")))
    return errors


def _failed_objects(doc, sheet):
    """{name: (label, host status)} of objects the host has marked as failed.

    The sheet is left out: its cells are reported one by one by _staged_errors.
    """
    failed = {}
    for obj in doc.Objects:
        if obj.Name == sheet.Name:
            continue
        state = getattr(obj, "State", []) or []
        if "Invalid" in state or "Error" in state:
            try:
                why = obj.getStatusString()
            except Exception:
                why = ""
            failed[obj.Name] = (obj.Label, why or "the feature failed to update")
    return failed


def _new_failures(doc, sheet, before):
    """[(label, host status)] for objects that failed only since ``before``."""
    return [row for name, row in _failed_objects(doc, sheet).items() if name not in before]


def _interpart_problems(doc, staged):
    problems = []
    by_label = {}
    for name in App.listDocuments():
        other = App.getDocument(name)
        by_label.setdefault(other.Label, other)
    for row in staged:
        for label, _sheet, _name in core.interpart_references(row["formula"]):
            other = by_label.get(label)
            if other is None:
                problems.append(f"{row['name']}: linked part {label!r} is not open")
            elif other is not doc and not getattr(other, "FileName", ""):
                problems.append(
                    f"{row['name']}: linked part {label!r} must be saved first "
                    "(the host refuses interpart links to an unsaved document)")
    return problems


def trial(doc, sheet, staged):
    """(problems, {name: (value, unit)}) for a staged set; the document is untouched.

    Shape problems (names, duplicates, cycles) come from expressions_core. Anything
    semantic is decided by trial-applying in a transaction and aborting it, so the
    reason shown is the host's. When another transaction is already open the trial
    cannot run; Apply then becomes the check, and no problems are claimed here.
    """
    problems = core.validate_rows([(r["name"], r["formula"]) for r in staged], sheet.Name)
    problems += _interpart_problems(doc, staged)
    if problems or App.getActiveTransaction() is not None:
        return problems, {}
    current = read_rows(sheet)
    failed = _failed_objects(doc, sheet)
    doc.openTransaction("Expressions (check)")
    try:
        _apply_plan(sheet, current, staged)
        doc.recompute()
        errors = _staged_errors(sheet, staged) + _new_failures(doc, sheet, failed)
        values = {r["name"]: (r["value"], r["unit"]) for r in read_rows(sheet)}
    except Exception as e:
        errors, values = [("", str(e))], {}
    finally:
        doc.abortTransaction()
        doc.recompute()
    return [f"{name}: {why}" if name else why for name, why in errors], values


def validate_staged(doc, sheet, staged):
    """Refusal reasons for a staged set, host verdict included; document untouched."""
    return trial(doc, sheet, staged)[0]


def preview_values(doc, sheet, staged):
    """{name: (value text, unit text)} for a staged set, by trial-applying and aborting."""
    return trial(doc, sheet, staged)[1]


def apply_rows(doc, sheet, staged, transaction="Expressions", also=None, instead=None):
    """Commit a staged set as one undo step. Returns (ok, problems).

    also: called after the values are written, for what changes with them in the same
    step. instead: called when everything is in place, after which all of it is undone:
    for writing out a variant without turning the part into it.

    On any host refusal the transaction is aborted and the document is as it was;
    problems carries the host's words.
    """
    problems = core.validate_rows([(r["name"], r["formula"]) for r in staged], sheet.Name)
    problems += _interpart_problems(doc, staged)
    if problems:
        return False, problems
    current = read_rows(sheet)
    failed = _failed_objects(doc, sheet)
    doc.openTransaction(transaction)
    try:
        _apply_plan(sheet, current, staged)
        if also is not None:
            also()
        doc.recompute()
        errors = _staged_errors(sheet, staged) + _new_failures(doc, sheet, failed)
        if instead is not None and not errors:
            instead()
    except Exception as e:
        doc.abortTransaction()
        doc.recompute()
        return False, [str(e)]
    if errors:
        doc.abortTransaction()
        doc.recompute()
        return False, [f"{name}: {why}" for name, why in errors]
    if instead is not None:
        doc.abortTransaction()
        doc.recompute()
        return True, []
    doc.commitTransaction()
    doc.recompute()
    return True, []


def driven_bindings(doc, sheet):
    """[(object label, property, expression)] driven from this sheet, timeline order.

    Bodies first, their Group in order (sketches included, so a driven sketch
    constraint appears where it sits in the history), then the remaining objects.
    """
    ordered, seen = [], set()
    for obj in doc.Objects:
        if obj.isDerivedFrom("PartDesign::Body"):
            for child in getattr(obj, "Group", []) or []:
                if child.Name not in seen:
                    seen.add(child.Name)
                    ordered.append(child)
    for obj in doc.Objects:
        if obj.Name not in seen:
            seen.add(obj.Name)
            ordered.append(obj)
    out = []
    for obj in ordered:
        for prop, expr in getattr(obj, "ExpressionEngine", []) or []:
            if core.expression_reference(expr, sheet.Name) is not None:
                out.append((obj.Label, prop.lstrip("."), expr))
    return out


def suppressible_features(doc):
    """[(object, current binding or None)] for features with a Suppressed property."""
    out = []
    for obj in doc.Objects:
        if "Suppressed" not in (getattr(obj, "PropertiesList", []) or []):
            continue
        binding = None
        for prop, expr in getattr(obj, "ExpressionEngine", []) or []:
            if prop == "Suppressed":
                binding = expr
        out.append((obj, binding))
    return out


def set_suppression_expression(doc, feature, expression):
    """Drive a feature's Suppressed state from an expression (None unbinds).

    One undo step; on a host refusal nothing changes and the reason is returned.
    Unbinding keeps the feature's current suppressed state.
    """
    doc.openTransaction("Suppression by expression" if expression else "Unbind suppression")
    try:
        feature.setExpression("Suppressed", expression)
        doc.recompute()
        state = getattr(feature, "State", []) or []
        if "Invalid" in state or "Error" in state:
            raise RuntimeError(feature.getStatusString() or "the feature failed to update")
    except Exception as e:
        doc.abortTransaction()
        doc.recompute()
        return False, [str(e)]
    doc.commitTransaction()
    doc.recompute()
    return True, []


def other_part_expressions(doc):
    """[(document label, sheet name, [names], saved)] for interpart linking."""
    out = []
    for name in App.listDocuments():
        other = App.getDocument(name)
        if other is doc:
            continue
        sheet = find_sheet(other)
        if sheet is None:
            continue
        out.append((other.Label, sheet.Name,
                    [r["name"] for r in read_rows(sheet)],
                    bool(getattr(other, "FileName", ""))))
    return out
