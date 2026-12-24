# SPDX-License-Identifier: LGPL-2.1-or-later
"""Opening a part written by Siemens NX, with the separate program nxprt2fcstd when it is installed.

It is a program of its own, not part of NX-Style: reading Parasolid data needs a schema file that comes with NX,
which NX-Style cannot give away. NX-Style looks for it as a Python module, or in the folder that the environment
variable NXPRT2FCSTD names (a checkout, or its src folder). The converted part holds the solid, not its features.
"""

import importlib.util
import os
import shutil
import subprocess
import sys

import FreeCAD as App

from .core import NXException, notes

VARIABLE = "NXPRT2FCSTD"


def _folder():
    """The folder that holds the package nxprt2fcstd, or None."""
    given = os.environ.get(VARIABLE, "")
    for folder in (given, os.path.join(given, "src")) if given else ():
        if os.path.isfile(os.path.join(folder, "nxprt2fcstd", "__main__.py")):
            return folder
    spec = importlib.util.find_spec("nxprt2fcstd")
    return os.path.dirname(os.path.dirname(spec.origin)) if spec is not None and spec.origin else None


def available():
    return _folder() is not None


def _python():
    here = os.path.join(App.getHomePath(), "bin")
    for name in ("python.exe", "python", "python3"):
        if os.path.isfile(os.path.join(here, name)):
            return os.path.join(here, name)
    if os.path.basename(sys.executable).lower().startswith("python"):
        return sys.executable
    return shutil.which("python3") or shutil.which("python")


def convert(path):
    """Write the .FCStd beside the .prt; returns its path."""
    folder = _folder()
    if folder is None:
        raise NXException(f"{path} is an NX file. NX-Style reads it through nxprt2fcstd, which is not installed: "
                          f"set {VARIABLE} to its folder, or export the part from NX as STEP")
    python = _python()
    if python is None:
        raise NXException("no Python was found to run nxprt2fcstd with")
    env = {**os.environ, "PYTHONPATH": folder}
    console = next((p for p in (os.path.join(App.getHomePath(), "bin", n) for n in
                                ("freecadcmd.exe", "FreeCADCmd.exe", "freecadcmd", "FreeCADCmd"))
                    if os.path.isfile(p)), None)
    if console:
        env.setdefault("FREECADCMD", console)
    flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
    try:
        done = subprocess.run([python, "-m", "nxprt2fcstd", path], env=env, capture_output=True, text=True,
                              timeout=600, encoding="utf-8", errors="replace", check=False, **flags)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise NXException(f"nxprt2fcstd: {err}") from None
    out = os.path.splitext(path)[0] + ".FCStd"
    if done.returncode != 0 or not os.path.isfile(out):
        said = (done.stderr or done.stdout).strip().splitlines()
        raise NXException(f"nxprt2fcstd could not read {path}: {said[-1] if said else done.returncode}")
    notes.add(f"{os.path.basename(path)} was converted to {out}: its solid, without its features")
    return out