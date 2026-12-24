# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX's expression language (no FreeCAD needed): read a formula, evaluate it, write it as a FreeCAD expression.

NX formulas carry no units of their own: in a Length expression ``L/2 + 10`` the 10 is millimetres. FreeCAD's
expressions do carry units and refuse that sum. to_freecad() therefore writes a plain reference where it can
(``Expressions.L``) and otherwise strips every reference to a number and gives the result its unit back:
``((Expressions.L / 1 mm) / 2 + 10) * 1 mm``. Angles are in degrees on both sides, trigonometry included.
"""

import math
import re

UNIT_OF = {"Length": "mm", "Angle": "deg", "Number": ""}

_TOKEN = re.compile(r"\s*(?:(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)|(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
                    r"|(?P<str>\"[^\"]*\")|(?P<op>>=|<=|==|!=|<>|&&|\|\||[-+*/^%()<>!,\[\]=]))")

LENGTH_UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "inch": 25.4, "ft": 304.8, "um": 1e-3}
ANGLE_UNITS = {"degrees": 1.0, "deg": 1.0, "radians": 180.0 / math.pi, "rad": 180.0 / math.pi}


class FormulaError(ValueError):
    pass


def _fix(x):
    return math.floor(x) if x >= 0 else math.ceil(x)


# name -> (python function, FreeCAD function or None, number of arguments or None for any)
FUNCTIONS = {
    "sin": (lambda a: math.sin(math.radians(a)), "sin", 1),
    "cos": (lambda a: math.cos(math.radians(a)), "cos", 1),
    "tan": (lambda a: math.tan(math.radians(a)), "tan", 1),
    "arcsin": (lambda a: math.degrees(math.asin(a)), "asin", 1),
    "arccos": (lambda a: math.degrees(math.acos(a)), "acos", 1),
    "arctan": (lambda a: math.degrees(math.atan(a)), "atan", 1),
    "arctan2": (lambda a, b: math.degrees(math.atan2(a, b)), "atan2", 2),
    "asin": (lambda a: math.degrees(math.asin(a)), "asin", 1),
    "acos": (lambda a: math.degrees(math.acos(a)), "acos", 1),
    "atan": (lambda a: math.degrees(math.atan(a)), "atan", 1),
    "atan2": (lambda a, b: math.degrees(math.atan2(a, b)), "atan2", 2),
    "sinh": (lambda a: math.sinh(math.radians(a)), None, 1),
    "cosh": (lambda a: math.cosh(math.radians(a)), None, 1),
    "tanh": (lambda a: math.tanh(math.radians(a)), None, 1),
    "sqrt": (math.sqrt, "sqrt", 1),
    "abs": (abs, "abs", 1),
    "exp": (math.exp, "exp", 1),
    "ln": (math.log, "log", 1),
    "log": (math.log, "log", 1),
    "log10": (math.log10, "log10", 1),
    "floor": (math.floor, "floor", 1),
    "ceiling": (math.ceil, "ceil", 1),
    "ceil": (math.ceil, "ceil", 1),
    "round": (lambda a: math.floor(a + 0.5), "round", 1),
    "trnc": (_fix, "trunc", 1),
    "min": (min, "min", None),
    "max": (max, "max", None),
    "mod": (lambda a, b: math.fmod(a, b), "mod", 2),
    "rad": (math.radians, None, 1),
    "deg": (math.degrees, None, 1),
    "hypot": (lambda a, b: math.hypot(a, b), None, 2),
}

# FreeCAD's inverse functions return an angle quantity; its forward ones take plain numbers as degrees
_RETURNS_ANGLE = {"asin", "acos", "atan", "atan2"}


class Node:
    """("num", value) ("name", text) ("str", text) ("neg"|"not", a) (operator, a, b) ("call", name, args)
    ("if", condition, then, otherwise)"""
    __slots__ = ("op", "args")

    def __init__(self, op, *args):
        self.op, self.args = op, args

    def __repr__(self):
        return f"{self.op}{self.args}"


def _tokens(text):
    pos, out = 0, []
    text = text.rstrip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise FormulaError(f"cannot read {text[pos:].strip()!r} in the formula {text!r}")
        out.append((m.lastgroup, m.group(m.lastgroup)))
        pos = m.end()
    return out


_LEVELS = [("||",), ("&&",), ("==", "!=", "<>"), ("<", ">", "<=", ">="), ("+", "-"), ("*", "/", "%")]


class _Parser:
    def __init__(self, text):
        self.text, self.toks, self.i = text, _tokens(text), 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self, want=None):
        kind, value = self.peek()
        if kind is None or (want is not None and value != want):
            raise FormulaError(f"expected {want or 'more'} in the formula {self.text!r}")
        self.i += 1
        return kind, value

    def parse(self):
        if not self.toks:
            raise FormulaError("the formula is empty")
        node = self.level(0)
        if self.i != len(self.toks):
            raise FormulaError(f"unexpected {self.peek()[1]!r} in the formula {self.text!r}")
        return node

    def level(self, n):
        if n == len(_LEVELS):
            return self.unary()
        left = self.level(n + 1)
        while self.peek()[0] == "op" and self.peek()[1] in _LEVELS[n]:
            op = self.take()[1]
            left = Node("!=" if op == "<>" else op, left, self.level(n + 1))
        return left

    def unary(self):
        kind, value = self.peek()
        if kind == "op" and value in "+-!":
            self.take()
            inner = self.unary()
            return inner if value == "+" else Node("neg" if value == "-" else "not", inner)
        return self.power()

    def power(self):
        base = self.atom()
        if self.peek() == ("op", "^"):
            self.take()
            return Node("^", base, self.unary())
        return base

    def unit(self, node):
        """10[mm], or 10 mm: a number with its own unit."""
        kind, value = self.peek()
        if (kind, value) == ("op", "["):
            self.take()
            name = self.take()[1]
            self.take("]")
        elif kind == "name" and node.op == "num" and value.lower() in (*LENGTH_UNITS, *ANGLE_UNITS):
            name = self.take()[1]
        else:
            return node
        factor = LENGTH_UNITS.get(name.lower(), ANGLE_UNITS.get(name.lower()))
        if factor is None:
            raise FormulaError(f"unknown unit {name!r} in the formula {self.text!r}")
        return node if factor == 1.0 else Node("num", node.args[0] * factor) if node.op == "num" \
            else Node("*", node, Node("num", factor))

    def atom(self):
        kind, value = self.take()
        if kind == "num":
            return self.unit(Node("num", float(value)))
        if kind == "str":
            return Node("str", value[1:-1])
        if kind == "op" and value == "(":
            node = self.level(0)
            self.take(")")
            return self.unit(node)
        if kind != "name":
            raise FormulaError(f"unexpected {value!r} in the formula {self.text!r}")
        low = value.lower()
        if low == "if" and self.peek() == ("op", "("):
            self.take("(")
            cond = self.level(0)
            self.take(")")
            then = self.level(0)
            if self.peek()[0] != "name" or self.peek()[1].lower() != "else":
                raise FormulaError(f"if without else in the formula {self.text!r}")
            self.take()
            return Node("if", cond, then, self.level(0))
        if self.peek() == ("op", "("):
            self.take("(")
            args = []
            while self.peek() != ("op", ")"):
                args.append(self.level(0))
                if self.peek() == ("op", ","):
                    self.take()
            self.take(")")
            if low == "pi" and not args:
                return Node("num", math.pi)
            if low not in FUNCTIONS:
                raise FormulaError(f"the function {value}() is not known here")
            count = FUNCTIONS[low][2]
            if (count is not None and len(args) != count) or not args:
                raise FormulaError(f"{value}() takes {count or 'at least 1'} argument(s), got {len(args)}")
            return Node("call", low, tuple(args))
        if low in ("true", "false"):
            return Node("num", 1.0 if low == "true" else 0.0)
        return Node("name", value)


def parse(text):
    return _Parser(str(text)).parse()


def split_assignment(text):
    """'L = 100' -> ('L', '100'); '100' -> (None, '100')."""
    m = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*(.*)$", text, re.S)
    return (m.group(1), m.group(2).strip()) if m else (None, text.strip())


def names(node):
    """The expressions a formula refers to, in order, each once."""
    out = []

    def walk(n):
        if n.op == "name":
            if n.args[0] not in out:
                out.append(n.args[0])
        elif n.op == "call":
            for a in n.args[1]:
                walk(a)
        elif n.op not in ("num", "str"):
            for a in n.args:
                walk(a)
    walk(node)
    return out


def substitute(node, table):
    """The formula with names replaced by formulas (Node values)."""
    if node.op == "name":
        return table.get(node.args[0], node)
    if node.op == "call":
        return Node("call", node.args[0], tuple(substitute(a, table) for a in node.args[1]))
    if node.op in ("num", "str"):
        return node
    return Node(node.op, *(substitute(a, table) for a in node.args))


_BINARY = {
    "+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b, "/": lambda a, b: a / b,
    "%": math.fmod, "^": lambda a, b: a ** b, "<": lambda a, b: float(a < b), ">": lambda a, b: float(a > b),
    "<=": lambda a, b: float(a <= b), ">=": lambda a, b: float(a >= b), "==": lambda a, b: float(a == b),
    "!=": lambda a, b: float(a != b), "&&": lambda a, b: float(bool(a) and bool(b)),
    "||": lambda a, b: float(bool(a) or bool(b)),
}


def evaluate(node, value_of):
    """The number (or string) a formula gives; value_of(name) supplies the other expressions."""
    if node.op in ("num", "str"):
        return node.args[0]
    if node.op == "name":
        return value_of(node.args[0])
    if node.op == "neg":
        return -evaluate(node.args[0], value_of)
    if node.op == "not":
        return float(not evaluate(node.args[0], value_of))
    if node.op == "if":
        return evaluate(node.args[1 if evaluate(node.args[0], value_of) else 2], value_of)
    try:
        if node.op == "call":
            return float(FUNCTIONS[node.args[0]][0](*(evaluate(a, value_of) for a in node.args[1])))
        result = _BINARY[node.op](evaluate(node.args[0], value_of), evaluate(node.args[1], value_of))
    except (ZeroDivisionError, OverflowError, ValueError) as e:
        raise FormulaError(f"the formula has no value: {e}") from None
    if isinstance(result, complex):
        raise FormulaError("the formula has no real value")
    return result


def number(x):
    """A float as formula text: every digit, no exponent FreeCAD would misread."""
    text = repr(float(x))
    if text.endswith(".0"):
        return text[:-2]
    if "e" in text:
        return f"{x:.17f}".rstrip("0").rstrip(".") if abs(x) < 1 else f"{x:.1f}"[:-2]
    return text


def to_freecad(node, kind, ref):
    """The formula as a FreeCAD expression giving a value of this kind (Length, Angle or Number).

    ref(name) -> (reference text, its kind)."""
    unit = UNIT_OF[kind]
    if node.op == "name":
        text, its = ref(node.args[0])
        if its == kind:
            return text
    body = _plain(node, ref)
    return f"({body}) * 1 {unit}" if unit else body


def _plain(node, ref):
    if node.op == "num":
        v = node.args[0]
        return number(v) if v >= 0 else f"({number(v)})"
    if node.op == "str":
        raise FormulaError("a text cannot drive a dimension")
    if node.op == "name":
        text, kind = ref(node.args[0])
        unit = UNIT_OF[kind]
        return f"({text} / 1 {unit})" if unit else text
    if node.op == "neg":
        return f"(-{_plain(node.args[0], ref)})"
    if node.op == "not":
        return f"({_plain(node.args[0], ref)} == 0 ? 1 : 0)"
    if node.op == "if":
        cond, a, b = node.args
        return f"({_condition(cond, ref)} ? {_plain(a, ref)} : {_plain(b, ref)})"
    if node.op == "call":
        name = node.args[0]
        args = [_plain(a, ref) for a in node.args[1]]
        if name == "rad":
            return f"({args[0]} * pi / 180)"
        if name == "deg":
            return f"({args[0]} * 180 / pi)"
        if name == "hypot":
            return f"sqrt(({args[0]})^2 + ({args[1]})^2)"
        host = FUNCTIONS[name][1]
        if host is None:
            raise FormulaError(f"{name}() cannot drive a FreeCAD dimension")
        text = f"{host}({'; '.join(args)})"
        return f"({text} / 1 deg)" if host in _RETURNS_ANGLE else text
    if node.op in ("<", ">", "<=", ">=", "==", "!=", "&&", "||"):
        return f"({_condition(node, ref)} ? 1 : 0)"
    a, b = (_plain(x, ref) for x in node.args)
    if node.op == "%":
        return f"mod({a}; {b})"
    if node.op == "^":
        return f"(({a})^({b}))"
    return f"({a} {node.op} {b})"


def _condition(node, ref):
    if node.op in ("<", ">", "<=", ">=", "==", "!="):
        a, b = (_plain(x, ref) for x in node.args)
        return f"{a} {node.op} {b}"
    if node.op == "&&":
        return f"({_truth(node.args[0], ref)}) * ({_truth(node.args[1], ref)}) != 0"
    if node.op == "||":
        return f"({_truth(node.args[0], ref)}) + ({_truth(node.args[1], ref)}) != 0"
    return f"{_plain(node, ref)} != 0"


def _truth(node, ref):
    return f"{_condition(node, ref)} ? 1 : 0"
