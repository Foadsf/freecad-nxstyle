# Verification

How NX-Style is checked, what each check proves, and what none of them prove.
The one command is:

```sh
python tools/verify.py            # every stage that can run on this machine
python tools/verify.py --list     # print the plan, run nothing
```

`tools/verify.py` is standard-library only and runs on Python 3.8+, the
launcher's floor. It runs the stages below in order, prints each stage's
output, and ends with a summary table (stage / result / time / counts where
the output states them). The exit code is nonzero when any stage that ran
failed.

## Stages

| Stage | Command | Needs | Proves | Does not prove |
|---|---|---|---|---|
| `unit` | `python -m unittest discover -s tests` | Python only | The pure-Python cores, launcher, ribbon JSON, engineering maths and mocked-host UI logic behave as the tests state. This is the CI `test` job's command. | Anything about a real FreeCAD: the host is mocked or absent. The `*_qt.py` tests skip in this stage when PySide6 is missing. |
| `qt` | `python -m unittest discover -s tests -p '*_qt.py'` with `QT_QPA_PLATFORM=offscreen`, `NXSTYLE_REQUIRE_QT=1` | PySide6 + Qt runtime libraries | Real Qt widgets, icons, keyboard interaction and finder behaviour, offscreen. `NXSTYLE_REQUIRE_QT=1` makes a missing/broken PySide6 fail instead of skip. | FreeCAD integration: FreeCAD's host services are stubbed in these tests. |
| `lint` | `ruff check --select F,E9 .` | ruff (CI pins `ruff==0.17.7`) | No undefined names / syntax errors (errors only, as in CI). | Style, typing, or correctness. |
| `freecad` | `NXSTYLE_OUT=<fresh dir> freecadcmd tests/fc_*.py`, once per script | A real FreeCAD 1.0+ with `freecadcmd` | The `fc_*.py` behaviour claims against a real FreeCAD kernel: document/assembly semantics, STEP round trips, release packages, clearance/claims geometry. | The GUI: no ribbon, no dialogs, no mouse/keyboard. See "Not covered" below. |

Select stages with `--only unit,qt` or `--skip lint`. `--timeout SECONDS`
bounds each subprocess (default: no bound; CI passes `--timeout 1800`).

### Skipped is not passed

A stage that cannot run on this machine is reported `SKIPPED` with the
reason, and does not fail the run — a laptop without FreeCAD should still get
a useful unit/Qt/lint verdict. But a skip is never dressed up as a pass, and
three flags turn a skip into a failure for machines that are supposed to
have the dependency:

```sh
python tools/verify.py --require-freecad --require-qt --require-lint
```

CI's `freecad-host` job runs exactly that. Requiring a stage that `--only` /
`--skip` excluded is a usage error, as is selecting no stages at all:
verifying nothing must not exit 0.

### Finding freecadcmd

The `freecad` stage looks for its command in this order:

1. `$NXSTYLE_FREECADCMD` — either a path to a `freecadcmd` binary
   (`/usr/lib/freecad/bin/freecadcmd`,
   `C:\Program Files\FreeCAD 1.1\bin\freecadcmd.exe`), or a command with
   leading arguments for an AppImage, which runs its bundled tool when named
   first: `NXSTYLE_FREECADCMD="/path/FreeCAD_1.1.4-Linux-x86_64-py311.AppImage freecadcmd"`.
   A value that names nothing runnable is reported as the skip reason; the
   harness does not silently fall back to some other FreeCAD on `PATH`,
   because you pointed at a specific one.
2. `freecadcmd` / `FreeCADCmd` on `PATH`.

A script that needs the window says `launch_nx.py --run` in its header and is not part of this stage; run it that way (for the dialogs: `fc_direct_ui.py`, `fc_assembly_panels.py`, `fc_analysis_dialogs.py` and `fc_topopt_ui.py`; `--env NXSTYLE_ONLY=compare` runs only the parts of one whose name contains that). Each `tests/fc_*.py` script documents its own invocation in its header
(`NXSTYLE_OUT=folder freecadcmd tests/fc_<name>.py`); the harness mirrors
that, with a fresh `NXSTYLE_OUT` directory per script (some scripts do not
create it, and their `results.txt` files must not clobber each other).

A script passes only on evidence: exit code 0 **and** a results file
(`results.txt`, or `carbon-results.txt` for `fc_carbon.py`) containing at
least one `PASS` line and no `FAIL` line. This matters because `freecadcmd`
exits 0 on an uncaught exception and may drop stdout — the scripts guard
with `os._exit`, but a script that dies before its guard (an import error,
say) would otherwise look green. No results file means the stage fails with
that stated, not that it passed quietly.

## In CI

`.github/workflows/ci.yml` has five jobs. Apart from `freecad-host`, they
keep their own commands, which the harness mirrors where it has a stage:

- `motion` (Ubuntu/Windows): installs the pinned JModelica and runs the
  Motion, robot and optimizer unit tests against it.
- `qt-interactions` (Ubuntu/Windows): the `qt` stage's command, plus an icon
  contact sheet.
- `test` (Ubuntu/Windows, submodules checked out,
  `NXSTYLE_REQUIRE_VENDOR=1` so the pinned-submodule tests run instead of
  skipping): lint + the `unit` stage's command.
- `launcher-compat` (Python 3.8/3.10, macOS): the launcher compiles and
  answers `--help`/`--list`.
- `freecad-host` (Ubuntu 22.04 and 24.04, submodules checked out): the only
  job that runs a real FreeCAD. It fetches the official FreeCAD AppImage
  pinned by version and SHA-256 in `packaging/freecad.json` (the same asset
  the release bundles carry; `packaging/bundle.py fetch` refuses a download
  that does not match the pin), unpacks it with `--appimage-extract`, points
  `NXSTYLE_FREECADCMD` at the unpacked `AppRun freecadcmd`, and runs
  `python tools/verify.py --require-freecad --require-qt --require-lint`.
  It installs the pinned JModelica first, as the `motion` job does, and sets
  `NXSTYLE_REQUIRE_JMODELICA=1`, so the Motion, robot and optimizer checks
  fail rather than skip without it (numpy and SciPy are installed for the
  unit stage).

Why not `apt install freecad`? Checked 2026-12-11: Ubuntu 22.04's universe
carries FreeCAD 0.19.2 and Ubuntu 24.04 has no `freecad` candidate at all,
while NX-Style requires FreeCAD 1.0 or newer (README). An apt leg would test
an unsupported host or fail to install. The matrix therefore varies the host
OS (glibc, system libraries), **not** the FreeCAD version — both legs run
the pinned FreeCAD. Testing a second FreeCAD version needs a second pin in
`packaging/freecad.json`; until one exists, "works on FreeCAD X and Y" is
only as proven as the release workflow's bundle checks and manual runs.

## Not covered by this harness

- **The GUI self-test and tutorial replay.** `NXStyle/nxstyle/smoke*.py` are
  modules called from `smoke.py` inside a GUI FreeCAD, not scripts for
  `freecadcmd`; `--list` names them as discovered-but-not-run so the gap
  stays visible. Run them the way they are meant to be run, against a GUI
  FreeCAD install with a display (or Xvfb on Linux):

  ```sh
  python launch_nx.py --smoke-test OUTDIR     # results in OUTDIR/smoke.json
  python launch_nx.py --tutorial OUTDIR       # --tutorials G,H picks some
  ```

  These drive the real UI (synthetic mouse/keyboard, ribbon lookups, sketch
  editing) in a throwaway profile and are the strongest behaviour evidence
  the project has — and they are not in CI. The release workflow runs a
  reduced smoke (`NXSTYLE_SMOKE_ONLY=s_static,s_icon_theme,s_document,s_strata`)
  against each built bundle, which is a start-up check, not the full suite.
- **Windows/macOS FreeCAD hosts.** The `freecad` stage itself is portable
  (point `NXSTYLE_FREECADCMD` at the install), but no CI job runs it there.
- **FreeCAD versions other than the pin**, as above. The README's tested
  range (1.0.2 and 1.1.4) rests on manual runs.
- **Anything visual** beyond what the Qt tests assert programmatically:
  pixel-level NX likeness is judged by screenshots, not by this harness.

## Adding a check

- A behaviour that needs a real FreeCAD kernel but no GUI: add
  `tests/fc_<name>.py` following the existing scripts' contract — header
  stating the `NXSTYLE_OUT=... freecadcmd tests/fc_<name>.py` invocation,
  `PASS `/`FAIL ` lines appended to `$NXSTYLE_OUT/results.txt`, and
  `os._exit(1 if failures else 0)` at the end. The harness discovers it by
  glob; no registration needed.
- A GUI behaviour: add it to the smoke suite (`NXStyle/nxstyle/smoke*.py`,
  called from `smoke.py`) and, where the logic allows, a mocked-host unit or
  Qt test so CI sees it without a display.
- The harness's own logic is tested in `tests/test_verify_harness.py`
  (plan construction, freecadcmd discovery, exit-code aggregation, and the
  no-evidence-no-pass rule), with subprocesses faked.
