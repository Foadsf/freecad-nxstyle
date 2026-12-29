# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bring the pictures of a tutorial replay to the documentation:

    python launch_nx.py --tutorial out --tutorials A,BH
    python tools/pictures.py out

docs/results/pictures.json says which picture of the replay each documentation picture is. The pictures are the
replay's own, only written smaller (PNG, no colour is changed). Prints what was taken and what the folders lack;
--list shows the documentation pictures no replay makes (the self-test's and hand-taken ones).
"""

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "docs" / "modules" / "ROOT" / "images"
MAP = ROOT / "docs" / "results" / "pictures.json"


def find(name, folders):
    """The newest picture of that name in the folders, or None."""
    found = [f / name for f in folders if (f / name).is_file()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def take(source, target):
    """Write source to target, as small as PNG goes without loss."""
    from PIL import Image
    with Image.open(source) as im:
        clear = "A" in im.getbands() and im.getchannel("A").getextrema()[0] < 255     # a round menu has clear corners
        im.convert("RGBA" if clear else "RGB").save(target, optimize=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="*", type=Path, help="output folders of launch_nx.py --tutorial")
    ap.add_argument("--only", help="comma-separated beginnings of documentation picture names")
    ap.add_argument("--list", action="store_true", help="the documentation pictures that no replay makes")
    args = ap.parse_args(argv)
    table = json.loads(MAP.read_text(encoding="utf-8"))
    if args.list:
        print("\n".join(sorted(p.name for p in IMAGES.glob("*.png") if p.name not in table)))
        return 0
    wanted = tuple(w.strip() for w in args.only.split(",")) if args.only else ("",)
    taken, missing = [], []
    for name, source in table.items():
        if not name.startswith(wanted):
            continue
        found = find(source, args.folders)
        if found is None:
            missing.append(f"{name} (from {source})")
        else:
            take(found, IMAGES / name)
            taken.append(name)
    print(f"{len(taken)} taken: {', '.join(taken)}")
    if missing:
        print(f"{len(missing)} not in these folders: {', '.join(missing)}")
    return 0 if taken else 1


if __name__ == "__main__":
    raise SystemExit(main())