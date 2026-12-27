# SPDX-License-Identifier: LGPL-2.1-or-later
"""The icon contact sheet CI renders (tools/preview_icons.py) is written."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from PySide6 import QtSvg  # noqa: F401
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_QT") == "1":
        raise
    QtSvg = None

TOOL = Path(__file__).resolve().parents[1] / "tools" / "preview_icons.py"


@unittest.skipIf(QtSvg is None, "PySide6 required to render the contact sheet")
class PreviewIcons(unittest.TestCase):
    def test_the_contact_sheet_is_saved_as_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sheet" / "icon-preview.png"
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            run = subprocess.run([sys.executable, str(TOOL), "--out", str(out)], capture_output=True,
                                 text=True, env=env, timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(out.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual([p.name for p in out.parent.iterdir()], ["icon-preview.png"])


if __name__ == "__main__":
    unittest.main()
