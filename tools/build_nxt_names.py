# SPDX-License-Identifier: LGPL-2.1-or-later
"""Rebuild NXStyle/nxstyle/resources/nxt/nx_names.qm from nx_names.ts: NX's names for FreeCAD-Nxt's words,
which nxstyle/nxt.py installs as a Qt translator while Nxt is on. Uses Qt's lrelease from a FreeCAD install
(FreeCAD ships it in lib/qt6/bin on Windows) or from PATH.

    python tools/build_nxt_names.py                 # lrelease next to the FreeCAD the launcher finds
    python tools/build_nxt_names.py C:/path/lrelease.exe
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import launch_nx  # noqa: E402

TS = ROOT / "NXStyle" / "nxstyle" / "resources" / "nxt" / "nx_names.ts"


def find_lrelease():
    # candidate paths only: finding lrelease must not execute every freecadcmd probe
    for exe in launch_nx.candidate_executables():
        install = launch_nx.Install(exe, None)
        root = install.exe.parent.parent
        for cand in (root / "lib" / "qt6" / "bin" / "lrelease.exe", root / "bin" / "lrelease",
                     root / "lib" / "qt6" / "bin" / "lrelease"):
            if cand.is_file():
                return cand
    found = shutil.which("lrelease") or shutil.which("lrelease-qt6")
    return Path(found) if found else None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) > 1:
        print(__doc__)
        return 2
    tool = Path(argv[0]) if argv else find_lrelease()
    if tool is None or not tool.is_file():
        print("lrelease not found: pass its path (FreeCAD ships it in lib/qt6/bin)")
        return 1
    env = dict(os.environ)
    # only the FreeCAD layout (FreeCAD/lib/qt6/bin/lrelease.exe -> FreeCAD/bin, for the Qt DLLs);
    # a PATH-found lrelease gets no invented bin folder prepended
    parts = tool.resolve().parts
    if len(parts) >= 4 and parts[-2] == "bin" and parts[-3] in ("qt6", "qt5") and parts[-4] == "lib":
        qt_bin = tool.resolve().parents[3] / "bin"
        if qt_bin.is_dir():
            env["PATH"] = f"{qt_bin}{os.pathsep}{env.get('PATH', '')}"
    return subprocess.run([str(tool), str(TS), "-qm", str(TS.with_suffix(".qm"))], env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
