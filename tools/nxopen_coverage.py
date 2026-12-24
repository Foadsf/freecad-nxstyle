# SPDX-License-Identifier: LGPL-2.1-or-later
"""How much of NXOpen does NX-Style implement? Counted against type stubs, and against journals (developers only).

    NXOPEN_STUBS=folder NXOPEN_JOURNALS=folder freecadcmd -M NXStyle tools/nxopen_coverage.py

NXOPEN_MISSING=100 lists that many missing names, the most used first; NXOPEN_LIST=20 lists journals. The stubs
folder holds .pyi files of NXOpen, which NX itself or others provide; they are read, never copied, and only numbers
and names come out. Journals are read as text and never run: a simple type inference follows their assignments,
so that part.Features.CreateBlockFeatureBuilder(None).Type counts as BlockFeatureBuilder.Type.
"""

import ast
import collections
import os
import pathlib
import re

ITEMS = {"BodyCollection": "Body", "PartCollection": "Part", "SketchCollection": "Sketch",
         "CurveCollection": "Curve", "ExpressionCollection": "Expression", "PointCollection": "Point"}


class Stubs:
    def __init__(self, root):
        self.classes = {}
        root = pathlib.Path(root)
        for f in root.rglob("*.pyi"):
            parts = list(f.relative_to(root).parts[:-1]) + ([] if f.stem == "__init__" else [f.stem])
            module = ".".join(["NXOpen", *(p for p in parts if p != "NXOpen")])
            for n in ast.parse(f.read_text(encoding="utf-8", errors="replace")).body:
                if isinstance(n, ast.ClassDef):
                    self._walk(n, module, module)

    def _walk(self, node, outer, module):
        c = {"bases": [ast.unparse(b) for b in node.bases], "members": {}, "module": module}
        name = f"{outer}.{node.name}"
        for n in node.body:
            if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                c["members"][n.target.id] = ast.unparse(n.annotation).strip("'\"")
            elif isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
                c["members"].setdefault(n.targets[0].id, "")
            elif isinstance(n, ast.FunctionDef):
                kind = ast.unparse(n.returns).strip("'\"") if n.returns else ""
                prop = any("property" in ast.unparse(d) for d in n.decorator_list)
                c["members"].setdefault(n.name, kind if prop else f"()->{kind}")
            elif isinstance(n, ast.ClassDef):
                self._walk(n, name, module)
                c["members"].setdefault(n.name, "class")
        self.classes[name] = c

    def resolve(self, text, module):
        """The full class name of an annotation, or None."""
        text = re.sub(r"^(list|List)\[(.*)\]$", r"\2", (text or "").strip("'\""))
        if text.startswith("NXOpen.UFSession."):
            text = "NXOpen.UF." + text.rsplit(".", 1)[1]
        for full in (f"{module}.{text}", text, f"NXOpen.{text}"):
            if full in self.classes:
                return full
        return None

    def find(self, cls, member, seen=()):
        """(class that declares it, its annotation) along the bases."""
        c = self.classes.get(cls)
        if c is None or cls in seen:
            return None
        if member in c["members"]:
            return cls, c["members"][member]
        for b in c["bases"]:
            base = self.resolve(b, c["module"])
            hit = base and self.find(base, member, (*seen, cls))
            if hit:
                return hit
        return None


# ---------------------------------------------------------------------------- what journals use
class Reader(ast.NodeVisitor):
    def __init__(self, stubs):
        self.stubs, self.env, self.used, self.unknown = stubs, {}, collections.Counter(), 0

    def type_of(self, node):
        """'class X' for a class itself, 'X' for an instance, 'module X', or None."""
        if isinstance(node, ast.Name):
            return "module NXOpen" if node.id == "NXOpen" else self.env.get(node.id)
        if isinstance(node, ast.Attribute):
            base = self.type_of(node.value)
            if base is None:
                if node.attr[:1].isupper():
                    self.unknown += 1
                return None
            if base.startswith("module "):
                full = f"{base[7:]}.{node.attr}"
                if full in self.stubs.classes:
                    self.used[(base[7:], node.attr)] += 1
                    return "class " + full
                return "module " + full if any(k.startswith(full + ".") for k in self.stubs.classes) else None
            cls = base.removeprefix("class ")
            if node.attr == "Null":
                return cls
            hit = self.stubs.find(cls, node.attr)
            if hit is None:
                self.unknown += 1
                return None
            owner, kind = hit
            self.used[(owner, node.attr)] += 1
            if kind == "class":
                return f"class {owner}.{node.attr}"
            if kind.startswith("()->"):
                return "call " + (self.stubs.resolve(kind[4:], self.stubs.classes[owner]["module"]) or "")
            return self.stubs.resolve(kind, self.stubs.classes[owner]["module"])
        if isinstance(node, ast.Call):
            for a in (*node.args, *(k.value for k in node.keywords)):
                self.type_of(a)
            f = self.type_of(node.func)
            if f and f.startswith("class "):
                return f[6:]
            if f and f.startswith("call "):
                return f[5:] or None
            return None
        if isinstance(node, ast.Subscript):
            return self.type_of(node.value)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self.type_of(child)
        return None

    def visit_Assign(self, node):
        t = self.type_of(node.value)
        for target in node.targets:
            if isinstance(target, ast.Name):
                self.env[target.id] = t
            else:
                self.type_of(target)

    def visit_For(self, node):
        t = self.type_of(node.iter)
        if isinstance(node.target, ast.Name):
            short = (t or "").rsplit(".", 1)[-1]
            self.env[node.target.id] = "NXOpen.Features.Feature" if short == "FeatureCollection" else \
                f"NXOpen.{ITEMS[short]}" if short in ITEMS else t
        for n in (*node.body, *node.orelse):
            self.visit(n)

    def visit_FunctionDef(self, node):
        outer = dict(self.env)
        for a, d in zip(node.args.args[len(node.args.args) - len(node.args.defaults):], node.args.defaults):
            self.env[a.arg] = self.type_of(d)
        for n in node.body:
            self.visit(n)
        self.env = outer | {k: v for k, v in self.env.items() if k not in outer}

    def generic_visit(self, node):
        if isinstance(node, ast.expr):
            self.type_of(node)
        else:
            super().generic_visit(node)


# ---------------------------------------------------------------------------- what is implemented
class Ours:
    def __init__(self):
        from nxstyle.nxopen import exchange, facade, features, uf
        self.names, self.lookup, self.groups = facade.NAMES, facade.lookup, uf._GROUPS
        self.made = {"FeatureCollection": features._BUILDERS, "DexManager": exchange._MAKERS}

    def cls(self, full):
        parts = full.split(".")[1:]
        for cut in range(len(parts), -1, -1):
            space = ".".join(parts[:cut])
            if space in self.names and cut < len(parts):
                name, rest = parts[cut], parts[cut + 1:]
                found = self.names[space].get(name) or (self.groups.get(name) if space == "UF" else None)
                if found is None:
                    try:
                        found = self.lookup(space)(name)
                    except AttributeError:
                        return None
                for r in rest:
                    found = next((vars(c)[r] for c in found.__mro__ if r in vars(c)), None) if \
                        isinstance(found, type) else None
                return found if isinstance(found, type) else None
        return None

    @staticmethod
    def _field(cls, member):
        """Set by __init__, or handed over by name (the structs of a sketch, the values of a measurement)."""
        code = getattr(cls.__init__, "__code__", None)
        return code is not None and member in code.co_names or member in getattr(cls, "_gives", ())

    def has(self, owner, member, stubs):
        if owner == "NXOpen" or owner in ("NXOpen." + n for n in self.names if n):
            return self.cls(f"{owner}.{member}") is not None
        cls = self.cls(owner)
        if cls is None:
            return False
        short = owner.rsplit(".", 1)[-1]
        if member in self.made.get(short, {}) or short == "UFSession" and member in self.groups:
            return True
        if any(member in vars(c) for c in cls.__mro__) or self._field(cls, member):
            return True
        # NX declares some things on a base class that only the classes made from it have here
        return any(member in vars(sub) for sub in _below(cls))


def _below(cls):
    out = list(cls.__subclasses__())
    for c in list(out):
        out += _below(c)
    return out


def main():
    stubs, ours = Stubs(os.environ["NXOPEN_STUBS"]), Ours()
    journals = os.environ.get("NXOPEN_JOURNALS")
    total = done = classes = 0
    skip = {"Null", "__str__", "__repr__", "__iter__", "ValueOf"}
    for name, c in stubs.classes.items():
        if name.endswith(("_Struct", "MemberType")):
            continue
        members = [m for m in c["members"] if m not in skip]
        have = [m for m in members if ours.has(name, m, stubs)]
        total, done, classes = total + len(members), done + len(have), classes + bool(have)
    print(f"API: {done} of {total} members of the stubs ({100 * done / total:.1f} %), in {classes} classes")
    if not journals:
        return
    used, whole, read, bad = collections.defaultdict(set), 0, 0, 0
    gaps = {}
    root = pathlib.Path(journals)
    for f in root.rglob("*.py"):
        text = f.read_text(encoding="utf-8", errors="replace")
        if "NXOpen" not in text:
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            bad += 1
            continue
        r = Reader(stubs)
        r.visit(tree)
        if not r.used:
            continue
        read += 1
        for key in r.used:
            used[key].add(f)
        gaps[f] = [k for k in r.used if k[1] not in skip and not ours.has(*k, stubs)]
        whole += not gaps[f]
    uses = sum(len(v) for v in used.values())
    good = sum(len(v) for k, v in used.items() if k[1] in skip or ours.has(*k, stubs))
    print(f"journals: {read} read, {bad} not Python 3; {whole} use only names that are implemented; "
          f"{100 * good / max(uses, 1):.1f} % of their {uses} uses are")
    missing = sorted(((len(v), k) for k, v in used.items() if k[1] not in skip and not ours.has(*k, stubs)),
                     reverse=True)
    for n, (owner, member) in missing[:int(os.environ.get("NXOPEN_MISSING", 60))]:
        print(f"  {n:3} {owner[7:]}.{member}")
    if os.environ.get("NXOPEN_LIST"):
        for f, g in sorted(gaps.items(), key=lambda x: len(x[1]))[:int(os.environ["NXOPEN_LIST"])]:
            print(f"  {len(g):3} {f.relative_to(root)}: {', '.join(o[7:] + '.' + m for o, m in g[:6])}")


main()