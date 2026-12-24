# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen's expressions and units.

A named expression is a row of the spreadsheet "Expressions", the one Ctrl+E opens: name in column A, value in
column B, the cell aliased with the name (T, W, A and others are units to FreeCAD, so their alias is T_, W_, A_).
A feature's own expressions (p6, p7, ...) stay with the feature and drive its dimensions; one that refers to a
named expression becomes a live FreeCAD expression, so editing the sheet by hand moves the model too.
"""

import re

import FreeCAD as App

from . import formula, host
from .core import (ERR_EXPRESSION_IN_USE, ERR_NOT_FOUND, NXEnum, NXException, TaggedObjectCollection, notes)
from .objects import NXObject

SHEET = "Expressions"
_SYSTEM = re.compile(r"^p(\d+)$")

# name -> (abbreviation, measure, how many base units one is); the base is mm, deg, kg, N and their products
_UNITS = {
    "MilliMeter": ("mm", "Length", 1.0), "CentiMeter": ("cm", "Length", 10.0), "Meter": ("m", "Length", 1000.0),
    "Inch": ("in", "Length", 25.4), "Feet": ("ft", "Length", 304.8), "MicroMeter": ("um", "Length", 1e-3),
    "Degrees": ("Degrees", "Angle", 1.0), "Radian": ("Radians", "Angle", 57.29577951308232),
    "SquareMilliMeter": ("mm^2", "Area", 1.0), "SquareCentiMeter": ("cm^2", "Area", 100.0),
    "SquareMeter": ("m^2", "Area", 1e6), "SquareInch": ("in^2", "Area", 645.16),
    "CubicMilliMeter": ("mm^3", "Volume", 1.0), "CubicCentiMeter": ("cm^3", "Volume", 1000.0),
    "CubicMeter": ("m^3", "Volume", 1e9), "CubicInch": ("in^3", "Volume", 16387.064),
    "Kilogram": ("kg", "Mass", 1.0), "Gram": ("g", "Mass", 1e-3), "PoundMass": ("lbm", "Mass", 0.45359237),
    "Newton": ("N", "Force", 1.0), "KiloNewton": ("kN", "Force", 1000.0), "PoundForce": ("lbf", "Force",
                                                                                         4.4482216152605),
}
_BASE = {"Length": "MilliMeter", "Angle": "Degrees", "Area": "SquareMilliMeter", "Volume": "CubicMilliMeter",
         "Mass": "Kilogram", "Force": "Newton"}


class Unit(NXObject):
    def __init__(self, part, name):
        self._part, self._unit = part, name
        self._abbreviation, self._measure, self._factor = _UNITS[name]

    Name = property(lambda self: self._unit)
    JournalIdentifier = property(lambda self: self._unit)
    TypeName = property(lambda self: self._unit)
    Symbol = property(lambda self: self._abbreviation)
    Abbreviation = property(lambda self: self._abbreviation)
    Measure = property(lambda self: self._measure)
    IsBaseUnit = property(lambda self: _BASE.get(self._measure) == self._unit)


class UnitCollection(TaggedObjectCollection):
    def __init__(self, part):
        super().__init__(part)
        self._units = {}

    def FindObject(self, name):
        if name not in _UNITS:
            raise NXException(f"No object found with this name: {name}", ERR_NOT_FOUND)
        if name not in self._units:
            self._units[name] = Unit(self._owner, name)
        return self._units[name]

    def _items(self):
        return [self.FindObject(n) for n in _UNITS]

    def GetBase(self, measure):
        if measure not in _BASE:
            raise NXException(f"unknown measure: {measure}")
        return self.FindObject(_BASE[measure])

    def GetMeasures(self):
        return list(_BASE)

    def GetMeasureTypes(self, measure):
        return [self.FindObject(n) for n, (_a, m, _f) in _UNITS.items() if m == measure]

    def Convert(self, source, target, value):
        if source._measure != target._measure:
            raise NXException("the units measure different things")
        return float(value) * source._factor / target._factor


class Expression(NXObject):
    """RightHandSide is the formula, Value what it gives now (mm, degrees)."""

    class UnitsOption(NXEnum):
        Base = 0
        Expression = 1

    def __init__(self, collection, name, text, kind, home=None, type_="Number", label=""):
        self._part, self._all = collection._owner, collection
        self._key, self._text, self._kind = name, text, kind
        self._home, self._type, self._label = home, type_, label   # home: None, "sheet", or a feature's object name

    # -- identity
    @property
    def Name(self):
        if self._key is None:
            self._key = self._all._next_name()
            self._all._memory[self._key] = self
        return self._key

    def SetName(self, text):
        self._all.Rename(self, text)

    JournalIdentifier = property(lambda self: self.Name)

    @property
    def Description(self):
        return self._label

    def EditComment(self, text):
        self._label = str(text)

    # -- the formula
    @property
    def RightHandSide(self):
        return self._all._formula_of(self)

    @RightHandSide.setter
    def RightHandSide(self, text):
        self._all._set(self, text)

    def SetFormula(self, text):
        self._all._set(self, text)

    def GetFormula(self):
        return self.RightHandSide

    @property
    def Equation(self):
        return f"{self.Name}={self.RightHandSide}"

    @property
    def Value(self):
        value = self._all._evaluate(self)
        return value if isinstance(value, str) else float(value)

    @Value.setter
    def Value(self, value):
        self._all._set(self, formula.number(float(value)))

    @property
    def IntegerValue(self):
        return int(round(self.Value))

    @IntegerValue.setter
    def IntegerValue(self, value):
        self._all._set(self, str(int(value)))

    NumberValue = Value

    @property
    def StringValue(self):
        value = self._all._evaluate(self)
        if not isinstance(value, str):
            raise NXException("the expression is not a String")
        return value

    @StringValue.setter
    def StringValue(self, text):
        self._all._set(self, f'"{text}"')

    @property
    def BooleanValue(self):
        return bool(self._all._evaluate(self))

    @BooleanValue.setter
    def BooleanValue(self, value):
        self._all._set(self, "true" if value else "false")

    def GetValueUsingUnits(self, option):
        return self.Value

    @property
    def Units(self):
        return None if self._kind == "Number" else self._part.UnitCollection.GetBase(self._kind)

    @property
    def Type(self):
        return self._type

    IsGeometricExpression = property(lambda self: False)
    IsMeasurementExpression = property(lambda self: False)
    IsInterpartExpression = property(lambda self: False)
    IsNoEdit = property(lambda self: False)

    # -- who uses it
    def GetOwningFeature(self):
        return self._part.Features._of_object(self._home) if self._home not in (None, "sheet") else None

    def GetUsingFeatures(self):
        return [f for f in self._part.Features if self.Name in self._all._names_used_by(f._host())]

    def GetReferencingExpressions(self):
        return [e for e in self._all if e is not self and self.Name in _names(e.RightHandSide)]

    def __repr__(self):
        return f"<Expression {self.Name}={self.RightHandSide}>"


def _names(text):
    try:
        return formula.names(formula.parse(text))
    except formula.FormulaError:
        return []


class ExpressionCollection(TaggedObjectCollection):
    def __init__(self, part):
        super().__init__(part)
        self._memory = {}               # system expressions no feature owns: they live as long as the session
        self._wrappers = {}
        part._steps.on_change.append(self._wrappers.clear)

    # -- the sheet
    def _sheet(self, create=False):
        doc = self._owner._doc
        for name in (SHEET, "ExpressionSheet"):
            o = doc.getObject(name)
            if o is not None and o.TypeId == "Spreadsheet::Sheet":
                return o
        if not create:
            return None
        import Spreadsheet  # noqa: F401  (registers the type)
        sheet = doc.addObject("Spreadsheet::Sheet", SHEET if doc.getObject(SHEET) is None else "ExpressionSheet")
        sheet.set("A1", "Name")
        sheet.set("B1", "Value")
        return sheet

    def _rows(self):
        """{NX name: {alias, row, kind, type, formula}} of the sheet as it is now, hand edits included."""
        sheet = self._sheet()
        if sheet is None:
            return {}
        known = host.kept_json(sheet, "NXExpressions", {})
        by_alias = {v["alias"]: (k, v) for k, v in known.items()}
        out = {}
        for cell in sheet.getUsedCells():
            alias = sheet.getAlias(cell)
            if not alias:
                continue
            contents = sheet.getContents(cell)
            name, its = by_alias.get(alias, (alias, None))
            row = {"alias": alias, "cell": cell}
            if its is not None and its["contents"] == contents:
                row.update(kind=its["kind"], type=its["type"], formula=its["formula"])
            else:                                               # written or edited by hand
                row.update(self._read_cell(sheet, alias, contents))
            out[name] = row
        return out

    @staticmethod
    def _read_cell(sheet, alias, contents):
        try:
            value = getattr(sheet, alias)
        except AttributeError:                                  # set, but not computed yet
            value = None
        if isinstance(value, str):
            return {"kind": "Number", "type": "String", "formula": f'"{value}"'}
        unit = getattr(getattr(value, "Unit", None), "Type", "")
        kind = {"Length": "Length", "Angle": "Angle"}.get(unit, "Number")
        text = contents.lstrip("=").strip()
        m = re.match(r"^([-+0-9.eE]+)\s*(mm|deg|\u00b0)?$", text)
        if m:
            text = m.group(1)
        else:
            try:                                                # a formula NX can read too, or only its value
                formula.parse(text)
            except formula.FormulaError:
                text = formula.number(getattr(value, "Value", value or 0.0))
        return {"kind": kind, "type": "Number", "formula": text}

    def _write(self, name, text, kind, type_):
        """Put a named expression in the sheet."""
        self._owner._steps.edit("Expression")
        sheet = self._sheet(create=True)
        known = host.kept_json(sheet, "NXExpressions", {})
        rows = self._rows()
        if name in rows:
            cell, alias = rows[name]["cell"], rows[name]["alias"]
        else:
            used = set(sheet.getUsedCells())
            row = 2
            while f"A{row}" in used or f"B{row}" in used:
                row += 1
            cell, alias = f"B{row}", None
            sheet.set(f"A{row}", name)
        if type_ == "String":
            contents = "'" + formula.evaluate(formula.parse(text), self._value_of)
        else:
            node = formula.parse(text)
            if formula.names(node):
                contents = "=" + formula.to_freecad(node, kind, self._ref)
            else:
                unit = formula.UNIT_OF[kind]
                contents = f"={formula.number(formula.evaluate(node, None))}" + (f" {unit}" if unit else "")
        sheet.set(cell, contents)
        if alias is None:
            for alias in (name, name + "_", "nx_" + name):
                try:
                    sheet.setAlias(cell, alias)
                    break
                except ValueError:
                    continue
            else:
                sheet.clear(cell)
                sheet.clear("A" + cell[1:])
                raise NXException(f"Invalid expression name: {name}")
        known[name] = {"alias": alias, "kind": kind, "type": type_, "formula": text,
                       "contents": sheet.getContents(cell)}
        host.keep_json(sheet, "NXExpressions", known)
        sheet.recompute()

    # -- expressions that belong to features
    def _owned(self):
        """{name: (object name, record)} of the features' own expressions."""
        out = {}
        for o in self._owner._doc.Objects:
            for name, record in host.kept_json(o, "NXParameters", {}).get("expressions", {}).items():
                out[name] = (o.Name, record)
        return out

    def _next_name(self):
        taken = [int(m.group(1)) for m in map(_SYSTEM.match, (*self._memory, *self._rows(), *self._owned())) if m]
        return f"p{max(taken, default=-1) + 1}"

    # -- values
    def _find(self, name):
        """The Expression of this name, or None."""
        if name in self._memory:
            return self._memory[name]
        rows = self._rows()
        if name in rows:
            r = rows[name]
            return self._wrap(name, "sheet", r["formula"], r["kind"], r["type"])
        owned = self._owned()
        if name in owned:
            home, r = owned[name]
            return self._wrap(name, home, r["rhs"], r["kind"], "Number", r.get("label", ""))
        return None

    def _wrap(self, name, home, text, kind, type_, label=""):
        e = self._wrappers.get(name)
        if e is None or e._home != home:
            e = self._wrappers[name] = Expression(self, name, text, kind, home, type_, label)
        e._text, e._kind, e._type = text, kind, type_
        return e

    def _need(self, name):
        e = self._find(name)
        if e is None:
            raise NXException(f"The expression {name} does not exist")
        return e

    def _value_of(self, name):
        return self._evaluate(self._need(name))

    def _evaluate(self, expression):
        text = self._formula_of(expression)
        try:
            return formula.evaluate(formula.parse(text), self._value_of)
        except formula.FormulaError as e:
            raise NXException(f"{expression._key or 'expression'}: {e}") from None
        except RecursionError:
            raise NXException(f"{expression._key} refers to itself") from None

    def _formula_of(self, expression):
        if expression._home == "sheet":
            rows = self._rows()
            if expression._key not in rows:
                raise NXException("the expression is no longer alive")
            expression._text = rows[expression._key]["formula"]
        elif expression._home is not None:
            record = self._record(expression)
            expression._text = record["rhs"]
        return expression._text

    def _record(self, expression):
        o = self._owner._doc.getObject(expression._home)
        table = host.kept_json(o, "NXParameters", {}) if o is not None else {}
        try:
            return table["expressions"][expression._key]
        except KeyError:
            raise NXException("the expression is no longer alive") from None

    def _ref(self, name):
        """(text, kind) of an expression inside a FreeCAD expression."""
        e = self._need(name)
        if e._type == "String":
            raise formula.FormulaError(f"{name} is a text")
        if e._home is None:                                 # a named use makes a system expression a real one
            self._memory.pop(e._key, None)
            self._write(e._key, e._text, e._kind, e._type)
            e._home = "sheet"
        if e._home == "sheet":
            sheet = self._sheet()
            return f"{sheet.Name}.{self._rows()[name]['alias']}", e._kind
        return f"({formula.to_freecad(formula.parse(self._formula_of(e)), e._kind, self._ref)})", e._kind

    def _check(self, text, name=None):
        try:
            node = formula.parse(text)
        except formula.FormulaError as e:
            raise NXException(f"Syntax error in the expression: {e}") from None
        todo, seen = formula.names(node), set()
        while todo:
            n = todo.pop()
            if n == name:
                raise NXException(f"{name} would refer to itself")
            if n not in seen:
                seen.add(n)
                todo.extend(_names(self._need(n)._text))
        return node

    def _loose(self, text, kind, label=""):
        """An expression of a builder: nothing owns it until the feature is made."""
        return Expression(self, None, str(text), kind, label=label)

    def _set(self, expression, text):
        text = str(text).strip()
        own = expression._key
        name, right = formula.split_assignment(text)
        text = right if name is not None and name == own else text
        self._check(text, own)
        if expression._home is None:
            expression._text = text
            return
        if expression._home == "sheet":
            self._write(own, text, expression._kind, expression._type)
        else:
            self._owner._steps.edit("Expression")
            o = self._owner._doc.getObject(expression._home)
            table = host.kept_json(o, "NXParameters", {})
            self._record(expression)
            table["expressions"][own]["rhs"] = text
            host.keep_json(o, "NXParameters", table)
            self._drive_users(own)
        expression._text = text

    # -- driving dimensions
    def _drive(self, obj, prop, kind, template, table):
        """Give a property the value of a template ('d / 2') whose names are filled in from table ({'d': 'HD'})."""
        node = formula.substitute(formula.parse(template), {k: formula.parse(v) for k, v in table.items()})
        if kind.startswith("Turn "):                        # a placement: that angle about a line (direction, point)
            n = kind[5:].split(",")
            angle = formula.to_freecad(node, "Angle", self._ref)
            obj.setExpression(prop, f"placement(vector(0; 0; 0); rotation(vector({n[0]}; {n[1]}; {n[2]}); {angle}); "
                                    f"vector({n[3]}; {n[4]}; {n[5]}))")
            return
        try:
            if formula.names(node):
                text, value = formula.to_freecad(node, kind, self._ref), None
            else:
                text, value = None, formula.evaluate(node, None)
        except formula.FormulaError as e:
            raise NXException(f"{obj.Label}: {e}") from None
        path = prop
        if prop.startswith("Constraints."):
            obj.setExpression(path, text)
            if value is not None:
                unit = formula.UNIT_OF[kind]
                obj.setDatum(prop.split(".", 1)[1], App.Units.Quantity(f"{formula.number(value)} {unit}"))
            return
        obj.setExpression(path, text)
        if value is not None:
            setattr(obj, prop, int(round(value)) if isinstance(getattr(obj, prop), int) else value)

    def _drive_all(self, obj):
        table = host.kept_json(obj, "NXParameters", {})
        rhs = {k: v["rhs"] for k, v in table.get("expressions", {}).items()}
        for name, prop, kind, template, keys in table.get("bindings", ()):
            target = self._owner._doc.getObject(name)
            if target is not None:
                self._drive(target, prop, kind, template, {ph: rhs[k] for ph, k in keys.items()})

    def _names_used_by(self, obj):
        if obj is None:
            return set()
        table = host.kept_json(obj, "NXParameters", {})
        used = {n for r in table.get("expressions", {}).values() for n in _names(r["rhs"])}
        for _path, text in obj.ExpressionEngine:
            sheet = self._sheet()
            if sheet is not None:
                aliases = {r["alias"]: n for n, r in self._rows().items()}
                used |= {aliases[a] for a in re.findall(re.escape(sheet.Name) + r"\.(\w+)", text) if a in aliases}
        return used

    def _drive_users(self, name):
        """A feature's own expression changed: write it anew wherever it is used, directly or through others."""
        changed, todo = {name}, [name]
        while todo:
            n = todo.pop()
            for other, (_home, record) in self._owned().items():
                if other not in changed and n in _names(record["rhs"]):
                    changed.add(other)
                    todo.append(other)
            for other, row in self._rows().items():
                if other not in changed and n in _names(row["formula"]):
                    changed.add(other)
                    todo.append(other)
                    self._write(other, row["formula"], row["kind"], row["type"])
        for o in self._owner._doc.Objects:
            table = host.kept_json(o, "NXParameters", {})
            if changed & set(table.get("expressions", {})) or \
                    any(changed & set(_names(r["rhs"])) for r in table.get("expressions", {}).values()):
                self._drive_all(o)

    # -- NXOpen
    def _items(self):
        names = list(self._rows()) + list(self._owned()) + list(self._memory)
        return [self._find(n) for n in dict.fromkeys(names)]

    def FindObject(self, name):
        e = self._find(str(name))
        if e is None:
            raise NXException(f"No object found with this name: {name}", ERR_NOT_FOUND)
        return e

    def _create(self, text, kind, type_="Number", system=False):
        name, right = formula.split_assignment(str(text))
        self._check(right, name)
        if name is None:
            if not system:
                raise NXException(f"the expression needs a name: name = {text}")
            return Expression(self, None, right, kind, type_=type_)
        if self._find(name) is not None:
            raise NXException(f"The expression {name} already exists")
        self._write(name, right, kind, type_)
        return self._find(name)

    @staticmethod
    def _kind_of(unit):
        if unit is None:
            return "Number"
        if unit._measure not in ("Length", "Angle"):
            notes.add(f"expressions in {unit.Name} are kept as plain numbers")
            return "Number"
        if unit._factor != 1.0:
            raise NXException(f"expressions in {unit.Name} are not supported here: use MilliMeter or Degrees, or "
                              "write the unit in the formula, 2[in]")
        return unit._measure

    def CreateExpression(self, type_, text):
        kinds = {"Number": ("Number", "Number"), "Integer": ("Number", "Integer"), "Boolean": ("Number", "Boolean"),
                 "String": ("Number", "String")}
        if type_ not in kinds:
            raise NXException(f"expressions of type {type_} are not supported here")
        return self._create(text, *kinds[type_])

    def CreateNumberExpression(self, text, unit):
        return self._create(text, self._kind_of(unit))

    def CreateWithUnits(self, text, unit):
        return self._create(text, self._kind_of(unit))

    def Create(self, text):
        return self._create(text, "Length")

    def CreateSystemExpression(self, *args):
        type_, text = args if len(args) == 2 else ("Number", args[0])
        return self._create(text, "Length" if len(args) == 1 else "Number", type_, system=True)

    def CreateSystemNumberExpression(self, text, unit):
        return self._create(text, self._kind_of(unit), system=True)

    def CreateSystemExpressionWithUnits(self, text, unit):
        return self._create(text, self._kind_of(unit), system=True)

    def Edit(self, expression, text):
        self._set(expression, text)

    def EditWithUnits(self, expression, unit, text):
        kind = self._kind_of(unit)
        if kind != expression._kind and expression._home is not None:
            raise NXException("the dimensionality of an expression in use cannot change")
        expression._kind = kind
        self._set(expression, text)

    EditExpression = Edit

    def Rename(self, expression, new):
        old = expression.Name
        if self._find(new) is not None:
            raise NXException(f"The expression {new} already exists")
        if expression._home is None:
            self._memory.pop(old, None)
            self._memory[new] = expression
            expression._key = new
            return
        if expression._home != "sheet":
            raise NXException("a feature's own expression keeps its name here: make a named one and refer to it")
        self._owner._steps.edit("Rename")
        word = re.compile(rf"\b{re.escape(old)}\b")
        sheet = self._sheet()
        known = host.kept_json(sheet, "NXExpressions", {})
        rows = self._rows()
        cell = rows[old]["cell"]
        for alias in (new, new + "_", "nx_" + new):
            try:
                sheet.setAlias(cell, alias)
                break
            except ValueError:
                continue
        else:
            raise NXException(f"Invalid expression name: {new}")
        sheet.set("A" + cell[1:], new)
        table = {}
        for name, row in rows.items():
            name = new if name == old else name
            row_cell = row["cell"]
            table[name] = {"alias": sheet.getAlias(row_cell), "kind": row["kind"], "type": row["type"],
                           "formula": word.sub(new, row["formula"]), "contents": sheet.getContents(row_cell)}
        known.clear()
        host.keep_json(sheet, "NXExpressions", table)
        for o in self._owner._doc.Objects:
            t = host.kept_json(o, "NXParameters", {})
            if t:
                for r in t.get("expressions", {}).values():
                    r["rhs"] = word.sub(new, r["rhs"])
                host.keep_json(o, "NXParameters", t)
        self._wrappers.clear()
        self._wrappers[new] = expression
        expression._key = new

    def Delete(self, expression):
        if expression._home is None:
            self._memory.pop(expression._key, None)
            return
        name = expression.Name
        used = expression._home != "sheet" or any(
            name in _names(e.RightHandSide) for e in self if e.Name != name) or any(
            name in self._names_used_by(o) for o in self._owner._doc.Objects)
        if used:
            raise NXException(f"The expression {name} is in use and cannot be deleted", ERR_EXPRESSION_IN_USE)
        self._owner._steps.edit("Delete Expression")
        sheet = self._sheet()
        cell = self._rows()[name]["cell"]
        sheet.setAlias(cell, "")
        sheet.clear(cell)
        sheet.clear("A" + cell[1:])
        known = host.kept_json(sheet, "NXExpressions", {})
        known.pop(name, None)
        host.keep_json(sheet, "NXExpressions", known)
        self._wrappers.pop(name, None)
