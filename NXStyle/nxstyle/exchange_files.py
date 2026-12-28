# SPDX-License-Identifier: LGPL-2.1-or-later
"""Finding the files an assembly refers to, beside the assembly only (no FreeCAD)."""

from __future__ import annotations

import os
import re

MAX_FOLDERS = 500
MAX_LEVELS = 2


class Folder:
    """The files beside an assembly, by name; nothing outside its folder is ever opened.

    A file may name its parts by any path, also one on somebody else's computer or on a
    network drive.  Only the last piece of that path is used, and only to look it up in
    the folder of the assembly and two levels below.
    """

    def __init__(self, folder: str, extension: str) -> None:
        self.folder, self.extension, self._names = folder, extension, None

    def find(self, name: str) -> str | None:
        if self._names is None:
            self._names = {}
            for number, (at, folders, files) in enumerate(os.walk(self.folder)):
                if at[len(self.folder):].count(os.sep) >= MAX_LEVELS or number > MAX_FOLDERS:
                    folders[:] = []
                folders.sort()
                for file in sorted(files):
                    if file.lower().endswith(self.extension):
                        self._names.setdefault(file.lower(), os.path.join(at, file))
        plain = re.split(r"[\\/]", name)[-1].lower()
        return self._names.get(plain if plain.endswith(self.extension) else plain + self.extension)
