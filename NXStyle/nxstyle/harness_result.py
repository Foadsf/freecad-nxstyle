# SPDX-License-Identifier: LGPL-2.1-or-later
"""The result file of a self-test or tutorial run, as the launcher accepts it (no FreeCAD needed).

The launcher (launch_nx.py) accepts a run only from a result that says it is this run's and that the run
finished: the schema, the harness, the run ID the launcher passed in NXSTYLE_RUN_ID, status "complete",
and every planned step listed as run. A stale file from an earlier run, an empty or truncated one, or one
written by a run that stopped half way therefore fails, whatever it says inside.

The file is written atomically (a temporary file renamed over it), so a crash while writing leaves the
previous file, which the run ID then rejects, never a half-written one.

Check statuses: "pass", "fail", and "skipped" (the capability it needs is absent in this FreeCAD, e.g. no
pythonocc); skipped checks are counted apart, never as passes.
"""

import json
import os

SCHEMA = "nxstyle-harness/1"
STATUSES = ("pass", "fail", "skipped")
# A tutorial step's outcome (tutorial.py SAME/DIFFERS/MISSING/LIMIT/FAIL and "skipped"): only FAILED
# fails a run, so an outcome outside this set must never be read as a pass.
OUTCOMES = ("same", "differs", "missing", "limit", "skipped", "FAILED")
# Every tutorial the replay knows (tutorial.py ALL_TUTORIALS; launch_nx.py carries its own copy for
# --tutorials validation, and a unit test keeps the two the same).
TUTORIAL_KEYS = ("A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O", "P", "Q", "R",
                 "S", "T", "U", "V", "W", "X", "Y", "Z", "AA", "AB", "AC", "AD", "AE", "AF", "AG", "AH",
                 "AJ", "AK", "AL", "AM", "AN", "AO", "AP", "AQ", "AR", "AS", "AT", "AU", "AV", "AW", "AX",
                 "AY", "AZ", "BA", "BB", "BC", "BD", "BE", "BF", "BG", "BH", "BI", "BJ", "BK")
# Tutorials that replay on a bundled add-on's workbench: key -> (workbench, NXSTYLE_*_EXPECTED env).
TUTORIAL_WORKBENCHES = {"O": ("KatydidWorkbench", "NXSTYLE_KATYDID_EXPECTED"),
                        "P": ("KatydidWorkbench", "NXSTYLE_KATYDID_EXPECTED"),
                        "Q": ("KatydidWorkbench", "NXSTYLE_KATYDID_EXPECTED"),
                        "R": ("KatydidWorkbench", "NXSTYLE_KATYDID_EXPECTED"),
                        "W": ("SMWorkbench", "NXSTYLE_SHEETMETAL_EXPECTED"),
                        "AD": ("LCInterlockingWorkbench", "NXSTYLE_LCINTERLOCKING_EXPECTED")}


def run_id():
    return os.environ.get("NXSTYLE_RUN_ID", "")


def _numbered(names):
    """Repeats told apart ("s_wait", "s_wait#2"): the self-test plans some steps more than once, and the
    judge refuses a list that names one step twice."""
    seen, out = {}, []
    for name in names:
        seen[name] = seen.get(name, 0) + 1
        out.append(name if seen[name] == 1 else f"{name}#{seen[name]}")
    return out


def write(path, harness, payload, planned, ran):
    """Write payload (a dict with "checks" or "steps") with the contract fields; atomic."""
    data = dict(payload)
    data.update(schema=SCHEMA, harness=harness, run_id=run_id(), status="complete",
                planned=_numbered(planned), ran=_numbered(ran))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, default=str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return data


def tutorial_request_problems(wanted, workbenches, expected):
    """Why a requested tutorial list cannot be replayed as asked: an unknown key (a typo must not
    silently shrink the run), or a tutorial whose add-on workbench is absent although the launcher
    expected it loaded (it failed to load, or was never installed -- as opposed to turned off with
    --no-katydid/--no-sheetmetal/--no-lcinterlocking, which the launcher reports as not expected and
    which drops those tutorials by design). wanted: the keys asked for, dependencies included;
    workbenches: Gui.listWorkbenches(); expected: {env name: bool}."""
    problems = []
    unknown = [w for w in wanted if w not in TUTORIAL_KEYS]
    if unknown:
        problems.append(f"unknown tutorial(s) {', '.join(unknown)} (known: {','.join(TUTORIAL_KEYS)})")
    if not wanted:
        problems.append("no tutorials requested")
    for key in wanted:
        wb, env = TUTORIAL_WORKBENCHES.get(key, (None, None))
        if wb is not None and wb not in workbenches and expected.get(env, True):
            problems.append(f"tutorial {key} needs {wb}, which is not loaded "
                            f"(the add-on failed to load or is not installed; turn it off explicitly to skip {key})")
    return problems


def smoke_only_problems(only, available):
    """NXSTYLE_SMOKE_ONLY names that are not smoke steps: a typo must not pass a subset as the run."""
    return [name for name in only if name not in available]


# FreeCAD's own notices: a window with an OK that only says what a command has just done. FreeCAD shows this one
# when a constraint takes the place of a weaker one (a tangency at a line's end replaces the end lying on the circle).
FREECAD_NOTICES = ("Sketcher Constraint Substitution",)


def expected_modals(seen):
    """The recorded modal dialogs that do not fail a replay: accepted by the step that expected them, or a notice."""
    return [s for s in seen if str(s).endswith(" -> accepted") or str(s) in FREECAD_NOTICES]


def unexpected_modals(seen):
    """The modal dialogs a tutorial replay met that no step expected: ModalWatcher records an expected
    dialog it accepted with a ' -> accepted' suffix, and a step that uses a dialog as evidence takes it
    out of the list (ModalWatcher.consume). FreeCAD's notices ask nothing. Everything else was
    auto-rejected unasked."""
    expected = expected_modals(seen)
    return [s for s in seen if s not in expected]


def typed_readback_problem(got, value, tol, text, field):
    """A typed number the field did not read back as typed, as a problem string (None when it did).
    got is the field's rawValue/value: a number, a Quantity-like object with a numeric .Value, or
    anything else -- which is a problem too, never a silent skip of the readback check."""
    if isinstance(got, bool):
        got = None
    elif not isinstance(got, (int, float)):
        got = getattr(got, "Value", None)
        if isinstance(got, bool) or not isinstance(got, (int, float)):
            got = None
    if got is None:
        return f"typed '{text}' into {field}, the field's value could not be read back as a number"
    if abs(got - float(value)) > tol:
        return f"typed '{text}' into {field}, the field read {got:g}"
    return None


def nxt_features_problems(res):
    """What of Nxt's features (smoke_nxt._features' recorded outcomes) did not work: an exception a
    probe caught, or a feature that did not do what it was tried for. Empty means they all worked;
    the smoke check fails on anything here instead of passing on 'tried'."""
    problems = []
    for name, outcome in res.items():
        if isinstance(outcome, dict) and "error" in outcome:
            problems.append(f"{name}: {outcome['error']}")
    def got(name):
        outcome = res.get(name)
        return outcome if isinstance(outcome, dict) and "error" not in outcome else {}
    if got("menu").get("View > FreeCAD-Nxt") is not True:
        problems.append(f"menu: no FreeCAD-Nxt entry in the View menu ({res.get('menu')})")
    rollback = got("rollback")
    if rollback.get("tip after rolling back") != "Sketch" or rollback.get("tip after rolling forward") != "Pad":
        problems.append(f"rollback: tip went {rollback.get('tip after rolling back')!r} then "
                        f"{rollback.get('tip after rolling forward')!r}, not Sketch then Pad")
    isolate = got("isolate")
    if not (isolate.get("active") and isolate.get("body hidden") and isolate.get("exited, body shown")):
        problems.append(f"isolate: {isolate}")
    if got("section view").get("open") is not True:
        problems.append(f"section view: did not open ({res.get('section view')})")
    if got("property inspector").get("open") is not True:
        problems.append(f"property inspector: did not open ({res.get('property inspector')})")
    if got("quick mass").get("shown") is not True:
        problems.append(f"quick mass: not shown ({res.get('quick mass')})")
    gizmos = got("pad gizmos")
    if not (gizmos.get("linear handles") or 0) > 0 or gizmos.get("EnableGizmos") is not True:
        problems.append(f"pad gizmos: {gizmos}")
    fillet = got("fillet")
    if not fillet.get("made") or not fillet.get("valid") or not all(fillet["valid"]):
        problems.append(f"fillet: made {fillet.get('made')}, valid {fillet.get('valid')}")
    return problems
