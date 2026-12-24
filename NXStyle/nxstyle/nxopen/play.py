# SPDX-License-Identifier: LGPL-2.1-or-later
"""Play a journal: run a Python file written for NX, and say plainly how it ended."""

import os
import re
import sys
import tokenize
import traceback

import FreeCAD as App

from .core import notes


class Result:
    def __init__(self, path):
        self.path, self.ok, self.error, self.line = path, True, "", 0
        self.output, self.notes = [], []

    def text(self):
        """What to tell the user, one line each."""
        name = os.path.basename(self.path)
        out = [f"{name}: done." if self.ok else
               f"{name}: stopped" + (f" at line {self.line}" if self.line else "") + f". {self.error}"]
        return out + [f"  note: {n}" for n in self.notes]


_NOT_PYTHON = {".vb": "Visual Basic", ".cs": "C#", ".java": "Java", ".cpp": "C++", ".grs": "GRIP", ".dll": "a library"}


def play(path, args=()):
    """Run the journal as NX does: __name__ is '__main__' and sys.argv holds the path and the arguments."""
    from .session import Session
    path = os.path.abspath(path)
    result = Result(path)
    session = Session.GetSession()
    ext = os.path.splitext(path)[1].lower()
    if ext in _NOT_PYTHON:
        result.ok, result.error = False, f"This journal is {_NOT_PYTHON[ext]}; NX-Style plays Python journals. In NX, " \
            "File > Preferences > User Interface > Journal sets the language to record in."
        return result
    try:
        with tokenize.open(path) as f:
            code = compile(f.read(), path, "exec", dont_inherit=True)
    except (OSError, SyntaxError, UnicodeDecodeError) as err:
        result.ok, result.error, result.line = False, f"{type(err).__name__}: {err}", getattr(err, "lineno", 0) or 0
        if isinstance(err, SyntaxError) and re.search(r"^\s*print\s+[^(\s]", _raw(path), re.M):
            result.error += " (this looks like Python 2, which NX used before NX 11)"
        return result
    folder = os.path.dirname(path)
    was_argv, was_path, was_journal, was_modules = sys.argv, list(sys.path), session._journal, set(sys.modules)
    # sys.modules keeps FreeCAD's own __main__: FreeCAD runs its commands there, and they need App and Gui
    space = type(sys)("__main__")
    space.__file__ = path
    space.App = App                                             # as every FreeCAD macro has them
    if App.GuiUp:
        import FreeCADGui
        space.Gui = FreeCADGui
    sys.argv, session._journal = [path, *map(str, args)], path
    sys.path.insert(0, folder)
    session.ListingWindow._lines = []
    notes.take()
    _any_text(sys.stdout, sys.stderr)
    try:
        exec(code, space.__dict__)                              # noqa: S102 (running it is the point)
    except SystemExit as err:
        if err.code not in (None, 0):
            result.ok, result.error = False, f"The journal ended with exit code {err.code}."
    except BaseException as err:                                # KeyboardInterrupt too: the state must be restored
        result.ok = False
        result.error = f"{type(err).__name__}: {err}"
        if "'NoneType' object" in str(err) and session.Parts.Work is None:
            result.error += " (no part is open: open one, or let the journal create it)"
        frames = traceback.extract_tb(err.__traceback__)
        mine = [f for f in frames if os.path.normcase(f.filename) == os.path.normcase(path)]
        result.line = mine[-1].lineno if mine else 0
        App.Console.PrintLog("".join(traceback.format_exception(err)))
        if not isinstance(err, Exception):
            _restore(session, was_argv, was_path, was_journal, was_modules, folder)
            raise
    _restore(session, was_argv, was_path, was_journal, was_modules, folder)
    result.output, result.notes = list(session.ListingWindow._lines), notes.take()
    return result


def _any_text(*streams):
    """print() of a character the console's code page lacks shows it escaped; it must not stop the journal."""
    for s in streams:
        if hasattr(s, "reconfigure") and getattr(s, "errors", "") == "strict":
            s.reconfigure(errors="backslashreplace")


def _raw(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _restore(session, argv, path, journal, modules, folder):
    sys.argv, sys.path[:], session._journal = argv, path, journal
    for name in set(sys.modules) - modules:         # the journal's own helper modules: read anew next time
        file = getattr(sys.modules[name], "__file__", None) or ""
        if os.path.normcase(os.path.dirname(os.path.abspath(file))).startswith(os.path.normcase(folder)) and file:
            del sys.modules[name]
    for p in session.Parts._items():
        p._steps.flush()