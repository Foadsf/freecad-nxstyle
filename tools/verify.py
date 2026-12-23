#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Repeatable local verification for NX-Style (see docs/VERIFICATION.md).

    python tools/verify.py                  # every stage that can run here
    python tools/verify.py --list           # print the plan, run nothing
    python tools/verify.py --only unit,qt   # select stages (or --skip lint)
    python tools/verify.py --require-freecad --require-qt

Stages, in order:

  unit     the full unittest suite (python -m unittest discover -s tests),
           the same command as the CI "test" job. No FreeCAD needed; the
           *_qt.py tests skip here when PySide6 is absent.
  qt       the *_qt.py tests offscreen with NXSTYLE_REQUIRE_QT=1, so a
           missing/broken PySide6 fails instead of skipping (the CI
           "qt-interactions" job's test command).
  lint     ruff check --select F,E9 . (the CI "test" job's lint), when a
           ruff binary or module is available.
  freecad  tests/fc_*.py in a real FreeCAD, each as
           ``NXSTYLE_OUT=<dir> freecadcmd tests/fc_<name>.py`` -- the
           invocation those scripts document in their own headers. The
           freecadcmd command comes from $NXSTYLE_FREECADCMD (a path, or a
           command with leading arguments such as
           "/path/FreeCAD.AppImage freecadcmd") or from PATH
           (freecadcmd / FreeCADCmd). With no freecadcmd the stage is
           SKIPPED with the reason -- never reported as passed.

The NXStyle/nxstyle/smoke*.py modules are NOT run by this harness: they are
GUI self-tests called from smoke.py inside a GUI FreeCAD started by
``launch_nx.py --smoke-test OUTDIR`` (likewise ``--tutorial OUTDIR``), which
needs a display (or Xvfb) and a GUI FreeCAD install, not freecadcmd. --list
names them as discovered-but-not-run so the gap stays visible.

A stage that cannot run here is SKIPPED and does not fail the run, unless
--require-freecad / --require-qt / --require-lint names it. The exit code is
nonzero when any stage that ran failed, or a required stage was skipped.

Standard library only, Python 3.8+ (the launcher's floor).
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
STAGES = ("unit", "qt", "lint", "freecad")
FREECADCMD_ENV = "NXSTYLE_FREECADCMD"
FREECADCMD_NAMES = ("freecadcmd", "FreeCADCmd", "freecadcmd.exe", "FreeCADCmd.exe")

PASS, FAIL, SKIPPED = "PASS", "FAIL", "SKIPPED"


@dataclass
class Command:
    """One subprocess of a stage. env values of None delete the variable."""

    argv: List[str]
    label: str = ""
    env: Dict[str, Optional[str]] = field(default_factory=dict)
    # freecad stage only: directory the script writes results*.txt into
    # (its NXSTYLE_OUT); the harness reads the PASS/FAIL lines back from
    # there because freecadcmd may drop stdout.
    results_dir: Optional[Path] = None


@dataclass
class Stage:
    name: str
    description: str
    commands: List[Command] = field(default_factory=list)
    skip_reason: Optional[str] = None     # set when the stage cannot run here
    notes: List[str] = field(default_factory=list)  # discovered-but-not-run etc.


@dataclass
class StageResult:
    name: str
    status: str                           # PASS / FAIL / SKIPPED
    detail: str = ""
    seconds: float = 0.0


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------

def discover_freecadcmd(env, which=shutil.which):
    """(command prefix list, how it was found) or (None, why not).

    $NXSTYLE_FREECADCMD wins: an existing file path is used as-is (spaces and
    all); otherwise the value is split as a command with leading arguments,
    which is how an AppImage is asked for its bundled tool
    (``FreeCAD.AppImage freecadcmd``, as launch_nx.py does). A value that
    names nothing runnable is reported, not silently replaced by PATH --
    the user pointed at a specific FreeCAD and must hear it is wrong.
    """
    raw = (env.get(FREECADCMD_ENV) or "").strip()
    if raw:
        if Path(raw).is_file():
            return [raw], "$%s" % FREECADCMD_ENV
        try:
            parts = shlex.split(raw, posix=(os.name != "nt"))
        except ValueError as e:
            return None, "$%s=%r cannot be parsed (%s)" % (FREECADCMD_ENV, raw, e)
        # a first word with a path separator in it must exist as a file;
        # only a bare name is looked up on PATH
        if parts:
            parts = [p.strip('"') for p in parts]     # non-POSIX splitting keeps the quotes
        # Windows takes both separators, so a word with either is a path, not a name
        if parts and (Path(parts[0]).is_file()
                      or (not any(s and s in parts[0] for s in (os.sep, os.altsep))
                          and which(parts[0]))):
            return parts, "$%s" % FREECADCMD_ENV
        return None, ("$%s=%r does not name an existing file or a command on PATH"
                      % (FREECADCMD_ENV, raw))
    for name in FREECADCMD_NAMES:
        found = which(name)
        if found:
            return [found], "PATH"
    return None, ("no freecadcmd on PATH and $%s is not set; install FreeCAD 1.0+ "
                  "or point $%s at its freecadcmd" % (FREECADCMD_ENV, FREECADCMD_ENV))


def discover_ruff(which=shutil.which, find_spec=None):
    """argv prefix for ruff, or None. Binary first (what CI installs), then
    ``python -m ruff`` for a venv that has the module but no script on PATH."""
    found = which("ruff")
    if found:
        return [found]
    if find_spec is None:
        import importlib.util
        find_spec = importlib.util.find_spec
    try:
        if find_spec("ruff") is not None:
            return [sys.executable, "-m", "ruff"]
    except (ImportError, ValueError):
        pass
    return None


def fc_scripts(root):
    """tests/fc_*.py for freecadcmd. A script whose header runs it with ``launch_nx.py --run`` needs the window."""
    return sorted(p for p in (root / "tests").glob("fc_*.py")
                  if "launch_nx.py --run tests/" + p.name not in p.read_text(encoding="utf-8"))


def smoke_modules(root):
    return sorted((root / "NXStyle" / "nxstyle").glob("smoke*.py"))


# --------------------------------------------------------------------------
# Plan
# --------------------------------------------------------------------------

def build_plan(root, env, python=None, which=shutil.which, ruff_argv="auto"):
    """The four stages for this checkout and environment, unfiltered.

    ruff_argv: "auto" discovers ruff; a list forces it; None forces absent
    (tests use the last two so the plan does not depend on the host).
    """
    python = python or sys.executable
    root = Path(root)
    plan = []

    plan.append(Stage(
        "unit", "full unittest suite (no FreeCAD; *_qt.py skip without PySide6)",
        [Command([python, "-m", "unittest", "discover", "-s", "tests"],
                 label="unittest discover",
                 # the qt stage owns NXSTYLE_REQUIRE_QT; a value exported in
                 # the shell must not turn this stage's skips into failures
                 env={"NXSTYLE_REQUIRE_QT": None})]))

    qt_files = sorted((root / "tests").glob("*_qt.py"))
    qt = Stage("qt", "Qt interaction tests, offscreen, PySide6 required")
    if qt_files:
        qt.commands = [Command(
            [python, "-m", "unittest", "discover", "-s", "tests", "-p", "*_qt.py"],
            label="unittest *_qt.py (%d files)" % len(qt_files),
            env={"QT_QPA_PLATFORM": "offscreen", "NXSTYLE_REQUIRE_QT": "1"})]
    else:
        qt.skip_reason = "no tests/*_qt.py in this checkout"
    plan.append(qt)

    lint = Stage("lint", "ruff check --select F,E9 . (errors only, as in CI)")
    argv = discover_ruff(which=which) if ruff_argv == "auto" else ruff_argv
    if argv:
        lint.commands = [Command(list(argv) + ["check", "--select", "F,E9", "."],
                                 label="ruff F,E9")]
    else:
        lint.skip_reason = ("ruff not found (no ruff on PATH, no ruff module); "
                            "pip install ruff==0.17.7, the version CI pins")
    plan.append(lint)

    fc = Stage("freecad", "tests/fc_*.py in a real FreeCAD (freecadcmd)")
    scripts = fc_scripts(root)
    prefix, how = discover_freecadcmd(env, which=which)
    if not scripts:
        fc.skip_reason = "no tests/fc_*.py in this checkout"
    elif prefix is None:
        fc.skip_reason = how
    else:
        fc.notes.append("freecadcmd: %s (from %s)" % (" ".join(prefix), how))
        for script in scripts:
            # NXSTYLE_OUT is filled in per run (a fresh directory per script,
            # so results.txt files cannot clobber or impersonate each other);
            # the placeholder keeps --list honest about the shape.
            fc.commands.append(Command(
                list(prefix) + [str(script.relative_to(root))],
                label=script.name,
                env={"NXSTYLE_OUT": "<fresh temp dir>"}))
    smoke = smoke_modules(root)
    if smoke:
        fc.notes.append(
            "discovered but NOT run here: %s -- GUI self-tests driven by "
            "launch_nx.py --smoke-test OUTDIR (needs a GUI FreeCAD and a "
            "display or Xvfb, not freecadcmd); tutorials likewise via "
            "launch_nx.py --tutorial OUTDIR"
            % ", ".join("NXStyle/nxstyle/" + p.name for p in smoke))
    plan.append(fc)
    return plan


def select_stages(plan, only=None, skip=None):
    """Filter a plan by --only/--skip stage names. Raises ValueError on an
    unknown name or an empty selection: verifying nothing must not pass."""
    known = [s.name for s in plan]
    for names in (only, skip):
        for name in names or ():
            if name not in known:
                raise ValueError("unknown stage %r (stages: %s)"
                                 % (name, ", ".join(known)))
    chosen = [s for s in plan
              if (not only or s.name in only) and s.name not in (skip or ())]
    if not chosen:
        raise ValueError("no stages selected (--only %s --skip %s)"
                         % (",".join(only or ()), ",".join(skip or ())))
    return chosen


# --------------------------------------------------------------------------
# Output parsing (counts for the summary; never decides pass/fail alone --
# the subprocess exit code and, for freecad, the results files do that)
# --------------------------------------------------------------------------

def parse_unittest_output(text):
    """{'ran': n, 'skipped': n, 'failures': n, 'errors': n} as far as the
    unittest summary lines state them."""
    counts = {}
    m = re.search(r"^Ran (\d+) tests?\b", text, re.M)
    if m:
        counts["ran"] = int(m.group(1))
    m = re.search(r"^(?:OK|FAILED) \((.*)\)\s*$", text, re.M)
    if m:
        for key in ("skipped", "failures", "errors", "expected failures",
                    "unexpected successes"):
            km = re.search(r"%s=(\d+)" % re.escape(key), m.group(1))
            if km:
                counts[key.replace(" ", "_")] = int(km.group(1))
    return counts


def parse_fc_results(text):
    """(pass count, fail count) from an fc_*.py results file's lines."""
    passed = len(re.findall(r"^PASS ", text, re.M))
    failed = len(re.findall(r"^FAIL ", text, re.M))
    return passed, failed


def _unittest_detail(counts):
    if "ran" not in counts:
        return ""
    bits = ["%d ran" % counts["ran"]]
    for key in ("failures", "errors", "skipped"):
        if counts.get(key):
            bits.append("%d %s" % (counts[key], key))
    return ", ".join(bits)


# --------------------------------------------------------------------------
# Running
# --------------------------------------------------------------------------

def _default_runner(argv, env, cwd, timeout):
    """(exit code, combined output). A timeout is a failure, not a hang."""
    try:
        proc = subprocess.run(argv, env=env, cwd=str(cwd), timeout=timeout or None,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              universal_newlines=True, errors="replace")
        return proc.returncode, proc.stdout or ""
    except subprocess.TimeoutExpired as e:
        out = e.output or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return 124, out + "\n[verify] timed out after %s s: %s\n" % (timeout, " ".join(argv))
    except OSError as e:
        return 127, "[verify] could not start %s: %s\n" % (argv[0], e)


def run_stage(stage, root, base_env, runner=_default_runner, timeout=0, emit=print):
    if stage.skip_reason:
        emit("== %s: SKIPPED -- %s" % (stage.name, stage.skip_reason))
        return StageResult(stage.name, SKIPPED, stage.skip_reason)
    started = time.time()
    failures = []
    details = []
    for command in stage.commands:
        env = dict(base_env)
        for key, value in command.env.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        results_dir = None
        if stage.name == "freecad":
            # Each fc_*.py writes results.txt (fc_carbon.py:
            # carbon-results.txt) into $NXSTYLE_OUT and some do not create
            # the directory, so the harness creates a fresh one per script.
            results_dir = Path(tempfile.mkdtemp(prefix="nxstyle-verify-"))
            env["NXSTYLE_OUT"] = str(results_dir)
        emit("== %s: %s" % (stage.name, " ".join(command.argv)))
        code, output = runner(command.argv, env, root, timeout)
        if output.strip():
            emit(output.rstrip("\n"))
        ok = code == 0
        detail = ""
        if stage.name in ("unit", "qt"):
            detail = _unittest_detail(parse_unittest_output(output))
            if "ran" not in parse_unittest_output(output):
                ok = False       # no unittest summary: it did not run as claimed
                detail = (detail + " " if detail else "") + "no unittest summary in output"
        elif stage.name == "lint":
            m = re.search(r"Found (\d+) errors?", output)
            detail = ("%s errors" % m.group(1)) if m else (
                "all checks passed" if "All checks passed" in output else "")
        elif stage.name == "freecad":
            # freecadcmd exits 0 on an uncaught exception and may drop
            # stdout (the fc_*.py headers say so); the scripts guard with
            # os._exit, but a script that never got that far -- an import
            # error before its try block -- would still exit 0. Believe
            # only the results file: at least one PASS, no FAIL.
            text = ""
            for path in sorted(results_dir.glob("*results*.txt")):
                text += path.read_text(encoding="utf-8", errors="replace")
            passed, failed = parse_fc_results(text)
            detail = "%s: %d passed, %d failed" % (command.label, passed, failed)
            if failed or not passed:
                ok = False
                if not text:
                    detail += " (no results file: the script left no evidence it ran)"
            shutil.rmtree(str(results_dir), ignore_errors=True)
        if detail:
            details.append(detail)
        if not ok:
            failures.append(command.label or " ".join(command.argv))
            emit("== %s: FAILED (%s, exit %d)" % (stage.name, command.label, code))
    status = FAIL if failures else PASS
    return StageResult(stage.name, status, "; ".join(details),
                       time.time() - started)


def aggregate(results, required=()):
    """Exit code for a run: 1 when a stage failed or a required stage was
    skipped (or, defensively, missing); 0 otherwise. Plain skips pass."""
    by_name = dict((r.name, r) for r in results)
    for result in results:
        if result.status == FAIL:
            return 1
    for name in required:
        result = by_name.get(name)
        if result is None or result.status == SKIPPED:
            return 1
    return 0


def print_plan(plan, required=(), emit=print):
    for stage in plan:
        emit("%s: %s" % (stage.name, stage.description))
        if stage.skip_reason:
            mark = " (REQUIRED: this would fail the run)" if stage.name in required else ""
            emit("  SKIPPED -- %s%s" % (stage.skip_reason, mark))
        for command in stage.commands:
            env_bits = ["%s=%s" % (k, v) for k, v in sorted(command.env.items())
                        if v is not None]
            emit("  $ %s%s" % ((" ".join(env_bits) + " ") if env_bits else "",
                                " ".join(shlex.quote(a) for a in command.argv)))
        for note in stage.notes:
            emit("  note: %s" % note)


def print_summary(results, required=(), emit=print):
    emit("")
    emit("%-8s %-8s %6s  %s" % ("stage", "result", "time", "detail"))
    for r in results:
        detail = r.detail
        if r.status == SKIPPED and r.name in required:
            detail += " [required: counts as failure]"
        emit("%-8s %-8s %5.1fs  %s" % (r.name, r.status, r.seconds, detail))


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _stage_list(value):
    return [v.strip() for v in value.split(",") if v.strip()]


def main(argv=None, env=None, runner=_default_runner, emit=print):
    parser = argparse.ArgumentParser(
        description="Run NX-Style's verification stages (docs/VERIFICATION.md).")
    parser.add_argument("--only", type=_stage_list, metavar="STAGES",
                        help="comma-separated stages to run (%s)" % ",".join(STAGES))
    parser.add_argument("--skip", type=_stage_list, metavar="STAGES",
                        help="comma-separated stages to leave out")
    parser.add_argument("--list", action="store_true",
                        help="print the plan and exit without running anything")
    parser.add_argument("--require-freecad", action="store_true",
                        help="fail if the freecad stage is skipped (CI host job)")
    parser.add_argument("--require-qt", action="store_true",
                        help="fail if the qt stage is skipped")
    parser.add_argument("--require-lint", action="store_true",
                        help="fail if the lint stage is skipped (ruff absent)")
    parser.add_argument("--timeout", type=int, default=0, metavar="SECONDS",
                        help="per-command timeout (default: none)")
    parser.add_argument("--root", type=Path, default=ROOT,
                        help="checkout to verify (default: this file's repository)")
    args = parser.parse_args(argv)
    env = dict(os.environ if env is None else env)
    required = tuple(name for name, flag in (("freecad", args.require_freecad),
                                             ("qt", args.require_qt),
                                             ("lint", args.require_lint)) if flag)
    plan = build_plan(args.root, env)
    try:
        chosen = select_stages(plan, only=args.only, skip=args.skip)
    except ValueError as e:
        parser.error(str(e))
    excluded_required = [n for n in required if n not in [s.name for s in chosen]]
    if excluded_required:
        parser.error("--require-%s but that stage is excluded by --only/--skip"
                     % excluded_required[0])
    if args.list:
        print_plan(chosen, required=required, emit=emit)
        return 0
    results = [run_stage(stage, args.root, env, runner=runner,
                         timeout=args.timeout, emit=emit) for stage in chosen]
    print_summary(results, required=required, emit=emit)
    return aggregate(results, required=required)


if __name__ == "__main__":
    sys.exit(main())
